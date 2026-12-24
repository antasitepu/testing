"""Load HistData XAU/USD M1 files into a research database and check the protocol rules.

Implements docs/superpowers/specs/2026-11-08-spot-gold-histdata-screening-protocol-design.md
with Amendment 1:
  - raw time is America/New_York before 2019-01-01, and UTC-5 (UTC-4 in EU summer
    time) from then on;
  - missing minutes inside the Monday-Thursday 17:00-18:00 New York break are filled
    with flat bars at the previous close when trading resumes within an hour on both
    sides; no other minute is filled;
  - minutes are aggregated in UTC into 5m, 15m, 30m, 1h, 4h and 1d.
Candles closing after --end-close are never stored. Rules Q1-Q3 use bars with at least
one HistData minute; Q2 counts missing bars after the break fill. T1-T2 compare
2025-12-11..2026-08-31 with XAUUSDT from the app database and are never stored.

Usage:
  python3 -m scripts.research.ingest_histdata --psql "<research psql command>" \
      --app-psql "<app psql command>" [--record]
"""

from __future__ import annotations

import argparse
import glob
import io
import json
import math
import shlex
import statistics
import subprocess
import sys
import zipfile
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.research.summarize_baseline import DEFAULT_LEDGER

MINUTE = 60_000
DURATIONS = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
RULE_TIMEFRAMES = ("5m", "15m", "30m", "1h")
END_CLOSE = 1765411199999  # 2025-12-10 23:59:59.999 UTC
TRACK_START, TRACK_END = 1765411200000, 1788220800000  # 2025-12-11 .. 2026-09-01 (exclusive)
SWITCH = datetime(2019, 1, 1)
NEW_YORK = ZoneInfo("America/New_York")
SYMBOL = "XAUUSD"


def last_sunday(year: int, month: int) -> date:
    day = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return day - timedelta(days=(day.weekday() + 1) % 7)


def eu_summer(utc: datetime) -> bool:
    start = datetime.combine(last_sunday(utc.year, 3), datetime.min.time()) + timedelta(hours=1)
    end = datetime.combine(last_sunday(utc.year, 10), datetime.min.time()) + timedelta(hours=1)
    return start <= utc.replace(tzinfo=None) < end


def raw_to_utc_ms(raw: str) -> int:
    local = datetime.strptime(raw, "%Y%m%d %H%M%S")
    if local < SWITCH:
        utc = local.replace(tzinfo=NEW_YORK).astimezone(timezone.utc)
    else:
        utc = (local + timedelta(hours=4)).replace(tzinfo=timezone.utc)
        if not eu_summer(utc):
            utc = (local + timedelta(hours=5)).replace(tzinfo=timezone.utc)
    return int(utc.timestamp() * 1000)


def break_window(ms: int) -> tuple[int, int] | None:
    """The Mon-Thu 17:00-18:00 New York break holding `ms`, as UTC ms, else None."""
    local = datetime.fromtimestamp(ms / 1000, NEW_YORK)
    if local.weekday() > 3 or local.hour != 17:
        return None
    start = local.replace(minute=0, second=0, microsecond=0)
    begin = int(start.timestamp() * 1000)
    return begin, begin + 60 * MINUTE


DUPLICATES = {"rows": 0, "trackingRows": 0, "conflicts": 0}


def minutes(files: list[str], skip_conflicts: bool = False):
    """Yield (utc_ms, open, high, low, close) in time order.

    A row whose time is not after the previous one is skipped only when it repeats an
    earlier row exactly (the source repeats whole hours around EU clock changes);
    anything else stops the run, unless `skip_conflicts` (tracking check only), which
    keeps the first row for a minute and counts the later one.
    """
    last, recent = None, {}
    for path in files:
        with zipfile.ZipFile(path) as bundle:
            name = next(n for n in bundle.namelist() if n.endswith(".csv"))
            for line in io.TextIOWrapper(bundle.open(name), encoding="ascii"):
                raw, o, h, l, c, _ = line.strip().split(";")
                ms = raw_to_utc_ms(raw)
                row = (float(o), float(h), float(l), float(c))
                if last is not None and ms <= last:
                    if recent.get(ms) == row:
                        DUPLICATES["trackingRows" if skip_conflicts else "rows"] += 1
                        continue
                    if skip_conflicts:
                        DUPLICATES["conflicts"] += 1
                        continue
                    raise RuntimeError(f"time goes backwards at {raw} in {path}")
                last = ms
                recent[ms] = row
                if len(recent) > 600:
                    for key in sorted(recent)[:300]:
                        del recent[key]
                yield (ms, *row)


