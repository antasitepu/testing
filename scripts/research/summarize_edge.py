"""Apply the edge-v1 pass rule to EDGE_CASE lines; the test window stays sealed.

A pair is (candidate, timeframe), where a candidate is
plan@algorithmVersion/parameterVersion. Only variant A decides; B is shown.
  train       pass at p <= 1 - 0.95^(1/N), N = distinct pairs ever scored on train
  validation  confirms a train pass at p <= 1 - 0.95^(1/M), M = pairs that ever passed train
  test        sealed; once opened, p <= 1 - 0.95^(1/T), T = open-test events in the ledger
The first scoring of a pair appends one edge-score event to the ledger; summarising
the same logs again adds nothing.

Usage: python3 -m scripts.research.summarize_edge LOG... [--open-test --reason TEXT]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts.research.summarize_baseline import (
    DEFAULT_LEDGER,
    RESEARCH_SYMBOL,
    SymbolMismatch,
    VaultBreach,
    ledger_key_symbol,
    read_cases,
    read_text,
    record_test_opening,
)

FAMILYWISE_ALPHA = 0.05


def threshold(count: int) -> float:
    """Sidak: the p-value the best of `count` independent nulls beats only alpha of the time."""
    return 1 - (1 - FAMILYWISE_ALPHA) ** (1 / max(count, 1))


def pair_key(line: dict, symbol: str | None = None) -> str:
    symbol = symbol or RESEARCH_SYMBOL
    key = (
        f"{line['plan']}@{line['algorithmVersion']}/{line['parameterVersion']}"
        f"|{line['timeframe']}"
    )
    # XAUUSDT keys predate other datasets and stay unprefixed in the ledger.
    return key if symbol == "XAUUSDT" else f"{ledger_key_symbol(symbol)}:{key}"


class SplitOverlap(ValueError):
    """Two jobs scored the same window of one pair."""


def read_edge_lines(paths: list[Path]) -> dict[str, dict[tuple[str, str], dict]]:
    """A pair's history may be split across jobs by cutoff, each window wholly inside
    one job; the other job scores that window over zero eligible bars and yields."""
    pairs: dict[str, dict[tuple[str, str], dict]] = {}
    for path in paths:
        for text in read_text(path).splitlines():
            if text.startswith("EDGE_CASE,"):
                line = json.loads(text.split(",", 1)[1])
                slot = pairs.setdefault(pair_key(line), {})
                key = (line["window"], line["variant"])
                previous = slot.get(key)
                if previous is None or previous == line or previous.get("eligibleBars") == 0:
                    slot[key] = line
                elif line.get("eligibleBars") != 0:
                    raise SplitOverlap(f"{pair_key(line)} {key} is scored by more than one job")
    return pairs


def read_ledger(ledger: Path) -> list[dict]:
    if not ledger.exists():
        return []
    return [json.loads(text) for text in ledger.read_text(encoding="utf-8").splitlines() if text]


def scored(line: dict | None) -> bool:
    return bool(line) and line["status"] == "OK" and line["entries"] >= line["minimumEntries"]


def passes(line: dict | None, limit: float) -> bool:
    return scored(line) and line["pValue"] <= limit


def append_events(ledger: Path, events: list[dict]) -> None:
    if not events:
        return
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True) + "\n")


def describe(line: dict | None, limit: float | None) -> str:
    if not line:
        return "-"
    if line["status"] != "OK":
        return f"INSUFFICIENT ({line['entries']} entries, needs {line['minimumEntries']})"
    verdict = "" if limit is None else ("  PASS" if line["pValue"] <= limit else "  FAIL")
    return (
        f"{line['entries']:>5} entries  meanR {line['observedMeanR']:+.3f}  "
        f"null p95 {line['nullQuantiles']['p95']:+.3f}  p {line['pValue']:.5f}{verdict}"
    )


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
        # The baseline lines in the same logs prove which dataset they came from.
        read_cases(args.logs)
        pairs = read_edge_lines(args.logs)
    except (VaultBreach, SymbolMismatch, SplitOverlap) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    events = read_ledger(args.ledger)
    recorded = {event["pair"]: event for event in events if event.get("event") == "edge-score"}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new_events = []
    for pair, lines in sorted(pairs.items()):
        train = lines.get(("train", "A"))
        if pair not in recorded and scored(train):
            new_events.append(
                {
                    "event": "edge-score",
                    "at": now,
                    "pair": pair,
                    "edgeVersion": train["edgeVersion"],
                    "pTrain": train["pValue"],
                    "entriesTrain": train["entries"],
                    "minimumEntries": train["minimumEntries"],
                }
            )
    append_events(args.ledger, new_events)
    recorded.update({event["pair"]: event for event in new_events})

    train_limit = threshold(len(recorded))
    passed_train = {
        pair
        for pair, event in recorded.items()
        if event["entriesTrain"] >= event["minimumEntries"] and event["pTrain"] <= train_limit
    }
    validation_limit = threshold(len(passed_train))
    test_limit = None
    if args.open_test:
        record_test_opening(args.ledger, args.logs, args.reason.strip())
        openings = sum(event.get("event") == "open-test" for event in read_ledger(args.ledger))
        test_limit = threshold(openings)

    print(
        f"N = {len(recorded)} pairs scored on train (threshold {train_limit:.5f}); "
        f"M = {len(passed_train)} passed train (validation threshold "
        f"{validation_limit:.5f})"
    )
    for pair, lines in sorted(pairs.items()):
        train = lines.get(("train", "A"))
        validation = lines.get(("validation", "A"))
        print(pair)
        print(f"  train      A {describe(train, train_limit)}")
        print(f"             B {describe(lines.get(('train', 'B')), None)}  (diagnostic)")
        confirm = validation_limit if pair in passed_train else None
        print(f"  validation A {describe(validation, confirm)}")
        print(f"             B {describe(lines.get(('validation', 'B')), None)}  (diagnostic)")
        if test_limit is None:
            print("  test         sealed")
        else:
            print(f"  test       A {describe(lines.get(('test', 'A')), test_limit)}")
        established = pair in passed_train and passes(validation, validation_limit)
        print(f"  entry edge established: {'YES' if established else 'no'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
