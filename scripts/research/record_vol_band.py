"""Record the vol-v2 band quantiles and the refit candidate from one XAUUSDT vol run.

Spec: docs/superpowers/specs/2026-11-08-range-forecast-vault-check-and-band-design.md

Refuses unless the live fit in the log has exactly the coefficients of the frozen
model file (the band must belong to the model the app shows), and unless no band
or vault event exists yet: the quantiles are recorded once, before any vault check.
Appends two vol-band-quantiles events and one vol-refit event, and writes the refit
candidate model next to the live one (private research/models, never public).

Usage: python3 -m scripts.research.record_vol_band LOG [--model PATH] [--ledger PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts.research.summarize_baseline import DEFAULT_LEDGER, ROOT, read_text
from scripts.research.summarize_edge import append_events, read_ledger

SYMBOL = "XAUUSDT"
TIMEFRAME = "15m"
MODEL = "HAR_RANGE_SEASONAL"
DEFAULT_MODEL = ROOT / "research" / "models" / "range-forecast-xauusdt-15m-vol-v1.json"
SPEC = "docs/superpowers/specs/2026-11-08-range-forecast-vault-check-and-band-design.md"


class Refused(ValueError):
    """The log or the ledger does not allow recording."""


def same(left: list[float], right: list[float]) -> bool:
    return len(left) == len(right) and all(
        math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12) for a, b in zip(left, right)
    )


def read_band_lines(log: Path) -> tuple[dict[str, dict], dict]:
    bands, refit = {}, None
    for text in read_text(log).splitlines():
        if not text.startswith(("VOL_BAND,", "VOL_REFIT,")):
            continue
        kind, payload = text.split(",", 1)
        line = json.loads(payload)
        if line["symbol"] != SYMBOL or line["timeframe"] != TIMEFRAME or line["model"] != MODEL:
            continue
        if kind == "VOL_BAND":
            bands[line["band"]["fit"]] = line
        else:
            refit = line
    if set(bands) != {"train", "refit-leave-one-month-out"} or refit is None:
        raise Refused(f"{log.name} lacks the {SYMBOL} {TIMEFRAME} band or refit lines")
    return bands, refit


def record(log: Path, model_path: Path, ledger: Path) -> list[dict]:
    events = read_ledger(ledger)
    for kind in ("vol-band-quantiles", "vol-refit", "vol-vault"):
        if any(event.get("event") == kind for event in events):
            raise Refused(f"a {kind} event already exists; bands are recorded once, before the vault")
    bands, refit = read_band_lines(log)
    live = json.loads(model_path.read_text(encoding="utf-8"))
    if not same(bands["train"]["coefficients"], live["coefficients"]):
        raise Refused("the live fit in the log differs from the frozen model file")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    source = {"log": log.name, "logSha256": hashlib.sha256(log.read_bytes()).hexdigest()}
    new_events = [
        {
            "event": "vol-band-quantiles",
            "at": now,
            "symbol": SYMBOL,
            "timeframe": TIMEFRAME,
            "model": MODEL,
            "fit": fit,
            "q10": bands[fit]["band"]["q10"],
            "q90": bands[fit]["band"]["q90"],
            "origins": bands[fit]["band"]["origins"],
            **source,
        }
        for fit in ("train", "refit-leave-one-month-out")
    ]
    candidate = model_path.with_name(model_path.stem + "-refit-candidate.json")
    new_events.append(
        {
            "event": "vol-refit",
            "at": now,
            "symbol": SYMBOL,
            "timeframe": TIMEFRAME,
            "model": MODEL,
            "coefficients": refit["fit"]["coefficients"],
            "baselineCoefficients": refit["fit"]["baselineCoefficients"],
            "origins": refit["fit"]["origins"],
            "candidateFile": candidate.name,
            **source,
        }
    )
    candidate.write_text(
        json.dumps(
            {
                **{key: live[key] for key in ("volVersion", "model", "symbol", "timeframe", "horizonBars")},
                "coefficients": refit["fit"]["coefficients"],
                "baselineCoefficients": refit["fit"]["baselineCoefficients"],
                "profile": refit["fit"]["profile"],
                "provenance": {
                    **source,
                    "fitWindow": "every XAUUSDT origin before the vault (2026-01-02..2026-11-04)",
                    "status": "candidate; adopted only by the vault rule of the spec",
                    "spec": SPEC,
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    append_events(ledger, new_events)
    return new_events


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    args = parser.parse_args(argv)
    try:
        events = record(args.log, args.model, args.ledger)
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    for event in events:
        if event["event"] == "vol-band-quantiles":
            print(
                f"band {event['fit']}: q10 {event['q10']:+.4f}  q90 {event['q90']:+.4f}  "
                f"({event['origins']} origins)"
            )
        else:
            print(f"refit: {event['origins']} origins -> {event['candidateFile']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