def with_break_fill(stream):
    """Yield (ms, o, h, l, c, own) adding flat minutes inside the daily break."""
    previous = None
    for ms, o, h, l, c in stream:
        if previous is not None and ms - previous[0] > MINUTE:
            window = break_window(previous[0] + MINUTE) or break_window(ms - MINUTE)
            if window and previous[0] >= window[0] - 60 * MINUTE and ms <= window[1] + 60 * MINUTE:
                for gap in range(previous[0] + MINUTE, ms, MINUTE):
                    if window[0] <= gap < window[1]:
                        yield gap, previous[4], previous[4], previous[4], previous[4], False
        yield ms, o, h, l, c, True
        previous = (ms, o, h, l, c)


def aggregate(stream, end_close: int, sink=None):
    """Return {interval: [(open_ms, o, h, l, c, own_minutes)]} for buckets closing <= end_close.

    With `sink`, finished 1m bars go to sink(bar) instead of the returned lists.
    """
    bars: dict[str, list] = {interval: [] for interval in DURATIONS}

    def emit(interval, bar):
        if sink is not None and interval == "1m":
            sink(bar)
        else:
            bars[interval].append(bar)

    current: dict[str, list | None] = {interval: None for interval in DURATIONS}
    for ms, o, h, l, c, own in stream:
        for interval, size in DURATIONS.items():
            open_ms = ms - ms % (size * MINUTE)
            bar = current[interval]
            if bar is None or bar[0] != open_ms:
                if bar is not None and bar[0] + size * MINUTE - 1 <= end_close:
                    emit(interval, tuple(bar))
                current[interval] = [open_ms, o, h, l, c, int(own)]
            else:
                bar[2], bar[3], bar[4], bar[5] = max(bar[2], h), min(bar[3], l), c, bar[5] + int(own)
    for interval, size in DURATIONS.items():
        bar = current[interval]
        if bar is not None and bar[0] + size * MINUTE - 1 <= end_close:
            emit(interval, tuple(bar))
    return bars


def psql(command: str, sql: str, stdin: str | None = None) -> str:
    result = subprocess.run(
        [*shlex.split(command), "-X", "-q", "-A", "-t", "-F,", "-v", "ON_ERROR_STOP=1", "-c", sql],
        input=stdin, capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"psql failed: {result.stderr.strip()}")
    return result.stdout


def csv_line(interval: str, bar: tuple) -> str:
    size = DURATIONS[interval] * MINUTE
    return f"{SYMBOL},{interval},{bar[0]},{bar[0] + size - 1},{bar[1]:.3f},{bar[2]:.3f},{bar[3]:.3f},{bar[4]:.3f}\n"


COPY_SQL = "\\copy candles (symbol, interval, open_time, close_time, open, high, low, close) FROM STDIN CSV"


