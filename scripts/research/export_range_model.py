"""Freeze a vol-v1 HAR range fit for display in the app.

Legacy fits require the pair to pass the test on XAUUSD and XAUUSDT. The Exness
fit uses the single XAUUSD symbol: the same log must show a passing validation
and test against ATR14_CAL. In both cases the train-window coefficients and
profile are exported exactly as the run printed them. The model file stays in
the private repository (research/ is not in the public allowlist).

Usage: python3 -m scripts.research.export_range_model LOG --timeframe 15m [--out PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from scripts.research.summarize_baseline import DEFAULT_LEDGER, ROOT, read_text
from scripts.research.summarize_edge import read_ledger, threshold
from scripts.research.summarize_volatility import (
    SCREENING_SYMBOL_OF,
    assess,
    pair_key,
    passes,
)

MODEL = "HAR_RANGE_SEASONAL"
BASELINE = "ATR14_CAL"
VERSION = "vol-v1"


class NotConfirmed(ValueError):
    """The pair has not passed every test step."""


def build_model(
    log: Path, timeframe: str, ledger: Path, model_name: str = MODEL
) -> dict:
    lines: dict[tuple[str, str], dict] = {}
    profile = None
    for text in read_text(log).splitlines():
        if text.startswith("VOL_CASE,"):
            line = json.loads(text.split(",", 1)[1])
            if line["timeframe"] == timeframe:
                lines[(line["model"], line["window"])] = line
        elif text.startswith("VOL_PROFILE,"):
            line = json.loads(text.split(",", 1)[1])
            if line["timeframe"] == timeframe:
                profile = line
    model = lines.get((model_name, "train"))
    baseline = lines.get((BASELINE, "train"))
    if not (model and baseline and profile):
        raise ValueError(f"{log.name} has no {model_name}/{BASELINE} train fit or profile for {timeframe}")
    if model["status"] != "OK" or baseline["status"] != "OK":
        raise ValueError("train fit is not OK")
    symbol = model["symbol"]
    screening = SCREENING_SYMBOL_OF.get(symbol)
    provenance = {
        "log": log.name,
        "logSha256": hashlib.sha256(log.read_bytes()).hexdigest(),
        "fitWindow": "train",
    }
    events = read_ledger(ledger)
    if screening is not None:
        passed = {
            event["pair"]
            for event in events
            if event.get("event") == "vol-test" and event.get("passed")
        }
        for checked in (screening, symbol):
            pair = pair_key(timeframe, model_name, VERSION, symbol=checked)
            if pair not in passed:
                raise NotConfirmed(f"{pair} has no passing vol-test event")
        provenance["passedTests"] = [
            pair_key(timeframe, model_name, VERSION, symbol=screening),
            pair_key(timeframe, model_name, VERSION, symbol=symbol),
        ]
    elif symbol == "XAUUSD":
        # Exness migrated the only research symbol to XAUUSD, so the legacy
        # two-symbol confirmation cannot apply. Require the same log's
        # validation and test MSE reductions and Diebold-Mariano p values.
        validation = assess(
            lines.get((BASELINE, "validation")),
            lines.get((model_name, "validation")),
        )
        test = assess(
            lines.get((BASELINE, "test")),
            lines.get((model_name, "test")),
        )
        scored_pairs = {
            event["pair"] for event in events if event.get("event") == "vol-score"
        }
        if validation is None or test is None:
            raise NotConfirmed("Exness log has no usable validation/test lines")
        validation_limit = threshold(len(scored_pairs))
        test_limit = threshold(1)
        if not passes(validation["reduction"], validation["p"], validation_limit):
            raise NotConfirmed(
                f"Exness {timeframe} validation did not pass the vol-v1 rule"
            )
        if not passes(test["reduction"], test["p"], test_limit):
            raise NotConfirmed(f"Exness {timeframe} test did not pass the vol-v1 rule")
        provenance.update(
            {
                "passedTests": [
                    f"{symbol}:VOL:{model_name}@{VERSION}|{timeframe}:validation+test",
                    f"{symbol}:VOL:{model_name}@{VERSION}|{timeframe}:exness",
                ],
                "validationReduction": validation["reduction"],
                "validationP": validation["p"],
                "testReduction": test["reduction"],
                "testP": test["p"],
                "disclosure": (
                    "XAUUSD test window was opened once before for vol-v1 on the "
                    "legacy spot dataset; this model is refitted on Exness XAUUSD"
                ),
            }
        )
    else:
        raise NotConfirmed(f"{symbol} is not a confirmation symbol")
    provenance["spec"] = (
        "docs/superpowers/specs/2026-11-08-gold-range-forecast-benchmark-design.md"
    )
    return {
        "volVersion": VERSION,
        "model": model_name,
        "symbol": symbol,
        "timeframe": timeframe,
        "horizonBars": model["horizonBars"],
        "coefficients": model["coefficients"],
        "baselineCoefficients": baseline["coefficients"],
        "profile": profile["profile"],
        "provenance": provenance,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path)
    parser.add_argument("--timeframe", required=True)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        model = build_model(args.log, args.timeframe, args.ledger, args.model)
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    out = args.out or ROOT / "research" / "models" / (
        f"range-forecast-{model['symbol'].lower()}-{args.timeframe}-{VERSION}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(model, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
