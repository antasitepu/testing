import json
import os
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import scripts.code_graph.cache as cache
from scripts.code_graph import EXTRACTOR_VERSION, SCHEMA_VERSION
from scripts.code_graph.cache import CachePaths, load_graph, refresh, validate_cache
from scripts.code_graph.model import Edge, Evidence, Graph, GraphValidationError, Node, stable_id
from scripts.code_graph.repository import fingerprint_files
from scripts.code_graph.trading_lineage import (
    LineageNodeObservation,
    LineageRelationObservation,
)


FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "repo"
FIXED_TIME = "2026-07-22T00:00:00Z"


class IncrementalCacheTest(unittest.TestCase):

    def _lineage_node(self, kind, label, semantic_key, owner_file):
        return Node(
            stable_id(kind, semantic_key),
            kind,
            label,
            owner_file,
            {
                "executionContext": "shared",
                "layer": "trading_lineage",
                "semanticKey": semantic_key,
            },
        )

    def _lineage_edge(self, source, target, context, detail, attributes=None):
        return Edge(
            stable_id("edge", "consumes_fact", source.id, target.id),
            "consumes_fact",
            source.id,
            target.id,
            "exact",
            (Evidence("plans/rsi.rs", 12, detail, "literal"),),
            attributes
            or {"executionContext": context, "layer": "trading_lineage", "plan": "rsi"},
        )

    def test_fragment_round_trips_edge_attributes_and_typed_evidence(self):
        source = self._lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = self._lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        edge = self._lineage_edge(source, target, "shared", "FactKind::Rsi")

        document = cache._fragment_document(
            "plans/rsi.rs", "fingerprint", cache.SourceFragment((source, target), (edge,), ())
        )
        _, restored_edges, _ = cache._fragment_parts(document)

        self.assertEqual(edge, restored_edges[0])
        self.assertEqual("literal", document["edges"][0]["evidence"][0]["evidenceKind"])
        self.assertEqual(edge.attributes, document["edges"][0]["attributes"])

    def test_fragment_round_trips_lineage_observations_with_exact_fields(self):
        node_observation = LineageNodeObservation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            "RsiEvaluator",
            23,
            "impl PlanEvaluator for RsiEvaluator",
        )
        relation_observation = LineageRelationObservation(
            "consumes_fact",
            "fact_kind",
            "analysis_domain::FactKind::Rsi",
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "shared",
            "crates/analysis-plans/src/rsi.rs",
            145,
            "FactKind::Rsi",
            "literal",
            "rsi",
        )
        fragment = cache.SourceFragment(
            (), (), (), (node_observation,), (relation_observation,)
        )

        document = cache._fragment_document(
            "crates/analysis-plans/src/rsi.rs", "fingerprint", fragment
        )
        restored_nodes, restored_relations = cache._fragment_observations(document)

        self.assertEqual((node_observation,), restored_nodes)
        self.assertEqual((relation_observation,), restored_relations)
        self.assertEqual(
            {
                "kind",
                "semanticKey",
                "label",
                "ownerFile",
                "symbol",
                "line",
                "detail",
            },
            set(document["lineageNodes"][0]),
        )
        self.assertEqual(
            {
                "kind",
                "sourceKind",
                "sourceKey",
                "targetKind",
                "targetKey",
                "executionContext",
                "path",
                "line",
                "detail",
                "evidenceKind",
                "plan",
            },
            set(document["lineageRelations"][0]),
        )

    def test_merge_promotes_only_live_and_backtest_lineage_pair_to_shared(self):
        source = self._lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = self._lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        live = self._lineage_edge(source, target, "live", "live FactKind::Rsi")
        backtest = self._lineage_edge(source, target, "backtest", "backtest FactKind::Rsi")
        fragments = (
            cache._fragment_document("live.rs", "one", cache.SourceFragment((source, target), (live,), ())),
            cache._fragment_document("backtest.rs", "two", cache.SourceFragment((source, target), (backtest,), ())),
        )

        merged = cache._merge_graph(Graph((source, target), (), ()), fragments)

        self.assertEqual({"executionContext": "shared", "layer": "trading_lineage", "plan": "rsi"}, merged.edges[0].attributes)
        self.assertEqual(("backtest FactKind::Rsi", "live FactKind::Rsi"), tuple(item.detail for item in merged.edges[0].evidence))

    def test_merge_lineage_context_promotion_is_order_independent(self):
        source = self._lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = self._lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        live_first = self._lineage_edge(source, target, "live", "live first FactKind::Rsi")
        backtest = self._lineage_edge(source, target, "backtest", "backtest FactKind::Rsi")
        live_second = self._lineage_edge(source, target, "live", "live second FactKind::Rsi")
        expected_attributes = {
            "executionContext": "shared",
            "layer": "trading_lineage",
            "plan": "rsi",
        }
        expected_evidence = (
            "backtest FactKind::Rsi",
            "live first FactKind::Rsi",
            "live second FactKind::Rsi",
        )

        for order in (
            (live_first, backtest, live_second),
            (live_second, backtest, live_first),
        ):
            with self.subTest(order=tuple(item.evidence[0].detail for item in order)):
                fragments = tuple(
                    cache._fragment_document(
                        "observation-{}.rs".format(index),
                        str(index),
                        cache.SourceFragment((source, target), (edge,), ()),
                    )
                    for index, edge in enumerate(order)
                )

                merged = cache._merge_graph(Graph((source, target), (), ()), fragments)

                self.assertEqual(expected_attributes, merged.edges[0].attributes)
                self.assertEqual(
                    expected_evidence,
                    tuple(item.detail for item in merged.edges[0].evidence),
                )

    def test_merge_rejects_conflicting_lineage_edge_attributes(self):
        source = self._lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = self._lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        live = self._lineage_edge(source, target, "live", "live FactKind::Rsi")
        incompatible = self._lineage_edge(
            source,
            target,
            "live",
            "other FactKind::Rsi",
            {"executionContext": "live", "layer": "trading_lineage", "plan": "other"},
        )
        fragments = (
            cache._fragment_document("live.rs", "one", cache.SourceFragment((source, target), (live,), ())),
            cache._fragment_document("other.rs", "two", cache.SourceFragment((source, target), (incompatible,), ())),
        )

        with self.assertRaisesRegex(GraphValidationError, "conflicting edge attributes"):
            cache._merge_graph(Graph((source, target), (), ()), fragments)

    def test_merge_rejects_invalid_lineage_context_before_aggregation(self):
        source = self._lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = self._lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        invalid = self._lineage_edge(source, target, "invalid", "invalid FactKind::Rsi")
        live = self._lineage_edge(source, target, "live", "live FactKind::Rsi")
        fragments = (
            cache._fragment_document("invalid.rs", "one", cache.SourceFragment((source, target), (invalid,), ())),
            cache._fragment_document("live.rs", "two", cache.SourceFragment((source, target), (live,), ())),
        )

        with self.assertRaisesRegex(GraphValidationError, "executionContext"):
            cache._merge_graph(Graph((source, target), (), ()), fragments)

    def test_merge_rejects_invalid_lineage_confidence_before_aggregation(self):
        source = self._lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = self._lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        invalid = replace(
            self._lineage_edge(source, target, "live", "invalid FactKind::Rsi"),
            confidence="invalid",
        )
        exact = self._lineage_edge(source, target, "live", "exact FactKind::Rsi")
        fragments = (
            cache._fragment_document("invalid.rs", "one", cache.SourceFragment((source, target), (invalid,), ())),
            cache._fragment_document("exact.rs", "two", cache.SourceFragment((source, target), (exact,), ())),
        )

        with self.assertRaisesRegex(GraphValidationError, "invalid edge confidence"):
            cache._merge_graph(Graph((source, target), (), ()), fragments)

    def _temporary_repository(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        repository_root = Path(temporary_directory.name) / "repo"
        shutil.copytree(FIXTURE_ROOT, repository_root)
        self._git(repository_root, "init", "--quiet")
        self._git(repository_root, "config", "user.email", "code-graph@example.com")
        self._git(repository_root, "config", "user.name", "Code Graph Test")
        self._git(repository_root, "add", "--all")
        self._git(repository_root, "commit", "--quiet", "-m", "fixture")
        return repository_root

    def _git(self, root, *args):
        return subprocess.run(
            ["git"] + list(args),
            cwd=str(root),
            check=True,
            text=True,
            capture_output=True,
        )

    def _clock(self):
        return FIXED_TIME

    def _assert_semantic_tamper_reextracts_only_its_fragment(
        self, collection, predicate, field, replacement
    ):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        first = refresh(root, cache_root, self._clock)
        fragment_path, document = next(
            (path, document)
            for path in CachePaths(cache_root).fragments.glob("*.json")
            for document in (json.loads(path.read_text(encoding="utf-8")),)
            if any(predicate(row) for row in document[collection])
        )
        owner_path = document["ownerPath"]
        row = next(row for row in document[collection] if predicate(row))
        original = row[field]
        row[field] = replacement
        fragment_path.write_text(json.dumps(document), encoding="utf-8")
        extracted_paths = []
        real_extract_file = cache.extract_file

        def record_extraction(extraction_root, path, known_nodes=()):
            extracted_paths.append(path)
            return real_extract_file(extraction_root, path, known_nodes)

        with mock.patch.object(
            cache, "extract_file", side_effect=record_extraction
        ):
            refreshed = refresh(root, cache_root, self._clock)
        restored = json.loads(fragment_path.read_text(encoding="utf-8"))

        self.assertEqual(1, refreshed.changed_files)
        self.assertEqual([owner_path], extracted_paths)
        self.assertEqual(first.content_hash, refreshed.content_hash)
        restored_row = next(
            row for row in restored[collection] if predicate(row)
        )
        self.assertEqual(original, restored_row[field])

    def test_bogus_evaluator_observation_reextracts_only_its_fragment(self):
        self._assert_semantic_tamper_reextracts_only_its_fragment(
            "lineageNodes",
            lambda row: row["kind"] == "plan_evaluator",
            "symbol",
            "BogusEvaluator",
        )

    def test_nonsense_relation_endpoint_kind_reextracts_only_its_fragment(self):
        self._assert_semantic_tamper_reextracts_only_its_fragment(
            "lineageRelations",
            lambda row: row["kind"] == "consumes_fact",
            "targetKind",
            "nonsense",
        )

    def test_banana_relation_plan_reextracts_only_its_fragment(self):
        self._assert_semantic_tamper_reextracts_only_its_fragment(
            "lineageRelations",
            lambda row: row["plan"] == "rsi",
            "plan",
            "banana",
        )

    def test_first_second_and_one_file_refresh_are_incremental(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"

        first = refresh(root, cache_root, self._clock)
        fragment = json.loads(
            next(CachePaths(cache_root).fragments.glob("*.json")).read_text(
                encoding="utf-8"
            )
        )
        second = refresh(root, cache_root, self._clock)
        changed_path = root / "crates" / "demo" / "src" / "lib.rs"
        changed_path.write_text("pub fn changed() {}\n", encoding="utf-8")
        third = refresh(root, cache_root, self._clock)

        self.assertEqual(first.tracked_files, first.changed_files)
        self.assertEqual(
            {
                "ownerPath",
                "fingerprint",
                "nodes",
                "edges",
                "warnings",
                "lineageNodes",
                "lineageRelations",
            },
            set(fragment),
        )
        self.assertEqual(0, second.changed_files)
        self.assertEqual(first.content_hash, second.content_hash)
        self.assertEqual(1, third.changed_files)

    def test_malformed_lineage_observation_reextracts_only_its_fragment(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        first = refresh(root, cache_root, self._clock)
        paths = CachePaths(cache_root)
        lineage_fragment_path = next(
            path
            for path in paths.fragments.glob("*.json")
            if json.loads(path.read_text(encoding="utf-8"))["lineageNodes"]
        )
        document = json.loads(lineage_fragment_path.read_text(encoding="utf-8"))
        del document["lineageNodes"][0]["detail"]
        lineage_fragment_path.write_text(json.dumps(document), encoding="utf-8")

        refreshed = refresh(root, cache_root, self._clock)
        restored = json.loads(lineage_fragment_path.read_text(encoding="utf-8"))

        self.assertEqual(1, refreshed.changed_files)
        self.assertEqual(first.content_hash, refreshed.content_hash)
        self.assertIn("detail", restored["lineageNodes"][0])

    def test_deleting_a_tracked_file_removes_its_state_fragment_and_graph_nodes(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        removed_path = "web/src/store.js"
        refresh(root, cache_root, self._clock)

        self._git(root, "rm", removed_path)
        report = refresh(root, cache_root, self._clock)
        paths = CachePaths(cache_root)
        state = json.loads(paths.file_state.read_text(encoding="utf-8"))
        graph = load_graph(cache_root)

        self.assertEqual(1, report.removed_files)
        self.assertNotIn(removed_path, state["files"])
        self.assertFalse(
            (paths.fragments / (stable_id("file", removed_path) + ".json")).exists()
        )
        self.assertNotIn(removed_path, {node["ownerFile"] for node in graph["nodes"]})

    def test_schema_or_extractor_version_change_invalidates_every_fragment(self):
        for version_key in ("schemaVersion", "extractorVersion"):
            with self.subTest(version_key=version_key):
                root = self._temporary_repository()
                cache_root = root / ".code-graph"
                first = refresh(root, cache_root, self._clock)
                state_path = CachePaths(cache_root).file_state
                state = json.loads(state_path.read_text(encoding="utf-8"))
                state[version_key] = -1
                state_path.write_text(json.dumps(state), encoding="utf-8")

                second = refresh(root, cache_root, self._clock)

                self.assertEqual(first.tracked_files, second.changed_files)

    def test_version_invalidation_still_prunes_a_removed_file_fragment(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        removed_path = "web/src/store.js"
        refresh(root, cache_root, self._clock)
        paths = CachePaths(cache_root)
        state = json.loads(paths.file_state.read_text(encoding="utf-8"))
        state["extractorVersion"] = -1
        paths.file_state.write_text(json.dumps(state), encoding="utf-8")
        fragment_path = paths.fragments / (stable_id("file", removed_path) + ".json")
        self._git(root, "rm", removed_path)

        report = refresh(root, cache_root, self._clock)

        self.assertEqual(1, report.removed_files)
        self.assertFalse(fragment_path.exists())

    def test_two_independent_full_refreshes_have_the_same_content_hash(self):
        root = self._temporary_repository()
        first_cache = root.parent / "cache-one"
        second_cache = root.parent / "cache-two"

        first = refresh(root, first_cache, lambda: "2026-07-22T00:00:00Z")
        second = refresh(root, second_cache, lambda: "2026-07-22T01:00:00Z")

        self.assertEqual(first.content_hash, second.content_hash)
        self.assertNotEqual(
            load_graph(first_cache)["generatedAt"],
            load_graph(second_cache)["generatedAt"],
        )

    def test_validation_failure_retains_the_last_valid_graph(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        refresh(root, cache_root, self._clock)
        graph_path = CachePaths(cache_root).graph
        previous_graph = graph_path.read_bytes()
        (root / "web" / "src" / "app.js").write_text(
            "export function changed() {}\n", encoding="utf-8"
        )

        with mock.patch(
            "scripts.code_graph.cache.Graph.validate",
            side_effect=GraphValidationError("injected validation failure"),
        ):
            with self.assertRaisesRegex(GraphValidationError, "injected"):
                refresh(root, cache_root, self._clock)

        self.assertEqual(previous_graph, graph_path.read_bytes())
        self.assertEqual(load_graph(cache_root), validate_cache(cache_root))

    def test_failed_atomic_graph_replace_retains_the_last_valid_graph(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        refresh(root, cache_root, self._clock)
        graph_path = CachePaths(cache_root).graph
        previous_graph = graph_path.read_bytes()
        (root / "web" / "src" / "app.js").write_text(
            "export function changed() {}\n", encoding="utf-8"
        )
        real_replace = os.replace

        def fail_graph_replace(source, destination):
            if Path(destination).name == "graph.json":
                raise OSError("injected graph replace failure")
            return real_replace(source, destination)

        with mock.patch("scripts.code_graph.cache.os.replace", side_effect=fail_graph_replace):
            with self.assertRaisesRegex(OSError, "injected"):
                refresh(root, cache_root, self._clock)

        self.assertEqual(previous_graph, graph_path.read_bytes())
        self.assertEqual(load_graph(cache_root), validate_cache(cache_root))

        state = json.loads(CachePaths(cache_root).file_state.read_text(encoding="utf-8"))
        committed_graph = load_graph(cache_root)
        self.assertNotEqual(
            committed_graph["contentHash"], state["contentHash"]
        )

        reconciled = refresh(root, cache_root, self._clock)
        self.assertEqual(reconciled.tracked_files, reconciled.changed_files)
        reconciled_state = json.loads(
            CachePaths(cache_root).file_state.read_text(encoding="utf-8")
        )
        self.assertEqual(
            load_graph(cache_root)["contentHash"],
            reconciled_state["contentHash"],
        )

    def test_refresh_rejects_external_symlinked_fragments_before_writing(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        external_fragments = root.parent / "external-fragments"
        cache_root.mkdir()
        external_fragments.mkdir()
        os.symlink(
            str(external_fragments),
            str(cache_root / "fragments"),
            target_is_directory=True,
        )

        with self.assertRaisesRegex(ValueError, "symlink"):
            refresh(root, cache_root, self._clock)

        self.assertEqual([], list(external_fragments.iterdir()))

    def test_refresh_rejects_external_symlinked_fragments_before_read_or_delete(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        removed_path = "web/src/store.js"
        refresh(root, cache_root, self._clock)
        fragment_directory = CachePaths(cache_root).fragments
        external_fragments = root.parent / "external-fragments"
        shutil.move(str(fragment_directory), str(external_fragments))
        os.symlink(
            str(external_fragments),
            str(fragment_directory),
            target_is_directory=True,
        )
        removed_fragment = external_fragments / (
            stable_id("file", removed_path) + ".json"
        )
        self._git(root, "rm", removed_path)

        with self.assertRaisesRegex(ValueError, "symlink"):
            refresh(root, cache_root, self._clock)

        self.assertTrue(removed_fragment.exists())

    def test_refresh_rejects_symlinked_top_level_cache_documents(self):
        for attribute in ("file_state", "refresh_report", "graph"):
            with self.subTest(attribute=attribute):
                root = self._temporary_repository()
                cache_root = root / ".code-graph"
                refresh(root, cache_root, self._clock)
                target = getattr(CachePaths(cache_root), attribute)
                external_target = root.parent / ("external-" + target.name)
                shutil.move(str(target), str(external_target))
                os.symlink(str(external_target), str(target))
                external_content = external_target.read_bytes()
                (root / "web" / "src" / "app.js").write_text(
                    "export function changed() {}\n", encoding="utf-8"
                )

                with self.assertRaisesRegex(ValueError, "symlink"):
                    refresh(root, cache_root, self._clock)

                self.assertEqual(external_content, external_target.read_bytes())

    def test_load_graph_rejects_an_external_symlinked_graph(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        refresh(root, cache_root, self._clock)
        graph_path = CachePaths(cache_root).graph
        external_graph = root.parent / "external-graph.json"
        shutil.move(str(graph_path), str(external_graph))
        os.symlink(str(external_graph), str(graph_path))

        with self.assertRaisesRegex(ValueError, "symlink"):
            load_graph(cache_root)

    def test_file_changed_during_refresh_warns_and_is_reprocessed_next_time(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        target = "crates/demo/src/lib.rs"
        before = fingerprint_files(root, [target])[target]
        real_extract_file = cache.extract_file
        mutated = False

        def extract_then_change(extraction_root, path, known_nodes=()):
            nonlocal mutated
            fragment = real_extract_file(extraction_root, path, known_nodes)
            if path == target and not mutated:
                mutated = True
                (root / target).write_text(
                    "pub fn changed_during_refresh() {}\n", encoding="utf-8"
                )
            return fragment

        with mock.patch.object(cache, "extract_file", side_effect=extract_then_change):
            first = refresh(root, cache_root, self._clock)

        state = json.loads(CachePaths(cache_root).file_state.read_text(encoding="utf-8"))
        graph = load_graph(cache_root)
        current = fingerprint_files(root, [target])[target]
        second = refresh(root, cache_root, self._clock)

        self.assertEqual(first.tracked_files, first.changed_files)
        self.assertEqual(before, state["files"][target])
        self.assertNotEqual(current, state["files"][target])
        self.assertTrue(
            any(
                warning.startswith("file_changed_during_refresh:")
                for warning in graph["warnings"]
            )
        )
        self.assertEqual(1, second.changed_files)

    def test_cache_documents_are_stable_scoped_and_graph_is_written_last(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        secret = "DO_NOT_CACHE_THIS_SECRET"
        (root / ".env").write_text("TOKEN={}\n".format(secret), encoding="utf-8")
        writes = []
        real_atomic_write = cache.atomic_write_json

        def recording_write(path, document, cache_boundary=None):
            writes.append(Path(path).name)
            return real_atomic_write(path, document, cache_boundary)

        with mock.patch.object(cache, "atomic_write_json", side_effect=recording_write):
            report = refresh(root, cache_root, self._clock)

        paths = CachePaths(cache_root)
        state = json.loads(paths.file_state.read_text(encoding="utf-8"))
        fragment = json.loads(
            next(paths.fragments.glob("*.json")).read_text(encoding="utf-8")
        )
        report_document = json.loads(paths.refresh_report.read_text(encoding="utf-8"))
        cache_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in cache_root.rglob("*.json")
        )

        self.assertEqual("graph.json", writes[-1])
        self.assertEqual(
            {"schemaVersion", "extractorVersion", "contentHash", "files"},
            set(state),
        )
        self.assertEqual(SCHEMA_VERSION, state["schemaVersion"])
        self.assertEqual(EXTRACTOR_VERSION, state["extractorVersion"])
        self.assertEqual(sorted(state["files"]), list(state["files"]))
        self.assertEqual(
            {
                "ownerPath",
                "fingerprint",
                "nodes",
                "edges",
                "warnings",
                "lineageNodes",
                "lineageRelations",
            },
            set(fragment),
        )
        self.assertEqual(
            [
                "trackedFiles",
                "changedFiles",
                "removedFiles",
                "nodeCount",
                "edgeCount",
                "warningCount",
                "contentHash",
                "sourceCommit",
            ],
            list(report_document),
        )
        self.assertEqual(report.to_document(), report_document)
        self.assertNotIn(secret, cache_text)

    def test_validate_cache_rejects_content_hash_tampering(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        refresh(root, cache_root, self._clock)
        graph_path = CachePaths(cache_root).graph
        document = json.loads(graph_path.read_text(encoding="utf-8"))
        document["contentHash"] = "0" * 64
        graph_path.write_text(json.dumps(document), encoding="utf-8")

        with self.assertRaisesRegex(GraphValidationError, "content hash"):
            validate_cache(cache_root)

    def test_validate_cache_rejects_tampered_evidence_line_and_detail(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        refresh(root, cache_root, self._clock)
        graph_path = CachePaths(cache_root).graph
        original = json.loads(graph_path.read_text(encoding="utf-8"))

        for field, replacement, expected_error in (
            ("line", -7, "evidence line"),
            ("detail", "", "evidence detail"),
        ):
            with self.subTest(field=field):
                document = json.loads(json.dumps(original))
                document["edges"][0]["evidence"][0][field] = replacement
                graph_path.write_text(json.dumps(document), encoding="utf-8")

                with self.assertRaisesRegex(GraphValidationError, expected_error):
                    validate_cache(cache_root)

    def test_invalid_graph_marker_cannot_authorize_fragment_reuse(self):
        root = self._temporary_repository()
        cache_root = root / ".code-graph"
        first = refresh(root, cache_root, self._clock)
        graph_path = CachePaths(cache_root).graph
        document = json.loads(graph_path.read_text(encoding="utf-8"))
        document["nodes"][0]["label"] = "tampered"
        graph_path.write_text(json.dumps(document), encoding="utf-8")

        refreshed = refresh(root, cache_root, self._clock)

        self.assertEqual(first.tracked_files, refreshed.changed_files)
        self.assertEqual(load_graph(cache_root), validate_cache(cache_root))


if __name__ == "__main__":
    unittest.main()
