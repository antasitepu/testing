import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts.research import summarize_vol_events as events

SYMBOL = events.RESEARCH_SYMBOL


def line(window, event_reduction=0.2, other_reduction=0.0, diffs_level=0.02):
    base_event, base_other = 0.30, 0.20
    diffs = [diffs_level + 0.002 * ((day % 5) - 2) for day in range(40)]
    return "VOL_EVENTS," + json.dumps(
        {
            "symbol": SYMBOL,
            "timeframe": "15m",
            "volVersion": "vol-v3",
            "model": "HAR_RANGE_SEASONAL_EVENTS",
            "baseline": "HAR_RANGE_SEASONAL",
            "window": window,
            "status": "OK",
            "originsEvent": 900,
            "originsOther": 20000,
            "horizonsByKind": [400, 380, 150],
            "mseBaselineEvent": base_event,
            "mseCandidateEvent": base_event * (1 - event_reduction),
            "mseBaselineOther": base_other,
            "mseCandidateOther": base_other * (1 - other_reduction),
            "dailyLossDiffEvent": diffs,
            "coefficients": [0.1] * 8,
            "baselineCoefficients": [0.1] * 5,
        }
    )


class VolEventsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ledger = self.root / "ledger.jsonl"

    def tearDown(self):
        self.directory.cleanup()

    def log(self, **validation):
        path = self.root / "run.log"
        path.write_text(
            "\n".join([line("train"), line("validation", **validation), line("test")]) + "\n",
            encoding="utf-8",
        )
        return path

    def run_main(self, *arguments):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = events.main([*map(str, arguments), "--ledger", str(self.ledger)])
        return code, output.getvalue()

    def recorded(self, kind):
        if not self.ledger.exists():
            return []
        rows = [json.loads(row) for row in self.ledger.read_text(encoding="utf-8").splitlines()]
        return [row for row in rows if row["event"] == kind]

    def test_a_pass_needs_size_significance_and_no_harm(self):
        code, output = self.run_main(self.log())
        self.assertEqual(code, 0, output)
        self.assertIn("validation R_E +0.200", output)
        self.assertIn("PASS", output.split("validation")[1].splitlines()[0])
        self.assertIn("test       sealed", output)
        self.assertEqual(len(self.recorded("vol-v3-score")), 1)
        self.run_main(self.log())
        self.assertEqual(len(self.recorded("vol-v3-score")), 1, "scored once")

    def test_harm_to_ordinary_horizons_fails(self):
        _, output = self.run_main(self.log(other_reduction=-0.02))
        self.assertIn("FAIL", output.split("validation")[1].splitlines()[0])
        self.assertFalse(self.recorded("vol-v3-score")[0]["passed"])

    def test_a_small_event_gain_fails(self):
        _, output = self.run_main(self.log(event_reduction=0.05))
        self.assertIn("FAIL", output.split("validation")[1].splitlines()[0])

    def test_the_test_window_opens_once_and_only_after_a_pass(self):
        code, output = self.run_main(self.log(event_reduction=0.05), "--open-test", "--reason", "try")
        self.assertEqual(code, 1)
        self.assertIn("stays sealed", output)

        self.ledger.unlink()
        code, output = self.run_main(self.log(), "--open-test", "--reason", "validation passed")
        self.assertEqual(code, 0, output)
        self.assertIn("opened before for vol-v1", output)
        code, output = self.run_main(self.log(), "--open-test", "--reason", "again")
        self.assertEqual(code, 1)
        self.assertIn("already opened once", output)
        self.assertEqual(len(self.recorded("vol-v3-open-test")), 1)
        [result] = self.recorded("vol-v3-test")
        self.assertTrue(result["passed"])
        self.run_main(self.log())
        self.assertEqual(len(self.recorded("vol-v3-test")), 1, "recorded once")


if __name__ == "__main__":
    unittest.main()
