import unittest

from scripts.code_graph.context_retrieval import (
    ContextInputError,
    ContextRequest,
    normalize_terms,
    rank_seed_nodes,
    retrieve_context,
)
from scripts.code_graph.query import AmbiguousSelector


def node(node_id, kind, label, owner_file, attributes=None):
    return {
        "id": node_id,
        "kind": kind,
        "label": label,
        "ownerFile": owner_file,
        "attributes": dict(attributes or {}),
    }


def edge(edge_id, source, target, confidence="exact", kind="defines_route"):
    return {
        "id": edge_id,
        "kind": kind,
        "from": source,
        "to": target,
        "confidence": confidence,
        "evidence": [{"path": "src/graph.rs", "line": 1, "detail": edge_id}],
    }


def lineage_edge(edge_id, kind, source, target, context="shared", plan=""):
    attributes = {"executionContext": context, "layer": "trading_lineage"}
    if plan:
        attributes["plan"] = plan
    return {
        "id": edge_id,
        "kind": kind,
        "from": source,
        "to": target,
        "confidence": "exact",
        "attributes": attributes,
        "evidence": [{
            "path": "src/lineage.rs",
            "line": 1,
            "detail": edge_id,
            "evidenceKind": "structural",
        }],
    }


class ContextRequestTest(unittest.TestCase):
    def test_defaults_lock_budget_depth_results_tests_and_empty_hints(self):
        request = ContextRequest("investigate readiness")

        self.assertEqual(8000, request.token_budget)
        self.assertEqual(3, request.max_depth)
        self.assertEqual(100, request.max_results)
        self.assertTrue(request.include_tests)
        self.assertEqual((), request.seed_selectors)
        self.assertEqual((), request.paths)

    def test_invalid_query_budget_limits_and_hint_counts_are_rejected(self):
        invalid = (
            {"query": "   ", "code": "invalid_query"},
            {"query": "x", "token_budget": 511, "code": "invalid_token_budget"},
            {"query": "x", "token_budget": 32001, "code": "invalid_token_budget"},
            {"query": "x", "max_depth": 9, "code": "invalid_limit"},
            {"query": "x", "max_results": 1001, "code": "invalid_limit"},
            {"query": "x", "seed_selectors": tuple(str(i) for i in range(9)),
             "code": "invalid_seed"},
            {"query": "x", "paths": tuple(str(i) for i in range(9)),
             "code": "invalid_path"},
        )
        for case in invalid:
            expected = case.pop("code")
            with self.subTest(case=case):
                with self.assertRaises(ContextInputError) as raised:
                    ContextRequest(**case)
                self.assertEqual(expected, raised.exception.code)


class QueryNormalizationTest(unittest.TestCase):
    def test_splits_identifier_styles_and_keeps_technical_tokens(self):
        self.assertEqual(
            (
                "active", "release", "analysis", "xauusdt",
                "runtime", "api", "readiness",
            ),
            normalize_terms(
                "ActiveRelease analysis XAUUSDT runtime_api readiness readiness"
            ),
        )

    def test_drops_only_the_locked_stop_words_and_is_deterministic(self):
        first = normalize_terms("investigate the readiness in active release")
        second = normalize_terms("investigate the readiness in active release")

        self.assertEqual(first, second)
        self.assertNotIn("the", first)
        self.assertNotIn("in", first)
        self.assertIn("readiness", first)


