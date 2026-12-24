import unittest

from scripts.code_graph.query import (
    AmbiguousSelector,
    InvalidLineageFilter,
    InvalidQueryLimit,
    NodeNotFound,
    explain_node,
    impact,
    lineage,
    resolve_node,
)


def node(node_id, kind, label, owner_file):
    return {
        "id": node_id,
        "kind": kind,
        "label": label,
        "ownerFile": owner_file,
        "attributes": {},
    }


def edge(edge_id, source, target, confidence="exact", line=1, kind="defines_route"):
    return {
        "id": edge_id,
        "kind": kind,
        "from": source,
        "to": target,
        "confidence": confidence,
        "evidence": [
            {"path": "src/graph.rs", "line": line, "detail": edge_id}
        ],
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


class QueryContractTest(unittest.TestCase):
    def setUp(self):
        self.source = node("file:source", "file", "source", "src/source.rs")
        self.exact = node("file:exact", "file", "exact", "src/exact.rs")
        self.inferred = node("file:inferred", "file", "inferred", "src/inferred.rs")
        self.shared = node("file:shared", "file", "shared", "src/shared.rs")
        self.test_node = node("test:source", "test", "source test", "tests/source.rs")
        self.graph = {
            "nodes": [
                self.test_node,
                self.shared,
                self.inferred,
                self.exact,
                self.source,
            ],
            "edges": [
                edge("edge:z-cycle", self.shared["id"], self.source["id"]),
                edge("edge:f-inferred", self.source["id"], self.inferred["id"], "inferred", 2),
                edge("edge:e-exact", self.source["id"], self.exact["id"], "exact", 1),
                edge("edge:exact-shared", self.exact["id"], self.shared["id"], "exact", 3),
                edge("edge:inferred-shared", self.inferred["id"], self.shared["id"], "exact", 4),
                edge("edge:tested", self.shared["id"], self.test_node["id"], "inferred", 5),
            ],
        }

    def test_resolve_precedence_is_id_then_owner_path_then_label(self):
        id_match = node("chosen", "file", "other", "src/other.rs")
        path_match = node("file:path", "file", "path-value", "path-value")
        label_match = node("file:label", "file", "only-label", "src/label.rs")
        graph = {"nodes": [label_match, path_match, id_match], "edges": []}

        self.assertEqual(id_match, resolve_node(graph, "chosen"))
        self.assertEqual(path_match, resolve_node(graph, "path-value"))
        self.assertEqual(label_match, resolve_node(graph, "only-label"))

    def test_ambiguous_owner_path_has_sorted_candidate_ids(self):
        graph = {
            "nodes": [
                node("rust_symbol:z", "rust_symbol", "z", "src/lib.rs"),
                node("file:a", "file", "a", "src/lib.rs"),
            ],
            "edges": [],
        }

        with self.assertRaises(AmbiguousSelector) as raised:
            resolve_node(graph, "src/lib.rs")

        self.assertEqual(["file:a", "rust_symbol:z"], raised.exception.candidates)

    def test_ambiguous_label_and_unknown_selector_are_explicit(self):
        graph = {
            "nodes": [
                node("file:b", "file", "duplicate", "src/b.rs"),
                node("file:a", "file", "duplicate", "src/a.rs"),
            ],
            "edges": [],
        }

        with self.assertRaises(AmbiguousSelector) as raised:
            resolve_node(graph, "duplicate")
        self.assertEqual(["file:a", "file:b"], raised.exception.candidates)
        with self.assertRaises(NodeNotFound):
            resolve_node(graph, "missing")

    def test_bounded_bfs_is_unique_orders_exact_first_and_marks_tests(self):
        result = impact(self.graph, self.source["id"], max_depth=3, max_results=100)

        self.assertEqual(
            len({row["node"]["id"] for row in result["results"]}),
            len(result["results"]),
        )
        self.assertEqual("exact", result["results"][0]["confidence"])
        self.assertTrue(any(row["verificationCandidate"] for row in result["results"]))
        self.assertLessEqual(max(row["depth"] for row in result["results"]), 3)
        self.assertEqual(
            ["file:exact", "file:inferred", "file:shared", "test:source"],
            [row["node"]["id"] for row in result["results"]],
        )

    def test_dependency_impact_reaches_consumer_only_in_semantic_direction(self):
        consumer = node("crate:consumer", "crate", "consumer", "crates/consumer/Cargo.toml")
        dependency = node("crate:dependency", "crate", "dependency", "crates/dependency/Cargo.toml")
        graph = {
            "nodes": [consumer, dependency],
            "edges": [
                edge(
                    "edge:dependency",
                    consumer["id"],
                    dependency["id"],
                    kind="depends_on",
                )
            ],
        }

        dependency_result = impact(graph, dependency["id"])
        consumer_result = impact(graph, consumer["id"])

        self.assertEqual([consumer["id"]], [row["node"]["id"] for row in dependency_result["results"]])
        self.assertEqual([], consumer_result["results"])
        self.assertEqual(
            "incoming", dependency_result["results"][0]["path"][0]["traversalDirection"]
        )

    def test_imported_file_reaches_consumer_and_its_verification_candidate(self):
        dependency = node("file:dependency", "file", "dependency", "src/dependency.rs")
        consumer = node("rust_module:consumer", "rust_module", "consumer", "src/consumer.rs")
        verification = node("test:consumer", "test", "consumer test", "tests/consumer.rs")
        graph = {
            "nodes": [dependency, consumer, verification],
            "edges": [
                edge("edge:imports", consumer["id"], dependency["id"], kind="imports"),
                edge("edge:tested", consumer["id"], verification["id"], kind="tested_by"),
            ],
        }

        result = impact(graph, dependency["id"])

        self.assertEqual(
            [consumer["id"], verification["id"]],
            [row["node"]["id"] for row in result["results"]],
        )
        self.assertTrue(result["results"][1]["verificationCandidate"])
        self.assertEqual(
            ["incoming", "outgoing"],
            [step["traversalDirection"] for step in result["results"][1]["path"]],
        )

    def test_containment_supports_file_owner_and_crate_contents(self):
        crate = node("crate:owner", "crate", "owner", "crates/owner/Cargo.toml")
        owned_file = node("file:owned", "file", "owned", "crates/owner/src/lib.rs")
        graph = {
            "nodes": [crate, owned_file],
            "edges": [edge("edge:contains", crate["id"], owned_file["id"], kind="contains")],
        }

        self.assertEqual(
            [crate["id"]],
            [row["node"]["id"] for row in impact(graph, owned_file["id"])["results"]],
        )
        self.assertEqual(
            [owned_file["id"]],
            [row["node"]["id"] for row in impact(graph, crate["id"])["results"]],
        )

    def test_shortest_path_is_retained_and_inferred_confidence_propagates(self):
        result = impact(self.graph, self.source["id"])
        rows = {row["node"]["id"]: row for row in result["results"]}

        self.assertEqual(2, rows["file:shared"]["depth"])
        self.assertEqual("exact", rows["file:shared"]["confidence"])
        self.assertEqual(
            ["edge:e-exact", "edge:exact-shared"],
            [item["id"] for item in rows["file:shared"]["path"]],
        )
        self.assertEqual("inferred", rows["file:inferred"]["confidence"])
        self.assertEqual("inferred", rows["test:source"]["confidence"])

    def test_equal_depth_path_choice_and_result_limit_are_deterministic(self):
        first = impact(self.graph, self.source["id"], max_depth=3, max_results=2)
        second = impact(
            {
                "nodes": list(reversed(self.graph["nodes"])),
                "edges": list(reversed(self.graph["edges"])),
            },
            self.source["id"],
            max_depth=3,
            max_results=2,
        )

        self.assertEqual(first, second)
        self.assertEqual(2, len(first["results"]))

    def test_cycle_terminates_and_zero_depth_returns_no_results(self):
        cycled = impact(self.graph, self.source["id"], max_depth=8)
        shallow = impact(self.graph, self.source["id"], max_depth=0)

        self.assertEqual(4, len(cycled["results"]))
        self.assertEqual([], shallow["results"])

    def test_defaults_and_hard_limits_are_enforced(self):
        result = impact(self.graph, self.source["id"])
        self.assertEqual(3, result["maxDepth"])
        self.assertEqual(100, result["maxResults"])

        for depth, results in ((9, 100), (-1, 100), (3, 1001), (3, 0)):
            with self.subTest(depth=depth, results=results):
                with self.assertRaises(InvalidQueryLimit):
                    impact(
                        self.graph,
                        self.source["id"],
                        max_depth=depth,
                        max_results=results,
                    )

    def test_explain_includes_sorted_incoming_outgoing_evidence(self):
        explanation = explain_node(self.graph, self.shared["id"])

        self.assertEqual(self.shared, explanation["node"])
        self.assertEqual(
            ["edge:exact-shared", "edge:inferred-shared"],
            [item["id"] for item in explanation["incomingEdges"]],
        )
        self.assertEqual(
            ["edge:tested", "edge:z-cycle"],
            [item["id"] for item in explanation["outgoingEdges"]],
        )
        self.assertTrue(
            all(
                item["evidence"]
                for item in explanation["incomingEdges"] + explanation["outgoingEdges"]
            )
        )

    def test_explain_requires_an_exact_node_id(self):
        with self.assertRaises(NodeNotFound):
            explain_node(self.graph, self.shared["ownerFile"])


class LineageQueryContractTest(unittest.TestCase):
    def setUp(self):
        self.candle = node("candle_contract:candle", "candle_contract", "Candle", "src/candle.rs")
        self.fact = node("fact_kind:rsi", "fact_kind", "RSI", "src/fact.rs")
        self.snapshot = node("market_snapshot:shared", "market_snapshot", "Shared", "src/snapshot.rs")
        self.rsi = node("plan_evaluator:rsi", "plan_evaluator", "RSI", "src/rsi.rs")
        self.ict = node("plan_evaluator:ict", "plan_evaluator", "ICT", "src/ict.rs")
        self.signal = node("signal_contract:rsi", "signal_contract", "RSI signal", "src/signal.rs")
        self.directive = node("directive_contract:rsi", "directive_contract", "RSI directive", "src/directive.rs")
        self.trade = node("virtual_trade_contract:backtest", "virtual_trade_contract", "Backtest trade", "src/trade.rs")
        self.graph = {
            "nodes": [
                self.trade, self.directive, self.signal, self.ict, self.rsi,
                self.snapshot, self.fact, self.candle,
            ],
            "edges": [
                lineage_edge("lineage:cycle", "manages_trade", self.trade["id"], self.snapshot["id"], "backtest"),
                lineage_edge("lineage:trade", "opens_trade", self.directive["id"], self.trade["id"], "backtest", "rsi"),
                lineage_edge("lineage:directive", "emits_directive", self.signal["id"], self.directive["id"]),
                lineage_edge("lineage:signal", "emits_signal", self.rsi["id"], self.signal["id"], "shared", "rsi"),
                lineage_edge("lineage:rsi", "consumes_snapshot", self.snapshot["id"], self.rsi["id"], "shared", "rsi"),
                lineage_edge("lineage:ict", "consumes_fact", self.fact["id"], self.ict["id"], "shared", "ict"),
                lineage_edge("lineage:snapshot", "included_in_snapshot", self.fact["id"], self.snapshot["id"]),
                lineage_edge("lineage:fact", "produces_fact", self.candle["id"], self.fact["id"], "live"),
            ],
        }

    def test_kind_label_selector_is_exact_and_ambiguous_candidates_are_sorted(self):
        duplicate = node("plan_evaluator:duplicate", "plan_evaluator", "RSI", "src/duplicate.rs")
        graph = {"nodes": [duplicate, self.rsi, self.ict], "edges": []}

        self.assertEqual(self.rsi, resolve_node(self.graph, "plan_evaluator:RSI"))
        with self.assertRaises(AmbiguousSelector) as raised:
            resolve_node(graph, "plan_evaluator:RSI")
        self.assertEqual(
            ["plan_evaluator:duplicate", "plan_evaluator:rsi"],
            raised.exception.candidates,
        )

    def test_lineage_traverses_downstream_upstream_and_both(self):
        downstream = lineage(self.graph, self.snapshot["id"], direction="downstream", max_depth=1)
        upstream = lineage(self.graph, self.snapshot["id"], direction="upstream", max_depth=1)
        both = lineage(self.graph, self.snapshot["id"], direction="both", max_depth=1)

        self.assertEqual([self.rsi["id"]], [row["node"]["id"] for row in downstream["results"]])
        self.assertEqual([self.fact["id"], self.trade["id"]], [row["node"]["id"] for row in upstream["results"]])
        self.assertEqual(
            [self.fact["id"], self.rsi["id"], self.trade["id"]],
            [row["node"]["id"] for row in both["results"]],
        )
        self.assertEqual(
            ["downstream"],
            [step["traversalDirection"] for step in downstream["results"][0]["path"]],
        )
        self.assertEqual(
            ["upstream"],
            [step["traversalDirection"] for step in upstream["results"][0]["path"]],
        )

    def test_context_filters_include_shared_and_only_the_requested_execution_context(self):
        source = node("candle_contract:context", "candle_contract", "Context", "src/context.rs")
        live = node("fact_kind:live", "fact_kind", "Live", "src/live.rs")
        shared = node("fact_kind:shared", "fact_kind", "Shared", "src/shared.rs")
        backtest = node("fact_kind:backtest", "fact_kind", "Backtest", "src/backtest.rs")
        graph = {
            "nodes": [source, live, shared, backtest],
            "edges": [
                lineage_edge("context:backtest", "produces_fact", source["id"], backtest["id"], "backtest"),
                lineage_edge("context:shared", "produces_fact", source["id"], shared["id"]),
                lineage_edge("context:live", "produces_fact", source["id"], live["id"], "live"),
            ],
        }

        live_result = lineage(graph, source["id"], direction="downstream", context="live")
        backtest_result = lineage(graph, source["id"], direction="downstream", context="backtest")
        all_result = lineage(graph, source["id"], direction="downstream")

        self.assertEqual(
            [live["id"], shared["id"]],
            [row["node"]["id"] for row in live_result["results"]],
        )
        self.assertEqual(
            [backtest["id"], shared["id"]],
            [row["node"]["id"] for row in backtest_result["results"]],
        )
        self.assertEqual(
            [backtest["id"], live["id"], shared["id"]],
            [row["node"]["id"] for row in all_result["results"]],
        )

    def test_plan_filter_rejects_other_tagged_edges_but_retains_untagged_shared_continuation(self):
        result = lineage(
            self.graph,
            self.candle["id"],
            direction="downstream",
            plan="rsi",
            max_depth=5,
        )

        self.assertEqual(
            [self.fact["id"], self.snapshot["id"], self.rsi["id"], self.signal["id"], self.directive["id"]],
            [row["node"]["id"] for row in result["results"]],
        )
        self.assertNotIn(self.ict["id"], [row["node"]["id"] for row in result["results"]])
        self.assertEqual({"live", "shared"}, set(result["results"][-1]["executionContexts"]))

    def test_lineage_is_bounded_unique_and_deterministic_with_cycles(self):
        first = lineage(self.graph, self.candle["id"], max_depth=8, max_results=3)
        second = lineage(
            {"nodes": list(reversed(self.graph["nodes"])), "edges": list(reversed(self.graph["edges"]))},
            self.candle["id"],
            max_depth=8,
            max_results=3,
        )
        depth_zero = lineage(self.graph, self.candle["id"], max_depth=0)

        self.assertEqual(first, second)
        self.assertEqual(3, len(first["results"]))
        self.assertEqual(
            len({row["node"]["id"] for row in first["results"]}),
            len(first["results"]),
        )
        self.assertEqual([], depth_zero["results"])

    def test_lineage_retains_the_deterministic_shortest_path(self):
        source = node("candle_contract:source", "candle_contract", "Source", "src/source.rs")
        middle = node("fact_kind:middle", "fact_kind", "Middle", "src/middle.rs")
        target = node("signal_contract:target", "signal_contract", "Target", "src/target.rs")
        graph = {
            "nodes": [target, middle, source],
            "edges": [
                lineage_edge("path:second", "emits_signal", middle["id"], target["id"]),
                lineage_edge("path:direct", "emits_signal", source["id"], target["id"]),
                lineage_edge("path:first", "produces_fact", source["id"], middle["id"]),
            ],
        }

        rows = {
            row["node"]["id"]: row
            for row in lineage(graph, source["id"], direction="downstream")["results"]
        }

        self.assertEqual(1, rows[target["id"]]["depth"])
        self.assertEqual(["path:direct"], [step["id"] for step in rows[target["id"]]["path"]])

    def test_lineage_rejects_inferred_edges_even_when_the_kind_is_allowlisted(self):
        inferred = lineage_edge(
            "lineage:inferred", "produces_fact", self.candle["id"], self.fact["id"]
        )
        inferred["confidence"] = "inferred"
        graph = {"nodes": [self.candle, self.fact], "edges": [inferred]}

        result = lineage(graph, self.candle["id"], direction="downstream")

        self.assertEqual([], result["results"])

    def test_lineage_rejects_allowlisted_edges_outside_the_trading_lineage_layer(self):
        wrong_layer = lineage_edge(
            "lineage:wrong-layer", "produces_fact", self.candle["id"], self.fact["id"]
        )
        wrong_layer["attributes"]["layer"] = "repository"
        graph = {"nodes": [self.candle, self.fact], "edges": [wrong_layer]}

        result = lineage(graph, self.candle["id"], direction="downstream")

        self.assertEqual([], result["results"])

    def test_lineage_default_compacts_evidence_and_explain_preserves_typed_evidence(self):
        compact = lineage(self.graph, self.candle["id"], direction="downstream")
        explained = lineage(
            self.graph, self.candle["id"], direction="downstream", explain=True
        )

        self.assertEqual(4, compact["maxDepth"])
        self.assertNotIn("evidence", compact["results"][0]["path"][0])
        self.assertEqual(
            {
                "id", "kind", "from", "to", "executionContext", "traversalDirection",
            },
            set(compact["results"][0]["path"][0]),
        )
        self.assertEqual("structural", explained["results"][0]["path"][0]["evidence"][0]["evidenceKind"])

    def test_lineage_rejects_invalid_filters_and_hard_limits(self):
        for kwargs in (
            {"direction": "sideways"},
            {"context": "paper"},
            {"plan": "macd"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InvalidLineageFilter):
                    lineage(self.graph, self.candle["id"], **kwargs)
        for kwargs in ({"max_depth": 9}, {"max_results": 1001}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InvalidQueryLimit):
                    lineage(self.graph, self.candle["id"], **kwargs)


if __name__ == "__main__":
    unittest.main()
