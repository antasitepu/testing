import json
import unittest

from scripts.code_graph.usage import build_usage_event
from scripts.code_graph.usage_report import build_usage_report


BENCHMARK_AGGREGATE = {
    "mandatoryRecall": 0.928571,
    "estimatedContextTokens": 41462,
    "manualWorkflowBaselineTokens": 136042,
    "manualWorkflowSaving": 0.695226,
}


class UsageReportTest(unittest.TestCase):
    def _event(
        self,
        usage_id,
        event_type,
        task_category="diagnosis",
        timestamp="2026-07-28T10:00:00Z",
        **metrics
    ):
        if event_type in ("context_retrieved", "context_refined"):
            stage = metrics.pop(
                "retrieval_stage",
                "refinement" if event_type == "context_refined" else "pre_task",
            )
            metrics.setdefault("retrieval_stage", stage)
            metrics.setdefault(
                "graph",
                {
                    "sourceCommit": "a" * 40,
                    "currentCommit": "a" * 40,
                    "contentHash": "b" * 64,
                    "dirty": False,
                    "refreshed": True,
                },
            )
            metrics.setdefault("requested_tokens", 0)
            metrics.setdefault("estimated_tokens", 0)
            metrics.setdefault(
                "selected_counts",
                {
                    "files": 0,
                    "symbols": 0,
                    "relationships": 0,
                    "snippets": 0,
                    "tests": 0,
                },
            )
            metrics.setdefault("truncated", False)
            metrics.setdefault("retrieval_duration_ms", 0)
            if event_type == "context_refined":
                metrics.setdefault("refinement_count", 1)
        return build_usage_event(
            usage_id=usage_id,
            event_type=event_type,
            task_category=task_category,
            reason_code="diagnosis",
            timestamp=timestamp,
            **metrics
        )

    def test_reports_eligible_adoption_without_identifiers_or_digests(self):
        retrieved = "550e8400-e29b-41d4-a716-446655440000"
        incomplete = "550e8400-e29b-41d4-a716-446655440001"
        bypassed = "550e8400-e29b-41d4-a716-446655440002"
        events = [
            self._event(retrieved, "context_retrieved", query_digest="a" * 64),
            self._event(retrieved, "task_verified", verification_outcome="passed"),
            self._event(retrieved, "task_completed"),
            self._event(incomplete, "context_fallback"),
            self._event(incomplete, "task_verified", verification_outcome="partial"),
            self._event(incomplete, "task_completed", task_category="feature"),
            self._event(bypassed, "task_bypassed", task_category="trivial_git"),
        ]

        report = build_usage_report(
            events, benchmark_aggregate=BENCHMARK_AGGREGATE, minimum_eligible=20
        )

        self.assertEqual(2, report["tasks"]["eligibleCompleted"])
        self.assertEqual(1, report["tasks"]["retrievalBeforeCompletion"])
        self.assertEqual(1, report["tasks"]["bypassed"])
        self.assertEqual(0.5, report["adoption"]["observedRate"])
        self.assertFalse(report["pilot"]["minimumEligibleMet"])
        self.assertFalse(report["pilot"]["adoptionMet"])
        self.assertEqual(1, report["retrieval"]["fallbackCount"])
        self.assertEqual(
            {"passed": 1, "partial": 1}, report["verification"]["outcomes"]
        )
        self.assertNotIn("usageId", json.dumps(report))
        self.assertNotIn("queryDigest", json.dumps(report))

    def test_sums_context_metrics_and_uses_zero_safe_rates(self):
        usage_id = "550e8400-e29b-41d4-a716-446655440003"
        events = [
            self._event(
                usage_id,
                "context_retrieved",
                requested_tokens=100,
                estimated_tokens=80,
                selected_counts={
                    "files": 1,
                    "symbols": 2,
                    "relationships": 3,
                    "snippets": 4,
                    "tests": 5,
                },
                truncated=True,
                retrieval_duration_ms=10,
            ),
            self._event(
                usage_id,
                "context_refined",
                requested_tokens=200,
                estimated_tokens=120,
                selected_counts={
                    "files": 6,
                    "symbols": 7,
                    "relationships": 8,
                    "snippets": 9,
                    "tests": 10,
                },
                refinement_count=1,
                retrieval_duration_ms=30,
            ),
            self._event(usage_id, "context_fallback"),
        ]

        report = build_usage_report(events, BENCHMARK_AGGREGATE)

        self.assertEqual(1, report["retrieval"]["retrievedCount"])
        self.assertEqual(1, report["retrieval"]["refinedCount"])
        self.assertEqual(1, report["retrieval"]["fallbackCount"])
        self.assertEqual(1 / 3, report["retrieval"]["fallbackRate"])
        self.assertEqual(300, report["retrieval"]["requestedTokens"])
        self.assertEqual(200, report["retrieval"]["estimatedTokens"])
        self.assertEqual(
            {
                "files": 7,
                "symbols": 9,
                "relationships": 11,
                "snippets": 13,
                "tests": 15,
            },
            report["retrieval"]["selectedCounts"],
        )
        self.assertEqual(40, report["retrieval"]["durationMsTotal"])
        self.assertEqual(20.0, report["retrieval"]["durationMsAverage"])
        self.assertEqual(1, report["retrieval"]["truncatedCount"])
        self.assertEqual(1, report["retrieval"]["maximumRefinementCount"])

        zero_report = build_usage_report([], BENCHMARK_AGGREGATE)
        self.assertEqual(0.0, zero_report["adoption"]["observedRate"])
        self.assertEqual(0.0, zero_report["retrieval"]["fallbackRate"])
        self.assertEqual(0.0, zero_report["retrieval"]["durationMsAverage"])

    def test_fallback_rate_is_bounded_for_all_fallback_mixed_and_duplicate_events(self):
        usage_id = "550e8400-e29b-41d4-a716-446655440007"
        all_fallback = build_usage_report(
            [
                self._event(usage_id, "context_fallback"),
                self._event(usage_id, "context_fallback"),
            ],
            BENCHMARK_AGGREGATE,
        )
        self.assertEqual(1.0, all_fallback["retrieval"]["fallbackRate"])

        mixed = build_usage_report(
            [
                self._event(usage_id, "context_retrieved"),
                self._event(usage_id, "context_fallback"),
                self._event(usage_id, "context_fallback"),
            ],
            BENCHMARK_AGGREGATE,
        )
        self.assertEqual(2 / 3, mixed["retrieval"]["fallbackRate"])
        self.assertGreaterEqual(mixed["retrieval"]["fallbackRate"], 0.0)
        self.assertLessEqual(mixed["retrieval"]["fallbackRate"], 1.0)

    def test_event_file_order_controls_retrieval_before_completion(self):
        before = "550e8400-e29b-41d4-a716-446655440004"
        after = "550e8400-e29b-41d4-a716-446655440005"
        events = [
            self._event(before, "context_retrieved"),
            self._event(before, "task_completed"),
            self._event(after, "task_completed"),
            self._event(after, "context_retrieved"),
        ]

        report = build_usage_report(events, BENCHMARK_AGGREGATE)

        self.assertEqual(2, report["tasks"]["eligibleCompleted"])
        self.assertEqual(1, report["tasks"]["retrievalBeforeCompletion"])

    def test_post_change_or_incomplete_retrieval_does_not_satisfy_adoption(self):
        usage_id = "550e8400-e29b-41d4-a716-446655440006"
        bare = self._event(usage_id, "context_retrieved")
        bare.pop("retrievalStage")
        events = [
            bare,
            self._event(
                usage_id,
                "context_retrieved",
                retrieval_stage="post_change",
            ),
            self._event(usage_id, "task_completed"),
        ]

        report = build_usage_report(events, BENCHMARK_AGGREGATE)

        self.assertEqual(1, report["tasks"]["eligibleCompleted"])
        self.assertEqual(0, report["tasks"]["retrievalBeforeCompletion"])
        self.assertFalse(report["pilot"]["adoptionMet"])