class SeedRankingTest(unittest.TestCase):
    def setUp(self):
        self.file = node(
            "file:readiness", "file", "readiness", "crates/runtime/src/readiness.rs"
        )
        self.forced = node(
            "rust_symbol:forced", "rust_symbol", "forced", "crates/runtime/src/readiness.rs"
        )
        self.route = node(
            "api_route:ready", "api_route", "GET /api/runtime/readiness", "apps/server/src/routes.rs"
        )
        self.evaluator = node(
            "plan_evaluator:active-release", "plan_evaluator", "active release", "crates/analysis/src/release.rs",
            {"plan": "active-release"},
        )
        self.test_node = node(
            "test:readiness", "test", "readiness test", "crates/runtime/tests/readiness.rs"
        )
        self.graph = {
            "nodes": [
                self.test_node,
                self.route,
                self.evaluator,
                self.forced,
                self.file,
            ],
            "edges": [],
        }

    def test_exact_hint_outranks_lexical_matches_and_reasons_are_structured(self):
        request = ContextRequest(
            "readiness active release",
            seed_selectors=("rust_symbol:forced",),
        )
        rows = rank_seed_nodes(self.graph, request)

        self.assertEqual("rust_symbol:forced", rows[0]["node"]["id"])
        self.assertIn("explicit_seed", rows[0]["reasons"])
        self.assertTrue(all(isinstance(row["score"], int) for row in rows))
        self.assertTrue(all(set(row) == {"node", "score", "reasons", "explicit"} for row in rows))

    def test_ranking_is_stable_when_graph_order_is_reversed(self):
        request = ContextRequest("runtime api readiness")

        first = rank_seed_nodes(self.graph, request)
        second = rank_seed_nodes(
            {"nodes": list(reversed(self.graph["nodes"])), "edges": self.graph["edges"]},
            request,
        )

        self.assertEqual(first, second)
        self.assertLessEqual(len(first), 8)

    def test_seed_limit_preserves_owner_diversity_before_backfilling_duplicates(self):
        duplicate_owner_nodes = [
            node(
                "rust_symbol:duplicate:{}".format(index),
                "rust_symbol",
                "alpha beta gamma {}".format(index),
                "src/duplicate.rs",
            )
            for index in range(8)
        ]
        distinct_owner = node(
            "rust_symbol:distinct",
            "rust_symbol",
            "alpha beta",
            "src/distinct.rs",
        )
        graph = {
            "nodes": duplicate_owner_nodes + [distinct_owner],
            "edges": [],
        }

        rows = rank_seed_nodes(graph, ContextRequest("alpha beta gamma"))

        self.assertEqual(8, len(rows))
        self.assertIn(
            distinct_owner["id"],
            [row["node"]["id"] for row in rows],
            msg="one owner must not consume every bounded seed slot",
        )
        self.assertEqual(
            sorted((row["score"] for row in rows), reverse=True),
            [row["score"] for row in rows],
        )

    def test_unknown_explicit_seed_is_an_error_but_no_lexical_match_is_empty(self):
        with self.assertRaises(ContextInputError) as raised:
            rank_seed_nodes(
                self.graph,
                ContextRequest("anything", seed_selectors=("missing",)),
            )
        self.assertEqual("seed_not_found", raised.exception.code)
        self.assertEqual([], rank_seed_nodes(self.graph, ContextRequest("zzzz-no-match")))

    def test_stop_word_only_query_has_no_lexical_seed(self):
        stop_word_graph = {
            "nodes": [node("file:stop", "file", "the", "src/stop.rs")],
            "edges": [],
        }

        self.assertEqual([], rank_seed_nodes(stop_word_graph, ContextRequest("the")))

    def test_ambiguous_explicit_seed_preserves_query_error(self):
        ambiguous_graph = {
            "nodes": [
                node("file:a", "file", "duplicate", "src/a.rs"),
                node("file:b", "file", "duplicate", "src/b.rs"),
            ],
            "edges": [],
        }

        with self.assertRaises(AmbiguousSelector):
            rank_seed_nodes(
                ambiguous_graph,
                ContextRequest("anything", seed_selectors=("duplicate",)),
            )

    def test_path_hint_outranks_lexical_matches_and_untracked_path_is_invalid(self):
        request = ContextRequest(
            "readiness",
            paths=("crates/runtime/src/readiness.rs",),
        )
        rows = rank_seed_nodes(self.graph, request)

        self.assertEqual("file:readiness", rows[0]["node"]["id"])
        self.assertIn("explicit_path", rows[0]["reasons"])
        missing_path = "crates/missing/src/readiness.rs"
        with self.assertRaises(ContextInputError) as raised:
            rank_seed_nodes(
                self.graph,
                ContextRequest("anything", paths=(missing_path,)),
            )
        self.assertEqual("invalid_path", raised.exception.code)
        self.assertEqual(
            {"path": missing_path},
            raised.exception.details,
        )

    def test_test_source_symbols_cannot_displace_a_production_primary(self):
        production = node(
            "plan_evaluator:rsi",
            "plan_evaluator",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            {"plan": "rsi"},
        )
        tuning_test = node(
            "rust_symbol:tuning-test",
            "rust_symbol",
            "rsi_tuning_facts_omit_primitives_unused_by_rsi_plan",
            "apps/server/src/runtime/tuning_tests.rs",
        )
        fixture_symbol = node(
            "rust_symbol:fixture",
            "rust_symbol",
            "RsiEvaluator",
            "scripts/tests/code_graph/fixtures/repo/crates/demo/src/lineage_fixture.rs",
        )
        graph = {
            "nodes": [tuning_test, fixture_symbol, production],
            "edges": [],
        }

        rows = rank_seed_nodes(
            graph,
            ContextRequest("RSI plan evaluator facts and tests"),
        )

        self.assertEqual(production["id"], rows[0]["node"]["id"])
        self.assertEqual(
            sorted((row["score"] for row in rows), reverse=True),
            [row["score"] for row in rows],
        )
        rows_by_id = {row["node"]["id"]: row for row in rows}
        self.assertEqual(600, rows_by_id[production["id"]]["score"])
        self.assertEqual(580, rows_by_id[tuning_test["id"]]["score"])
        self.assertIn(
            "test_source:-160",
            rows_by_id[tuning_test["id"]]["reasons"],
        )

    def test_excluding_tests_removes_symbols_owned_by_test_sources(self):
        production = node(
            "plan_evaluator:rsi",
            "plan_evaluator",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
        )
        test_sources = [
            node(
                "rust_symbol:tuning-test",
                "rust_symbol",
                "rsi tuning tests",
                "apps/server/src/runtime/tuning_tests.rs",
            ),
            node(
                "rust_symbol:fixture",
                "rust_symbol",
                "rsi fixture",
                "scripts/tests/code_graph/fixtures/repo/crates/demo/src/lineage_fixture.rs",
            ),
        ]
        graph = {"nodes": test_sources + [production], "edges": []}

        rows = rank_seed_nodes(
            graph,
            ContextRequest("rsi", include_tests=False),
        )

        self.assertEqual([production["id"]], [row["node"]["id"] for row in rows])


