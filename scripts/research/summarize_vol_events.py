"""Apply the vol-v3 rule to VOL_EVENTS lines; the test window stays sealed.

Spec: docs/superpowers/specs/2026-11-08-event-aware-range-forecast-design.md
On validation (fit on train), HAR_RANGE_SEASONAL_EVENTS passes against
HAR_RANGE_SEASONAL only if all hold:
  R_E = 1 - MSE_candidate,E / MSE_baseline,E >= 0.10   (horizons touching an event)
  Diebold-Mariano on E, daily means, Newey-West lag 10 days: one-sided p <= 0.05
  R_N = 1 - MSE_candidate,N / MSE_baseline,N >= -0.01  (all other horizons)
The first scoring appends one vol-v3-score event. The test window opens once, only
after a validation pass, recorded as vol-v3-open-test; its result is recorded once
as vol-v3-test. It was opened once before for vol-v1, which is disclosed with it.

Usage: python3 -m scripts.research.summarize_vol_events LOG [--open-test --reason TEXT]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts.research.summarize_baseline import (
    DEFAULT_LEDGER,
    RESEARCH_SYMBOL,
    ledger_key_symbol,
    read_text,
)
from scripts.research.summarize_edge import append_events, read_ledger
from scripts.research.summarize_volatility import event_prefix, newey_west_t, one_sided_p

MIN_EVENT_REDUCTION = 0.10
MAX_OTHER_HARM = -0.01
ALPHA = 0.05
WINDOWS = ("train", "validation", "test")


class Refused(ValueError):
    """The logs or the ledger do not allow this step."""


def pair_key(symbol: str | None = None) -> str:
    return f"{ledger_key_symbol(symbol or RESEARCH_SYMBOL)}:VOL:HAR_RANGE_SEASONAL_EVENTS@vol-v3|15m"


def read_lines(paths: list[Path]) -> dict[str, dict]:
    windows: dict[str, dict] = {}
    for path in paths:
        for text in read_text(path).splitlines():
            if not text.startswith("VOL_EVENTS,"):
                continue
            line = json.loads(text.split(",", 1)[1])
            if line["symbol"] != RESEARCH_SYMBOL or line["timeframe"] != "15m":
                raise Refused(f"{path.name}: lines for {line['symbol']} {line['timeframe']}")
            if line["window"] in windows and windows[line["window"]] != line:
                raise Refused(f"{line['window']} differs between logs")
            windows[line["window"]] = line
    if not windows:
        raise Refused("no VOL_EVENTS lines")
    return windows


def assess(line: dict | None) -> dict | None:
    if not line or line["status"] != "OK" or not line["mseBaselineEvent"] or not line["mseBaselineOther"]:
        return None
    t = newey_west_t(line["dailyLossDiffEvent"])
    p = None if t is None else one_sided_p(t)
    reduction_event = 1 - line["mseCandidateEvent"] / line["mseBaselineEvent"]
    reduction_other = 1 - line["mseCandidateOther"] / line["mseBaselineOther"]
    return {
        "reductionEvent": reduction_event,
        "pEvent": p,
        "reductionOther": reduction_other,
        "originsEvent": line["originsEvent"],
        "originsOther": line["originsOther"],
        "days": len(line["dailyLossDiffEvent"]),
        "passed": p is not None
        and reduction_event >= MIN_EVENT_REDUCTION
        and p <= ALPHA
        and reduction_other >= MAX_OTHER_HARM,
    }


def describe(result: dict | None) -> str:
    if not result:
        return "-"
    p = "-" if result["pEvent"] is None else f"{result['pEvent']:.5f}"
    return (
        f"R_E {result['reductionEvent']:+.3f}  p {p}  R_N {result['reductionOther']:+.3f}  "
        f"({result['originsEvent']} event / {result['originsOther']} other origins, "
        f"{result['days']} event days)  {'PASS' if result['passed'] else 'FAIL'}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--open-test", action="store_true")
    parser.add_argument("--reason")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    args = parser.parse_args(argv)
    if args.open_test and not (args.reason and args.reason.strip()):
        parser.error("--open-test needs --reason; every opening is recorded")
    try:
        windows = read_lines(args.logs)
        events = read_ledger(args.ledger)
        recorded = next(
            (e for e in events if e.get("event") == "vol-v3-score" and e.get("pair") == pair_key()),
            None,
        )
        validation = assess(windows.get("validation"))
        if recorded is None and validation is not None:
            recorded = {
                "event": "vol-v3-score",
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "symbol": RESEARCH_SYMBOL,
                "keyPrefix": ledger_key_symbol(RESEARCH_SYMBOL),
                "pair": pair_key(),
                **{key: value for key, value in validation.items()},
                "coefficients": windows["validation"]["coefficients"],
                "horizonsByKind": windows["validation"]["horizonsByKind"],
            }
            append_events(args.ledger, [recorded])
        opened = any(
            e.get("event") == "vol-v3-open-test"
            and event_prefix(e) == ledger_key_symbol(RESEARCH_SYMBOL)
            for e in events
        )
        if args.open_test:
            if opened:
                raise Refused("the vol-v3 test window was already opened once")
            if not (recorded and recorded["passed"]):
                raise Refused("validation did not pass; the test window stays sealed")
            append_events(
                args.ledger,
                [
                    {
                        "event": "vol-v3-open-test",
                        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "symbol": RESEARCH_SYMBOL,
                        "keyPrefix": ledger_key_symbol(RESEARCH_SYMBOL),
                        "reason": args.reason.strip(),
                        "logs": [
                            {"name": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                            for p in args.logs
                        ],
                    }
                ],
            )
            opened = True
        # Once opened, the test result is recorded once, like vol-test for vol-v1.
        test = assess(windows.get("test"))
        if opened and test is not None and not any(
            e.get("event") == "vol-v3-test" and e.get("pair") == pair_key()
            for e in read_ledger(args.ledger)
        ):
            append_events(
                args.ledger,
                [
                    {
                        "event": "vol-v3-test",
                        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "symbol": RESEARCH_SYMBOL,
                        "keyPrefix": ledger_key_symbol(RESEARCH_SYMBOL),
                        "pair": pair_key(),
                        **test,
                        "disclosure": "the window was opened once before, for vol-v1",
                    }
                ],
            )
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1

    print(f"vol-v3 {RESEARCH_SYMBOL} 15m: HAR_RANGE_SEASONAL_EVENTS vs HAR_RANGE_SEASONAL")
    print(f"  train      {describe(assess(windows.get('train')))}  (in sample)")
    print(f"  validation {describe(validation)}")
    if opened:
        print(f"  test       {describe(assess(windows.get('test')))}  (window opened before for vol-v1)")
    else:
        print("  test       sealed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
