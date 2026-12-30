"""Apply the vol-v1 rule to VOL_CASE lines; the test window stays sealed.

A pair is (symbol, candidate model, timeframe). Train is in-sample for the
least-squares fit, so the decision is on validation:
  R = 1 - MSE_candidate / MSE_baseline >= 0.10, and
  Diebold-Mariano on the daily mean loss differentials, Newey-West lag 10 days:
  one-sided p <= 1 - 0.95^(1/K), K = distinct vol-v1 pairs ever scored.
Per timeframe the passing candidate with the lower validation MSE is selected.
On a confirmation symbol (XAUUSDT) the selection is instead what passed the
screening symbol's (XAUUSD) test; its validation is reported only.
The test window opens once per symbol, for the selected candidates together,
and each passes at R >= 0.10 and p <= 1 - 0.95^(1/S), S = candidates selected.
Once opened it stays visible, and each selected pair's test result is recorded
once as a vol-test event. The first scoring of a pair appends one vol-score
event, and the validation decision uses that recorded scoring.

Usage: python3 -m scripts.research.summarize_volatility LOG... [--open-test --reason TEXT]
Spec: docs/superpowers/specs/2026-11-08-gold-range-forecast-benchmark-design.md
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts.research.summarize_baseline import (
    DEFAULT_LEDGER,
    RESEARCH_SYMBOL,
    SymbolMismatch,
    ledger_key_symbol,
    read_text,
)
from scripts.research.summarize_edge import append_events, read_ledger, threshold

MIN_REDUCTION = 0.10
NEWEY_WEST_LAG_DAYS = 10
WINDOWS = ("train", "validation", "test")
# Spec step 2: a confirmation symbol tests what passed its screening symbol's test.
SCREENING_SYMBOL_OF = {"XAUUSDT": "XAUUSD"}


class DuplicateLine(ValueError):
    """Two logs hold different results for one (timeframe, model, window)."""


def newey_west_t(values: list[float], lag: int = NEWEY_WEST_LAG_DAYS) -> float | None:
    """t statistic of the mean with a Bartlett-kernel (Newey-West) standard error."""
    count = len(values)
    if count < 2:
        return None
    mean = sum(values) / count
    centred = [value - mean for value in values]
    variance = sum(value * value for value in centred) / count
    for k in range(1, min(lag, count - 1) + 1):
        covariance = sum(centred[i] * centred[i - k] for i in range(k, count)) / count
        variance += 2 * (1 - k / (lag + 1)) * covariance
    if variance <= 0:
        return None
    return mean / math.sqrt(variance / count)


def one_sided_p(t: float) -> float:
    """P(Z >= t) for a standard normal Z."""
    return 0.5 * math.erfc(t / math.sqrt(2))


def pair_key(
    timeframe: str, model: str, version: str, symbol: str | None = None
) -> str:
    return f"{ledger_key_symbol(symbol or RESEARCH_SYMBOL)}:VOL:{model}@{version}|{timeframe}"


def event_prefix(event: dict) -> str:
    """Ledger namespace of an opening/test event, including legacy events."""
    return event.get("keyPrefix") or event.get("symbol", "")


def read_vol_lines(paths: list[Path]) -> dict[str, dict[tuple[str, str], dict]]:
    """{timeframe: {(model, window): line}} for the research symbol."""
    timeframes: dict[str, dict[tuple[str, str], dict]] = {}
    for path in paths:
        for text in read_text(path).splitlines():
            if not text.startswith("VOL_CASE,"):
                continue
            line = json.loads(text.split(",", 1)[1])
            if line["symbol"] != RESEARCH_SYMBOL:
                raise SymbolMismatch(
                    f"{path.name} holds {line['symbol']} lines but the windows are for "
                    f"{RESEARCH_SYMBOL}; set GOLD_RESEARCH_SYMBOL"
                )
            if line["window"] not in WINDOWS:
                raise ValueError(f"{path.name}: unknown window {line['window']}")
            lines = timeframes.setdefault(line["timeframe"], {})
            key = (line["model"], line["window"])
            if key in lines and lines[key] != line:
                raise DuplicateLine(f"{line['timeframe']} {key} differs between logs")
            lines[key] = line
    return timeframes


def assess(baseline: dict | None, candidate: dict | None) -> dict | None:
    """R and the one-sided Diebold-Mariano p of a candidate against the baseline."""
    if not (baseline and candidate) or baseline["status"] != "OK" or candidate["status"] != "OK":
        return None
    differentials = candidate.get("dailyLossDiff") or []
    t = newey_west_t(differentials)
    return {
        "reduction": 1 - candidate["mse"] / baseline["mse"],
        "mse": candidate["mse"],
        "t": t,
        "p": None if t is None else one_sided_p(t),
        "days": len(differentials),
        "origins": candidate["origins"],
    }


def passes(reduction: float | None, p: float | None, limit: float) -> bool:
    return reduction is not None and p is not None and reduction >= MIN_REDUCTION and p <= limit


def models(lines: dict[tuple[str, str], dict], role: str) -> list[str]:
    return sorted({model for (model, _), line in lines.items() if line["role"] == role})


def describe(result: dict | None, limit: float | None) -> str:
    if not result:
        return "-"
    p = "p -" if result["p"] is None else f"p {result['p']:.5f}"
    text = f"R {result['reduction']:+.3f}  {p}  ({result['days']} days)"
    if limit is not None:
        text += "  PASS" if passes(result["reduction"], result["p"], limit) else "  FAIL"
    return text


def mse_text(line: dict | None) -> str:
    if not line or line["status"] != "OK":
        return "-" if not line else line["status"]
    return f"mse {line['mse']:.4f} (rmse {math.sqrt(line['mse']):.3f}, n {line['origins']})"


def parse_pair(pair: str) -> tuple[str, str]:
    """(timeframe, model) of `SYMBOL:VOL:MODEL@VERSION|TIMEFRAME`."""
    model_version, timeframe = pair.split(":VOL:", 1)[1].rsplit("|", 1)
    return timeframe, model_version.split("@", 1)[0]


def record_opening(ledger: Path, paths: list[Path], reason: str, selected: list[str]) -> dict:
    event = {
        "event": "vol-open-test",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "symbol": RESEARCH_SYMBOL,
        "keyPrefix": ledger_key_symbol(RESEARCH_SYMBOL),
        "reason": reason,
        "selected": selected,
        "logs": [
            {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in paths
        ],
    }
    append_events(ledger, [event])
    return event


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--open-test", action="store_true", help="show the sealed test window")
    parser.add_argument("--reason", help="required with --open-test; recorded in the ledger")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    args = parser.parse_args(argv)
    if args.open_test and not (args.reason and args.reason.strip()):
        parser.error("--open-test needs --reason; every opening is recorded")

    try:
        timeframes = read_vol_lines(args.logs)
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    if not timeframes:
        print("refused: no VOL_CASE lines", file=sys.stderr)
        return 1

    events = read_ledger(args.ledger)
    recorded = {event["pair"]: event for event in events if event.get("event") == "vol-score"}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    key_prefix = ledger_key_symbol(RESEARCH_SYMBOL)
    new_events = []
    for timeframe, lines in sorted(timeframes.items()):
        baseline = models(lines, "baseline")[0]
        for model in models(lines, "candidate"):
            line = lines.get((model, "validation"))
            result = assess(lines.get((baseline, "validation")), line)
            key = pair_key(timeframe, model, line["volVersion"] if line else "?")
            if key not in recorded and result is not None:
                new_events.append(
                    {
                        "event": "vol-score",
                        "at": now,
                        "symbol": RESEARCH_SYMBOL,
                        "keyPrefix": key_prefix,
                        "pair": key,
                        "volVersion": line["volVersion"],
                        "reductionValidation": result["reduction"],
                        "pValidation": result["p"],
                        "mseValidation": result["mse"],
                        "daysValidation": result["days"],
                        "originsValidation": result["origins"],
                    }
                )
    append_events(args.ledger, new_events)
    recorded.update({event["pair"]: event for event in new_events})

    limit = threshold(len(recorded))
    screening = SCREENING_SYMBOL_OF.get(RESEARCH_SYMBOL)
    selected: dict[str, str] = {}
    if screening is None:
        for timeframe, lines in sorted(timeframes.items()):
            passing = []
            for model in models(lines, "candidate"):
                line = lines.get((model, "validation"))
                event = recorded.get(pair_key(timeframe, model, line["volVersion"])) if line else None
                if event and passes(event["reductionValidation"], event["pValidation"], limit):
                    passing.append((event["mseValidation"], model))
            if passing:
                selected[timeframe] = min(passing)[1]
    else:
        # Spec step 2: confirm what passed the screening symbol's test, refitted here.
        for event in events:
            if (
                event.get("event") == "vol-test"
                and event.get("symbol") == screening
                and event.get("passed")
                and event["timeframe"] in timeframes
            ):
                selected[event["timeframe"]] = event["model"]

    opening = next(
        (
            event
            for event in events
            if event.get("event") == "vol-open-test" and event_prefix(event) == key_prefix
        ),
        None,
    )
    if args.open_test:
        if opening:
            print(f"refused: the {RESEARCH_SYMBOL} test window was already opened once", file=sys.stderr)
            return 1
        if not selected:
            print("refused: no candidate is selected; the test window stays sealed", file=sys.stderr)
            return 1
        selected_pairs = [
            pair_key(timeframe, model, timeframes[timeframe][(model, "validation")]["volVersion"])
            for timeframe, model in sorted(selected.items())
        ]
        opening = record_opening(args.ledger, args.logs, args.reason.strip(), selected_pairs)

    # Once opened, the test stays visible; the pairs selected at the opening decide.
    test_limit = None
    deciding: dict[str, str] = {}
    if opening:
        deciding = dict(parse_pair(pair) for pair in opening["selected"])
        test_limit = threshold(len(deciding))
        results = []
        tested = {
            event["pair"]
            for event in read_ledger(args.ledger)
            if event.get("event") == "vol-test" and event_prefix(event) == key_prefix
        }
        for pair in opening["selected"]:
            timeframe, model = parse_pair(pair)
            lines = timeframes.get(timeframe, {})
            baseline = models(lines, "baseline")[0] if lines else None
            result = assess(lines.get((baseline, "test")), lines.get((model, "test")))
            if pair not in tested and result is not None:
                results.append(
                    {
                        "event": "vol-test",
                        "at": now,
                        "symbol": RESEARCH_SYMBOL,
                        "keyPrefix": key_prefix,
                        "pair": pair,
                        "timeframe": timeframe,
                        "model": model,
                        "reductionTest": result["reduction"],
                        "pTest": result["p"],
                        "threshold": test_limit,
                        "passed": passes(result["reduction"], result["p"], test_limit),
                    }
                )
        append_events(args.ledger, results)

    print(
        f"vol-v1: K = {len(recorded)} pairs scored (validation threshold {limit:.5f}); "
        f"R >= {MIN_REDUCTION:.2f} required"
    )
    if screening:
        print(f"confirmation of the {screening} test passes; validation is reported only")
    for timeframe, lines in sorted(timeframes.items()):
        baseline = models(lines, "baseline")[0]
        print(f"{RESEARCH_SYMBOL} {timeframe}")
        print(f"  {baseline} (baseline)")
        for window in WINDOWS:
            if window != "test" or test_limit is not None:
                print(f"    {window:<10} {mse_text(lines.get((baseline, window)))}")
        for model in models(lines, "candidate"):
            print(f"  {model}")
            print(f"    train      {mse_text(lines.get((model, 'train')))}")
            validation = assess(lines.get((baseline, "validation")), lines.get((model, "validation")))
            print(f"    validation {mse_text(lines.get((model, 'validation')))}")
            print(f"               {describe(validation, None if screening else limit)}")
            if test_limit is None:
                print("    test       sealed")
            else:
                test = assess(lines.get((baseline, "test")), lines.get((model, "test")))
                decides = deciding.get(timeframe) == model
                print(f"    test       {mse_text(lines.get((model, 'test')))}")
                print(f"               {describe(test, test_limit if decides else None)}")
        print(f"  selected: {selected.get(timeframe, 'none')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