class MinuteLoader:
    """Streams 1m bars into psql and remembers which minutes came from HistData."""

    def __init__(self, command: str):
        self.process = subprocess.Popen(
            [*shlex.split(command), "-X", "-q", "-v", "ON_ERROR_STOP=1", "-c", COPY_SQL],
            stdin=subprocess.PIPE, text=True,
        )
        self.count, self.filled, self.first = 0, 0, None
        self.own = bytearray()

    def __call__(self, bar: tuple) -> None:
        self.process.stdin.write(csv_line("1m", bar))
        self.count += 1

    def track(self, stream):
        for item in stream:
            ms, own = item[0], item[5]
            if self.first is None:
                self.first = ms
            index = (ms - self.first) // MINUTE
            if index >= len(self.own):
                self.own.extend(b"\0" * (index - len(self.own) + 1_000_000))
            if own:
                self.own[index] = 1
            else:
                self.filled += 1
            yield item

    def is_own(self, ms: int) -> bool:
        index = (ms - self.first) // MINUTE
        return 0 <= index < len(self.own) and self.own[index] == 1

    def finish(self) -> None:
        self.process.stdin.close()
        if self.process.wait() != 0:
            raise RuntimeError("psql failed while loading 1m candles")


def load_rest(command: str, bars: dict[str, list]) -> dict[str, int]:
    counts = {}
    for interval, rows in bars.items():
        if interval == "1m":
            continue
        psql(command, COPY_SQL, "".join(csv_line(interval, bar) for bar in rows))
        counts[interval] = len(rows)
    return counts


def regular_sessions(command: str) -> list[tuple[int, int]]:
    rows = psql(command, "SELECT session_start_time, session_end_time FROM market_sessions "
                         "WHERE session_market = 'COMMODITY' AND session_status = 'REGULAR' ORDER BY 1")
    return [tuple(map(int, line.split(","))) for line in rows.splitlines() if line]


def lag1(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 30:
        return None
    x, y = zip(*pairs)
    return statistics.correlation(x, y)


def year_of(ms: int) -> int:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).year


