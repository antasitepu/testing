import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts.research import record_vol_events_fit as fit

SEASONAL = [0.1, 0.6, 0.2, 0.0, 1.0]
PROFILE = [1.0] * 96


def fit_line(seasonal=SEASONAL):
    return "VOL_EVENTS_FIT," + json.dumps(
        {
            "symbol": "XAUUSDT",
            "timeframe": "15m",
            "volVersion": "vol-v3",
            "calendarVersion": "macro-events-v1",
            "coefficients": seasonal + [0.5, 0.1, 0.7],
            "seasonalCoefficients": seasonal,
            "profile": PROFILE,
            "origins": 19425,
        }
    )


class RecordEventsFitTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ledger = self.root / "ledger.jsonl"
        (self.root / fit.REFIT).write_text(
            json.dumps({"coefficients": SEASONAL, "profile": PROFILE}), encoding="utf-8"
        )

    def tearDown(self):
        self.directory.cleanup()

    def run_main(self, line):
        log = self.root / "run.log"
        log.write_text(line + "\n", encoding="utf-8")
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = fit.main([str(log), "--models", str(self.root), "--ledger", str(self.ledger)])
        return code, output.getvalue()

    def test_records_the_fit_once_and_writes_the_candidate(self):
        code, output = self.run_main(fit_line())
        self.assertEqual(code, 0, output)
        model = json.loads((self.root / fit.CANDIDATE).read_text())
        self.assertEqual(model["coefficients"][5:], [0.5, 0.1, 0.7])
        self.assertEqual(model["calendarVersion"], "macro-events-v1")
        code, output = self.run_main(fit_line())
        self.assertEqual(code, 1)
        self.assertIn("frozen once", output)

    def test_a_seasonal_part_unlike_the_refit_is_refused(self):
        code, output = self.run_main(fit_line(seasonal=[0.2, 0.6, 0.2, 0.0, 1.0]))
        self.assertEqual(code, 1)
        self.assertIn("differs from the vol-v2 refit", output)
        self.assertFalse((self.root / fit.CANDIDATE).exists())


if __name__ == "__main__":
    unittest.main()
