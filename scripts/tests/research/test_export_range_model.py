import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts.research import export_range_model as export


def case(model, coefficients):
    return "VOL_CASE," + json.dumps(
        {
            "volVersion": "vol-v1",
            "symbol": "XAUUSDT",
            "timeframe": "15m",
            "model": model,
            "window": "train",
            "status": "OK",
            "horizonBars": 24,
            "coefficients": coefficients,
        }
    )


def passed(symbol):
    prefix = "EXNESS_XAUUSD" if symbol == "XAUUSD" else symbol
    return {
        "event": "vol-test",
        "symbol": symbol,
        "keyPrefix": prefix,
        "pair": f"{prefix}:VOL:HAR_RANGE_SEASONAL@vol-v1|15m",
        "passed": True,
    }


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ledger = self.root / "ledger.jsonl"
        self.log = self.root / "run.log"
        self.log.write_text(
            "\n".join(
                [
                    case("ATR14_CAL", [-1.6, 0.5]),
                    case("HAR_RANGE_SEASONAL", [1.1, 0.5, 0.3, 0.1, 1.0]),
                    "VOL_PROFILE,"
                    + json.dumps({"symbol": "XAUUSDT", "timeframe": "15m", "profile": [1.0] * 96}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        self.out = self.root / "model.json"

    def tearDown(self):
        self.directory.cleanup()

    def run_main(self, *extra):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = export.main(
                [
                    str(self.log),
                    "--timeframe",
                    "15m",
                    "--ledger",
                    str(self.ledger),
                    "--out",
                    str(self.out),
                    *extra,
                ]
            )
        return code, output.getvalue()

    def write_ledger(self, *events):
        self.ledger.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")

    def test_a_pair_must_pass_both_tests(self):
        self.write_ledger(passed("XAUUSD"))
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(
            "XAUUSDT:VOL:HAR_RANGE_SEASONAL@vol-v1|15m has no passing vol-test",
            output,
        )
        self.assertFalse(self.out.exists())

    def test_a_confirmed_pair_is_exported_with_its_train_fit(self):
        self.write_ledger(passed("XAUUSD"), passed("XAUUSDT"))
        code, _ = self.run_main()
        self.assertEqual(code, 0)
        model = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(model["coefficients"], [1.1, 0.5, 0.3, 0.1, 1.0])
        self.assertEqual(model["baselineCoefficients"], [-1.6, 0.5])
        self.assertEqual(len(model["profile"]), 96)
        self.assertEqual(model["provenance"]["fitWindow"], "train")

    def test_exness_xauusd_single_symbol_requires_passing_validation_and_test(self):
        def exness_case(model, window, mse, daily=None):
            value = {
                "volVersion": "vol-v1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "model": model,
                "window": window,
                "status": "OK",
                "horizonBars": 24,
                "coefficients": [1.1, 0.5, 0.3, 0.1, 1.0],
                "mse": mse,
                "origins": 100,
            }
            if daily is not None:
                value["dailyLossDiff"] = daily
            return "VOL_CASE," + json.dumps(value)

        positive_daily = [0.1 + 0.001 * i for i in range(30)]
        lines = [
            exness_case("ATR14_CAL", "train", 1.0),
            exness_case("HAR_RANGE_SEASONAL", "train", 0.8),
            exness_case("ATR14_CAL", "validation", 1.0, [0.0] * 30),
            exness_case("HAR_RANGE_SEASONAL", "validation", 0.7, positive_daily),
            exness_case("ATR14_CAL", "test", 1.0, [0.0] * 30),
            exness_case("HAR_RANGE_SEASONAL", "test", 0.7, positive_daily),
            "VOL_PROFILE,"
            + json.dumps(
                {
                    "symbol": "XAUUSD",
                    "timeframe": "15m",
                    "volVersion": "vol-v1",
                    "profile": [1.0] * 96,
                }
            ),
        ]
        self.log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.write_ledger(
            {
                "event": "vol-score",
                "pair": "EXNESS_XAUUSD:VOL:HAR_RANGE_SEASONAL@vol-v1|15m",
            }
        )
        code, output = self.run_main()
        self.assertEqual(code, 0, output)
        model = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(model["symbol"], "XAUUSD")
        self.assertEqual(
            model["provenance"]["passedTests"][0],
            "EXNESS_XAUUSD:VOL:HAR_RANGE_SEASONAL@vol-v1|15m:validation+test",
        )
        self.assertIn("validationReduction", model["provenance"])

        failing = lines.copy()
        failing[5] = exness_case(
            "HAR_RANGE_SEASONAL", "test", 1.05, [0.0] * 30
        )
        self.out.unlink()
        self.log.write_text("\n".join(failing) + "\n", encoding="utf-8")
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("test did not pass", output)
        self.assertFalse(self.out.exists())

    def test_exness_harp_model_can_be_exported_with_explicit_model_flag(self):
        def exness_case(model, window, mse, daily=None):
            value = {
                "volVersion": "vol-v1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "model": model,
                "window": window,
                "status": "OK",
                "horizonBars": 24,
                "coefficients": [1.1, 0.5, 0.3, 0.1, 1.0],
                "mse": mse,
                "origins": 100,
            }
            if daily is not None:
                value["dailyLossDiff"] = daily
            return "VOL_CASE," + json.dumps(value)

        positive_daily = [0.1 + 0.001 * i for i in range(30)]
        self.log.write_text(
            "\n".join(
                [
                    exness_case("ATR14_CAL", "train", 1.0),
                    exness_case("HAR_RANGE_HARP_SEASONAL", "train", 0.8),
                    exness_case("ATR14_CAL", "validation", 1.0, [0.0] * 30),
                    exness_case(
                        "HAR_RANGE_HARP_SEASONAL", "validation", 0.7, positive_daily
                    ),
                    exness_case("ATR14_CAL", "test", 1.0, [0.0] * 30),
                    exness_case("HAR_RANGE_HARP_SEASONAL", "test", 0.7, positive_daily),
                    "VOL_PROFILE,"
                    + json.dumps(
                        {
                            "symbol": "XAUUSD",
                            "timeframe": "15m",
                            "volVersion": "vol-v1",
                            "profile": [1.0] * 96,
                        }
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        self.write_ledger(
            {
                "event": "vol-score",
                "pair": "EXNESS_XAUUSD:VOL:HAR_RANGE_HARP_SEASONAL@vol-v1|15m",
            }
        )
        code, output = self.run_main(
            "--model",
            "HAR_RANGE_HARP_SEASONAL",
        )
        self.assertEqual(code, 0, output)
        model = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(model["model"], "HAR_RANGE_HARP_SEASONAL")
        self.assertEqual(
            model["provenance"]["passedTests"][0],
            "EXNESS_XAUUSD:VOL:HAR_RANGE_HARP_SEASONAL@vol-v1|15m:validation+test",
        )


if __name__ == "__main__":
    unittest.main()
