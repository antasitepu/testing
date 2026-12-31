"""Summarize decrypted Exness backtest and tuning artifacts.

Usage: python3 -m scripts.research.summarize_evaluation INPUT_ROOT OUTPUT_DIR

The input tree is the result of extracting the encrypted `age` archives from a
GitHub workflow run. The script detects baseline logs, grid validation logs and
staged-tuning artifact directories, then writes CSV summaries into OUTPUT_DIR.
It never prints performance values so it is safe to run in a public CI job;
the generated files are encrypted again before upload.
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


BASELINE_COLUMNS = [
    "timeframe",
    "plan",
    "trades",
    "winRate",
    "netR",
    "expectancyR",
    "profitFactor",
    "maxDrawdownR",
    "ambiguous",
    "longTrades",
    "shortTrades",
    "symbol",
    "cutoff",
    "spreadPrice",
    "candleReference",
]

TRADE_DIAGNOSTIC_COLUMNS = [
    "trades",
    "winRate",
    "netR",
    "avgMfeR",
    "avgMaeR",
    "avgDurationMinutes",
]

EXIT_REASON_COLUMNS = ["timeframe", "plan", "exitReason", *TRADE_DIAGNOSTIC_COLUMNS]
SESSION_COLUMNS = ["timeframe", "plan", "session", *TRADE_DIAGNOSTIC_COLUMNS]
SPLIT_COLUMNS = [
    "timeframe",
    "plan",
    "split",
    "trades",
    "winRate",
    "netR",
    "expectancyR",
    "profitFactor",
    "maxDrawdownR",
    "excludedBoundaryTrades",
]

GRID_COLUMNS = [
    "timeframe",
    "plan",
    "shard",
    "decision",
    "candidate",
    "validationTrades",
    "validationWinRate",
    "validationNetR",
    "validationExpectancyR",
    "validationProfitFactor",
    "validationMaxDdR",
    "testTrades",
    "testWinRate",
    "testNetR",
    "testExpectancyR",
    "testProfitFactor",
    "testMaxDdR",
    "baselineTestTrades",
    "baselineTestWinRate",
    "baselineTestNetR",
    "baselineTestExpectancyR",
    "baselineTestProfitFactor",
    "baselineTestMaxDdR",
]

VOLATILITY_COLUMNS = [
    "symbol",
    "timeframe",
    "volVersion",
    "model",
    "role",
    "window",
    "status",
    "horizonBars",
    "origins",
    "skipped",
    "mse",
    "mae",
    "meanError",
    "coefficients",
]

BIAS_COLUMNS = [
    "window",
    "horizonBars",
    "bucket",
    "decisions",
    "up",
    "down",
    "neutral",
    "directional",
    "correct",
    "accuracy",
    "meanForwardReturnPct",
    "meanDirectionalReturnPct",
    "meanUpReturnPct",
    "meanDownReturnPct",
    "meanConfidence",
    "brierScore",
    "logLoss",
    "calibrationError",
]

BIAS_COMPARE_COLUMNS = ["model", *BIAS_COLUMNS]

STAGED_COLUMNS = [
    "plan",
    "timeframe",
    "decision",
    "candidate",
    "trainTrades",
    "trainWinRate",
    "trainNetR",
    "trainExpectancyR",
    "trainProfitFactor",
    "trainMaxDdR",
    "validationTrades",
    "validationWinRate",
    "validationNetR",
    "validationExpectancyR",
    "validationProfitFactor",
    "validationMaxDdR",
    "testTrades",
    "testWinRate",
    "testNetR",
    "testExpectancyR",
    "testProfitFactor",
    "testMaxDdR",
    "baselineTestTrades",
    "baselineTestWinRate",
    "baselineTestNetR",
    "baselineTestExpectancyR",
    "baselineTestProfitFactor",
    "baselineTestMaxDdR",
]


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def summarize_baseline(root: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for log_path in sorted(root.rglob("baseline-*.log")):
        case = None
        protocol = None
        symbol = ""
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("BASELINE_CASE,"):
                case = json.loads(line.split(",", 1)[1])
            elif line.startswith("BASELINE_PROTOCOL,"):
                protocol = json.loads(line.split(",", 1)[1])
            elif line.startswith("DATASET,"):
                fields = line.split(",")
                if len(fields) > 1:
                    symbol = fields[1]
        if not case:
            continue
        metrics = case["metrics"]
        spread = (protocol or {}).get("spread") or {}
        rows.append(
            {
                "timeframe": str(case["timeframe"]),
                "plan": str(case["plan"]),
                "trades": str(metrics["totalTrades"]),
                "winRate": str(metrics["winRate"]),
                "netR": str(metrics["netReturnR"]),
                "expectancyR": str(metrics["expectancyR"]),
                "profitFactor": str(metrics["profitFactor"]),
                "maxDrawdownR": str(metrics["maxDrawdownR"]),
                "ambiguous": str(metrics["ambiguousIntrabarCount"]),
                "longTrades": str(metrics["longTrades"]),
                "shortTrades": str(metrics["shortTrades"]),
                "symbol": symbol,
                "cutoff": str(protocol["cutoff"]) if protocol else "",
                "spreadPrice": str(spread.get("price", "")),
                "candleReference": str(spread.get("candleReference", "")),
            }
        )
    rows.sort(key=lambda row: (row["timeframe"], row["plan"]))
    return rows


def _split_metrics(trades: list[dict]) -> dict[str, str]:
    ordered = sorted(
        trades,
        key=lambda trade: trade.get("sequence", 0),
    )
    net_values = []
    wins = 0
    gross_wins = Decimal(0)
    gross_losses = Decimal(0)
    for trade in ordered:
        net_r = _decimal(str(trade.get("netR", ""))) or Decimal(0)
        net_values.append(net_r)
        if net_r > 0:
            wins += 1
            gross_wins += net_r
        elif net_r < 0:
            gross_losses += -net_r
    count = len(net_values)
    net_r = sum(net_values, Decimal(0))
    profit_factor = (
        (gross_wins / gross_losses) if gross_losses > 0 else Decimal(0)
    )
    equity = Decimal(0)
    peak = Decimal(0)
    max_drawdown = Decimal(0)
    for value in net_values:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    return {
        "trades": str(count),
        "winRate": f"{(Decimal(wins) / Decimal(count)):.4f}" if count else "0.0000",
        "netR": f"{net_r:.4f}",
        "expectancyR": f"{(net_r / Decimal(count)):.4f}" if count else "0.0000",
        "profitFactor": f"{profit_factor:.4f}",
        "maxDrawdownR": f"{max_drawdown:.4f}",
    }


def summarize_baseline_splits(root: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for log_path in sorted(root.rglob("baseline-*.log")):
        case = None
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("BASELINE_CASE,"):
                case = json.loads(line.split(",", 1)[1])
        if not case or "trainEnd" not in case or "validationEnd" not in case:
            continue
        train_end = int(case["trainEnd"])
        validation_end = int(case["validationEnd"])
        grouped: dict[str, list[dict]] = {"train": [], "validation": [], "test": []}
        excluded = 0
        for trade in case.get("trades", []):
            entry = trade.get("entryTime")
            exit_time = trade.get("exitTime")
            if not isinstance(entry, (int, float)) or not isinstance(exit_time, (int, float)):
                continue
            entry = int(entry)
            exit_time = int(exit_time)
            if exit_time <= train_end:
                grouped["train"].append(trade)
            elif entry > train_end and exit_time <= validation_end:
                grouped["validation"].append(trade)
            elif entry > validation_end:
                grouped["test"].append(trade)
            else:
                excluded += 1
        for split in ("train", "validation", "test"):
            rows.append(
                {
                    "timeframe": str(case.get("timeframe", "")),
                    "plan": str(case.get("plan", "")),
                    "split": split,
                    **_split_metrics(grouped[split]),
                    "excludedBoundaryTrades": str(excluded),
                }
            )
    rows.sort(key=lambda row: (row["timeframe"], row["plan"], row["split"]))
    return rows


def _session_bucket(entry_ms: int) -> str:
    hour = datetime.fromtimestamp(entry_ms / 1000, timezone.utc).hour
    if hour < 7:
        return "ASIA"
    if hour < 12:
        return "LONDON"
    if hour < 16:
        return "OVERLAP"
    if hour < 21:
        return "NEW_YORK"
    return "BREAK"


def _diagnostic_values(trades: list[dict]) -> dict[str, str]:
    net_values = []
    mfe_values = []
    mae_values = []
    durations = []
    wins = 0
    for trade in trades:
        net_r = _decimal(str(trade.get("netR", "")))
        if net_r is not None:
            net_values.append(net_r)
            wins += int(net_r > 0)
        mfe = _decimal(str(trade.get("mfeR", "")))
        if mfe is not None:
            mfe_values.append(mfe)
        mae = _decimal(str(trade.get("maeR", "")))
        if mae is not None:
            mae_values.append(mae)
        duration = trade.get("durationMs")
        if isinstance(duration, (int, float)):
            durations.append(Decimal(str(duration)))
    count = len(trades)

    def average(values: list[Decimal]) -> str:
        if not values:
            return ""
        return f"{sum(values, Decimal(0)) / Decimal(len(values)):.4f}"

    return {
        "trades": str(count),
        "winRate": f"{wins / count:.4f}" if count else "",
        "netR": f"{sum(net_values, Decimal(0)):.4f}",
        "avgMfeR": average(mfe_values),
        "avgMaeR": average(mae_values),
        "avgDurationMinutes": (
            f"{sum(durations, Decimal(0)) / Decimal(len(durations)) / Decimal(60000):.2f}"
            if durations
            else ""
        ),
    }


def summarize_trade_diagnostics(root: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    grouped_exit: dict[tuple[str, str, str], list[dict]] = {}
    grouped_session: dict[tuple[str, str, str], list[dict]] = {}
    for log_path in sorted(root.rglob("baseline-*.log")):
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith("BASELINE_CASE,"):
                continue
            case = json.loads(line.split(",", 1)[1])
            timeframe = str(case.get("timeframe", ""))
            plan = str(case.get("plan", ""))
            for trade in case.get("trades", []):
                exit_reason = str(trade.get("exitReason", ""))
                grouped_exit.setdefault((timeframe, plan, exit_reason), []).append(trade)
                entry_time = trade.get("entryTime")
                if isinstance(entry_time, (int, float)):
                    session = _session_bucket(int(entry_time))
                    grouped_session.setdefault((timeframe, plan, session), []).append(trade)
    exit_rows = []
    for (timeframe, plan, exit_reason), trades in sorted(grouped_exit.items()):
        exit_rows.append(
            {
                "timeframe": timeframe,
                "plan": plan,
                "exitReason": exit_reason,
                **_diagnostic_values(trades),
            }
        )
    session_rows = []
    for (timeframe, plan, session), trades in sorted(grouped_session.items()):
        session_rows.append(
            {
                "timeframe": timeframe,
                "plan": plan,
                "session": session,
                **_diagnostic_values(trades),
            }
        )
    return exit_rows, session_rows


def _parse_pair_log(path: Path) -> tuple[str | None, dict[tuple[str, str], dict[str, str]]]:
    splits: dict[tuple[str, str], dict[str, str]] = {}
    labels: set[str] = set()
    header: list[str] | None = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split(",")
        if parts[0] == "split":
            header = parts
            continue
        if header and len(parts) == len(header) and parts[0] in ("train", "validation", "test"):
            row = dict(zip(header, parts))
            splits[(row["label"], row["split"])] = row
            labels.add(row["label"])
    labels.discard("baseline-current")
    candidate = sorted(labels)[0] if labels else None
    return candidate, splits


def _decimal(value: str | None) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _grid_decision(
    candidate_validation: dict[str, str],
    candidate_test: dict[str, str],
    baseline_test: dict[str, str],
) -> str:
    try:
        validation_trades = int(candidate_validation["trades"])
        test_trades = int(candidate_test["trades"])
    except (KeyError, ValueError):
        return "INSUFFICIENT_SAMPLE"
    if validation_trades < 30 or test_trades < 30:
        return "INSUFFICIENT_SAMPLE"
    positive = True
    for row in (candidate_validation, candidate_test):
        net_r = _decimal(row.get("netR"))
        expectancy = _decimal(row.get("expectancyR"))
        profit_factor = _decimal(row.get("profitFactor"))
        if (
            net_r is None
            or expectancy is None
            or profit_factor is None
            or net_r <= 0
            or expectancy <= 0
            or profit_factor <= 1
        ):
            positive = False
    if not positive:
        return "KEPT_BASELINE"
    candidate_net = _decimal(candidate_test.get("netR"))
    baseline_net = _decimal(baseline_test.get("netR"))
    candidate_dd = _decimal(candidate_test.get("maxDdR"))
    baseline_dd = _decimal(baseline_test.get("maxDdR"))
    if (
        candidate_net is not None
        and baseline_net is not None
        and candidate_dd is not None
        and baseline_dd is not None
        and candidate_net > baseline_net
        and candidate_dd <= baseline_dd
    ):
        return "CHANGED"
    return "KEPT_BASELINE"


def _scope_fields(row: dict[str, str] | None, prefix: str = "") -> dict[str, str]:
    if row is None:
        return {
            f"{prefix}Trades": "",
            f"{prefix}WinRate": "",
            f"{prefix}NetR": "",
            f"{prefix}ExpectancyR": "",
            f"{prefix}ProfitFactor": "",
            f"{prefix}MaxDdR": "",
        }
    return {
        f"{prefix}Trades": row.get("trades", ""),
        f"{prefix}WinRate": row.get("winRate", ""),
        f"{prefix}NetR": row.get("netR", ""),
        f"{prefix}ExpectancyR": row.get("expectancyR", ""),
        f"{prefix}ProfitFactor": row.get("profitFactor", ""),
        f"{prefix}MaxDdR": row.get("maxDdR", ""),
    }


def summarize_grid(root: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for pair_path in sorted(root.rglob("*-pair.log")):
        candidate, splits = _parse_pair_log(pair_path)
        baseline_validation = splits.get(("baseline-current", "validation"))
        baseline_test = splits.get(("baseline-current", "test"))
        if candidate is None:
            # Use the baseline rows to retain the timeframe/plan identity.
            identity = baseline_test or baseline_validation
            if identity is None:
                continue
            rows.append(
                {
                    "timeframe": identity["timeframe"],
                    "plan": identity["plan"].lower(),
                    "shard": _shard_label(pair_path),
                    "decision": "NO_CANDIDATE",
                    "candidate": "",
                    **_scope_fields(None, "validation"),
                    **_scope_fields(None, "test"),
                    **_scope_fields(baseline_test, "baselineTest"),
                }
            )
            continue
        candidate_validation = splits.get((candidate, "validation"))
        candidate_test = splits.get((candidate, "test"))
        identity = candidate_test or candidate_validation or baseline_test
        if identity is None:
            continue
        decision = (
            _grid_decision(candidate_validation, candidate_test, baseline_test)
            if candidate_validation is not None
            and candidate_test is not None
            and baseline_test is not None
            else "MISSING_SPLIT"
        )
        rows.append(
            {
                "timeframe": identity["timeframe"],
                "plan": identity["plan"].lower(),
                "shard": _shard_label(pair_path),
                "decision": decision,
                "candidate": candidate,
                **_scope_fields(candidate_validation, "validation"),
                **_scope_fields(candidate_test, "test"),
                **_scope_fields(baseline_test, "baselineTest"),
            }
        )
    rows.sort(
        key=lambda row: (
            row["timeframe"],
            row["plan"],
            row.get("shard", ""),
            row.get("candidate", ""),
        )
    )
    return rows


def _shard_label(path: Path) -> str:
    for part in path.parts:
        if part.startswith("shard-"):
            return part.removeprefix("shard-")
    return ""


def _metric_fields(log_path: Path, stage: str, label: str) -> list[str]:
    if not label or not log_path.is_file():
        return [""] * 6
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split(",")
        if len(parts) >= 14 and parts[0] == "STAGED" and parts[1] == stage and parts[4] == label:
            return parts[8:14]
    return [""] * 6


def summarize_volatility(root: Path) -> list[dict[str, str]]:
    rows: dict[tuple[str, str, str, str, str], dict[str, str]] = {}
    for log_path in sorted(root.rglob("baseline-*.log")):
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith("VOL_CASE,"):
                continue
            value = json.loads(line.split(",", 1)[1])
            key = (
                str(value.get("symbol", "")),
                str(value.get("timeframe", "")),
                str(value.get("volVersion", "")),
                str(value.get("model", "")),
                str(value.get("window", "")),
            )
            rows[key] = {
                "symbol": key[0],
                "timeframe": key[1],
                "volVersion": key[2],
                "model": key[3],
                "role": str(value.get("role", "")),
                "window": key[4],
                "status": str(value.get("status", "")),
                "horizonBars": str(value.get("horizonBars", "")),
                "origins": str(value.get("origins", "")),
                "skipped": str(value.get("skipped", "")),
                "mse": str(value.get("mse", "")),
                "mae": str(value.get("mae", "")),
                "meanError": str(value.get("meanError", "")),
                "coefficients": json.dumps(value.get("coefficients", [])),
            }
    return sorted(rows.values(), key=lambda row: (row["timeframe"], row["model"], row["window"]))


def summarize_bias(root: Path) -> list[dict[str, str]]:
    rows: dict[tuple[str, str, str], dict[str, str]] = {}
    for log_path in sorted(root.rglob("diagnostics-*.log")):
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith("BIAS_BACKTEST,"):
                continue
            value = json.loads(line.split(",", 1)[1])
            key = (
                str(value.get("window", "")),
                str(value.get("horizonBars", "")),
                str(value.get("bucket", "")),
            )
            row = {"window": key[0], "horizonBars": key[1], "bucket": key[2]}
            for column in BIAS_COLUMNS[3:]:
                cell = value.get(column)
                row[column] = "" if cell is None else str(cell)
            rows[key] = row
    def order(row: dict[str, str]) -> tuple[int, int, int]:
        windows = {"train": 0, "validation": 1, "test": 2}
        buckets = {"ALL": 0, "0-39": 1, "40-59": 2, "60-79": 3, "80-100": 4}
        try:
            horizon = int(row["horizonBars"])
        except ValueError:
            horizon = 0
        return (windows.get(row["window"], 9), horizon, buckets.get(row["bucket"], 9))
    return sorted(rows.values(), key=order)


def summarize_bias_comparison(root: Path) -> list[dict[str, str]]:
    rows: dict[tuple[str, str, str, str], dict[str, str]] = {}
    for log_path in sorted(root.rglob("diagnostics-*.log")):
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith("BIAS_COMPARE,"):
                continue
            value = json.loads(line.split(",", 1)[1])
            key = (
                str(value.get("model", "")),
                str(value.get("window", "")),
                str(value.get("horizonBars", "")),
                str(value.get("bucket", "")),
            )
            row = {
                "model": key[0],
                "window": key[1],
                "horizonBars": key[2],
                "bucket": key[3],
            }
            for column in BIAS_COLUMNS[3:]:
                cell = value.get(column)
                row[column] = "" if cell is None else str(cell)
            rows[key] = row

    def order(row: dict[str, str]) -> tuple[int, int, int, str]:
        windows = {"train": 0, "validation": 1, "test": 2}
        buckets = {"ALL": 0, "0-39": 1, "40-59": 2, "60-79": 3, "80-100": 4}
        try:
            horizon = int(row["horizonBars"])
        except ValueError:
            horizon = 0
        return (
            windows.get(row["window"], 9),
            horizon,
            buckets.get(row["bucket"], 9),
            row["model"],
        )

    return sorted(rows.values(), key=order)


def summarize_staged(root: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for decision_path in sorted(root.rglob("decision.txt")):
        artifact_dir = decision_path.parent
        name = artifact_dir.name
        if "-" not in name:
            continue
        plan, remainder = name.split("-", 1)
        if "-" not in remainder:
            continue
        timeframe = remainder.split("-", 1)[0]
        decision = decision_path.read_text(encoding="utf-8", errors="replace").strip()
        winner_path = artifact_dir / "winner.txt"
        candidate = (
            winner_path.read_text(encoding="utf-8", errors="replace").strip()
            if winner_path.is_file()
            else ""
        )
        row = {
            "plan": plan,
            "timeframe": timeframe,
            "decision": decision,
            "candidate": candidate,
        }
        for prefix, stage, label, filename in (
            ("train", "TRAIN", candidate, "train.log"),
            ("validation", "VALIDATION", candidate, "validation.log"),
            ("test", "TEST", candidate, "test.log"),
        ):
            fields = _metric_fields(artifact_dir / filename, stage, label)
            for key, value in zip(
                ("Trades", "WinRate", "NetR", "ExpectancyR", "ProfitFactor", "MaxDdR"),
                fields,
            ):
                row[f"{prefix}{key}"] = value
        baseline_fields = _metric_fields(artifact_dir / "test.log", "TEST", "baseline-current")
        for key, value in zip(
            ("Trades", "WinRate", "NetR", "ExpectancyR", "ProfitFactor", "MaxDdR"),
            baseline_fields,
        ):
            row[f"baselineTest{key}"] = value
        rows.append(row)
    rows.sort(key=lambda row: (row["timeframe"], row["plan"]))
    return rows


def summarize(root: Path, output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    baseline_rows = summarize_baseline(root)
    if baseline_rows:
        path = output_dir / "baseline-summary.csv"
        _write_csv(path, BASELINE_COLUMNS, baseline_rows)
        written.append(path)
    baseline_split_rows = summarize_baseline_splits(root)
    if baseline_split_rows:
        path = output_dir / "baseline-splits.csv"
        _write_csv(path, SPLIT_COLUMNS, baseline_split_rows)
        written.append(path)
    grid_rows = summarize_grid(root)
    if grid_rows:
        path = output_dir / "grid-summary.csv"
        _write_csv(path, GRID_COLUMNS, grid_rows)
        written.append(path)
    staged_rows = summarize_staged(root)
    if staged_rows:
        path = output_dir / "staged-summary.csv"
        _write_csv(path, STAGED_COLUMNS, staged_rows)
        written.append(path)
    volatility_rows = summarize_volatility(root)
    if volatility_rows:
        path = output_dir / "volatility-summary.csv"
        _write_csv(path, VOLATILITY_COLUMNS, volatility_rows)
        written.append(path)
    bias_rows = summarize_bias(root)
    if bias_rows:
        path = output_dir / "bias-summary.csv"
        _write_csv(path, BIAS_COLUMNS, bias_rows)
        written.append(path)
    bias_comparison_rows = summarize_bias_comparison(root)
    if bias_comparison_rows:
        path = output_dir / "bias-comparison.csv"
        _write_csv(path, BIAS_COMPARE_COLUMNS, bias_comparison_rows)
        written.append(path)
    exit_rows, session_rows = summarize_trade_diagnostics(root)
    if exit_rows:
        path = output_dir / "exit-reason-summary.csv"
        _write_csv(path, EXIT_REASON_COLUMNS, exit_rows)
        written.append(path)
    if session_rows:
        path = output_dir / "session-summary.csv"
        _write_csv(path, SESSION_COLUMNS, session_rows)
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print(
            "usage: python3 -m scripts.research.summarize_evaluation INPUT_ROOT OUTPUT_DIR",
            file=sys.stderr,
        )
        return 2
    root = Path(args[0])
    output_dir = Path(args[1])
    if not root.is_dir():
        print(f"input root is not a directory: {root}", file=sys.stderr)
        return 1
    written = summarize(root, output_dir)
    if not written:
        print(f"no recognised evaluation logs under {root}", file=sys.stderr)
        return 1
    for path in written:
        print(f"wrote {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
