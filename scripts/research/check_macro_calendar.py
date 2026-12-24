"""Compare a freshly built macro calendar with the shipped config/macro-events.json.

Rebuilds from the BLS pages in research/data/macro/bls (refresh them first with
fetch_bls_pages, with the owner's approval) and the Board's current FOMC calendar
(re-fetched; historical pages never change), then lists events added or removed,
marking those in the next 120 days. Exits 1 when anything differs, so the
calendar is rebuilt, committed and released (the release needs the owner's yes).

Usage: python3 -m scripts.research.check_macro_calendar [--shipped PATH]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.research import build_macro_events as macro
from scripts.research.summarize_baseline import ROOT

SOON = timedelta(days=120)


def keyed(calendar: dict) -> set[tuple[str, str, str]]:
    return {(event["type"], event["start"], event["end"]) for event in calendar["events"]}


def differences(shipped: dict, fresh: dict, now: datetime) -> list[str]:
    lines = []
    for label, events in (("added", keyed(fresh) - keyed(shipped)), ("removed", keyed(shipped) - keyed(fresh))):
        for kind, start, _ in sorted(events, key=lambda event: event[1]):
            when = datetime.fromisoformat(start)
            soon = "  <- within 120 days" if now <= when <= now + SOON else ""
            lines.append(f"{label:<8} {kind:<5} {start}{soon}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shipped", type=Path, default=ROOT / "config" / "macro-events.json")
    parser.add_argument("--bls-dir", type=Path, default=ROOT / "research" / "data" / "macro" / "bls")
    parser.add_argument("--fed-dir", type=Path, default=ROOT / "research" / "data" / "macro" / "fed")
    args = parser.parse_args(argv)
    # The current FOMC calendar changes; drop its cache so it is fetched again.
    (args.fed_dir / macro.FED_CURRENT.rsplit("/", 1)[-1]).unlink(missing_ok=True)
    try:
        fresh = macro.build(args.bls_dir, args.fed_dir)
    except macro.MissingSource as error:
        print(error, file=sys.stderr)
        return 2
    shipped = json.loads(args.shipped.read_text(encoding="utf-8"))
    lines = differences(shipped, fresh, datetime.now(timezone.utc))
    if not lines:
        print(f"calendar unchanged ({len(fresh['events'])} events)")
        return 0
    print("\n".join(lines))
    print("rebuild with build_macro_events, commit, and release with the owner's yes", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
