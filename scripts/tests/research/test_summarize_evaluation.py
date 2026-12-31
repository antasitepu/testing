import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.research import summarize_evaluation as summary


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class BaselineSummaryTest(unittest.TestCase):
    def test_extracts_metrics_and_symbol_from_baseline_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            log = root / "baseline-15m-RSI.log"
            case = {
                "timeframe": "15m",
                "plan": "RSI",
                "metrics": {
                    "totalTrades": 12,
                    "winRate": "0.5",
                    "netReturnR": "1.2",
                    "expectancyR": "0.1",
                    "profitFactor": "1.3",
                    "maxDrawdownR": "0.4",
                    "ambiguousIntrabarCount": 0,
                    "longTrades": 6,
                    "shortTrades": 6,
                },
            }
            log.write_text(
                "\n".join(
                    [
                        "DATASET,XAUUSD,15m,1,2,3,4,0,commodity-session-policy-v2,commodity-overrides-v2,hash",
                        'BASELINE_PROTOCOL,{"cutoff": 999}',
                        "BASELINE_CASE," + json.dumps(case),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            output = Path(directory) / "summary"
            written = summary.summarize(root, output)
            self.assertEqual([path.name for path in written], ["baseline-summary.csv"])
            rows = read_csv(output / "baseline-summary.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["symbol"], "XAUUSD")
            self.assertEqual(rows[0]["plan"], "RSI")
            self.assertEqual(rows[0]["netR"], "1.2")
            self.assertEqual(rows[0]["cutoff"], "999")


class BaselineSplitsTest(unittest.TestCase):
    def test_summarizes_train_validation_test_and_excludes_crossing_trades(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            case = {
                "timeframe": "15m",
                "plan": "SESSION_BREAKOUT",
                "start": 0,
                "trainEnd": 100,
                "validationEnd": 200,
                "end": 300,
                "trades": [
                    {"sequence": 1, "entryTime": 10, "exitTime": 20, "netR": "1"},
                    {"sequence": 2, "entryTime": 90, "exitTime": 110, "netR": "5"},
                    {"sequence": 3, "entryTime": 120, "exitTime": 150, "netR": "-1"},
                    {"sequence": 4, "entryTime": 190, "exitTime": 210, "netR": "5"},
                    {"sequence": 5, "entryTime": 220, "exitTime": 230, "netR": "2"},
                    {"sequence": 6, "entryTime": 240, "exitTime": 250, "netR": "-1"},
                ],
            }
            (root / "baseline-15m-SESSION_BREAKOUT.log").write_text(
                "BASELINE_CASE," + json.dumps(case) + "\n", encoding="utf-8"
            )
            rows = summary.summarize_baseline_splits(root)
            by_split = {row["split"]: row for row in rows}
            self.assertEqual(by_split["train"]["trades"], "1")
            self.assertEqual(by_split["train"]["netR"], "1.0000")
            self.assertEqual(by_split["validation"]["trades"], "1")
            self.assertEqual(by_split["validation"]["netR"], "-1.0000")
            self.assertEqual(by_split["validation"]["profitFactor"], "0.0000")
            self.assertEqual(by_split["test"]["trades"], "2")
            self.assertEqual(by_split["test"]["netR"], "1.0000")
            self.assertEqual(by_split["test"]["maxDrawdownR"], "1.0000")
            self.assertEqual(by_split["test"]["excludedBoundaryTrades"], "2")


def split_lines(timeframe, plan, label, validation, test):
    header = (
        "split,timeframe,plan,label,start,end,candles,trades,winRate,netR,"
        "expectancyR,profitFactor,maxDdR,excludedBoundaryTrades,hardStops"
    )

    def line(stage, entry, net_r, expectancy, profit_factor, drawdown):
        return ",".join(
            [
                stage,
                timeframe,
                plan,
                label,
                "0",
                "1",
                "10",
                str(entry),
                "0.5",
                str(net_r),
                str(expectancy),
                str(profit_factor),
                str(drawdown),
                "0",
                "0",
            ]
        )

    return [
        header,
        line("validation", validation["trades"], validation["netR"], validation["expectancyR"], validation["profitFactor"], validation["maxDdR"]),
        line("test", test["trades"], test["netR"], test["expectancyR"], test["profitFactor"], test["maxDdR"]),
    ]


class GridSummaryTest(unittest.TestCase):
    def write_pair(self, root, plan, timeframe, candidate, baseline_test, candidate_validation, candidate_test):
        directory = root / "test-results" / "session-clean-validation"
        directory.mkdir(parents=True, exist_ok=True)
        baseline_validation = {
            "trades": 40,
            "netR": "1.0",
            "expectancyR": "0.02",
            "profitFactor": "1.1",
            "maxDdR": "4.0",
        }
        lines = split_lines(
            timeframe,
            plan,
            "baseline-current",
            baseline_validation,
            baseline_test,
        )
        lines += split_lines(
            timeframe,
            plan,
            candidate,
            candidate_validation,
            candidate_test,
        )
        (directory / f"{plan.lower()}-{timeframe}-pair.log").write_text(
            "\n".join(lines) + "\n",
            encoding="utf-8",
        )

    def test_gate_changed_kept_and_insufficient_sample(self):
        metrics = {
            "trades": 40,
            "netR": "2.0",
            "expectancyR": "0.05",
            "profitFactor": "1.2",
            "maxDdR": "3.0",
        }
        baseline_test = {
            "trades": 40,
            "netR": "1.0",
            "expectancyR": "0.025",
            "profitFactor": "1.1",
            "maxDdR": "4.0",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            self.write_pair(root, "TREND_BREAKOUT", "1h", "candidate-win", baseline_test, metrics, metrics)
            self.write_pair(
                root,
                "RSI",
                "15m",
                "candidate-high-dd",
                baseline_test,
                metrics,
                {**metrics, "maxDdR": "5.0"},
            )
            self.write_pair(
                root,
                "SMC",
                "5m",
                "candidate-small-sample",
                baseline_test,
                metrics,
                {**metrics, "trades": 29},
            )
            output = Path(directory) / "summary"
            summary.summarize(root, output)
            rows = read_csv(output / "grid-summary.csv")
            decisions = {(row["timeframe"], row["plan"]): row["decision"] for row in rows}
            self.assertEqual(decisions[("1h", "trend_breakout")], "CHANGED")
            self.assertEqual(decisions[("15m", "rsi")], "KEPT_BASELINE")
            self.assertEqual(decisions[("5m", "smc")], "INSUFFICIENT_SAMPLE")


class TradeDiagnosticsTest(unittest.TestCase):
    def test_groups_trades_by_exit_reason_and_utc_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            case = {
                "timeframe": "15m",
                "plan": "TREND_BREAKOUT",
                "trades": [
                    {
                        "entryTime": 0,
                        "durationMs": 1800000,
                        "exitReason": "TAKE_PROFIT",
                        "netR": "1.5",
                        "mfeR": "2.0",
                        "maeR": "-0.2",
                    },
                    {
                        "entryTime": 8 * 3_600_000,
                        "durationMs": 600000,
                        "exitReason": "STOP_LOSS",
                        "netR": "-1.0",
                        "mfeR": "0.3",
                        "maeR": "-1.0",
                    },
                    {
                        "entryTime": 9 * 3_600_000,
                        "durationMs": 1200000,
                        "exitReason": "TAKE_PROFIT",
                        "netR": "0.5",
                        "mfeR": "1.0",
                        "maeR": "-0.1",
                    },
                ],
            }
            (root / "baseline-15m-TREND_BREAKOUT.log").write_text(
                "BASELINE_CASE," + json.dumps(case) + "\n", encoding="utf-8"
            )
            exit_rows, session_rows = summary.summarize_trade_diagnostics(root)
            exit_by_reason = {row["exitReason"]: row for row in exit_rows}
            self.assertEqual(exit_by_reason["TAKE_PROFIT"]["trades"], "2")
            self.assertEqual(exit_by_reason["TAKE_PROFIT"]["netR"], "2.0000")
            self.assertEqual(exit_by_reason["STOP_LOSS"]["trades"], "1")
            session_by_name = {row["session"]: row for row in session_rows}
            self.assertEqual(session_by_name["ASIA"]["trades"], "1")
            self.assertEqual(session_by_name["LONDON"]["trades"], "2")


class VolatilitySummaryTest(unittest.TestCase):
    def test_extracts_vol_case_lines_into_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            line = {
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "volVersion": "vol-v1",
                "model": "HAR_RANGE_SEASONAL",
                "role": "candidate",
                "window": "validation",
                "status": "OK",
                "horizonBars": 24,
                "origins": 100,
                "skipped": 0,
                "mse": 0.123,
                "mae": 0.2,
                "meanError": 0.01,
                "coefficients": [1.0, 2.0],
            }
            (root / "baseline-15m-VOL_FORECAST.log").write_text(
                "VOL_CASE," + json.dumps(line) + "\n", encoding="utf-8"
            )
            output = Path(directory) / "summary"
            summary.summarize(root, output)
            rows = read_csv(output / "volatility-summary.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["symbol"], "XAUUSD")
            self.assertEqual(rows[0]["model"], "HAR_RANGE_SEASONAL")
            self.assertEqual(rows[0]["mse"], "0.123")


class BiasBacktestSummaryTest(unittest.TestCase):
    def test_extracts_bias_backtest_rows_in_window_horizon_bucket_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            rows = [
                {
                    "window": "validation",
                    "horizonBars": 8,
                    "bucket": "ALL",
                    "decisions": 100,
                    "up": 45,
                    "down": 40,
                    "neutral": 15,
                    "directional": 85,
                    "correct": 51,
                    "accuracy": 60.0,
                    "meanForwardReturnPct": 0.02,
                    "meanDirectionalReturnPct": 0.05,
                    "meanUpReturnPct": 0.1,
                    "meanDownReturnPct": -0.03,
                    "meanConfidence": 58.0,
                    "brierScore": 0.24,
                    "logLoss": 0.67,
                    "calibrationError": 2.0,
                },
                {
                    "window": "train",
                    "horizonBars": 4,
                    "bucket": "40-59",
                    "decisions": 20,
                    "up": 10,
                    "down": 8,
                    "neutral": 2,
                    "directional": 18,
                    "correct": 9,
                    "accuracy": 50.0,
                    "meanForwardReturnPct": None,
                    "meanDirectionalReturnPct": 0.01,
                    "meanUpReturnPct": 0.02,
                    "meanDownReturnPct": -0.01,
                },
            ]
            (root / "diagnostics-market_bias_backtest.log").write_text(
                "\n".join(
                    ["BIAS_BACKTEST," + json.dumps(row) for row in rows] + ["BIAS_BACKTEST_META,{}"]
                )
                + "\n",
                encoding="utf-8",
            )
            output = Path(directory) / "summary"
            written = summary.summarize(root, output)
            self.assertEqual([path.name for path in written], ["bias-summary.csv"])
            parsed = read_csv(output / "bias-summary.csv")
            self.assertEqual(
                [(row["window"], row["horizonBars"], row["bucket"]) for row in parsed],
                [("train", "4", "40-59"), ("validation", "8", "ALL")],
            )
            self.assertEqual(parsed[0]["accuracy"], "50.0")
            self.assertEqual(parsed[0]["meanForwardReturnPct"], "")
            self.assertEqual(parsed[0]["brierScore"], "")
            self.assertEqual(parsed[1]["meanDirectionalReturnPct"], "0.05")
            self.assertEqual(parsed[1]["meanConfidence"], "58.0")
            self.assertEqual(parsed[1]["brierScore"], "0.24")
            self.assertEqual(parsed[1]["logLoss"], "0.67")
            self.assertEqual(parsed[1]["calibrationError"], "2.0")


class BiasComparisonSummaryTest(unittest.TestCase):
    def test_writes_model_comparison_rows_side_by_side(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            row = lambda model, accuracy: {
                "model": model,
                "window": "validation",
                "horizonBars": 8,
                "bucket": "ALL",
                "decisions": 100,
                "up": 45,
                "down": 40,
                "neutral": 15,
                "directional": 85,
                "correct": 51,
                "accuracy": accuracy,
                "meanForwardReturnPct": 0.02,
                "meanDirectionalReturnPct": 0.05,
                "meanUpReturnPct": 0.1,
                "meanDownReturnPct": -0.03,
                "meanConfidence": 54.0,
                "brierScore": 0.245,
                "logLoss": 0.684,
                "calibrationError": 2.0,
            }
            (root / "diagnostics-market_bias_backtest.log").write_text(
                "\n".join(
                    [
                        "BIAS_COMPARE," + json.dumps(row("v2", 60.0)),
                        "BIAS_COMPARE," + json.dumps(row("v1", 50.0)),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            output = Path(directory) / "summary"
            written = summary.summarize(root, output)
            self.assertEqual([path.name for path in written], ["bias-comparison.csv"])
            parsed = read_csv(output / "bias-comparison.csv")
            self.assertEqual([item["model"] for item in parsed], ["v1", "v2"])
            self.assertEqual([item["accuracy"] for item in parsed], ["50.0", "60.0"])
            self.assertEqual(parsed[1]["brierScore"], "0.245")


class StagedSummaryTest(unittest.TestCase):
    def test_reads_decision_candidate_and_notional_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            artifact = (
                root
                / "test-results"
                / "low-timeframe-staged-tuning"
                / "trend-1m-key"
            )
            artifact.mkdir(parents=True)
            (artifact / "decision.txt").write_text("CHANGED\n", encoding="utf-8")
            (artifact / "winner.txt").write_text("candidate-a\n", encoding="utf-8")
            for stage, stage_upper, net_r in (
                ("train", "TRAIN", "3.0"),
                ("validation", "VALIDATION", "2.0"),
            ):
                (artifact / f"{stage}.log").write_text(
                    f"STAGED,{stage_upper},1m,TREND_BREAKOUT,candidate-a,0,1,10,40,0.5,{net_r},0.05,1.2,3.0,0,0\n",
                    encoding="utf-8",
                )
            (artifact / "test.log").write_text(
                "STAGED,TEST,1m,TREND_BREAKOUT,candidate-a,0,1,10,40,0.5,4.0,0.05,1.2,3.0,0,0\n"
                "STAGED,TEST,1m,TREND_BREAKOUT,baseline-current,0,1,10,40,0.5,1.0,0.02,1.1,4.0,0,0\n",
                encoding="utf-8",
            )
            output = Path(directory) / "summary"
            summary.summarize(root, output)
            rows = read_csv(output / "staged-summary.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decision"], "CHANGED")
            self.assertEqual(rows[0]["candidate"], "candidate-a")
            self.assertEqual(rows[0]["testNetR"], "4.0")
            self.assertEqual(rows[0]["baselineTestNetR"], "1.0")


if __name__ == "__main__":
    unittest.main()
