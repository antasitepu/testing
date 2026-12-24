import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts.research import record_vol_band as band

LIVE = [-0.142, 0.717, 0.102, -0.109, 1.142]


def band_line(fit, coefficients, q10, q90):
    return "VOL_BAND," + json.dumps(
        {
            "symbol": "XAUUSDT",
            "timeframe": "15m",
            "volVersion": "vol-v2",
            "model": "HAR_RANGE_SEASONAL",
            "band": {"fit": fit, "q10": q10, "q90": q90, "origins": 8000},
            "coefficients": coefficients,
        }
    )


def refit_line():
    return "VOL_REFIT," + json.dumps(
        {
            "symbol": "XAUUSDT",
            "timeframe": "15m",
            "volVersion": "vol-v2",
            "model": "HAR_RANGE_SEASONAL",
            "fit": {
                "coefficients": [0.1, 0.6, 0.2, 0.0, 1.0],
                "baselineCoefficients": [-0.1, 0.7],
                "profile": [1.0] * 96,
                "origins": 19000,
            },
        }
    )


class RecordBandTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ledger = self.root / "ledger.jsonl"
        self.model = self.root / "range-forecast-xauusdt-15m-vol-v1.json"
        self.model.write_text(
            json.dumps(
                {
                    "volVersion": "vol-v1",
                    "model": "HAR_RANGE_SEASONAL",
                    "symbol": "XAUUSDT",
                    "timeframe": "15m",
                    "horizonBars": 24,
                    "coefficients": LIVE,
                    "baselineCoefficients": [-0.063, 0.722],
                    "profile": [1.0] * 96,
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.directory.cleanup()

    def write_log(self, live=LIVE):
        log = self.root / "run.log"
        log.write_text(
            "\n".join(
                [
                    band_line("train", live, -0.55, 0.48),
                    band_line("refit-leave-one-month-out", [0.1, 0.6, 0.2, 0.0, 1.0], -0.5, 0.5),
                    refit_line(),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        return log

    def run_main(self, log):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = band.main([str(log), "--model", str(self.model), "--ledger", str(self.ledger)])
        return code, output.getvalue()

    def events(self):
        if not self.ledger.exists():
            return []
        return [json.loads(row) for row in self.ledger.read_text(encoding="utf-8").splitlines()]

    def test_records_both_bands_and_the_refit_candidate_once(self):
        log = self.write_log()
        code, output = self.run_main(log)
        self.assertEqual(code, 0, output)
        kinds = [(event["event"], event.get("fit")) for event in self.events()]
        self.assertEqual(
            kinds,
            [
                ("vol-band-quantiles", "train"),
                ("vol-band-quantiles", "refit-leave-one-month-out"),
                ("vol-refit", None),
            ],
        )
        candidate = json.loads(
            (self.root / "range-forecast-xauusdt-15m-vol-v1-refit-candidate.json").read_text()
        )
        self.assertEqual(candidate["coefficients"], [0.1, 0.6, 0.2, 0.0, 1.0])
        self.assertEqual(candidate["horizonBars"], 24)

        code, output = self.run_main(log)
        self.assertEqual(code, 1)
        self.assertIn("recorded once", output)
        self.assertEqual(len(self.events()), 3)

    def test_a_band_of_another_fit_is_refused(self):
        code, output = self.run_main(self.write_log(live=[0.0, 0.7, 0.1, -0.1, 1.1]))
        self.assertEqual(code, 1)
        self.assertIn("differs from the frozen model file", output)
        self.assertEqual(self.events(), [])

    def test_nothing_is_recorded_after_a_vault_check(self):
        self.ledger.write_text(json.dumps({"event": "vol-vault"}) + "\n", encoding="utf-8")
        code, output = self.run_main(self.write_log())
        self.assertEqual(code, 1)
        self.assertIn("vol-vault", output)


if __name__ == "__main__":
    unittest.main()
