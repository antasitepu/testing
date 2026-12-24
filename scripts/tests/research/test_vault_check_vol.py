import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts.research import vault_check_vol as vault

DAY = 86_400_000
START = 1_794_009_600_000  # 2026-11-07 00:00 UTC


def residual_pattern(count, low=-0.5, high=0.45):
    """80% inside [low, high], 10% below, 10% above, repeating."""
    pattern = [low - 0.2] + [low + (high - low) * step / 9 for step in range(1, 9)] + [high + 0.2]
    return [pattern[index % 10] for index in range(count)]


def vault_line(model, days=60, scale=1.0, baseline=0.9):
    times = [START + (index // 20) * DAY + (index % 20) * 900_000 for index in range(days * 20)]
    residuals = [value * scale for value in residual_pattern(len(times))]
    # The baseline misses by more, unevenly across days.
    baselines = [
        (abs(value) + baseline + 0.1 * ((index // 20) % 3)) * (1 if index % 2 else -1)
        for index, value in enumerate(residuals)
    ]
    return "VOL_VAULT," + json.dumps(
        {
            "symbol": "XAUUSDT",
            "timeframe": "15m",
            "model": model,
            "modelFile": f"{model}.json",
            "vaultStart": START,
            "cutoff": START + days * DAY,
            "tradingDays": days,
            "origins": len(times),
            "openTimes": times,
            "residuals": residuals,
            "baselineResiduals": baselines,
        }
    )


def events_line(days=60, event_scale=0.6, other_scale=1.0):
    times = [START + (index // 20) * DAY + (index % 20) * 900_000 for index in range(days * 20)]
    flags = [index % 10 == 0 for index in range(len(times))]
    baseline = [0.5 * (1 if index % 2 else -1) for index in range(len(times))]
    residuals = [
        value * (event_scale if flag else other_scale) for value, flag in zip(baseline, flags)
    ]
    return "VOL_VAULT_EVENTS," + json.dumps(
        {
            "symbol": "XAUUSDT",
            "timeframe": "15m",
            "model": "events",
            "cutoff": START + days * DAY,
            "tradingDays": days,
            "origins": len(times),
            "openTimes": times,
            "eventHorizon": flags,
            "residuals": residuals,
            "baselineResiduals": baseline,
        }
    )


def prior_events():
    return [
        {"event": "vol-band-quantiles", "fit": "train", "q10": -0.5, "q90": 0.45},
        {"event": "vol-band-quantiles", "fit": "refit-leave-one-month-out", "q10": -0.5, "q90": 0.45},
        {"event": "vol-refit"},
        {"event": "vol-v3-fit"},
    ]


class VaultCheckTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ledger = self.root / "ledger.jsonl"

    def tearDown(self):
        self.directory.cleanup()

    def write(self, events, lines):
        self.ledger.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        log = self.root / "vault.log"
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return log

    def run_main(self, log):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = vault.main([str(log), "--ledger", str(self.ledger)])
        return code, output.getvalue()

    def vault_events(self):
        rows = [json.loads(row) for row in self.ledger.read_text(encoding="utf-8").splitlines()]
        return [row for row in rows if row["event"] == "vol-vault"]

    def test_too_few_trading_days_refuse_without_any_statistic(self):
        log = self.write(prior_events(), [vault_line("live", days=59), vault_line("refit", days=59), events_line(days=59)])
        code, output = self.run_main(log)
        self.assertEqual(code, 1)
        self.assertIn("59 trading days", output)
        self.assertNotIn("R ", output)
        self.assertNotIn("coverage", output)
        self.assertEqual(self.vault_events(), [])

    def test_the_band_and_refit_must_be_recorded_first(self):
        log = self.write([], [vault_line("live"), vault_line("refit"), events_line()])
        code, output = self.run_main(log)
        self.assertEqual(code, 1)
        self.assertIn("record_vol_band", output)

    def test_rules_are_applied_once_and_recorded(self):
        # The refit errs a little more than the live model: both pass, refit not adopted.
        log = self.write(prior_events(), [vault_line("live"), vault_line("refit", scale=1.05), events_line()])
        code, output = self.run_main(log)
        self.assertEqual(code, 0, output)
        [event] = self.vault_events()
        self.assertTrue(event["live"]["passed"])
        self.assertAlmostEqual(event["liveBand"]["coverage"], 0.8)
        self.assertAlmostEqual(event["liveBand"]["below"], 0.1)
        self.assertTrue(event["liveBand"]["passed"])
        self.assertTrue(event["refit"]["passed"])
        self.assertFalse(event["adoptRefit"])
        self.assertEqual(event["live"]["days"], 60)
        self.assertIn("coverageByNewYorkHour", event["liveBand"])
        self.assertTrue(event["events"]["passed"])
        self.assertAlmostEqual(event["events"]["reduction_event"], 1 - 0.36)

        code, output = self.run_main(log)
        self.assertEqual(code, 1)
        self.assertIn("already ran", output)
        self.assertEqual(len(self.vault_events()), 1)

    def test_a_better_refit_is_adopted(self):
        log = self.write(prior_events(), [vault_line("live"), vault_line("refit", scale=0.9), events_line()])
        code, _ = self.run_main(log)
        self.assertEqual(code, 0)
        self.assertTrue(self.vault_events()[0]["adoptRefit"])


class VaultEventsTest(VaultCheckTest):
    def test_event_terms_that_harm_ordinary_horizons_fail(self):
        log = self.write(
            prior_events(),
            [vault_line("live"), vault_line("refit"), events_line(other_scale=1.02)],
        )
        code, _ = self.run_main(log)
        self.assertEqual(code, 0)
        self.assertFalse(self.vault_events()[0]["events"]["passed"])

    def test_the_vol_v3_fit_must_be_frozen_first(self):
        log = self.write(prior_events()[:3], [vault_line("live"), vault_line("refit"), events_line()])
        code, output = self.run_main(log)
        self.assertEqual(code, 1)
        self.assertIn("record_vol_events_fit", output)


if __name__ == "__main__":
    unittest.main()
