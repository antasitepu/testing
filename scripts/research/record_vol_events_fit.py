"""Record the vol-v3 XAUUSDT fit on every pre-vault origin, once, before the vault.

Spec: docs/superpowers/specs/2026-11-08-event-aware-range-forecast-design.md

Refuses unless the fit's seasonal part equals the vol-v2 refit candidate (same
origins, same procedure, so the vault compares like with like), and unless no
vol-v3-fit or vol-vault event exists. Writes the frozen candidate next to the
other models (private research/models) and appends one vol-v3-fit event.

Usage: python3 -m scripts.research.record_vol_events_fit LOG [--models DIR] [--ledger PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts.research.record_vol_band import same
from scripts.research.summarize_baseline import DEFAULT_LEDGER, ROOT, read_text
from scripts.research.summarize_edge import append_events, read_ledger

MODELS = ROOT / "research" / "models"
REFIT = "range-forecast-xauusdt-15m-vol-v1-refit-candidate.json"
CANDIDATE = "range-forecast-xauusdt-15m-vol-v3-candidate.json"


class Refused(ValueError):
    """The log or the ledger does not allow recording."""


def read_fit(log: Path) -> dict:
    fits = [
        json.loads(text.split(",", 1)[1])
        for text in read_text(log).splitlines()
        if text.startswith("VOL_EVENTS_FIT,")
    ]
    fits = [fit for fit in fits if fit["symbol"] == "XAUUSDT" and fit["timeframe"] == "15m"]
    if len(fits) != 1:
        raise Refused(f"{log.name} holds {len(fits)} XAUUSDT 15m VOL_EVENTS_FIT lines, not one")
    return fits[0]


def record(log: Path, models: Path, ledger: Path) -> dict:
    events = read_ledger(ledger)
    for kind in ("vol-v3-fit", "vol-vault"):
        if any(event.get("event") == kind for event in events):
            raise Refused(f"a {kind} event already exists; the fit is frozen once, before the vault")
    fit = read_fit(log)
    refit = json.loads((models / REFIT).read_text(encoding="utf-8"))
    if not (same(fit["seasonalCoefficients"], refit["coefficients"]) and same(fit["profile"], refit["profile"])):
        raise Refused("the seasonal part differs from the vol-v2 refit candidate")
    if len(fit["coefficients"]) != 8:
        raise Refused("the vol-v3 fit needs 8 coefficients")
    source = {"log": log.name, "logSha256": hashlib.sha256(log.read_bytes()).hexdigest()}
    model = {
        "volVersion": "vol-v3",
        "symbol": "XAUUSDT",
        "timeframe": "15m",
        "horizonBars": 24,
        "calendarVersion": fit["calendarVersion"],
        "coefficients": fit["coefficients"],
        "seasonalCoefficients": fit["seasonalCoefficients"],
        "profile": fit["profile"],
        "origins": fit["origins"],
        "provenance": {
            **source,
            "fitWindow": "every XAUUSDT origin before the vault (2026-01-02..2026-11-04)",
            "status": "frozen for the vault check of the vol-v3 spec",
        },
    }
    (models / CANDIDATE).write_text(json.dumps(model, indent=2) + "\n", encoding="utf-8")
    event = {
        "event": "vol-v3-fit",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "symbol": "XAUUSDT",
        "timeframe": "15m",
        "calendarVersion": fit["calendarVersion"],
        "coefficients": fit["coefficients"],
        "origins": fit["origins"],
        "candidateFile": CANDIDATE,
        **source,
    }
    append_events(ledger, [event])
    return event


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path)
    parser.add_argument("--models", type=Path, default=MODELS)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    args = parser.parse_args(argv)
    try:
        event = record(args.log, args.models, args.ledger)
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    print(f"vol-v3 fit frozen: {event['origins']} origins -> {event['candidateFile']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
