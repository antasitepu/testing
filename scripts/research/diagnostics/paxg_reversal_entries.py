"""Post-hoc (2026-11-08, PAXG Finding 1): is the PAXG MEAN_REVERSION 15m entry edge a microstructure effect?

Only train+validation windows are read (PAXG 2021-01-01..2024-12-31, XAUUSDT 2026-01-02..2026-08-31).
Reports per dataset:
  - lag-1 autocorrelation of 15m close-to-close log returns inside REGULAR sessions
  - Roll spread estimate 2*sqrt(-cov) in price, and as R of the edge-v1 bracket (1.5 ATR14)
  - for MEAN_REVERSION 15m entries: signed move, in units of 1.5*ATR14 at the signal bar,
    from the signal close to the entry open (gap) and from the entry open to the close k bars later
"""
import gzip, json, math, statistics, subprocess, sys
from bisect import bisect_right

M15 = 900_000
SETS = {
    "PAXGUSDT": ("gold_research", 1609459200000, 1735689600000,
                 "research/runs/42401276543/baseline-15m-MEAN_REVERSION.log.gz"),
    "XAUUSDT": ("gold-monitoring", 1767312000000, 1788220800000,
                "research/runs/42393523437/baseline-15m-MEAN_REVERSION.log.gz"),
}


def query(db, sql):
    out = subprocess.run(["podman", "exec", "postgres16", "psql", "-U", "admin@example.com", "-d", db,
                          "-AtF,", "-c", sql], capture_output=True, text=True, check=True).stdout
    return [line.split(",") for line in out.splitlines() if line]


for symbol, (db, start, end, log) in SETS.items():
    sessions = [(int(a), int(b)) for a, b in query(db,
        "select session_start_time, session_end_time from market_sessions "
        "where session_market='COMMODITY' and session_status='REGULAR' order by 1")]
    starts = [s for s, _ in sessions]

    def session_of(t):
        i = bisect_right(starts, t) - 1
        return i if i >= 0 and sessions[i][0] <= t < sessions[i][1] else None

    rows = query(db, f"select open_time, open, high, low, close from candles where symbol='{symbol}' "
                     f"and interval='15m' and open_time >= {start - 30 * 86_400_000} "
                     f"and close_time < {end} order by open_time")
    bars = [(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows]
    bars = [b for b in bars if session_of(b[0]) is not None and session_of(b[0] + M15 - 1) == session_of(b[0])]
    index = {b[0]: i for i, b in enumerate(bars)}
    # Wilder ATR14 on session-clean bars
    atr, prev_close, value = [], None, None
    for i, (_, o, h, l, c) in enumerate(bars):
        tr = h - l if prev_close is None else max(h - l, abs(h - prev_close), abs(l - prev_close))
        value = tr if value is None else (value * 13 + tr) / 14
        atr.append(value if i >= 14 else None)
        prev_close = c
    # returns within one session, consecutive bars, inside the windows
    pairs = []
    for i in range(2, len(bars)):
        t = bars[i][0]
        if not (start <= t < end):
            continue
        if bars[i][0] - bars[i - 1][0] == M15 and bars[i - 1][0] - bars[i - 2][0] == M15 \
                and session_of(bars[i][0]) == session_of(bars[i - 2][0]):
            r1 = math.log(bars[i - 1][4] / bars[i - 2][4])
            r2 = math.log(bars[i][4] / bars[i - 1][4])
            pairs.append((r1, r2, bars[i][4], atr[i]))
    x = [p[0] for p in pairs]; y = [p[1] for p in pairs]
    mx, my = statistics.fmean(x), statistics.fmean(y)
    cov = statistics.fmean([(a - mx) * (b - my) for a, b in zip(x, y)])
    corr = cov / (statistics.pstdev(x) * statistics.pstdev(y))
    price = statistics.fmean(p[2] for p in pairs)
    roll = 2 * math.sqrt(-cov) * price if cov < 0 else 0.0
    atr_med = statistics.median(p[3] for p in pairs if p[3])
    print(f"{symbol}: {len(pairs)} return pairs, lag-1 autocorr {corr:+.4f}, "
          f"Roll spread {roll:.3f} (price {price:.0f}), median ATR14 {atr_med:.3f}, "
          f"Roll / (1.5*ATR) = {roll / (1.5 * atr_med):.3f} R")

    with gzip.open(log, "rt") as handle:
        case = next(json.loads(l.split(",", 1)[1]) for l in handle if l.startswith("BASELINE_CASE,"))
    gap, moves = [], {1: [], 4: [], 24: []}
    for trade in case["trades"]:
        t = trade["entryTime"]
        if not (start <= t < end) or t not in index:
            continue
        i = index[t]
        sign = 1 if trade["direction"] == "BUY" else -1
        unit = 1.5 * atr[i - 1] if atr[i - 1] else None
        if unit is None or bars[i][0] - bars[i - 1][0] != M15:
            continue
        entry = bars[i][1]
        gap.append(sign * (entry - bars[i - 1][4]) / unit)
        for k in moves:
            j = i + k - 1
            if j < len(bars) and bars[j][0] - bars[i][0] == (k - 1) * M15:
                moves[k].append(sign * (bars[j][4] - entry) / unit)
    print(f"  MR 15m entries {len(gap)}: signal close -> entry open {statistics.fmean(gap):+.4f} R"
          + "".join(f"; open -> close +{k} bars {statistics.fmean(v):+.4f} R (n {len(v)})"
                    for k, v in moves.items()))
