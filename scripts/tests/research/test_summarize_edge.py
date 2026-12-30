import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts.research import summarize_edge as edge


def edge_line(plan, timeframe, window, variant, p_value, entries=40, status="OK"):
    return "EDGE_CASE," + json.dumps(
        {
            "edgeVersion": "edge-v1",
            "plan": plan,
            "timeframe": timeframe,
            "algorithmVersion": f"{plan.lower()}-v1",
            "parameterVersion": "p1",
            "window": window,
            "variant": variant,
            "status": status,
            "entries": entries,
            "minimumEntries": 30,
            "observedMeanR": 0.25,
            "nullQuantiles": {"p50": 0.0, "p95": 0.1, "p99": 0.15, "p999": 0.2},
            "pValue": p_value,
        }
    )


def case(plan, timeframe, p_train, p_validation=0.5, p_test=0.75, status="OK"):
    return [
        edge_line(plan, timeframe, "train", "A", p_train, status=status),
        edge_line(plan, timeframe, "train", "B", 0.5, status=status),
        edge_line(plan, timeframe, "validation", "A", p_validation),
        edge_line(plan, timeframe, "test", "A", p_test),
    ]


class EdgeSummaryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ledger = self.root / "ledger.jsonl"

    def tearDown(self):
        self.directory.cleanup()

    def write_log(self, name, lines):
        path = self.root / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def run_main(self, log, *extra):
        output = io.StringIO()
        with redirect_stdout(output):
            code = edge.main([str(log), "--ledger", str(self.ledger), *extra])
        return code, output.getvalue()

    def events(self, kind):
        if not self.ledger.exists():
            return []
        rows = [json.loads(row) for row in self.ledger.read_text(encoding="utf-8").splitlines()]
        return [row for row in rows if row["event"] == kind]

    def test_threshold_is_sidak(self):
        self.assertAlmostEqual(edge.threshold(1), 0.05)
        self.assertAlmostEqual(edge.threshold(24), 0.002135, places=6)

    def test_pairs_are_counted_once_and_insufficient_cases_do_not_count(self):
        log = self.write_log(
            "a.log",
            case("RSI", "15m", 0.01) + case("ICT", "15m", 0.9, status="INSUFFICIENT"),
        )
        code, output = self.run_main(log)
        self.assertEqual(code, 0)
        self.assertIn("N = 1 pairs", output)
        self.assertEqual(len(self.events("edge-score")), 1)
        self.run_main(log)
        self.assertEqual(len(self.events("edge-score")), 1, "re-summarising adds nothing")

    def test_bar_rises_with_the_number_of_pairs(self):
        alone = self.write_log("alone.log", case("RSI", "15m", 0.01))
        _, output = self.run_main(alone)
        self.assertIn("train      A    40 entries", output)
        self.assertIn("PASS", output.split("  validation A")[0])

        self.ledger.unlink()
        many = [line for index in range(24) for line in case(f"PLAN{index}", "15m", 0.5)]
        crowded = self.write_log("crowded.log", many + case("RSI", "15m", 0.01))
        _, output = self.run_main(crowded)
        self.assertIn("N = 25 pairs", output)
        rsi = output.split("RSI@")[1]
        self.assertIn("FAIL", rsi.split("  validation A")[0])
        self.assertIn("entry edge established: no", rsi)

    def test_validation_confirms_only_train_passes(self):
        log = self.write_log("confirm.log", case("RSI", "1h", 0.001, p_validation=0.01))
        _, output = self.run_main(log)
        self.assertIn("M = 1 passed train", output)
        self.assertIn("entry edge established: YES", output)

    def test_test_window_is_sealed_and_openings_are_logged(self):
        log = self.write_log("seal.log", case("RSI", "15m", 0.01, p_test=0.75))
        _, output = self.run_main(log)
        self.assertIn("test         sealed", output)
        self.assertNotIn("0.75000", output)
        self.assertEqual(self.events("open-test"), [])
        with self.assertRaises(SystemExit):
            self.run_main(log, "--open-test")
        _, output = self.run_main(log, "--open-test", "--reason", "frozen candidate")
        self.assertIn("p 0.75000", output)
        self.assertEqual(self.events("open-test")[0]["reason"], "frozen candidate")

    def test_split_jobs_take_each_window_from_the_job_that_covered_it(self):
        def line(window, p_value, eligible):
            value = json.loads(edge_line("RSI", "15m", window, "A", p_value).split(",", 1)[1])
            return "EDGE_CASE," + json.dumps({**value, "eligibleBars": eligible})

        train_job = self.write_log("a.log", [line("train", 0.01, 900), line("validation", 1.0, 0)])
        later_job = self.write_log("b.log", [line("train", 1.0, 0), line("validation", 0.02, 300)])
        for order in ([train_job, later_job], [later_job, train_job]):
            lines = edge.read_edge_lines(order)["RSI@rsi-v1/p1|15m"]
            self.assertEqual(lines[("train", "A")]["pValue"], 0.01)
            self.assertEqual(lines[("validation", "A")]["pValue"], 0.02)

        overlap = self.write_log("c.log", [line("train", 0.5, 10)])
        with self.assertRaises(edge.SplitOverlap):
            edge.read_edge_lines([train_job, overlap])


class DatasetTest(unittest.TestCase):
    def test_paxg_pairs_are_prefixed_and_xauusdt_keys_are_unchanged(self):
        line = json.loads(edge_line("RSI", "1h", "train", "A", 0.5).split(",", 1)[1])
        self.assertEqual(edge.pair_key(line, "XAUUSDT"), "RSI@rsi-v1/p1|1h")
        self.assertEqual(edge.pair_key(line, "PAXGUSDT"), "PAXGUSDT:RSI@rsi-v1/p1|1h")
        self.assertEqual(
            edge.pair_key(line, "XAUUSD"), "EXNESS_XAUUSD:RSI@rsi-v1/p1|1h"
        )


if __name__ == "__main__":
    unittest.main()
