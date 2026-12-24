import gzip
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts.research import summarize_baseline as summary
from scripts.research.summarize_baseline import (
    TEST_START,
    TRAIN_START,
    VALIDATION_START,
    VAULT_START,
    Case,
)

DAY = 86_400_000


def log_line(timeframe, plan, trades):
    case = {
        "timeframe": timeframe,
        "plan": plan,
        "trades": [{"entryTime": entry, "grossR": str(r)} for entry, r in trades],
    }
    return "BASELINE_CASE," + json.dumps(case)


class WindowTest(unittest.TestCase):
    def test_boundaries_belong_to_the_later_window(self):
        self.assertEqual(summary.window_of(TRAIN_START - 1), "warm-up")
        self.assertEqual(summary.window_of(TRAIN_START), "train")
        self.assertEqual(summary.window_of(VALIDATION_START), "validation")
        self.assertEqual(summary.window_of(TEST_START), "test")
        self.assertEqual(summary.window_of(VAULT_START - 1), "test")

    def test_a_vault_trade_is_refused(self):
        with self.assertRaises(summary.VaultBreach):
            summary.window_of(VAULT_START)


class CriteriaTest(unittest.TestCase):
    def spread(self, count, r):
        step = (TEST_START - TRAIN_START) // count
        return tuple((TRAIN_START + index * step, r) for index in range(count))

    def test_steady_positive_case_passes(self):
        case = Case("15m", "TREND_BREAKOUT", self.spread(120, 0.2))
        self.assertEqual(summary.criteria(case, TRAIN_START, TEST_START), [])

    def test_small_sample_and_negative_tail_fail(self):
        trades = self.spread(80, 0.2)
        trades = trades[:60] + tuple((entry, -0.5) for entry, _ in trades[60:])
        failures = summary.criteria(Case("15m", "ICT", trades), TRAIN_START, TEST_START)
        self.assertIn("80 trades < 100", failures)
        self.assertIn("24 trades in last 30% < 30", failures)
        self.assertTrue(any(failure.startswith("avgR last 30%") for failure in failures))

    def test_one_hour_uses_the_relaxed_sample_rule(self):
        case = Case("1h", "RSI", self.spread(60, 0.2))
        self.assertEqual(summary.criteria(case, TRAIN_START, TEST_START), [])


class SealTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.log = root / "baseline-15m.log"
        self.ledger = root / "ledger.jsonl"
        self.log.write_text(
            log_line("15m", "SMC", [(TRAIN_START + DAY, 1.0), (TEST_START + DAY, 7.25)]) + "\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.directory.cleanup()

    def run_main(self, *extra):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = summary.main([str(self.log), "--ledger", str(self.ledger), *extra])
        return code, output.getvalue()

    def test_test_window_stays_sealed_by_default(self):
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("test        sealed", output)
        self.assertNotIn("+7.250", output)
        self.assertFalse(self.ledger.exists())

    def test_opening_requires_a_reason_and_is_recorded(self):
        with self.assertRaises(SystemExit):
            self.run_main("--open-test")
        code, output = self.run_main("--open-test", "--reason", "baseline reference")
        self.assertEqual(code, 0)
        self.assertIn("+7.250", output)
        event = json.loads(self.ledger.read_text(encoding="utf-8"))
        self.assertEqual(event["event"], "open-test")
        self.assertEqual(event["reason"], "baseline reference")

    def test_gzipped_log_is_read(self):
        compressed = self.log.with_suffix(".log.gz")
        compressed.write_bytes(gzip.compress(self.log.read_bytes()))
        cases = summary.read_cases([compressed])
        self.assertEqual(cases[0].trades, ((TRAIN_START + DAY, 1.0), (TEST_START + DAY, 7.25)))

    def test_vault_trade_in_log_is_refused(self):
        self.log.write_text(log_line("15m", "SMC", [(VAULT_START, 1.0)]) + "\n", encoding="utf-8")
        code, _ = self.run_main()
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()


class DatasetWindowsTest(unittest.TestCase):
    def test_a_log_from_another_symbol_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "baseline-1h.log"
            case = {
                "timeframe": "1h",
                "plan": "RSI",
                "trades": [{"entryTime": TRAIN_START + DAY, "grossR": "1", "symbol": "PAXGUSDT"}],
            }
            log.write_text("BASELINE_CASE," + json.dumps(case) + "\n", encoding="utf-8")
            with self.assertRaises(summary.SymbolMismatch):
                summary.read_cases([log])

    def test_paxg_windows_are_selected_by_environment(self):
        import os
        import subprocess
        import sys

        script = (
            "from scripts.research import summarize_baseline as s;"
            "print(s.RESEARCH_SYMBOL, s.VALIDATION_START, s.VAULT_START)"
        )
        output = subprocess.run(
            [sys.executable, "-c", script],
            env={**os.environ, "GOLD_RESEARCH_SYMBOL": "PAXGUSDT"},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        self.assertEqual(output[0], "PAXGUSDT")
        self.assertEqual(int(output[1]), summary.utc_ms(2024, 1, 1))
        self.assertEqual(int(output[2]), summary.utc_ms(2025, 12, 11))
