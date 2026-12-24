import concurrent.futures
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import scripts.code_graph.usage as usage
from scripts.code_graph.usage import (
    FALLBACK_CODES,
    RETRIEVAL_STAGES,
    UsageInputError,
    UsagePaths,
    append_usage_event,
    build_usage_event,
    digest_query,
    load_usage_events,
    new_usage_id,
)
from scripts.code_graph.usage_report import build_usage_report


class UsageEventContractTest(unittest.TestCase):
    def test_builds_a_versioned_context_event_from_allowlisted_aggregates(self):
        event = build_usage_event(
            usage_id="550e8400-e29b-41d4-a716-446655440000",
            event_type="context_retrieved",
            task_category="diagnosis",
            reason_code="diagnosis",
            timestamp="2026-07-28T10:00:00Z",
            query_digest="a" * 64,
            graph={
                "sourceCommit": "a" * 40,
                "currentCommit": "b" * 40,
                "contentHash": "c" * 64,
                "dirty": False,
                "refreshed": True,
            },
            requested_tokens=8000,
            estimated_tokens=2100,
            selected_counts={
                "files": 3,
                "symbols": 2,
                "relationships": 4,
                "snippets": 2,
                "tests": 1,
            },
            truncated=False,
            refinement_count=0,
            retrieval_duration_ms=125,
            retrieval_stage="pre_task",
        )

        self.assertEqual(1, event["schemaVersion"])
        self.assertEqual("context_retrieved", event["eventType"])
        self.assertEqual(2100, event["context"]["estimatedTokens"])
        self.assertEqual("pre_task", event["retrievalStage"])
        self.assertIn("queryDigest", event)
        self.assertNotIn("rawTask", event)
        self.assertNotIn("prompt", event)
        self.assertNotIn("sourcePath", event)

    def test_rejects_unknown_enums_raw_fields_negative_counts_and_refinement_two(self):
        cases = (
            {"event_type": "unknown"},
            {"task_category": "unknown"},
            {"reason_code": "unknown"},
            {"verification_outcome": "unknown"},
            {"estimated_tokens": -1},
            {"retrieval_duration_ms": -1},
            {"refinement_count": 2},
            {"extra_fields": {"prompt": "secret"}},
        )
        for overrides in cases:
            arguments = {
                "usage_id": "550e8400-e29b-41d4-a716-446655440000",
                "event_type": "task_completed",
                "task_category": "diagnosis",
                "reason_code": "diagnosis",
                "timestamp": "2026-07-28T10:00:00Z",
            }
            arguments.update(overrides)
            with self.subTest(overrides=overrides):
                with self.assertRaises(UsageInputError):
                    build_usage_event(**arguments)

    def test_retrieval_stage_is_allowlisted_and_matches_the_event_type(self):
        self.assertEqual(
            frozenset({"pre_task", "refinement", "post_change"}),
            RETRIEVAL_STAGES,
        )
        valid = (
            ("context_retrieved", "pre_task", 0),
            ("context_refined", "refinement", 1),
            ("context_retrieved", "post_change", 0),
        )
        for event_type, stage, refinement_count in valid:
            with self.subTest(event_type=event_type, stage=stage):
                event = build_usage_event(
                    usage_id=new_usage_id(),
                    event_type=event_type,
                    task_category="diagnosis",
                    reason_code="diagnosis",
                    timestamp="2026-07-28T10:00:00Z",
                    retrieval_stage=stage,
                    refinement_count=refinement_count,
                )
                self.assertEqual(stage, event["retrievalStage"])

        invalid = (
            ("context_retrieved", None, 0),
            ("context_retrieved", "refinement", 0),
            ("context_refined", "pre_task", 1),
            ("task_completed", "pre_task", 0),
            ("context_retrieved", "database_url_secret", 0),
        )
        for event_type, stage, refinement_count in invalid:
            with self.subTest(event_type=event_type, stage=stage):
                with self.assertRaises(UsageInputError):
                    build_usage_event(
                        usage_id=new_usage_id(),
                        event_type=event_type,
                        task_category="diagnosis",
                        reason_code="diagnosis",
                        timestamp="2026-07-28T10:00:00Z",
                        retrieval_stage=stage,
                        refinement_count=refinement_count,
                    )

    def test_fallback_code_uses_a_finite_public_allowlist(self):
        self.assertEqual(
            frozenset({
                "no_relevant_context",
                "pack_unusable",
                "refresh_failed",
                "retrieval_failed",
            }),
            FALLBACK_CODES,
        )
        for fallback_code in FALLBACK_CODES:
            with self.subTest(fallback_code=fallback_code):
                event = build_usage_event(
                    usage_id=new_usage_id(),
                    event_type="context_fallback",
                    task_category="diagnosis",
                    reason_code="diagnosis",
                    timestamp="2026-07-28T10:00:00Z",
                    fallback_code=fallback_code,
                )
                self.assertEqual(fallback_code, event["fallbackCode"])

        with self.assertRaises(UsageInputError) as raised:
            build_usage_event(
                usage_id=new_usage_id(),
                event_type="context_fallback",
                task_category="diagnosis",
                reason_code="diagnosis",
                timestamp="2026-07-28T10:00:00Z",
                fallback_code="path_not_represented",
            )
        self.assertEqual("invalid_fallback_code", raised.exception.code)

    def test_rejects_non_scalar_enum_values(self):
        with self.assertRaises(UsageInputError):
            build_usage_event(
                usage_id="550e8400-e29b-41d4-a716-446655440000",
                event_type=[],
                task_category="diagnosis",
                reason_code="diagnosis",
                timestamp="2026-07-28T10:00:00Z",
            )

    def test_rejects_graph_identifier_injection_and_non_iso_timestamp_separator(self):
        arguments = {
            "usage_id": "550e8400-e29b-41d4-a716-446655440000",
            "event_type": "task_completed",
            "task_category": "diagnosis",
            "reason_code": "diagnosis",
            "timestamp": "2026-07-28T10:00:00Z",
        }
        cases = (
            {"graph": {"sourceCommit": "src/private.py"}},
            {"graph": {"currentCommit": "api_key=secret"}},
            {"graph": {"contentHash": "source snippet"}},
            {"timestamp": "2026-07-28X10:00:00Z"},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                candidate = dict(arguments)
                candidate.update(overrides)
                with self.assertRaises(UsageInputError):
                    build_usage_event(**candidate)


class UsageStorageTest(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.cache = Path(temporary_directory.name) / ".code-graph"
        self.paths = UsagePaths(self.cache)

    def _event(self, event_type, usage_id=None):
        event_options = {}
        if event_type == "context_retrieved":
            event_options["retrieval_stage"] = "pre_task"
        elif event_type == "context_refined":
            event_options.update(
                retrieval_stage="refinement",
                refinement_count=1,
            )
        return build_usage_event(
            usage_id=usage_id or "550e8400-e29b-41d4-a716-446655440000",
            event_type=event_type,
            task_category="diagnosis",
            reason_code="diagnosis",
            timestamp="2026-07-28T10:00:00Z",
            **event_options
        )

    def test_digest_is_stable_keyed_and_never_writes_the_raw_query(self):
        query = "diagnose DATABASE_URL secret"
        first = digest_query(self.cache, query)
        second = digest_query(self.cache, query)

        self.assertEqual(first, second)
        self.assertEqual(64, len(first))
        self.assertNotIn(query.encode("utf-8"), self.paths.key.read_bytes())

    def test_append_is_json_lines_restrictive_and_load_preserves_order(self):
        first = self._event("context_retrieved")
        second = self._event("task_completed")
        append_usage_event(self.cache, first)
        append_usage_event(self.cache, second)

        self.assertEqual([first, second], load_usage_events(self.cache))
        self.assertEqual(0o600, stat.S_IMODE(self.paths.events.stat().st_mode))
        self.assertLessEqual(self.paths.events.stat().st_size, 8192)

    def test_parallel_appends_keep_every_row_valid_and_complete(self):
        events = [self._event("task_completed", usage_id=new_usage_id())
                  for _ in range(24)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(
                lambda event: append_usage_event(self.cache, event), events
            ))

        loaded = load_usage_events(self.cache)
        self.assertEqual(24, len(loaded))
        self.assertEqual(
            sorted(event["usageId"] for event in events),
            sorted(event["usageId"] for event in loaded),
        )

    def test_independent_processes_share_one_complete_key_and_jsonl_log(self):
        usage_ids = [new_usage_id() for _ in range(12)]
        script = (
            "from pathlib import Path\n"
            "from scripts.code_graph.usage import "
            "append_usage_event,build_usage_event,digest_query\n"
            "import sys\n"
            "cache=Path(sys.argv[1])\n"
            "event=build_usage_event("
            "usage_id=sys.argv[2],event_type='task_completed',"
            "task_category='diagnosis',reason_code='diagnosis',"
            "timestamp='2026-07-28T10:00:00Z')\n"
            "print(digest_query(cache,'independent process query'))\n"
            "append_usage_event(cache,event)\n"
        )
        environment = dict(os.environ)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", script, str(self.cache), usage_id],
                cwd=Path(__file__).resolve().parents[3],
                env=environment,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for usage_id in usage_ids
        ]
        results = [process.communicate(timeout=15) for process in processes]
        self.assertTrue(all(process.returncode == 0 for process in processes))
        self.assertTrue(all(not stderr for _, stderr in results))
        digests = [stdout.strip() for stdout, _ in results]

        loaded = load_usage_events(self.cache)
        self.assertEqual(1, len(set(digests)))
        self.assertEqual(12, len(loaded))
        self.assertEqual(
            sorted(usage_ids),
            sorted(event["usageId"] for event in loaded),
        )
        self.assertEqual(32, len(self.paths.key.read_bytes()))
        self.assertTrue(
            all(
                json.loads(line)["eventType"] == "task_completed"
                for line in self.paths.events.read_text(encoding="utf-8").splitlines()
            )
        )

    def test_rejects_category_or_reason_conflicts_for_one_usage_id(self):
        usage_id = new_usage_id()
        append_usage_event(self.cache, self._event("task_completed", usage_id))

        conflicts = (
            ("feature", "diagnosis"),
            ("diagnosis", "bugfix"),
        )
        for task_category, reason_code in conflicts:
            with self.subTest(
                task_category=task_category,
                reason_code=reason_code,
            ):
                conflicting = build_usage_event(
                    usage_id=usage_id,
                    event_type="task_verified",
                    task_category=task_category,
                    reason_code=reason_code,
                    timestamp="2026-07-28T10:00:01Z",
                    verification_outcome="passed",
                )
                with self.assertRaises(UsageInputError) as raised:
                    append_usage_event(self.cache, conflicting)
                self.assertEqual("usage_identity_conflict", raised.exception.code)

    def test_parallel_digest_waits_for_stable_key_initialization_lock(self):
        first_entropy_requested = threading.Event()
        allow_first_entropy = threading.Event()
        second_lock_attempted = threading.Event()
        errors = []
        digest_results = []
        original_acquire = usage._acquire_key_lock

        def observe_lock_attempt(path):
            if threading.current_thread().name == "digest-loser":
                second_lock_attempted.set()
            return original_acquire(path)

        def observe_token_request(size):
            if threading.current_thread().name == "digest-creator":
                first_entropy_requested.set()
                allow_first_entropy.wait(timeout=1)
            return b"k" * size

        def digest_in_parallel():
            try:
                digest_results.append(digest_query(self.cache, "diagnosis"))
            except Exception as error:
                errors.append(error)

        with mock.patch.object(
            usage, "_acquire_key_lock", side_effect=observe_lock_attempt
        ), mock.patch.object(
            usage.secrets, "token_bytes", side_effect=observe_token_request
        ):
            creator = threading.Thread(
                name="digest-creator", target=digest_in_parallel
            )
            loser = threading.Thread(name="digest-loser", target=digest_in_parallel)
            creator.start()
            self.assertTrue(first_entropy_requested.wait(timeout=1))
            loser.start()
            self.assertTrue(second_lock_attempted.wait(timeout=1))
            allow_first_entropy.set()
            creator.join(timeout=1)
            loser.join(timeout=1)

        self.assertFalse(creator.is_alive())
        self.assertFalse(loser.is_alive())
        self.assertEqual([], errors)
        self.assertEqual(2, len(digest_results))
        self.assertEqual(digest_results[0], digest_results[1])
        self.assertEqual(0o600, stat.S_IMODE(self.paths.key_lock.stat().st_mode))

    def test_rejects_an_oversized_serialized_event(self):
        event = self._event("task_completed")
        event["unexpected"] = "x" * 4096

        with self.assertRaises(UsageInputError):
            append_usage_event(self.cache, event)

    def test_load_rejects_malformed_jsonl(self):
        self.paths.directory.mkdir(parents=True)
        self.paths.events.write_text("{not-json}\n", encoding="utf-8")

        with self.assertRaisesRegex(
            UsageInputError, "usage log contains invalid JSON"
        ) as raised:
            load_usage_events(self.cache)

        self.assertEqual("usage_log_invalid", raised.exception.code)

    def test_load_rejects_an_unknown_field_in_a_jsonl_row(self):
        event = self._event("task_completed")
        event["rawTask"] = "secret"
        self.paths.directory.mkdir(parents=True)
        self.paths.events.write_text(json.dumps(event) + "\n", encoding="utf-8")

        with self.assertRaisesRegex(
            UsageInputError, "usage log contains invalid event"
        ) as raised:
            load_usage_events(self.cache)

        self.assertEqual("usage_log_invalid", raised.exception.code)

    def test_load_preserves_a_legacy_bare_retrieval_without_counting_it_as_new(self):
        legacy = {
            "schemaVersion": 1,
            "usageId": new_usage_id(),
            "eventType": "context_retrieved",
            "taskCategory": "diagnosis",
            "reasonCode": "diagnosis",
            "timestamp": "2026-07-28T10:00:00Z",
        }
        self.paths.directory.mkdir(parents=True)
        self.paths.events.write_text(
            json.dumps(legacy) + "\n",
            encoding="utf-8",
        )

        self.assertEqual([legacy], load_usage_events(self.cache))

    def test_load_rejects_a_current_bare_refinement_row(self):
        current_bare_refinement = {
            "schemaVersion": 1,
            "usageId": new_usage_id(),
            "eventType": "context_refined",
            "taskCategory": "diagnosis",
            "reasonCode": "diagnosis",
            "timestamp": "2026-07-28T10:00:00Z",
            "retrievalStage": "refinement",
        }
        self.paths.directory.mkdir(parents=True)
        self.paths.events.write_text(
            json.dumps(current_bare_refinement) + "\n", encoding="utf-8"
        )

        with self.assertRaisesRegex(
            UsageInputError, "usage log contains invalid event"
        ) as raised:
            load_usage_events(self.cache)

        self.assertEqual("usage_log_invalid", raised.exception.code)

    def test_load_rejects_unhashable_fallback_codes_as_invalid_usage_logs(self):
        for fallback_code in ([], {}):
            with self.subTest(fallback_code=fallback_code):
                malformed = {
                    "schemaVersion": 1,
                    "usageId": new_usage_id(),
                    "eventType": "context_fallback",
                    "taskCategory": "diagnosis",
                    "reasonCode": "diagnosis",
                    "timestamp": "2026-07-28T10:00:00Z",
                    "fallbackCode": fallback_code,
                }
                self.paths.directory.mkdir(parents=True, exist_ok=True)
                self.paths.events.write_text(
                    json.dumps(malformed) + "\n", encoding="utf-8"
                )

                with self.assertRaisesRegex(
                    UsageInputError, "usage log contains invalid event"
                ) as raised:
                    load_usage_events(self.cache)

                self.assertEqual("usage_log_invalid", raised.exception.code)

    def test_loads_pre_fix_stream_appends_and_reports_without_current_adoption(self):
        fixture = Path(__file__).parent / "fixtures" / "legacy_usage_events_v1.jsonl"
        legacy_bytes = fixture.read_bytes()
        legacy_events = [
            json.loads(line) for line in legacy_bytes.decode("utf-8").splitlines()
        ]
        self.paths.directory.mkdir(parents=True)
        self.paths.events.write_bytes(legacy_bytes)

        self.assertEqual(legacy_events, load_usage_events(self.cache))

        current_event = self._event("task_completed", usage_id=new_usage_id())
        append_usage_event(self.cache, current_event)
        loaded_events = load_usage_events(self.cache)

        self.assertEqual(legacy_events + [current_event], loaded_events)
        self.assertEqual(legacy_bytes, self.paths.events.read_bytes()[:len(legacy_bytes)])
        report = build_usage_report(
            loaded_events,
            benchmark_aggregate={
                "mandatoryRecall": 1.0,
                "estimatedContextTokens": 0,
                "manualWorkflowBaselineTokens": 0,
                "manualWorkflowSaving": 0.0,
            },
        )
        self.assertEqual(2, report["tasks"]["eligibleCompleted"])
        self.assertEqual(0, report["tasks"]["retrievalBeforeCompletion"])
        self.assertEqual(0.0, report["adoption"]["observedRate"])
        self.assertEqual(1, report["retrieval"]["fallbackCount"])
        self.assertFalse(report["pilot"]["readyForDecision"])

    def test_existing_key_and_event_modes_are_corrected(self):
        self.paths.directory.mkdir(parents=True)
        self.paths.key.write_bytes(b"k" * 32)
        self.paths.events.write_text("", encoding="utf-8")
        os.chmod(self.paths.key, 0o644)
        os.chmod(self.paths.events, 0o664)

        digest_query(self.cache, "diagnosis")
        append_usage_event(self.cache, self._event("task_completed"))

        self.assertEqual(0o600, stat.S_IMODE(self.paths.key.stat().st_mode))
        self.assertEqual(0o600, stat.S_IMODE(self.paths.events.stat().st_mode))
