import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from scripts.research import summarize_volatility as vol

SYMBOL = vol.RESEARCH_SYMBOL


def vol_line(model, window, mse, diffs=None, timeframe="15m", symbol=SYMBOL, status="OK"):
    line = {
        "volVersion": "vol-v1",
        "symbol": symbol,
        "timeframe": timeframe,
        "model": model,
        "role": "baseline" if model == "ATR14_CAL" else "candidate",
        "window": window,
        "status": status,
        "horizonBars": 24,
        "origins": 1000,
        "skipped": 0,
        "mse": mse,
        "mae": None,
        "meanError": None,
        "coefficients": [],
    }
    if diffs is not None:
        line["dailyLossDiff"] = diffs
    return "VOL_CASE," + json.dumps(line)


def strong(level, days=60):
    """Clearly positive daily differentials with a little variation."""
    return [level + 0.002 * ((day % 5) - 2) for day in range(days)]


def timeframe_lines(timeframe="15m", har=0.08, seasonal=0.095, symbol=SYMBOL):
    lines = []
    for window in ("train", "validation", "test"):
        lines.append(vol_line("ATR14_CAL", window, 0.10, timeframe=timeframe, symbol=symbol))
        lines.append(vol_line("HAR_RANGE", window, har, strong(0.10 - har), timeframe, symbol))
        lines.append(
            vol_line("HAR_RANGE_SEASONAL", window, seasonal, strong(0.10 - seasonal), timeframe, symbol)
        )
    return lines


class StatisticsTest(unittest.TestCase):
    def test_newey_west_t_matches_hand_computed_values(self):
        self.assertAlmostEqual(vol.newey_west_t([1, 2, 3, 4], lag=0), 2.5 / (1.25 / 4) ** 0.5)
        # Lag 1 adds 2 * 0.5 * 0.3125 to the variance: 1.5625, so t = 2.5 / 0.625.
        self.assertAlmostEqual(vol.newey_west_t([1, 2, 3, 4], lag=1), 4.0)
        self.assertIsNone(vol.newey_west_t([1.0]))
        self.assertIsNone(vol.newey_west_t([2.0, 2.0, 2.0]))

    def test_one_sided_p_is_the_normal_upper_tail(self):
        self.assertAlmostEqual(vol.one_sided_p(0.0), 0.5)
        self.assertAlmostEqual(vol.one_sided_p(1.6448536), 0.05, places=6)

    def test_exness_xauusd_pair_keys_do_not_reuse_legacy_spot_keys(self):
        self.assertEqual(
            vol.pair_key("15m", "HAR_RANGE", "vol-v1", symbol="XAUUSD"),
            "EXNESS_XAUUSD:VOL:HAR_RANGE@vol-v1|15m",
        )
        self.assertEqual(
            vol.pair_key("15m", "HAR_RANGE", "vol-v1", symbol="XAUUSDT"),
            "XAUUSDT:VOL:HAR_RANGE@vol-v1|15m",
        )


