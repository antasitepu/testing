import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scripts.code_graph.cache import CachePaths, load_graph
from scripts.code_graph.cli import main
from scripts.code_graph.context_pack import estimate_tokens
from scripts.code_graph.context_sources import ContextSourceError
from scripts.code_graph.query import InvalidLineageFilter
from scripts.code_graph.usage import UsagePaths, load_usage_events, new_usage_id


FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "repo"


class CliContractTest(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.root = Path(temporary_directory.name) / "repo"
        shutil.copytree(FIXTURE_ROOT, self.root)
        self._git("init", "--quiet")
        self._git("config", "user.email", "code-graph@example.com")
        self._git("config", "user.name", "Code Graph Test")
        self._git("add", "--all")
        self._git("commit", "--quiet", "-m", "fixture")
        self.cache = self.root / ".code-graph"

    def _git(self, *args):
        subprocess.run(
            ["git"] + list(args),
            cwd=str(self.root),
            check=True,
            text=True,
            capture_output=True,
        )

    def _run(self, *arguments):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = main(list(arguments))
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def _base(self, command):
        return (command, "--root", str(self.root), "--cache", str(self.cache))

    def _refresh(self):
        code, stdout, stderr = self._run(*self._base("refresh"), "--json")
        self.assertEqual((0, ""), (code, stderr))
        return json.loads(stdout)

    def _lineage_evaluator(self):
        graph = load_graph(self.cache)
        return next(node for node in graph["nodes"] if node["kind"] == "plan_evaluator")

    def test_usage_id_returns_a_canonical_opaque_uuid(self):
        code, stdout, stderr = self._run("usage-id", "--json")

        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(
            str(uuid.UUID(json.loads(stdout)["usageId"])),
            json.loads(stdout)["usageId"],
        )

    def test_usage_record_appends_only_the_allowlisted_event(self):
        usage_id = "550e8400-e29b-41d4-a716-446655440000"
        code, stdout, stderr = self._run(
            "usage-record", "--root", str(self.root),
            "--cache", str(self.cache),
            "--usage-id", usage_id,
            "--event-type", "task_bypassed",
            "--task-category", "trivial_git",
            "--reason-code", "git_status",
            "--json",
        )

        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(usage_id, json.loads(stdout)["usageId"])
        events = load_usage_events(self.cache)
        self.assertEqual("task_bypassed", events[0]["eventType"])

    def test_usage_record_rejects_retrieval_event_types_without_running_retrieval(self):
        for event_type in ("context_retrieved", "context_refined"):
            with self.subTest(event_type=event_type):
                code, stdout, stderr = self._run(
                    "usage-record", "--root", str(self.root),
                    "--cache", str(self.cache),
                    "--usage-id", new_usage_id(),
                    "--event-type", event_type,
                    "--task-category", "diagnosis",
                    "--reason-code", "diagnosis",
                    "--json",
                )
                self.assertEqual((2, ""), (code, stdout))
                self.assertEqual(
                    "invalid_arguments",
                    json.loads(stderr)["error"]["code"],
                )
        self.assertEqual([], load_usage_events(self.cache))

    def test_usage_record_rejects_legacy_fallback_code(self):
        code, stdout, stderr = self._run(
            "usage-record", "--root", str(self.root),
            "--cache", str(self.cache),
            "--usage-id", new_usage_id(),
            "--event-type", "context_fallback",
            "--task-category", "diagnosis",
            "--reason-code", "diagnosis",
            "--fallback-code", "path_not_represented",
            "--json",
        )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_arguments", json.loads(stderr)["error"]["code"])
        self.assertEqual([], load_usage_events(self.cache))

    def test_usage_report_aggregates_local_events_and_benchmark(self):
        usage_id = "550e8400-e29b-41d4-a716-446655440006"
        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "json",
            "--usage-id", usage_id,
            "--task-category", "diagnosis",
            "--reason-code", "diagnosis",
            "--retrieval-stage", "pre_task",
        )
        self.assertEqual((0, ""), (code, stderr))
        code, stdout, stderr = self._run(
            "usage-record", "--root", str(self.root),
            "--cache", str(self.cache),
            "--usage-id", usage_id,
            "--event-type", "task_completed",
            "--task-category", "diagnosis",
            "--reason-code", "diagnosis",
            "--json",
        )
        self.assertEqual((0, ""), (code, stderr))

        aggregate = {
            "mandatoryRecall": 1.0,
            "estimatedContextTokens": 100,
            "manualWorkflowBaselineTokens": 200,
            "manualWorkflowSaving": 0.5,
        }
        with mock.patch(
            "scripts.code_graph.cli.run_benchmark",
            return_value={"aggregate": aggregate},
            create=True,
        ):
            code, stdout, stderr = self._run(
                "usage-report", "--root", str(self.root),
                "--cache", str(self.cache),
                "--minimum-eligible", "20", "--json",
            )

        self.assertEqual((0, ""), (code, stderr))
        report = json.loads(stdout)
        self.assertEqual(20, report["pilot"]["minimumEligible"])
        self.assertIn("benchmark", report)
        self.assertFalse(report["pilot"]["minimumEligibleMet"])

    def test_usage_report_rejects_out_of_range_minimum_eligible(self):
        code, stdout, stderr = self._run(
            "usage-report", "--minimum-eligible", "0", "--json"
        )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_arguments", json.loads(stderr)["error"]["code"])

    def test_context_usage_flags_record_pack_metrics_without_changing_stdout(self):
        usage_id = "550e8400-e29b-41d4-a716-446655440000"
        base = self._base("context")
        code, plain_stdout, plain_stderr = self._run(
            *base, "demo store", "--format", "json"
        )
        self.assertEqual((0, ""), (code, plain_stderr))

        code, tracked_stdout, tracked_stderr = self._run(
            *base, "demo store", "--format", "json",
            "--usage-id", usage_id,
            "--task-category", "diagnosis",
            "--reason-code", "diagnosis",
            "--retrieval-stage", "pre_task",
            "--refinement-count", "0",
            "--digest-query",
        )
        self.assertEqual((0, ""), (code, tracked_stderr))
        self.assertEqual(plain_stdout, tracked_stdout)

        event = load_usage_events(self.cache)[0]
        pack = json.loads(tracked_stdout)
        self.assertEqual("context_retrieved", event["eventType"])
        self.assertEqual(pack["budget"]["estimatedTokens"], event["context"]["estimatedTokens"])
        self.assertEqual(64, len(event["queryDigest"]))
        events_path = UsagePaths(self.cache).events
        self.assertNotIn("demo store", events_path.read_text(encoding="utf-8"))

    def test_context_usage_counts_unique_seed_file_symbol_and_test_nodes_exactly(self):
        code, stdout, stderr = self._run(
            *self._base("context"), "app test", "--format", "json",
            "--usage-id", "550e8400-e29b-41d4-a716-446655440008",
            "--task-category", "test_discovery",
            "--reason-code", "test_discovery",
            "--retrieval-stage", "pre_task",
        )

        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(
            {
                "files": 2,
                "symbols": 3,
                "relationships": 0,
                "snippets": 2,
                "tests": 1,
            },
            load_usage_events(self.cache)[0]["context"]["selectedCounts"],
        )

    def test_context_refinement_one_records_context_refined(self):
        usage_id = "550e8400-e29b-41d4-a716-446655440001"
        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "json",
            "--usage-id", usage_id,
            "--task-category", "analysis",
            "--reason-code", "dependency_trace",
            "--retrieval-stage", "refinement",
            "--refinement-count", "1",
        )
        self.assertEqual((0, ""), (code, stderr))
        event = load_usage_events(self.cache)[0]
        self.assertEqual("context_refined", event["eventType"])
        self.assertEqual(1, event["context"]["refinementCount"])
        self.assertEqual("refinement", event["retrievalStage"])

    def test_context_usage_stage_is_required_and_validated_before_retrieval(self):
        with mock.patch(
            "scripts.code_graph.cli._context",
            side_effect=AssertionError("retrieval must not run"),
        ):
            code, stdout, stderr = self._run(
                *self._base("context"), "demo store", "--format", "json",
                "--usage-id", "550e8400-e29b-41d4-a716-446655440009",
                "--task-category", "diagnosis",
                "--reason-code", "diagnosis",
            )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual(
            "invalid_usage_options",
            json.loads(stderr)["error"]["code"],
        )

    def test_context_usage_options_are_all_or_none(self):
        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "json",
            "--usage-id", "550e8400-e29b-41d4-a716-446655440002",
        )
        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual(
            "invalid_usage_options",
            json.loads(stderr)["error"]["code"],
        )

    def test_context_usage_options_reject_refinement_count_two_before_retrieval(self):
        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "json",
            "--usage-id", "550e8400-e29b-41d4-a716-446655440004",
            "--task-category", "diagnosis",
            "--reason-code", "diagnosis",
            "--retrieval-stage", "pre_task",
            "--refinement-count", "2",
        )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual(
            "invalid_usage_options",
            json.loads(stderr)["error"]["code"],
        )
        self.assertEqual([], load_usage_events(self.cache))

    def test_context_usage_options_return_invalid_usage_id_not_recorder_warning(self):
        with mock.patch(
            "scripts.code_graph.cli._context",
            side_effect=AssertionError("retrieval must not run"),
        ):
            code, stdout, stderr = self._run(
                *self._base("context"), "demo store", "--format", "json",
                "--usage-id", "not-a-uuid",
                "--task-category", "diagnosis",
                "--reason-code", "diagnosis",
                "--retrieval-stage", "pre_task",
            )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_usage_id", json.loads(stderr)["error"]["code"])
        self.assertNotIn("usage_record_failed", stderr)
        self.assertEqual([], load_usage_events(self.cache))

    def test_recorder_failure_warns_but_context_still_succeeds(self):
        with mock.patch(
            "scripts.code_graph.cli.append_usage_event",
            side_effect=OSError("private recorder detail"),
        ):
            code, stdout, stderr = self._run(
                *self._base("context"), "demo store", "--format", "json",
                "--usage-id", "550e8400-e29b-41d4-a716-446655440003",
                "--task-category", "diagnosis",
                "--reason-code", "diagnosis",
                "--retrieval-stage", "pre_task",
            )
        self.assertEqual(0, code)
        self.assertEqual(1, json.loads(stdout)["schemaVersion"])
        self.assertIn("usage_record_failed", stderr)
        self.assertNotIn("private recorder detail", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_corrupt_local_hmac_key_warns_but_context_still_succeeds(self):
        usage_paths = UsagePaths(self.cache)
        usage_paths.directory.mkdir(parents=True)
        usage_paths.key.write_bytes(b"corrupt")

        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "json",
            "--usage-id", "550e8400-e29b-41d4-a716-446655440010",
            "--task-category", "diagnosis",
            "--reason-code", "diagnosis",
            "--retrieval-stage", "pre_task",
            "--digest-query",
        )

        self.assertEqual(0, code)
        self.assertEqual(1, json.loads(stdout)["schemaVersion"])
        self.assertEqual(
            "warning [usage_record_failed]: local usage event was not recorded\n",
            stderr,
        )
        self.assertEqual([], load_usage_events(self.cache))

    def test_refresh_json_returns_the_stable_report(self):
        report = self._refresh()

        self.assertEqual(
            {
                "trackedFiles",
                "changedFiles",
                "removedFiles",
                "nodeCount",
                "edgeCount",
                "warningCount",
                "contentHash",
                "sourceCommit",
            },
            set(report),
        )
        self.assertEqual(report["trackedFiles"], report["changedFiles"])

    def test_refresh_and_stats_human_output_summarize_their_contract_fields(self):
        code, refresh_output, stderr = self._run(*self._base("refresh"))
        self.assertEqual((0, ""), (code, stderr))
        for field in (
            "changedFiles=",
            "nodeCount=",
            "edgeCount=",
            "warningCount=",
            "durationMs=",
            "contentHash=",
        ):
            self.assertIn(field, refresh_output)

        code, stats_output, stderr = self._run(*self._base("stats"))
        self.assertEqual((0, ""), (code, stderr))
        for field in (
            "schemaVersion=",
            "sourceCommit=",
            "contentHash=",
            "nodeCounts=",
            "edgeCounts=",
            "warningCount=",
            "dirty=",
        ):
            self.assertIn(field, stats_output)

    def test_context_supports_markdown_and_json_formats(self):
        code, stdout, stderr = self._run(
            *self._base("context"),
            "demo store",
            "--token-budget",
            "8000",
            "--format",
            "json",
        )

        self.assertEqual((0, ""), (code, stderr))
        formatted = json.loads(stdout)
        self.assertEqual(1, formatted["schemaVersion"])
        self.assertEqual("demo store", formatted["query"])
        self.assertEqual(8000, formatted["budget"]["requestedTokens"])
        self.assertTrue(formatted["graph"]["refreshed"])

        code, markdown, stderr = self._run(
            *self._base("context"), "demo store", "--token-budget", "8000"
        )
        self.assertEqual((0, ""), (code, stderr))
        self.assertIn("# Static source-backed context", markdown)

        code, stdout, stderr = self._run(
            *self._base("context"),
            "demo store",
            "--token-budget",
            "8000",
            "--json",
        )
        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(formatted, json.loads(stdout))

    def test_context_json_stdout_stays_within_the_requested_token_budget(self):
        requested_tokens = 1000

        code, stdout, stderr = self._run(
            *self._base("context"),
            "demo store",
            "--token-budget",
            str(requested_tokens),
            "--format",
            "json",
        )

        self.assertEqual((0, ""), (code, stderr))
        self.assertLessEqual(estimate_tokens(stdout), requested_tokens)
        self.assertEqual(
            estimate_tokens(stdout),
            json.loads(stdout)["budget"]["estimatedTokens"],
        )

    def test_context_default_refresh_creates_and_incrementally_updates_cache(self):
        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "json"
        )
        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(json.loads(stdout)["graph"]["refreshed"])
        self.assertTrue(CachePaths(self.cache).graph.exists())

        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "json"
        )
        self.assertEqual((0, ""), (code, stderr))
        self.assertFalse(json.loads(stdout)["graph"]["dirty"])
        report = json.loads(CachePaths(self.cache).refresh_report.read_text(encoding="utf-8"))
        self.assertEqual(0, report["changedFiles"])

    def test_context_uses_canonical_root_for_its_default_cache(self):
        nested_root = self.root / "crates" / "demo"
        code, stdout, stderr = self._run(
            "context",
            "--root",
            str(nested_root),
            "demo store",
            "--format",
            "json",
        )

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(CachePaths(self.cache).graph.exists())
        self.assertFalse((nested_root / ".code-graph").exists())

        code, stdout, stderr = self._run(
            "context",
            "--root",
            str(self.root),
            "demo store",
            "--no-refresh",
            "--format",
            "json",
        )
        self.assertEqual((0, ""), (code, stderr))
        self.assertFalse(json.loads(stdout)["graph"]["dirty"])

    def test_context_honors_an_explicit_cache_from_a_nested_root(self):
        nested_root = self.root / "crates" / "demo"
        explicit_cache = self.root / "custom-context-cache"
        code, stdout, stderr = self._run(
            "context",
            "--root",
            str(nested_root),
            "--cache",
            str(explicit_cache),
            "demo store",
            "--format",
            "json",
        )

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(CachePaths(explicit_cache).graph.exists())
        self.assertFalse(CachePaths(self.cache).graph.exists())

    def test_context_no_refresh_requires_a_valid_cache(self):
        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--no-refresh", "--json"
        )
        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("cache_missing", json.loads(stderr)["error"]["code"])

        self.cache.mkdir()
        CachePaths(self.cache).graph.write_text("{", encoding="utf-8")
        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--no-refresh", "--json"
        )
        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("cache_invalid", json.loads(stderr)["error"]["code"])

    def test_context_no_refresh_warns_when_tracked_source_is_dirty(self):
        self._run(*self._base("context"), "demo store", "--format", "json")
        tracked = self.root / "crates" / "demo" / "src" / "lib.rs"
        tracked.write_text("pub fn changed() {}\n", encoding="utf-8")

        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--no-refresh", "--json"
        )
        result = json.loads(stdout)

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(result["graph"]["dirty"])
        self.assertIn("stale_graph", [row["code"] for row in result["warnings"]])

    def test_context_wraps_refresh_failures_without_stdout_or_traceback(self):
        with mock.patch(
            "scripts.code_graph.cli._refresh", side_effect=ValueError("sensitive detail")
        ):
            code, stdout, stderr = self._run(
                *self._base("context"), "demo store", "--json"
            )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("refresh_failed", json.loads(stderr)["error"]["code"])
        self.assertNotIn("Traceback", stderr)
        self.assertNotIn("sensitive detail", stderr)

    def test_context_without_lexical_match_returns_a_warning_document(self):
        code, stdout, stderr = self._run(
            *self._base("context"), "unmatchablelexicalterm", "--json"
        )
        result = json.loads(stdout)

        self.assertEqual((0, ""), (code, stderr))
        self.assertIn("no_relevant_context", [row["code"] for row in result["warnings"]])

    def test_context_preserves_structured_source_errors(self):
        with mock.patch(
            "scripts.code_graph.cli.collect_source_snippets",
            side_effect=ContextSourceError(
                "unsupported_source", "source file is not valid UTF-8", {"path": "src/lib.rs"}
            ),
        ):
            code, stdout, stderr = self._run(
                *self._base("context"), "demo store", "--json"
            )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual(
            {
                "code": "unsupported_source",
                "message": "source file is not valid UTF-8",
                "details": {"path": "src/lib.rs"},
            },
            json.loads(stderr)["error"],
        )

    def test_context_parse_errors_honor_format_json_and_invalid_format_is_structured(self):
        code, stdout, stderr = self._run("context", "--format", "json")
        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_arguments", json.loads(stderr)["error"]["code"])

        code, stdout, stderr = self._run(
            *self._base("context"), "demo store", "--format", "yaml", "--json"
        )
        self.assertEqual((2, ""), (code, stdout))
        error = json.loads(stderr)["error"]
        self.assertEqual("unsupported_format", error["code"])
        self.assertEqual({"format": "yaml"}, error["details"])

    def test_refresh_rejects_an_external_tracked_symlink_as_configuration_error(self):
        external = self.root.parent / "external.rs"
        external.write_text("SECRET_OUTSIDE_REPOSITORY\n", encoding="utf-8")
        os.symlink(external, self.root / "web" / "src" / "external.rs")
        self._git("add", "web/src/external.rs")

        code, stdout, stderr = self._run(*self._base("refresh"), "--json")
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_configuration", error["error"]["code"])
        self.assertNotIn("SECRET_OUTSIDE_REPOSITORY", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_stats_json_reports_counts_metadata_and_tracked_dirty_state(self):
        self._refresh()

        code, stdout, stderr = self._run(*self._base("stats"), "--json")
        clean = json.loads(stdout)
        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(
            {
                "schemaVersion",
                "sourceCommit",
                "contentHash",
                "nodeCounts",
                "edgeCounts",
                "warningCount",
                "dirty",
            },
            set(clean),
        )
        self.assertFalse(clean["dirty"])
        self.assertTrue(clean["nodeCounts"])
        self.assertTrue(clean["edgeCounts"])

        secret_path = self.root / ".env"
        secret_path.write_text("TOKEN=DO_NOT_READ\n", encoding="utf-8")
        real_read_bytes = Path.read_bytes

        def reject_secret_read(path):
            if path == secret_path:
                raise AssertionError("stats read an untracked secret")
            return real_read_bytes(path)

        with mock.patch.object(Path, "read_bytes", reject_secret_read):
            code, stdout, stderr = self._run(*self._base("stats"), "--json")
        self.assertEqual((0, ""), (code, stderr))
        self.assertFalse(json.loads(stdout)["dirty"])

        tracked = self.root / "crates" / "demo" / "src" / "lib.rs"
        tracked.write_text("pub fn changed() {}\n", encoding="utf-8")
        code, stdout, stderr = self._run(*self._base("stats"), "--json")
        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(json.loads(stdout)["dirty"])

    def test_stats_is_dirty_when_state_content_hash_does_not_match_graph_marker(self):
        self._refresh()
        state_path = CachePaths(self.cache).file_state
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["contentHash"] = "0" * 64
        state_path.write_text(json.dumps(state), encoding="utf-8")

        code, stdout, stderr = self._run(*self._base("stats"), "--json")

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(json.loads(stdout)["dirty"])

    def test_stats_does_not_trust_cached_untracked_paths_or_read_their_content(self):
        self._refresh()
        secret_path = self.root / ".env"
        secret_path.write_text("TOKEN=DO_NOT_READ\n", encoding="utf-8")
        state_path = CachePaths(self.cache).file_state
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["files"][".env"] = "malicious-cached-value"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        real_read_bytes = Path.read_bytes

        def reject_secret_read(path):
            if path == secret_path:
                raise AssertionError("stats read a cached untracked secret")
            return real_read_bytes(path)

        with mock.patch.object(Path, "read_bytes", reject_secret_read):
            code, stdout, stderr = self._run(*self._base("stats"), "--json")

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(json.loads(stdout)["dirty"])

    def test_stats_treats_a_deleted_tracked_file_as_dirty_without_traceback(self):
        self._refresh()
        (self.root / "web" / "src" / "store.js").unlink()

        code, stdout, stderr = self._run(*self._base("stats"), "--json")

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(json.loads(stdout)["dirty"])
        self.assertNotIn("Traceback", stdout + stderr)

    def test_stats_treats_an_external_tracked_symlink_as_dirty_without_reading_it(self):
        self._refresh()
        external = self.root.parent / "external.rs"
        external.write_text("SECRET_OUTSIDE_REPOSITORY\n", encoding="utf-8")
        symlink = self.root / "web" / "src" / "external.rs"
        os.symlink(external, symlink)
        self._git("add", "web/src/external.rs")

        code, stdout, stderr = self._run(*self._base("stats"), "--json")

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(json.loads(stdout)["dirty"])
        self.assertNotIn("SECRET_OUTSIDE_REPOSITORY", stdout + stderr)

    def test_validate_json_accepts_valid_cache_and_rejects_incompatible_schema(self):
        self._refresh()

        code, stdout, stderr = self._run(*self._base("validate"), "--json")
        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(True, json.loads(stdout)["valid"])

        graph_path = CachePaths(self.cache).graph
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        graph["schemaVersion"] = graph["schemaVersion"] + 1
        graph_path.write_text(json.dumps(graph), encoding="utf-8")
        code, stdout, stderr = self._run(*self._base("validate"), "--json")
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("schema_incompatible", error["error"]["code"])
        self.assertNotIn("Traceback", stderr)

    def test_validate_json_rejects_a_structurally_malformed_cache_as_user_error(self):
        self._refresh()
        graph_path = CachePaths(self.cache).graph
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        del graph["nodes"]
        graph_path.write_text(json.dumps(graph), encoding="utf-8")

        code, stdout, stderr = self._run(*self._base("validate"), "--json")
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("cache_invalid", error["error"]["code"])
        self.assertEqual({}, error["error"]["details"])
        self.assertNotIn("Traceback", stderr)

    def test_validate_json_rejects_non_object_edge_attributes_as_cache_invalid(self):
        self._refresh()
        graph_path = CachePaths(self.cache).graph
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        graph["edges"][0]["attributes"] = "bad"
        graph_path.write_text(json.dumps(graph), encoding="utf-8")

        code, stdout, stderr = self._run(*self._base("validate"), "--json")
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("cache_invalid", error["error"]["code"])
        self.assertEqual({}, error["error"]["details"])
        self.assertNotIn("Traceback", stderr)

    def test_impact_json_resolves_selector_and_returns_bounded_results(self):
        self._refresh()
        graph = load_graph(self.cache)
        source = next(edge["from"] for edge in graph["edges"])

        code, stdout, stderr = self._run(
            *self._base("impact"),
            source,
            "--max-depth",
            "1",
            "--max-results",
            "1",
            "--json"
        )
        result = json.loads(stdout)

        self.assertEqual((0, ""), (code, stderr))
        self.assertLessEqual(len(result["results"]), 1)
        self.assertTrue(all(row["depth"] <= 1 for row in result["results"]))

    def test_lineage_json_returns_bounded_explained_results_for_a_plan_evaluator(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        code, stdout, stderr = self._run(
            *self._base("lineage"),
            evaluator["id"],
            "--direction",
            "both",
            "--context",
            "all",
            "--max-depth",
            "2",
            "--max-results",
            "10",
            "--explain",
            "--json",
        )
        result = json.loads(stdout)

        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(evaluator["id"], result["source"]["id"])
        self.assertTrue(all(row["depth"] <= 2 for row in result["results"]))
        self.assertTrue(
            all(
                step["evidence"]
                for row in result["results"]
                for step in row["path"]
            )
        )

    def test_lineage_default_compact_output_uses_default_filters(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        code, stdout, stderr = self._run(*self._base("lineage"), evaluator["id"])
        result = json.loads(stdout)

        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual("both", result["direction"])
        self.assertEqual("all", result["context"])
        self.assertIsNone(result["plan"])
        self.assertEqual(4, result["maxDepth"])
        self.assertEqual(100, result["maxResults"])
        self.assertFalse(result["explain"])
        self.assertTrue(result["results"])
        self.assertTrue(
            all(
                "evidence" not in step
                for row in result["results"]
                for step in row["path"]
            )
        )

    def test_lineage_accepts_exact_kind_label_selector(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        code, stdout, stderr = self._run(
            *self._base("lineage"),
            "{}:{}".format(evaluator["kind"], evaluator["label"]),
            "--json",
        )
        result = json.loads(stdout)

        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(evaluator["id"], result["source"]["id"])

    def test_lineage_accepts_each_context_choice(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        for context in ("shared", "live", "backtest", "all"):
            with self.subTest(context=context):
                code, stdout, stderr = self._run(
                    *self._base("lineage"),
                    evaluator["id"],
                    "--context",
                    context,
                    "--json",
                )
                self.assertEqual((0, ""), (code, stderr))
                self.assertEqual(context, json.loads(stdout)["context"])

    def test_lineage_accepts_each_plan_choice(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        for plan in (
            "ict",
            "smc",
            "rsi",
            "quasimodo",
            "trend-breakout",
            "mean-reversion",
        ):
            with self.subTest(plan=plan):
                code, stdout, stderr = self._run(
                    *self._base("lineage"),
                    evaluator["id"],
                    "--plan",
                    plan,
                    "--json",
                )
                self.assertEqual((0, ""), (code, stderr))
                self.assertEqual(plan, json.loads(stdout)["plan"])

    def test_lineage_rejects_invalid_choices_as_invalid_arguments(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        code, stdout, stderr = self._run(
            *self._base("lineage"),
            evaluator["id"],
            "--context",
            "unsupported",
            "--json",
        )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_arguments", json.loads(stderr)["error"]["code"])
        self.assertNotIn("Traceback", stderr)

    def test_lineage_query_filter_error_is_a_stable_user_error(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        with mock.patch(
            "scripts.code_graph.cli.lineage",
            side_effect=InvalidLineageFilter("unsupported lineage filter"),
        ):
            code, stdout, stderr = self._run(
                *self._base("lineage"), evaluator["id"], "--json"
            )
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_lineage_filter", error["error"]["code"])
        self.assertNotIn("Traceback", stderr)

    def test_lineage_before_refresh_is_a_stable_cache_missing_error(self):
        code, stdout, stderr = self._run(
            *self._base("lineage"), "plan_evaluator:missing", "--json"
        )
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("cache_missing", error["error"]["code"])
        self.assertNotIn("Traceback", stderr)

    def test_lineage_ambiguous_selector_returns_two_without_traceback(self):
        self._refresh()

        code, stdout, stderr = self._run(
            *self._base("lineage"), "crates/demo/src/lib.rs", "--json"
        )
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("ambiguous_selector", error["error"]["code"])
        self.assertEqual(
            sorted(error["error"]["details"]["candidates"]),
            error["error"]["details"]["candidates"],
        )
        self.assertNotIn("Traceback", stderr)

    def test_lineage_rejects_hard_limits_as_user_errors(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        code, stdout, stderr = self._run(
            *self._base("lineage"),
            evaluator["id"],
            "--max-depth",
            "9",
            "--json",
        )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_limit", json.loads(stderr)["error"]["code"])
        self.assertNotIn("Traceback", stderr)

    def test_lineage_internal_failure_returns_one_without_traceback(self):
        self._refresh()
        evaluator = self._lineage_evaluator()

        with mock.patch(
            "scripts.code_graph.cli.lineage",
            side_effect=ValueError("sensitive internal detail"),
        ):
            code, stdout, stderr = self._run(
                *self._base("lineage"), evaluator["id"], "--json"
            )
        error = json.loads(stderr)

        self.assertEqual((1, ""), (code, stdout))
        self.assertEqual("internal_error", error["error"]["code"])
        self.assertEqual({}, error["error"]["details"])
        self.assertNotIn("sensitive internal detail", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_explain_json_includes_edge_evidence(self):
        self._refresh()
        graph = load_graph(self.cache)
        edge = graph["edges"][0]

        code, stdout, stderr = self._run(
            *self._base("explain"), edge["from"], "--json"
        )
        explanation = json.loads(stdout)

        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(explanation["incomingEdges"] or explanation["outgoingEdges"])
        self.assertTrue(
            all(
                item["evidence"]
                for item in explanation["incomingEdges"] + explanation["outgoingEdges"]
            )
        )

    def test_query_before_refresh_is_a_stable_cache_missing_error(self):
        code, stdout, stderr = self._run(
            *self._base("impact"), "file:missing", "--json"
        )
        error = json.loads(stderr)

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual(
            {
                "code": "cache_missing",
                "message": "code graph cache does not exist; run refresh first",
                "details": {},
            },
            error["error"],
        )

    def test_unknown_and_ambiguous_selectors_return_two_without_traceback(self):
        self._refresh()
        for selector, expected_code in (
            ("missing-selector", "node_not_found"),
            ("crates/demo/src/lib.rs", "ambiguous_selector"),
        ):
            with self.subTest(selector=selector):
                code, stdout, stderr = self._run(
                    *self._base("impact"), selector, "--json"
                )
                error = json.loads(stderr)
                self.assertEqual((2, ""), (code, stdout))
                self.assertEqual(expected_code, error["error"]["code"])
                self.assertNotIn("Traceback", stderr)
        self.assertEqual(
            sorted(error["error"]["details"]["candidates"]),
            error["error"]["details"]["candidates"],
        )

    def test_invalid_hard_limit_is_a_user_error(self):
        self._refresh()
        graph = load_graph(self.cache)
        source = graph["nodes"][0]["id"]

        code, stdout, stderr = self._run(
            *self._base("impact"), source, "--max-depth", "9", "--json"
        )

        self.assertEqual((2, ""), (code, stdout))
        self.assertEqual("invalid_limit", json.loads(stderr)["error"]["code"])
        self.assertNotIn("Traceback", stderr)

    def test_unexpected_internal_failure_returns_one_without_traceback(self):
        self._refresh()
        with mock.patch(
            "scripts.code_graph.cli.validate_cache",
            side_effect=ValueError("sensitive internal detail"),
        ):
            code, stdout, stderr = self._run(*self._base("stats"), "--json")
        error = json.loads(stderr)

        self.assertEqual((1, ""), (code, stdout))
        self.assertEqual("internal_error", error["error"]["code"])
        self.assertEqual({}, error["error"]["details"])
        self.assertNotIn("sensitive internal detail", stderr)
        self.assertNotIn("Traceback", stderr)


if __name__ == "__main__":
    unittest.main()
