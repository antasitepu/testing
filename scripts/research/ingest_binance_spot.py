"""Load Binance spot klines into the `candles` table of a research database.

Rows take the shape the app writes for XAUUSDT: interval strings 1m..1d,
close_time = open_time + duration - 1, prices as Binance's decimal text. Only
candles that close at or before --end-close are stored. The run resumes from the
latest stored candle of each interval and inserts with ON CONFLICT DO NOTHING,
so it is safe to repeat.

Usage:
  DATABASE_URL=<research db> python3 scripts/research/ingest_binance_spot.py \
      --symbol PAXGUSDT --end-close 1765411199999
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from pathlib import Path

API = "https://api.binance.com/api/v3"
USER_AGENT = "gold-monitoring-research/1.0"
MIN_REQUEST_GAP = 0.2  # at most 5 requests per second
INTERVALS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}
FLUSH_ROWS = 200_000
_last_request = 0.0


def get_json(path: str, params: dict[str, object]) -> object:
    """GET a public endpoint, paced and retried on rate limits and server errors."""
    global _last_request
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    delay = 1.0
    for attempt in range(8):
        wait = MIN_REQUEST_GAP - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                used = int(response.headers.get("X-MBX-USED-WEIGHT-1M", "0") or 0)
                body = json.load(response)
            if used > 4800:
                time.sleep(60 - time.time() % 60 + 1)
            return body
        except urllib.error.HTTPError as error:
            if error.code in (418, 429) or error.code >= 500:
                retry_after = error.headers.get("Retry-After")
                time.sleep(float(retry_after) if retry_after else delay)
                delay = min(delay * 2, 60)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(delay)
            delay = min(delay * 2, 60)
    raise RuntimeError(f"giving up on {url} after {attempt + 1} attempts")


def psql(database_url: str, script: str) -> str:
    result = subprocess.run(
        ["psql", database_url, "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1"],
        input=script,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"psql failed: {result.stderr.strip()}")
    return result.stdout.strip()


def tick_size(symbol: str) -> Decimal:
    info = get_json("exchangeInfo", {"symbol": symbol})
    filters = info["symbols"][0]["filters"]
    return Decimal(next(f["tickSize"] for f in filters if f["filterType"] == "PRICE_FILTER"))


def first_open(symbol: str) -> int:
    rows = get_json("klines", {"symbol": symbol, "interval": "1m", "startTime": 0, "limit": 1})
    return int(rows[0][0])


def ensure_market(database_url: str, symbol: str, tick: Decimal, onboard: int) -> None:
    psql(
        database_url,
        "INSERT INTO markets (symbol, enabled, status, price_tick, onboard_time, session_market) "
        f"VALUES ('{symbol}', false, 'TRADING', {tick}, {onboard}, 'COMMODITY') "
        "ON CONFLICT (symbol) DO NOTHING;\n",
    )


def load_rows(database_url: str, path: Path) -> int:
    before = int(psql(database_url, "SELECT count(*) FROM candles;"))
    psql(
        database_url,
        "CREATE TEMP TABLE staging (LIKE candles INCLUDING DEFAULTS);\n"
        f"\\copy staging (symbol, interval, open_time, close_time, open, high, low, close) FROM '{path}' CSV\n"
        "INSERT INTO candles (symbol, interval, open_time, close_time, open, high, low, close) "
        "SELECT symbol, interval, open_time, close_time, open, high, low, close FROM staging "
        "ON CONFLICT DO NOTHING;\n",
    )
    return int(psql(database_url, "SELECT count(*) FROM candles;")) - before


def ingest_interval(database_url: str, symbol: str, interval: str, end_close: int) -> tuple[int, int, int]:
    duration = INTERVALS[interval]
    latest = psql(
        database_url,
        f"SELECT COALESCE(MAX(open_time), -1) FROM candles WHERE symbol = '{symbol}' AND interval = '{interval}';",
    )
    # Start from the first kline of each interval (startTime 0), not the first 1m
    # open: the first 1h/4h/1d candle opens before it, as XAUUSDT's 1d row does.
    cursor = int(latest) + duration if int(latest) >= 0 else 0
    inserted = rejected = truncated = 0
    buffer: list[list[str]] = []

    def flush() -> None:
        nonlocal inserted
        if not buffer:
            return
        with tempfile.NamedTemporaryFile("w", newline="", suffix=".csv", delete=False) as handle:
            csv.writer(handle).writerows(buffer)
            name = handle.name
        try:
            inserted += load_rows(database_url, Path(name))
        finally:
            os.unlink(name)
        buffer.clear()

    while cursor + duration - 1 <= end_close:
        rows = get_json(
            "klines",
            {"symbol": symbol, "interval": interval, "startTime": cursor, "limit": 1000},
        )
        if not rows:
            break
        for row in rows:
            open_time, close_time = int(row[0]), int(row[6])
            if close_time > end_close:
                continue
            o, h, l, c = (Decimal(value) for value in row[1:5])
            # Same acceptance as the app's `Candle::new`: Binance's close time is
            # kept, so a bar cut short by maintenance is stored as Binance sent it.
            if not open_time <= close_time <= open_time + duration - 1 or min(o, h, l, c) <= 0 or h < max(o, c) or l > min(o, c):
                rejected += 1
                continue
            truncated += close_time < open_time + duration - 1
            buffer.append([symbol, interval, str(open_time), str(close_time), row[1], row[2], row[3], row[4]])
        if len(buffer) >= FLUSH_ROWS:
            flush()
        cursor = int(rows[-1][0]) + duration
    flush()
    return inserted, rejected, truncated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--end-close", type=int, required=True, help="last close_time to store (ms)")
    parser.add_argument("--intervals", default=",".join(INTERVALS))
    args = parser.parse_args()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL must point to the research database")
    intervals = args.intervals.split(",")
    unknown = [interval for interval in intervals if interval not in INTERVALS]
    if unknown:
        parser.error(f"unknown intervals: {unknown}")

    tick = tick_size(args.symbol)
    start = first_open(args.symbol)
    ensure_market(database_url, args.symbol, tick, start)
    print(f"{args.symbol}: tick {tick}, first 1m open {start}")
    for interval in intervals:
        began = time.monotonic()
        inserted, rejected, truncated = ingest_interval(database_url, args.symbol, interval, args.end_close)
        print(
            f"{interval}: inserted {inserted}, rejected {rejected}, truncated {truncated}, "
            f"{time.monotonic() - began:.0f}s",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
