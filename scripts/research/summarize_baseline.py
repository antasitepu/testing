"""Summarise baseline logs by the fixed research windows.

Trades are assigned by entry time (UTC) to the windows of the dataset's symbol,
shared with the Rust edge benchmark (config/research-windows.json for XAUUSDT,
config/research-windows-paxg.json for PAXGUSDT; pick with GOLD_RESEARCH_SYMBOL,
default XAUUSDT). A log whose trades carry another symbol is refused:
  warm-up     before trainStart          indicator history only, never counted
  train       trainStart .. validationStart
  validation  validationStart .. testStart
  test        testStart .. vaultStart    sealed unless --open-test, which is logged
Data from vaultStart is the vault and must never appear in these logs.

Usage: python3 -m scripts.research.summarize_baseline LOG... [--open-test --reason TEXT]
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import random
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WINDOWS_CONFIGS = {
    "XAUUSDT": ROOT / "config" / "research-windows.json",
    "PAXGUSDT": ROOT / "config" / "research-windows-paxg.json",
    "XAUUSD": ROOT / "config" / "research-windows-xauusd.json",
}
RESEARCH_SYMBOL = os.environ.get("GOLD_RESEARCH_SYMBOL", "XAUUSDT")
if RESEARCH_SYMBOL not in WINDOWS_CONFIGS:
    raise SystemExit(f"no research windows for {RESEARCH_SYMBOL}")
WINDOWS_CONFIG = WINDOWS_CONFIGS[RESEARCH_SYMBOL]

# Legacy XAUUSDT keys are unprefixed in edge-v1 and use the `XAUUSDT:` prefix in
# vol-v1. Other symbols use `<symbol>:`. Exness XAUUSD shares its symbol with
# the historical HistData spot dataset whose `XAUUSD:` keys are already in the
# ledger, so Exness keys use a distinct dataset prefix and never reuse them.
LEDGER_KEY_PREFIXES = {"XAUUSD": "EXNESS_XAUUSD"}


def ledger_key_symbol(symbol: str = RESEARCH_SYMBOL) -> str:
    """Prefix that identifies this dataset's pairs in the research ledger."""
    return LEDGER_KEY_PREFIXES.get(symbol, symbol)


def utc_ms(year: int, month: int, day: int) -> int:
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp() * 1000)


def load_window_starts(path: Path = WINDOWS_CONFIG) -> tuple[int, int, int, int]:
    dates = json.loads(path.read_text(encoding="utf-8"))
    starts = tuple(
        utc_ms(*(int(part) for part in dates[key].split("-")))
        for key in ("trainStart", "validationStart", "testStart", "vaultStart")
    )
    if list(starts) != sorted(set(starts)):
        raise ValueError(f"{path} windows must be in ascending order")
    return starts


TRAIN_START, VALIDATION_START, TEST_START, VAULT_START = load_window_starts()
WINDOWS = (
    ("train", TRAIN_START, VALIDATION_START),
    ("validation", VALIDATION_START, TEST_START),
    ("test", TEST_START, VAULT_START),
)
# Release criteria agreed on 2026-11-06. 30m was not named then; it takes the
# stricter 5m/15m sample rule rather than the relaxed 1h one.
MIN_TRADES = {"1h": (50, 15)}
DEFAULT_MIN_TRADES = (100, 30)
BOOTSTRAP_SAMPLES = 10_000
DEFAULT_LEDGER = ROOT / "research" / "ledger.jsonl"


class SymbolMismatch(ValueError):
    """A log was summarised with another dataset's research windows."""


class VaultBreach(ValueError):
    """A log contains a trade that entered inside the vault."""


@dataclass(frozen=True)
class Case:
    timeframe: str
    plan: str
    trades: tuple[tuple[int, float], ...]  # (entry time ms, gross R), sorted by entry


@dataclass(frozen=True)
class Stats:
    trades: int
    average: float
    ci_low: float
    ci_high: float
    win_rate: float
    profit_factor: float | None
    total: float


def window_of(entry_ms: int) -> str:
    if entry_ms >= VAULT_START:
        raise VaultBreach(f"trade entered at {entry_ms}, inside the vault")
    for name, start, end in WINDOWS:
        if start <= entry_ms < end:
            return name
    return "warm-up"


def read_text(path: Path) -> str:
    data = path.read_bytes()
    return (gzip.decompress(data) if path.suffix == ".gz" else data).decode("utf-8")


