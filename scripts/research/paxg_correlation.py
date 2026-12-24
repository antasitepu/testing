"""Measure how closely PAXGUSDT tracks XAUUSDT over their overlap.

PAXGUSDT klines from 2025-12-11 to the vault boundary are cached as files (never
stored in a database). XAUUSDT comes read-only from the app database, never past
close time 1793836799999 (later data is the vault). Only bars inside REGULAR
COMMODITY sessions count, and a return needs the previous bar of the same
session, so weekend gaps never form a return. Reports log-return correlation,
the median ratio of bar ranges and the price gap. Measures tracking only, not
any strategy outcome.

Usage: APP_DATABASE_URL=<app db> python3 scripts/research/paxg_correlation.py --cache-dir DIR
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.binance.com/api/v3/klines"
USER_AGENT = "gold-monitoring-research/1.0"
OVERLAP_START = 1765411200000  # 2025-12-11 00:00 UTC, XAUUSDT listing day
VAULT_END = 1793836799999  # 2026-11-04 23:59:59.999 UTC
TIMEFRAMES = {"5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000}


def download(timeframe: str, cache: Path) -> list[list]:
    path = cache / f"PAXGUSDT-{timeframe}.json"
    if path.exists():
        return json.loads(path.read_text())
    duration, cursor, rows = TIMEFRAMES[timeframe], OVERLAP_START, []
    while cursor + duration - 1 <= VAULT_END:
        query = urllib.parse.urlencode(
            {"symbol": "PAXGUSDT", "interval": timeframe, "startTime": cursor, "limit": 1000}
        )
        request = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": USER_AGENT})
        for attempt in range(6):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    page = json.load(response)
                break
            except Exception:  # noqa: BLE001 - public endpoint, retry with backoff
                time.sleep(2**attempt)
        else:
            raise RuntimeError(f"download failed for {timeframe} at {cursor}")
        if not page:
            break
        rows += [row for row in page if int(row[6]) <= VAULT_END]
        cursor = int(page[-1][0]) + duration
        time.sleep(0.25)
    path.write_text(json.dumps(rows))
    return rows


def query(database_url: str, sql: str) -> list[list[str]]:
    result = subprocess.run(
        ["psql", database_url, "-X", "-A", "-t", "-F", "\t", "-v", "ON_ERROR_STOP=1",
         "-c", "SET default_transaction_read_only = on", "-c", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.split("\t") for line in result.stdout.splitlines() if "\t" in line]


def regular_sessions(database_url: str) -> list[tuple[int, int]]:
    return [
        (int(start), int(end))
        for start, end in query(
            database_url,
            "SELECT session_start_time, session_end_time FROM market_sessions "
            "WHERE session_market = 'COMMODITY' AND session_status = 'REGULAR' ORDER BY 1",
        )
    ]


def session_of(open_time: int, sessions: list[tuple[int, int]]) -> int | None:
    for index, (start, end) in enumerate(sessions):
        if start <= open_time < end:
            return index
    return None


def bars(rows, duration, sessions) -> dict[int, tuple[float, float, float, int]]:
    """open_time -> (high, low, close, session index) for full bars inside REGULAR sessions."""
    out = {}
    for open_time, close_time, high, low, close in rows:
        if close_time != open_time + duration - 1:
            continue
        session = session_of(open_time, sessions)
        if session is not None:
            out[open_time] = (high, low, close, session)
    return out


def log_returns(series, duration) -> dict[int, float]:
    returns = {}
    for open_time, (_, _, close, session) in series.items():
        previous = series.get(open_time - duration)
        if previous and previous[3] == session:
            returns[open_time] = math.log(close / previous[2])
    return returns


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache-dir", type=Path, required=True)
    args = parser.parse_args()
    database_url = os.environ.get("APP_DATABASE_URL")
    if not database_url:
        parser.error("APP_DATABASE_URL must point to the app database (read-only use)")
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    sessions = regular_sessions(database_url)
    print("tf    pairs  corr    median_range_ratio  median_gap  max_gap")
    for timeframe, duration in TIMEFRAMES.items():
        paxg_rows = [
            (int(r[0]), int(r[6]), float(r[2]), float(r[3]), float(r[4])) for r in download(timeframe, args.cache_dir)
        ]
        xau_rows = [
            (int(o), int(c), float(h), float(l), float(cl))
            for o, c, h, l, cl in query(
                database_url,
                "SELECT open_time, close_time, high, low, close FROM candles "
                f"WHERE symbol = 'XAUUSDT' AND interval = '{timeframe}' "
                f"AND open_time >= {OVERLAP_START} AND close_time <= {VAULT_END} ORDER BY open_time",
            )
        ]
        paxg, xau = bars(paxg_rows, duration, sessions), bars(xau_rows, duration, sessions)
        paxg_r, xau_r = log_returns(paxg, duration), log_returns(xau, duration)
        common = sorted(set(paxg_r) & set(xau_r))
        corr = statistics.correlation([paxg_r[t] for t in common], [xau_r[t] for t in common])
        shared = [t for t in set(paxg) & set(xau) if xau[t][0] > xau[t][1]]
        ratio = statistics.median((paxg[t][0] - paxg[t][1]) / (xau[t][0] - xau[t][1]) for t in shared)
        gaps = [abs(paxg[t][2] / xau[t][2] - 1) for t in shared]
        print(
            f"{timeframe:<4} {len(common):>6}  {corr:.3f}  {ratio:>18.2f}  {statistics.median(gaps):>9.2%}  {max(gaps):>7.2%}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
