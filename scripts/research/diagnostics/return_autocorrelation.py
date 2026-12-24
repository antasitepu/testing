"""Post-hoc (2026-11-08, PAXG Finding 1): lag-1 autocorrelation of close-to-close returns inside REGULAR sessions, train+validation only."""
import math, statistics, subprocess
from bisect import bisect_right
SETS = {"PAXGUSDT": ("gold_research", 1609459200000, 1735689600000),
        "XAUUSDT": ("gold-monitoring", 1767312000000, 1788220800000)}
STEP = {"15m": 900_000, "30m": 1_800_000, "1h": 3_600_000}
def q(db, sql):
    out = subprocess.run(["podman","exec","postgres16","psql","-U","admin@example.com","-d",db,"-AtF,","-c",sql],
                         capture_output=True, text=True, check=True).stdout
    return [l.split(",") for l in out.splitlines() if l]
for symbol, (db, start, end) in SETS.items():
    ses = [(int(a), int(b)) for a, b in q(db, "select session_start_time, session_end_time from market_sessions where session_market='COMMODITY' and session_status='REGULAR' order by 1")]
    st = [s for s, _ in ses]
    def sid(t):
        i = bisect_right(st, t) - 1
        return i if i >= 0 and ses[i][0] <= t < ses[i][1] else None
    for tf, step in STEP.items():
        rows = [(int(a), float(c)) for a, c in q(db, f"select open_time, close from candles where symbol='{symbol}' and interval='{tf}' and open_time >= {start} and close_time < {end} order by 1")]
        rows = [r for r in rows if sid(r[0]) is not None and sid(r[0] + step - 1) == sid(r[0])]
        x, y = [], []
        for i in range(2, len(rows)):
            if rows[i][0] - rows[i-2][0] == 2 * step and sid(rows[i][0]) == sid(rows[i-2][0]):
                x.append(math.log(rows[i-1][1] / rows[i-2][1])); y.append(math.log(rows[i][1] / rows[i-1][1]))
        mx, my = statistics.fmean(x), statistics.fmean(y)
        c = statistics.fmean([(a-mx)*(b-my) for a, b in zip(x, y)]) / (statistics.pstdev(x) * statistics.pstdev(y))
        print(f"{symbol} {tf}: lag-1 autocorr {c:+.4f}  (n {len(x)}, 2-sigma noise ~{2/math.sqrt(len(x)):.4f})")
