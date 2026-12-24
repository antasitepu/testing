"""Post-hoc (2026-11-08, PAXG Finding 1), same period: lag-1 return autocorrelation of PAXGUSDT (cached Binance spot klines)
vs XAUUSDT (app db), 2025-12-11..2026-08-31 (stops before the sealed test window).
Only bars inside REGULAR COMMODITY sessions; returns never cross a session."""
import json, math, statistics, subprocess, sys
from bisect import bisect_right
CACHE = sys.argv[1]
START, END = 1765411200000, 1788220800000  # 2025-12-11 .. 2026-09-01 (exclusive)
STEP = {"15m": 900_000, "30m": 1_800_000, "1h": 3_600_000}
def q(sql):
    out = subprocess.run(["podman","exec","postgres16","psql","-U","admin@example.com","-d","gold-monitoring","-AtF,","-c",sql],
                         capture_output=True, text=True, check=True).stdout
    return [l.split(",") for l in out.splitlines() if l]
ses = [(int(a), int(b)) for a, b in q("select session_start_time, session_end_time from market_sessions where session_market='COMMODITY' and session_status='REGULAR' order by 1")]
st = [s for s, _ in ses]
def sid(t):
    i = bisect_right(st, t) - 1
    return i if i >= 0 and ses[i][0] <= t < ses[i][1] else None
def autocorr(rows, step):
    rows = [r for r in rows if START <= r[0] and r[0] + step <= END and sid(r[0]) is not None and sid(r[0] + step - 1) == sid(r[0])]
    x, y = [], []
    for i in range(2, len(rows)):
        if rows[i][0] - rows[i-2][0] == 2 * step and sid(rows[i][0]) == sid(rows[i-2][0]):
            x.append(math.log(rows[i-1][1] / rows[i-2][1])); y.append(math.log(rows[i][1] / rows[i-1][1]))
    mx, my = statistics.fmean(x), statistics.fmean(y)
    return statistics.fmean([(a-mx)*(b-my) for a, b in zip(x, y)]) / (statistics.pstdev(x) * statistics.pstdev(y)), len(x)
for tf, step in STEP.items():
    paxg = [(int(k[0]), float(k[4])) for k in json.load(open(f"{CACHE}/PAXGUSDT-{tf}.json"))]
    xau = [(int(a), float(c)) for a, c in q(f"select open_time, close from candles where symbol='XAUUSDT' and interval='{tf}' and open_time >= {START} and close_time < {END} order by 1")]
    (cp, np_), (cx, nx) = autocorr(paxg, step), autocorr(xau, step)
    print(f"{tf}: PAXG {cp:+.4f} (n {np_})   XAUUSDT {cx:+.4f} (n {nx})   2-sigma noise ~{2/math.sqrt(min(np_, nx)):.4f}")