class ContextExpansionTest(unittest.TestCase):
    def setUp(self):
        self.evaluator = node(
            "plan_evaluator:rsi", "plan_evaluator", "rsi evaluator", "src/rsi.rs"
        )
        self.consumer = node(
            "api_route:rsi", "api_route", "rsi consumer", "src/routes.rs"
        )
        self.test_node = node(
            "test:rsi", "test", "rsi evaluator test", "tests/rsi.rs"
        )
        self.signal = node(
            "signal_contract:rsi", "signal_contract", "rsi signal", "src/signal.rs"
        )
        self.graph = {
            "nodes": [self.test_node, self.signal, self.consumer, self.evaluator],
            "edges": [
                edge("impact:consumer", self.evaluator["id"], self.consumer["id"]),
                edge(
                    "impact:test", self.evaluator["id"], self.test_node["id"],
                    "inferred", "tested_by",
                ),
                lineage_edge(
                    "lineage:signal", "emits_signal", self.evaluator["id"],
                    self.signal["id"], plan="rsi",
                ),
            ],
        }

    def test_combines_impact_and_lineage_without_duplicate_nodes(self):
        result = retrieve_context(self.graph, ContextRequest("evaluator"))

        ids = [row["node"]["id"] for row in result["items"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("plan_evaluator:rsi", ids)
        self.assertIn("signal_contract:rsi", ids)
        self.assertTrue(result["relationships"])
        self.assertTrue(
            all({"score", "reasons", "depth", "path"} <= set(row)
                for row in result["items"])
        )

    def test_excluding_tests_removes_test_nodes_before_budgeting(self):
        result = retrieve_context(
            self.graph,
            ContextRequest("evaluator", include_tests=False),
        )

        self.assertFalse(
            any(row["node"]["kind"] == "test" for row in result["items"])
        )


class ContextRerankingTest(unittest.TestCase):
    def setUp(self):
        self.root = node(
            "rust_symbol:root", "rust_symbol", "rank seed", "src/root.rs"
        )
        self.exact = node(
            "api_route:exact", "api_route", "exact consumer", "src/exact.rs"
        )
        self.duplicate_owner = node(
            "rust_symbol:duplicate", "rust_symbol", "duplicate consumer", "src/exact.rs"
        )
        self.no_owner = node(
            "file:no-owner", "file", "ownerless consumer", ""
        )
        self.bridge = node(
            "file:bridge", "file", "inferred bridge", "src/bridge.rs"
        )
        self.inferred = node(
            "file:inferred", "file", "inferred consumer", "src/inferred.rs"
        )
        self.graph = {
            "nodes": [
                self.inferred,
                self.bridge,
                self.no_owner,
                self.duplicate_owner,
                self.exact,
                self.root,
            ],
            "edges": [
                edge("edge:cycle", self.exact["id"], self.root["id"]),
                edge("edge:inferred-target", self.bridge["id"], self.inferred["id"]),
                edge(
                    "edge:inferred-bridge", self.root["id"], self.bridge["id"],
                    "inferred",
                ),
                edge("edge:no-owner", self.root["id"], self.no_owner["id"]),
                edge("edge:duplicate", self.root["id"], self.duplicate_owner["id"]),
                edge("edge:exact", self.root["id"], self.exact["id"]),
            ],
        }

    def test_reranking_is_deterministic_and_exact_one_hop_outranks_inferred(self):
        request = ContextRequest("rank seed", max_depth=3, max_results=10)
        first = retrieve_context(self.graph, request)
        second = retrieve_context(
            {
                "nodes": list(reversed(self.graph["nodes"])),
                "edges": list(reversed(self.graph["edges"])),
            },
            request,
        )

        self.assertEqual(first, second)
        ids = [row["node"]["id"] for row in first["items"]]
        self.assertLess(ids.index(self.exact["id"]), ids.index(self.inferred["id"]))
        self.assertEqual(len(ids), len(set(ids)))

    def test_score_contributions_lock_distance_confidence_source_and_coverage(self):
        result = retrieve_context(
            self.graph,
            ContextRequest("rank seed", max_depth=3, max_results=10),
        )
        rows = {row["node"]["id"]: row for row in result["items"]}
        seed_score = 2420

        exact_expected = (
            0
            + seed_score // 10
            + max(0, 400 - 1 * 80)
            + 80
            + 90
            + 20
            - 0
        )
        no_owner_expected = (
            0
            + seed_score // 10
            + max(0, 400 - 1 * 80)
            + 80
            + 60
            + 0
            - 40
        )
        duplicate_expected = (
            0
            + seed_score // 10
            + max(0, 400 - 1 * 80)
            + 80
            + 80
            + 20
            - 30
        )

        self.assertEqual(exact_expected, rows[self.exact["id"]]["score"])
        self.assertEqual(no_owner_expected, rows[self.no_owner["id"]]["score"])
        self.assertEqual(
            duplicate_expected, rows[self.duplicate_owner["id"]]["score"]
        )
        self.assertEqual(
            sorted(rows[self.exact["id"]]["reasons"]),
            rows[self.exact["id"]]["reasons"],
        )
        self.assertIn("source:20", rows[self.exact["id"]]["reasons"])
        self.assertIn("source:0", rows[self.no_owner["id"]]["reasons"])
        self.assertIn("missing_owner:-40", rows[self.no_owner["id"]]["reasons"])
        self.assertIn(
            "duplicate_owner:-30", rows[self.duplicate_owner["id"]]["reasons"]
        )

    def test_cycles_terminate_and_global_result_bound_applies_after_reranking(self):
        result = retrieve_context(
            self.graph,
            ContextRequest("rank seed", max_depth=8, max_results=3),
        )

        self.assertLessEqual(len(result["items"]), 3)
        self.assertEqual(
            len({row["node"]["id"] for row in result["items"]}),
            len(result["items"]),
        )

    def test_exact_lineage_path_outranks_equally_useful_inferred_impact_path(self):
        source = node(
            "plan_evaluator:rsi", "plan_evaluator", "rsi evaluator", "src/rsi.rs"
        )
        lineage_target = node(
            "signal_contract:exact", "signal_contract", "exact signal", "src/signal.rs"
        )
        impact_target = node(
            "plan_evaluator:impact", "plan_evaluator", "impact evaluator", "src/impact.rs"
        )
        graph = {
            "nodes": [impact_target, lineage_target, source],
            "edges": [
                edge(
                    "impact:inferred", source["id"], impact_target["id"],
                    "inferred",
                ),
                lineage_edge(
                    "lineage:exact", "emits_signal", source["id"],
                    lineage_target["id"], plan="rsi",
                ),
            ],
        }

        result = retrieve_context(
            graph,
            ContextRequest("unmatched", seed_selectors=(source["id"],), max_depth=1),
        )
        rows = {row["node"]["id"]: row for row in result["items"]}
        ids = [row["node"]["id"] for row in result["items"]]

        self.assertIn("confidence:80", rows[lineage_target["id"]]["reasons"])
        self.assertEqual("exact", rows[lineage_target["id"]]["path"][0]["confidence"])
        self.assertLess(ids.index(lineage_target["id"]), ids.index(impact_target["id"]))