def read_cases(paths: list[Path]) -> list[Case]:
    cases = []
    for path in paths:
        for line in read_text(path).splitlines():
            if not line.startswith("BASELINE_CASE,"):
                continue
            case = json.loads(line.split(",", 1)[1])
            symbols = {trade.get("symbol", RESEARCH_SYMBOL) for trade in case["trades"]}
            if symbols - {RESEARCH_SYMBOL}:
                raise SymbolMismatch(
                    f"{path.name} holds {sorted(symbols)} trades but the windows are for "
                    f"{RESEARCH_SYMBOL}; set GOLD_RESEARCH_SYMBOL"
                )
            trades = tuple(
                sorted((int(trade["entryTime"]), float(trade["grossR"])) for trade in case["trades"])
            )
            for entry_ms, _ in trades:
                window_of(entry_ms)
            cases.append(Case(case["timeframe"], case["plan"], trades))
    return cases


def bootstrap_ci(values: list[float], seed: str) -> tuple[float, float]:
    rng = random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16))
    count = len(values)
    means = sorted(sum(rng.choices(values, k=count)) / count for _ in range(BOOTSTRAP_SAMPLES))
    return means[int(BOOTSTRAP_SAMPLES * 0.025)], means[int(BOOTSTRAP_SAMPLES * 0.975) - 1]


def stats(values: list[float], seed: str) -> Stats | None:
    if not values:
        return None
    gains = sum(value for value in values if value > 0)
    losses = -sum(value for value in values if value < 0)
    low, high = bootstrap_ci(values, seed)
    return Stats(
        trades=len(values),
        average=sum(values) / len(values),
        ci_low=low,
        ci_high=high,
        win_rate=sum(value > 0 for value in values) / len(values),
        profit_factor=gains / losses if losses else None,
        total=sum(values),
    )


def criteria(case: Case, start: int, end: int) -> list[str]:
    """Return the failed release criteria over [start, end); empty means pass."""
    trades = [(entry, r) for entry, r in case.trades if start <= entry < end]
    min_trades, min_last = MIN_TRADES.get(case.timeframe, DEFAULT_MIN_TRADES)
    failures = []
    split = int(len(trades) * 0.7)
    first, last = trades[:split], trades[split:]
    if len(trades) < min_trades:
        failures.append(f"{len(trades)} trades < {min_trades}")
    if len(last) < min_last:
        failures.append(f"{len(last)} trades in last 30% < {min_last}")
    for label, part in (("first 70%", first), ("last 30%", last)):
        average = sum(r for _, r in part) / len(part) if part else 0.0
        if average <= 0:
            failures.append(f"avgR {label} {average:+.3f} <= 0")
    quarter = (end - start) / 4
    positive = 0
    for index in range(4):
        low, high = start + index * quarter, start + (index + 1) * quarter
        part = [r for entry, r in trades if low <= entry < high]
        positive += bool(part) and sum(part) / len(part) > 0
    if positive < 3:
        failures.append(f"{positive}/4 periods positive")
    return failures


def format_stats(name: str, value: Stats | None) -> str:
    if value is None:
        return f"  {name:<11} {0:>6}"
    profit_factor = "-" if value.profit_factor is None else f"{value.profit_factor:.2f}"
    return (
        f"  {name:<11} {value.trades:>6} {value.average:>+8.3f} "
        f"[{value.ci_low:+.3f}, {value.ci_high:+.3f}] {value.win_rate * 100:>6.1f} "
        f"{profit_factor:>6} {value.total:>+8.2f}"
    )


def record_test_opening(ledger: Path, paths: list[Path], reason: str) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "event": "open-test",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "reason": reason,
        "logs": [
            {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in paths
        ],
    }
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def render(cases: list[Case], open_test: bool) -> str:
    lines = []
    for case in sorted(cases, key=lambda case: (case.timeframe, case.plan)):
        lines.append(f"{case.timeframe} {case.plan}")
        lines.append("  window      trades     avgR  95% CI of avgR     win%     PF   totalR")
        warm_up = sum(window_of(entry) == "warm-up" for entry, _ in case.trades)
        lines.append(f"  warm-up     {warm_up:>6}  (not counted)")
        for name, _, _ in WINDOWS:
            if name == "test" and not open_test:
                lines.append("  test        sealed")
                continue
            values = [r for entry, r in case.trades if window_of(entry) == name]
            lines.append(format_stats(name, stats(values, f"{case.timeframe}/{case.plan}/{name}")))
        dev_failures = criteria(case, TRAIN_START, TEST_START)
        lines.append(
            "  criteria train+validation: "
            + ("PASS" if not dev_failures else "FAIL - " + "; ".join(dev_failures))
        )
        if open_test:
            all_failures = criteria(case, TRAIN_START, VAULT_START)
            lines.append(
                "  criteria train..test:      "
                + ("PASS" if not all_failures else "FAIL - " + "; ".join(all_failures))
            )
        lines.append("")
    return "\n".join(lines)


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
        cases = read_cases(args.logs)
    except (VaultBreach, SymbolMismatch) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    if args.open_test:
        record_test_opening(args.ledger, args.logs, args.reason.strip())
    print(render(cases, args.open_test), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