def quality(bars: dict[str, list], sessions: list[tuple[int, int]]) -> dict:
    starts = [start for start, _ in sessions]

    def session_of(open_ms: int, size: int):
        index = bisect_right(starts, open_ms) - 1
        if index >= 0 and sessions[index][0] <= open_ms and open_ms + size <= sessions[index][1]:
            return index
        return None

    report = {}
    for interval in RULE_TIMEFRAMES:
        size = DURATIONS[interval] * MINUTE
        stats = defaultdict(lambda: {"expected": 0, "missing": 0, "own": 0, "flat": 0, "pairs": []})
        present = {bar[0]: bar for bar in bars[interval]}
        for start, end in sessions:
            first = -(-start // size) * size
            for open_ms in range(first, end - size + 1, size):
                if open_ms + size - 1 > END_CLOSE:
                    break
                row = stats[year_of(open_ms)]
                row["expected"] += 1
                bar = present.get(open_ms)
                if bar is None:
                    row["missing"] += 1
                    continue
                if bar[5]:
                    row["own"] += 1
                    row["flat"] += bar[2] == bar[3]
        ordered = [bar for bar in bars[interval] if bar[5] and session_of(bar[0], size) is not None]
        for a, b, c in zip(ordered, ordered[1:], ordered[2:]):
            if c[0] - a[0] == 2 * size and session_of(a[0], size) == session_of(c[0], size):
                stats[year_of(c[0])]["pairs"].append((math.log(b[4] / a[4]), math.log(c[4] / b[4])))
        report[interval] = {
            year: {
                "flatShare": row["flat"] / row["own"] if row["own"] else None,
                "missingShare": row["missing"] / row["expected"] if row["expected"] else None,
                "lag1": lag1(row["pairs"]),
                "returnPairs": len(row["pairs"]),
            }
            for year, row in sorted(stats.items())
            if 2010 <= year <= 2025
        }
    return report


def break_alignment(loader: MinuteLoader) -> dict[int, dict]:
    """Per year, over Mon-Thu days with HistData minutes on at least 200 of 15:00-20:00 New York:
    the longest run of missing minutes (>= 10) and where it starts. `at1700` is the share
    starting at 17:00 +- 2 min, `in1700to1720` the share starting 16:58-17:20 (the hour is right).
    """
    days = defaultdict(lambda: {"days": 0, "at1700": 0, "in1700to1720": 0, "starts": defaultdict(int)})
    day = datetime.fromtimestamp(loader.first / 1000, NEW_YORK).date()
    last = datetime.fromtimestamp(END_CLOSE / 1000, NEW_YORK).date()
    while day <= last:
        if day.weekday() <= 3:
            base = int(datetime(day.year, day.month, day.day, 15, tzinfo=NEW_YORK).timestamp() * 1000)
            if sum(loader.is_own(base + k * MINUTE) for k in range(300)) >= 200:
                best, run = (0, None), None
                for k in range(301):
                    if k < 300 and not loader.is_own(base + k * MINUTE):
                        run = k if run is None else run
                    elif run is not None:
                        best = max(best, (k - run, run), key=lambda item: item[0])
                        run = None
                if best[0] >= 10:
                    offset = best[1] - 120  # minutes after 17:00 New York
                    row = days[day.year]
                    row["days"] += 1
                    row["at1700"] += abs(offset) <= 2
                    row["in1700to1720"] += -2 <= offset <= 20
                    start = 17 * 60 + offset
                    row["starts"][f"{start // 60:02d}:{start % 60:02d}"] += 1
        day += timedelta(days=1)
    return {
        year: {"days": row["days"], "at1700": round(row["at1700"] / row["days"], 3),
               "in1700to1720": round(row["in1700to1720"] / row["days"], 3),
               "commonStarts": dict(sorted(row["starts"].items(), key=lambda kv: -kv[1])[:3])}
        for year, row in sorted(days.items()) if row["days"]
    }


def tracking(files: list[str], app_command: str) -> dict:
    stream = (m for m in minutes(files, skip_conflicts=True) if TRACK_START <= m[0] < TRACK_END)
    bars = aggregate(with_break_fill(stream), TRACK_END - 1)
    sessions = regular_sessions(app_command)
    starts = [start for start, _ in sessions]

    def session_of(open_ms: int, size: int):
        index = bisect_right(starts, open_ms) - 1
        if index >= 0 and sessions[index][0] <= open_ms and open_ms + size <= sessions[index][1]:
            return index
        return None

    report = {}
    for interval in RULE_TIMEFRAMES:
        size = DURATIONS[interval] * MINUTE
        rows = psql(app_command, "SELECT open_time, close FROM candles WHERE symbol = 'XAUUSDT' "
                                 f"AND interval = '{interval}' AND open_time >= {TRACK_START} "
                                 f"AND close_time < {TRACK_END} ORDER BY 1")
        xau = {int(a): float(b) for a, b in (line.split(",") for line in rows.splitlines() if line)}
        spot = {bar[0]: bar[4] for bar in bars[interval] if bar[5]}

        def returns(series: dict[int, float]) -> dict[int, float]:
            out = {}
            for open_ms, close in series.items():
                before = series.get(open_ms - size)
                if before and session_of(open_ms, size) is not None \
                        and session_of(open_ms - size, size) == session_of(open_ms, size):
                    out[open_ms] = math.log(close / before)
            return out

        rs, rx = returns(spot), returns(xau)
        common = sorted(set(rs) & set(rx))

        def autocorr(r: dict[int, float]) -> tuple[float, int]:
            pairs = [(r[t - size], r[t]) for t in sorted(r) if t - size in r]
            return statistics.correlation(*zip(*pairs)), len(pairs)

        (a_spot, n_spot), (a_xau, n_xau) = autocorr(rs), autocorr(rx)
        gaps = sorted(abs(spot[t] - xau[t]) / xau[t] for t in set(spot) & set(xau))
        report[interval] = {
            "returnCorrelation": statistics.correlation([rs[t] for t in common], [rx[t] for t in common]),
            "commonReturns": len(common),
            "lag1Spot": a_spot, "lag1Xauusdt": a_xau,
            "lag1Noise2Sigma": 2 / math.sqrt(min(n_spot, n_xau)),
            "medianRelativePriceGap": gaps[len(gaps) // 2],
        }
    return report


def rules(report: dict, track: dict) -> dict:
    verdict = {}
    for interval in RULE_TIMEFRAMES:
        years = report[interval]

        def passes(year: int) -> bool:
            row = years.get(year)
            return bool(row) and row["flatShare"] is not None and row["flatShare"] <= 0.05 \
                and row["missingShare"] <= 0.05 and row["lag1"] is not None and abs(row["lag1"]) <= 0.05

        train_start = next((y for y in range(2010, 2015) if all(passes(z) for z in range(y, 2022))), None)
        t = track[interval]
        tracking_ok = t["returnCorrelation"] >= 0.95 and \
            abs(t["lag1Spot"] - t["lag1Xauusdt"]) <= t["lag1Noise2Sigma"]
        verdict[interval] = {
            "trainStartYear": train_start,
            "testYearsFailing": [y for y in range(2022, 2026) if not passes(y)],
            "tracking": tracking_ok,
            "screened": train_start is not None and tracking_ok,
        }
    return verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=Path("research/data/histdata"))
    parser.add_argument("--psql", required=True, help="psql command for the research database")
    parser.add_argument("--app-psql", required=True, help="psql command for the app database (read only)")
    parser.add_argument("--report", type=Path, default=Path("research/data/histdata/quality.json"))
    parser.add_argument("--record", action="store_true", help="append the rule result to the ledger")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    args = parser.parse_args(argv)

    yearly = sorted(glob.glob(str(args.data / "HISTDATA_COM_ASCII_XAUUSD_M1_20[0-2][0-9].zip")))
    if not yearly:
        raise SystemExit("no yearly files found")
    first_ms = next(minutes(yearly[:1]))[0]
    psql(args.psql, f"DELETE FROM candles WHERE symbol = '{SYMBOL}'")
    psql(
        args.psql,
        "INSERT INTO markets (symbol, enabled, status, price_tick, onboard_time, session_market) "
        f"VALUES ('{SYMBOL}', false, 'TRADING', 0.01, {first_ms}, 'COMMODITY') "
        "ON CONFLICT (symbol) DO NOTHING",
    )
    loader = MinuteLoader(args.psql)
    stream = with_break_fill(m for m in minutes(yearly) if m[0] + MINUTE - 1 <= END_CLOSE)
    bars = aggregate(loader.track(stream), END_CLOSE, sink=loader)
    loader.finish()
    counts = {"1m": loader.count, **load_rest(args.psql, bars)}
    filled = loader.filled
    print(f"loaded {counts}; filled break minutes {filled}; duplicate rows skipped {DUPLICATES['rows']}")
    report = quality(bars, regular_sessions(args.psql))
    alignment = break_alignment(loader)
    monthly = sorted(glob.glob(str(args.data / "HISTDATA_COM_ASCII_XAUUSD_M1_2026[0-1][0-9].zip")))
    if any(Path(name).stem[-2:] > "08" for name in monthly):
        raise SystemExit("a 2026 file after August is present; it must not exist")
    track = tracking([yearly[-1], *monthly], args.app_psql)
    verdict = rules(report, track)
    result = {"candles": counts, "filledBreakMinutes": filled, "duplicateRowsSkipped": DUPLICATES["rows"], "trackingConflictRowsSkipped": DUPLICATES["conflicts"], "breakAlignment": alignment,
              "quality": report, "tracking": track, "verdict": verdict}
    args.report.write_text(json.dumps(result, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"breakAlignment": alignment, "tracking": track, "verdict": verdict}, indent=1))
    if args.record:
        event = {
            "event": "xauusd-quality",
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "spec": "2026-11-08-spot-gold-histdata-screening-protocol-design.md (Amendment 1)",
            "candles": counts, "filledBreakMinutes": filled, "breakAlignment": alignment,
            "duplicateRowsSkipped": DUPLICATES["rows"], "trackingConflictRowsSkipped": DUPLICATES["conflicts"], "verdict": verdict,
            "tracking": track,
            "quality": {tf: {str(y): {k: (round(v, 4) if isinstance(v, float) else v)
                                      for k, v in row.items()} for y, row in years.items()}
                        for tf, years in report.items()},
        }
        with args.ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
