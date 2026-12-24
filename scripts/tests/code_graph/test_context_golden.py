import json
import tempfile
import unittest
from pathlib import Path, PurePosixPath

from scripts.code_graph.context_benchmark import run_benchmark


PROJECT_ROOT = Path(__file__).resolve().parents[3]
CASES_PATH = Path(__file__).resolve().parent / "fixtures" / "context_cases.json"


class ContextGoldenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary_directory = tempfile.TemporaryDirectory(
            prefix="gold-monitoring-context-golden-"
        )
        cls.addClassCleanup(cls.temporary_directory.cleanup)
        cls.cache_root = Path(cls.temporary_directory.name) / "cache"
        cls.cases = sorted(
            json.loads(CASES_PATH.read_text(encoding="utf-8")),
            key=lambda case: case["id"],
        )
        cls.report = run_benchmark(PROJECT_ROOT, cls.cache_root, CASES_PATH)

    def test_primary_entrypoints_and_mandatory_recall_are_retained(self):
        case_rows = self.report["cases"]
        self.assertEqual(
            [case["id"] for case in self.cases],
            [row["id"] for row in case_rows],
        )
        for case, row in zip(self.cases, case_rows):
            with self.subTest(case=case["id"]):
                self.assertEqual(case["primaryPath"], row["primaryEntrypoint"])
                self.assertIn(row["primaryEntrypoint"], row["selectedPaths"])
                self.assertGreater(row["mandatoryFound"], 0)

        required = sum(len(case["mandatoryPaths"]) for case in self.cases)
        found = sum(
            len(set(case["mandatoryPaths"]) & set(row["selectedPaths"]))
            for case, row in zip(self.cases, case_rows)
        )
        self.assertEqual(required, self.report["aggregate"]["mandatoryRequired"])
        self.assertEqual(found, self.report["aggregate"]["mandatoryFound"])
        self.assertGreaterEqual(found / required, 0.90)

    def test_report_distinguishes_initial_retrieval_from_hint_refinement(self):
        for case, row in zip(self.cases, self.report["cases"]):
            with self.subTest(case=case["id"]):
                refinement_expected = bool(
                    case["seedSelectors"] or case["paths"]
                )
                self.assertEqual(
                    refinement_expected,
                    row["refinementApplied"],
                )
                self.assertTrue(row["initialPrimaryEntrypoint"])

    def test_selected_context_is_repository_relative_secure_and_within_budget(self):
        for case, row in zip(self.cases, self.report["cases"]):
            with self.subTest(case=case["id"]):
                for selected_path in row["selectedPaths"]:
                    candidate = PurePosixPath(selected_path)
                    self.assertNotIn("\\", selected_path)
                    self.assertFalse(candidate.is_absolute())
                    self.assertNotIn("..", candidate.parts)
                    self.assertEqual(selected_path, candidate.as_posix())
                self.assertLessEqual(
                    row["estimatedContextTokens"],
                    row["tokenBudget"],
                )
                self.assertEqual([], row["securityViolations"])

    def test_report_is_versioned_sorted_and_has_empirical_savings_metrics(self):
        self.assertEqual(1, self.report["schemaVersion"])
        self.assertTrue(self.report["graphContentHash"])
        self.assertEqual(
            sorted(row["id"] for row in self.report["cases"]),
            [row["id"] for row in self.report["cases"]],
        )
        aggregate = self.report["aggregate"]
        self.assertGreater(aggregate["allSourceBaselineTokens"], 0)
        self.assertGreater(aggregate["manualWorkflowBaselineTokens"], 0)
        self.assertEqual(
            aggregate["mandatoryFound"] / aggregate["mandatoryRequired"],
            aggregate["mandatoryRecall"],
        )
        self.assertEqual(
            1
            - aggregate["estimatedContextTokens"]
            / aggregate["allSourceBaselineTokens"],
            aggregate["allSourceSaving"],
        )
        self.assertEqual(
            1
            - aggregate["estimatedContextTokens"]
            / aggregate["manualWorkflowBaselineTokens"],
            aggregate["manualWorkflowSaving"],
        )

    def test_aggregate_manual_baseline_sums_each_independent_workflow(self):
        aggregate = self.report["aggregate"]
        expected_baseline = sum(
            row["manualWorkflowBaselineTokens"] for row in self.report["cases"]
        )

        self.assertEqual(
            expected_baseline,
            aggregate["manualWorkflowBaselineTokens"],
        )
        self.assertEqual(
            1 - aggregate["estimatedContextTokens"] / expected_baseline,
            aggregate["manualWorkflowSaving"],
        )


if __name__ == "__main__":
    unittest.main()
