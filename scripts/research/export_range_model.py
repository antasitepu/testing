"""Freeze a vol-v1 HAR_RANGE_SEASONAL fit for display in the app.

Only a pair that passed the test on the screening symbol (XAUUSD) and on the
confirmation symbol (XAUUSDT) is exported, with the train-window coefficients and
profile exactly as the confirmation run printed them. The model file stays in the
private repository (research/ is not in the public allowlist).

Usage: python3 -m scripts.research.export_range_model LOG --timeframe 15m [--out PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from scripts.research.summarize_baseline import DEFAULT_LEDGER, ROOT, read_text
from scripts.research.summarize_edge import read_ledger
from scripts.research.summarize_volatility import SCREENING_SYMBOL_OF, pair_key

MODEL = "HAR_RANGE_SEASONAL"
BASELINE = "ATR14_CAL"
VERSION = "vol-v1"


class NotConfirmed(ValueError):
    """The pair has not passed every test step."""


def build_model(log: Path, timeframe: str, ledger: Path) -> dict:
    lines, profile = {}, None
    for text in read_text(log).splitlines():
        if text.startswith("VOL_CASE,"):
            line = json.loads(text.split(",", 1)[1])
            if line["timeframe"] == timeframe and line["window"] == "train":
                lines[line["model"]] = line
        elif text.startswith("VOL_PROFILE,"):
            line = json.loads(text.split(",", 1)[1])
            if line["timeframe"] == timeframe:
                profile = line
    model, baseline = lines.get(MODEL), lines.get(BASELINE)
    if not (model and baseline and profile):
        raise ValueError(f"{log.name} has no {MODEL}/{BASELINE} train fit or profile for {timeframe}")
    symbol = model["symbol"]
    screening = SCREENING_SYMBOL_OF.get(symbol)
    if screening is None:
        raise NotConfirmed(f"{symbol} is not a confirmation symbol")
    passed = {
        event["pair"]
        for event in read_ledger(ledger)
        if event.get("event") == "vol-test" and event.get("passed")
    }
    for checked in (screening, symbol):
        pair = pair_key(timeframe, MODEL, VERSION, symbol=checked)
        if pair not in passed:
            raise NotConfirmed(f"{pair} has no passing vol-test event")
    if model["status"] != "OK" or baseline["status"] != "OK":
        raise ValueError("train fit is not OK")
    return {
        "volVersion": VERSION,
        "model": MODEL,
        "symbol": symbol,
        "timeframe": timeframe,
        "horizonBars": model["horizonBars"],
        "coefficients": model["coefficients"],
        "baselineCoefficients": baseline["coefficients"],
        "profile": profile["profile"],
        "provenance": {
            "log": log.name,
            "logSha256": hashlib.sha256(log.read_bytes()).hexdigest(),
            "fitWindow": "train",
            "passedTests": [
                pair_key(timeframe, MODEL, VERSION, symbol=screening),
                pair_key(timeframe, MODEL, VERSION, symbol=symbol),
            ],
            "spec": "docs/superpowers/specs/2026-11-08-gold-range-forecast-benchmark-design.md",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path)
    parser.add_argument("--timeframe", required=True)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        model = build_model(args.log, args.timeframe, args.ledger)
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