class SummaryCase(unittest.TestCase):
    screening_of: dict = {}

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ledger = self.root / "ledger.jsonl"
        patcher = mock.patch.dict(vol.SCREENING_SYMBOL_OF, self.screening_of, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.directory.cleanup()

    def write_log(self, name, lines):
        path = self.root / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def run_main(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = vol.main([*map(str, arguments), "--ledger", str(self.ledger)])
        return code, output.getvalue() + errors.getvalue()

    def events(self, kind):
        if not self.ledger.exists():
            return []
        rows = [json.loads(row) for row in self.ledger.read_text(encoding="utf-8").splitlines()]
        return [row for row in rows if row["event"] == kind]


class VolatilitySummaryTest(SummaryCase):
    def test_a_candidate_needs_both_the_size_and_the_significance(self):
        log = self.write_log("a.log", timeframe_lines())
        code, output = self.run_main(log)
        self.assertEqual(code, 0)
        self.assertIn("K = 2 pairs", output)
        # HAR_RANGE: R = 0.20 passes; HAR_RANGE_SEASONAL: R = 0.05 is too small.
        self.assertIn("R +0.200", output)
        self.assertIn("R +0.050", output)
        self.assertIn("selected: HAR_RANGE\n", output)
        self.assertEqual(len(self.events("vol-score")), 2)
        self.run_main(log)
        self.assertEqual(len(self.events("vol-score")), 2, "re-summarising adds nothing")

    def test_the_lower_validation_error_is_selected_when_both_pass(self):
        log = self.write_log("a.log", timeframe_lines(har=0.085, seasonal=0.07))
        _, output = self.run_main(log)
        self.assertIn("selected: HAR_RANGE_SEASONAL\n", output)

    def test_the_test_window_stays_sealed_until_opened_once(self):
        log = self.write_log("a.log", timeframe_lines())
        _, output = self.run_main(log)
        self.assertIn("test       sealed", output)
        self.assertNotIn("    test       mse", output)

        code, output = self.run_main(log, "--open-test", "--reason", "HAR_RANGE passed")
        self.assertEqual(code, 0)
        self.assertIn("    test       mse", output)
        opened = self.events("vol-open-test")
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["selected"], [f"{SYMBOL}:VOL:HAR_RANGE@vol-v1|15m"])

        tests = self.events("vol-test")
        self.assertEqual([(row["model"], row["passed"]) for row in tests], [("HAR_RANGE", True)])

        code, output = self.run_main(log, "--open-test", "--reason", "again")
        self.assertEqual(code, 1)
        self.assertIn("already opened once", output)
        self.assertEqual(len(self.events("vol-open-test")), 1)

        # Once opened the test stays visible, and its result is recorded once.
        code, output = self.run_main(log)
        self.assertEqual(code, 0)
        self.assertIn("    test       mse", output)
        self.assertEqual(len(self.events("vol-test")), 1)

    def test_opening_without_a_selected_candidate_is_refused(self):
        log = self.write_log("a.log", timeframe_lines(har=0.099, seasonal=0.098))
        code, output = self.run_main(log, "--open-test", "--reason", "curious")
        self.assertEqual(code, 1)
        self.assertIn("stays sealed", output)
        self.assertEqual(self.events("vol-open-test"), [])

    def test_threshold_grows_with_every_pair_scored(self):
        log = self.write_log(
            "a.log",
            timeframe_lines("15m") + timeframe_lines("30m") + timeframe_lines("1h"),
        )
        _, output = self.run_main(log)
        self.assertIn(f"K = 6 pairs scored (validation threshold {vol.threshold(6):.5f})", output)

    def test_other_symbols_and_conflicting_logs_are_refused(self):
        other = self.write_log("b.log", timeframe_lines(symbol="PAXGUSDT" if SYMBOL != "PAXGUSDT" else "XAUUSD"))
        code, output = self.run_main(other)
        self.assertEqual(code, 1)
        self.assertIn("refused", output)

        first = self.write_log("c.log", timeframe_lines(har=0.08))
        second = self.write_log("d.log", timeframe_lines(har=0.07))
        code, output = self.run_main(first, second)
        self.assertEqual(code, 1)
        self.assertIn("differs between logs", output)
        self.assertEqual(self.events("vol-score"), [])


class ExnessNamespaceTest(SummaryCase):
    def test_legacy_spot_events_do_not_block_the_exness_namespace(self):
        legacy_open = {
            "event": "vol-open-test",
            "symbol": "XAUUSD",
            "selected": ["XAUUSD:VOL:HAR_RANGE_SEASONAL@vol-v1|15m"],
        }
        legacy_test = {
            "event": "vol-test",
            "symbol": "XAUUSD",
            "pair": "XAUUSD:VOL:HAR_RANGE_SEASONAL@vol-v1|15m",
            "passed": True,
        }
        self.ledger.write_text(
            json.dumps(legacy_open) + "\n" + json.dumps(legacy_test) + "\n",
            encoding="utf-8",
        )
        log = self.write_log("exness.log", timeframe_lines(symbol="XAUUSD"))
        with mock.patch.object(vol, "RESEARCH_SYMBOL", "XAUUSD"):
            code, output = self.run_main(log)
            self.assertEqual(code, 0, output)
            scores = self.events("vol-score")
            self.assertEqual(len(scores), 2)
            self.assertTrue(
                all(row["pair"].startswith("EXNESS_XAUUSD:VOL:") for row in scores)
            )
            self.assertTrue(all(row["keyPrefix"] == "EXNESS_XAUUSD" for row in scores))

            code, output = self.run_main(log, "--open-test", "--reason", "Exness HARP")
            self.assertEqual(code, 0, output)
            opened = [
                row
                for row in self.events("vol-open-test")
                if row.get("keyPrefix") == "EXNESS_XAUUSD"
            ]
            self.assertEqual(len(opened), 1)
            self.assertEqual(
                opened[0]["selected"], ["EXNESS_XAUUSD:VOL:HAR_RANGE@vol-v1|15m"]
            )
            tests = [
                row
                for row in self.events("vol-test")
                if row.get("keyPrefix") == "EXNESS_XAUUSD"
            ]
            self.assertEqual(
                [(row["pair"], row["passed"]) for row in tests],
                [("EXNESS_XAUUSD:VOL:HAR_RANGE@vol-v1|15m", True)],
            )


class ConfirmationTest(SummaryCase):
    screening_of = {SYMBOL: "XAUUSD"}

    def screening_result(self, timeframe, model, passed):
        return {
            "event": "vol-test",
            "symbol": "XAUUSD",
            "pair": f"XAUUSD:VOL:{model}@vol-v1|{timeframe}",
            "timeframe": timeframe,
            "model": model,
            "passed": passed,
        }

    def test_confirmation_tests_what_passed_the_screening_test(self):
        self.ledger.write_text(
            json.dumps(self.screening_result("15m", "HAR_RANGE_SEASONAL", True))
            + "\n"
            + json.dumps(self.screening_result("30m", "HAR_RANGE_SEASONAL", False))
            + "\n",
            encoding="utf-8",
        )
        # Weak here on validation, which is reported only.
        log = self.write_log(
            "a.log",
            timeframe_lines("15m", har=0.099, seasonal=0.098)
            + timeframe_lines("30m", har=0.099, seasonal=0.098),
        )
        code, output = self.run_main(log)
        self.assertEqual(code, 0)
        self.assertIn("validation is reported only", output)
        self.assertNotIn("PASS", output)
        self.assertNotIn("FAIL", output)
        self.assertIn("selected: HAR_RANGE_SEASONAL\n", output)
        self.assertIn("selected: none\n", output)

        code, output = self.run_main(log, "--open-test", "--reason", "confirm 15m")
        self.assertEqual(code, 0)
        opened = self.events("vol-open-test")
        self.assertEqual(opened[0]["selected"], [f"{SYMBOL}:VOL:HAR_RANGE_SEASONAL@vol-v1|15m"])
        tests = [row for row in self.events("vol-test") if row["symbol"] == SYMBOL]
        # R = 0.02 on this test: the confirmation fails.
        self.assertEqual([(row["timeframe"], row["passed"]) for row in tests], [("15m", False)])


if __name__ == "__main__":
    unittest.main()
