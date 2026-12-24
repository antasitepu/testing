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
    return {
        "event": "vol-test",
        "symbol": symbol,
        "pair": f"{symbol}:VOL:HAR_RANGE_SEASONAL@vol-v1|15m",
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

    def run_main(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = export.main(
                [str(self.log), "--timeframe", "15m", "--ledger", str(self.ledger), "--out", str(self.out)]
            )
        return code, output.getvalue()

    def write_ledger(self, *events):
        self.ledger.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")

    def test_a_pair_must_pass_both_tests(self):
        self.write_ledger(passed("XAUUSD"))
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("XAUUSDT:VOL:HAR_RANGE_SEASONAL@vol-v1|15m has no passing vol-test", output)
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


if __name__ == "__main__":
    unittest.main()
