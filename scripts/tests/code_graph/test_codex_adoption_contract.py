import json
import unittest
from pathlib import Path

from scripts.code_graph.usage import FALLBACK_CODES, REASON_CODES, TASK_CATEGORIES


PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCENARIOS_PATH = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "codex_adoption_scenarios.json"
)
AGENTS_PATH = PROJECT_ROOT / "AGENTS.md"
SKILL_PATH = PROJECT_ROOT / ".agents" / "skills" / "code-graph-context" / "SKILL.md"


class CodexAdoptionContractTest(unittest.TestCase):
    def test_locked_scenarios_define_the_adaptive_policy_contract(self):
        scenarios = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))

        expected_outcomes = {
            "diagnosis_cross_module": (True, "diagnosis", "diagnosis", False),
            "feature_route_storage": (True, "feature", "feature_change", True),
            "refactor_downstream_impact": (True, "refactor", "refactor", True),
            "review_test_discovery": (True, "review", "code_review", False),
            "git_status_bypass": (False, "trivial_git", "git_status", False),
            "documentation_exact_bypass": (
                False,
                "trivial_exact_file",
                "trivial_exact_file",
                False,
            ),
            "empty_context_fallback": (True, "analysis", "code_flow", False),
            "refresh_failure_fallback": (True, "diagnosis", "diagnosis", False),
            "one_refinement_success": (
                True,
                "analysis",
                "dependency_trace",
                False,
            ),
            "post_change_verification": (
                True,
                "feature",
                "cross_module_change",
                True,
            ),
        }

        self.assertEqual(10, len(scenarios))
        self.assertEqual(8, sum(case["eligible"] for case in scenarios))
        self.assertEqual(expected_outcomes, {
            case["id"]: (
                case["eligible"],
                case["taskCategory"],
                case["reasonCode"],
                case["postChangeQueryRequired"],
            )
            for case in scenarios
        })
        self.assertTrue(all(
            case["taskCategory"] in TASK_CATEGORIES and
            case["reasonCode"] in REASON_CODES
            for case in scenarios
        ))
        self.assertTrue(all(
            case["graphRequired"] == case["eligible"]
            for case in scenarios
        ))
        self.assertTrue(all(
            case["maximumRefinements"] == (1 if case["eligible"] else 0)
            for case in scenarios
        ))
        self.assertTrue(all(
            case.get("fallbackCode") in FALLBACK_CODES
            for case in scenarios
            if "fallbackCode" in case
        ))

    def test_agents_file_contains_stable_adaptive_policy_markers(self):
        agents = AGENTS_PATH.read_text(encoding="utf-8")

        self.assertTrue(agents.startswith("@RTK.md\n"))
        for marker in (
            "ADAPTIVE CODE GRAPH POLICY",
            "$code-graph-context",
            "task_bypassed",
            "maksimal satu pre-task refinement",
            "authoritative",
            "fallback",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, agents)

    def test_skill_workflow_markers_are_ordered_for_task_six(self):
        skill = SKILL_PATH.read_text(encoding="utf-8").lower()
        workflow = (
            "classify",
            "retrieve",
            "health",
            "source",
            "change",
            "post-change",
            "verify",
            "complete",
        )
        missing = [marker for marker in workflow if marker not in skill]
        self.assertEqual([], missing)
        if missing:
            return
        positions = [skill.index(marker) for marker in workflow]

        self.assertEqual(positions, sorted(positions))

    def test_skill_records_classified_metadata_and_executable_follow_up_queries(self):
        skill = SKILL_PATH.read_text(encoding="utf-8")

        self.assertIn('CODE_GRAPH_TASK_CATEGORY="<classified category>"', skill)
        self.assertIn('CODE_GRAPH_REASON_CODE="<classified reason code>"', skill)
        self.assertNotIn("--task-category diagnosis", skill)
        self.assertNotIn("--reason-code diagnosis", skill)

        usage_commands = [
            line for line in skill.splitlines()
            if "scripts.code_graph.cli usage-record" in line
            or "scripts.code_graph.cli context" in line
        ]
        self.assertGreaterEqual(len(usage_commands), 5)
        for command in usage_commands:
            with self.subTest(command=command):
                self.assertIn('--usage-id "$CODE_GRAPH_USAGE_ID"', command)
                self.assertIn(
                    '--task-category "$CODE_GRAPH_TASK_CATEGORY"', command
                )
                self.assertIn('--reason-code "$CODE_GRAPH_REASON_CODE"', command)

        refinement_command = next(
            command for command in usage_commands
            if "--refinement-count 1" in command
        )
        self.assertIn('context "$CODE_GRAPH_TASK_QUERY"', refinement_command)
        self.assertIn('--path "$CODE_GRAPH_REFINEMENT_PATH"', refinement_command)
        self.assertIn("--retrieval-stage refinement", refinement_command)

        post_change_command = next(
            command for command in usage_commands
            if 'context "$CODE_GRAPH_CHANGED_ENTRYPOINT"' in command
        )
        self.assertIn("--refinement-count 0", post_change_command)
        self.assertIn('--path "$CODE_GRAPH_CHANGED_ENTRYPOINT"', post_change_command)
        self.assertIn("--retrieval-stage post_change", post_change_command)

        initial_command = next(
            command for command in usage_commands
            if 'context "$CODE_GRAPH_TASK_QUERY"' in command
            and "--refinement-count 0" in command
        )
        self.assertIn("--retrieval-stage pre_task", initial_command)


if __name__ == "__main__":
    unittest.main()
