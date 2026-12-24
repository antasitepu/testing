"""Apply the PAXG quality rule from the screening protocol.

For each calendar month: the share of 1m candles inside REGULAR sessions whose
high equals their low. The train window starts at the first month Q, never
earlier than 2021-01, such that Q and every later month up to 2025-11 have a
flat share at or below 25%. If Q is later than 2023-01 the protocol stops for
the user's decision. Only data quality is computed here, never returns.

Usage: DATABASE_URL=<research db> python3 scripts/research/paxg_quality.py
"""

from __future__ import annotations

import os
import subprocess
import sys

SYMBOL = "PAXGUSDT"
SESSION_MARKET = "COMMODITY"
MAX_FLAT_SHARE = 0.25
EARLIEST_Q = "2021-01"
LAST_MONTH = "2025-11"
LATEST_ACCEPTABLE_Q = "2023-01"

QUERY = f"""
SELECT to_char(date_trunc('month', to_timestamp(c.open_time / 1000) AT TIME ZONE 'UTC'), 'YYYY-MM'),
       count(*),
       count(*) FILTER (WHERE c.high = c.low)
FROM candles c
JOIN market_sessions s
  ON s.session_market = '{SESSION_MARKET}' AND s.session_status = 'REGULAR'
 AND c.open_time >= s.session_start_time AND c.open_time < s.session_end_time
WHERE c.symbol = '{SYMBOL}' AND c.interval = '1m'
GROUP BY 1 ORDER BY 1;
"""

# Expected REGULAR minutes per month, to show how complete each month is.
EXPECTED = f"""
WITH months AS (
  SELECT generate_series(date_trunc('month', to_timestamp(min(session_start_time) / 1000) AT TIME ZONE 'UTC'),
                         date_trunc('month', to_timestamp(max(session_end_time) / 1000 - 1) AT TIME ZONE 'UTC'),
                         interval '1 month') AS month
  FROM market_sessions WHERE session_market = '{SESSION_MARKET}'
)
SELECT to_char(m.month, 'YYYY-MM'),
       sum(GREATEST(0, LEAST(s.session_end_time,
             (extract(epoch FROM (m.month + interval '1 month') AT TIME ZONE 'UTC') * 1000)::bigint)
           - GREATEST(s.session_start_time, (extract(epoch FROM m.month AT TIME ZONE 'UTC') * 1000)::bigint))) / 60000
FROM months m
JOIN market_sessions s ON s.session_market = '{SESSION_MARKET}' AND s.session_status = 'REGULAR'
GROUP BY 1 ORDER BY 1;
"""


def rows(database_url: str, query: str) -> list[list[str]]:
    result = subprocess.run(
        ["psql", database_url, "-X", "-A", "-t", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-c", query],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.split("\t") for line in result.stdout.splitlines() if line]


def choose_q(shares: dict[str, float | None]) -> str | None:
    months = [month for month in sorted(shares) if EARLIEST_Q <= month <= LAST_MONTH]
    for index, month in enumerate(months):
        tail = months[index:]
        if all(shares[later] is not None and shares[later] <= MAX_FLAT_SHARE for later in tail):
            return month
    return None


def main() -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL must point to the research database", file=sys.stderr)
        return 2
    observed = {month: (int(total), int(flat)) for month, total, flat in rows(database_url, QUERY)}
    expected = {month: float(minutes) for month, minutes in rows(database_url, EXPECTED)}
    shares: dict[str, float | None] = {}
    print("month    regular_1m  expected  coverage  flat   flat_share")
    for month in sorted(set(expected) | set(observed)):
        total, flat = observed.get(month, (0, 0))
        share = flat / total if total else None
        shares[month] = share
        coverage = total / expected[month] if expected.get(month) else 0.0
        shown = "-" if share is None else f"{share:6.1%}"
        print(f"{month}  {total:>10}  {expected.get(month, 0):>8.0f}  {coverage:>7.1%}  {flat:>6}  {shown}")
    q = choose_q(shares)
    if q is None:
        print("Q: none; no month from 2021-01 satisfies the rule through 2025-11")
        return 1
    print(f"Q: {q}")
    if q > LATEST_ACCEPTABLE_Q:
        print(f"STOP: Q is later than {LATEST_ACCEPTABLE_Q}; the protocol needs the user's decision")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
