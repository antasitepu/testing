import unittest
from dataclasses import replace

from scripts.code_graph.model import (
    Edge,
    Evidence,
    Graph,
    GraphValidationError,
    Node,
    stable_id,
)


def lineage_node(kind, label, semantic_key, owner_file):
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


class GraphModelTest(unittest.TestCase):
    def test_stable_id_is_portable_and_deterministic(self):
        first = stable_id("file", "apps/server/src/main.rs")
        second = stable_id("file", "apps/server/src/main.rs")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("file:"))
        home_prefix = "/" + "Users/"
        self.assertNotIn(home_prefix, first)

    def test_document_sorting_and_content_hash_ignore_generated_time(self):
        file_node = Node(
            id=stable_id("file", "src/lib.rs"),
            kind="file",
            label="src/lib.rs",
            owner_file="src/lib.rs",
            attributes={},
        )
        crate_node = Node(
            id=stable_id("crate", "Cargo.toml", "demo"),
            kind="crate",
            label="demo",
            owner_file="Cargo.toml",
            attributes={"manifestPath": "Cargo.toml"},
        )
        edge = Edge(
            id=stable_id("edge", "contains", crate_node.id, file_node.id),
            kind="contains",
            source=crate_node.id,
            target=file_node.id,
            confidence="exact",
            evidence=(Evidence(path="Cargo.toml", line=1, detail="workspace target"),),
        )
        graph = Graph(nodes=[file_node, crate_node], edges=[edge], warnings=[])
        first = graph.to_document(source_commit="abc", generated_at="2026-07-21T00:00:00Z")
        second = graph.to_document(source_commit="abc", generated_at="2026-07-21T01:00:00Z")
        self.assertEqual(first["contentHash"], second["contentHash"])
        self.assertEqual(sorted([crate_node.id, file_node.id]), [row["id"] for row in first["nodes"]])

    def test_validation_rejects_dangling_edge(self):
        edge = Edge(
            id=stable_id("edge", "imports", "missing-a", "missing-b"),
            kind="imports",
            source="missing-a",
            target="missing-b",
            confidence="exact",
            evidence=(Evidence(path="src/lib.rs", line=1, detail="use declaration"),),
        )
        with self.assertRaisesRegex(GraphValidationError, "missing endpoint"):
            Graph(nodes=[], edges=[edge], warnings=[]).validate()

    def test_validation_rejects_absolute_owner_path(self):
        graph = Graph(
            nodes=[Node("file:bad", "file", "bad", "/tmp/bad.rs", {})],
            edges=[],
            warnings=[],
        )
        with self.assertRaisesRegex(GraphValidationError, "repository-relative"):
            graph.validate()

    def test_validation_rejects_non_posix_or_drive_relative_owner_path(self):
        for path in ("src\\lib.rs", "C:notes.rs"):
            with self.subTest(path=path):
                graph = Graph(
                    nodes=[Node("file:bad", "file", "bad", path, {})],
                    edges=[],
                    warnings=[],
                )
                with self.assertRaisesRegex(GraphValidationError, "repository-relative"):
                    graph.validate()

    def test_validation_rejects_non_posix_or_drive_relative_evidence_path(self):
        source = Node(stable_id("file", "src/lib.rs"), "file", "source", "src/lib.rs", {})
        target = Node(stable_id("file", "src/main.rs"), "file", "target", "src/main.rs", {})
        for path in ("src\\lib.rs", "C:notes.rs"):
            with self.subTest(path=path):
                edge = Edge(
                    "edge:imports",
                    "imports",
                    source.id,
                    target.id,
                    "exact",
                    (Evidence(path, 1, "use declaration"),),
                )
                graph = Graph([source, target], [edge], [])
                with self.assertRaisesRegex(GraphValidationError, "repository-relative"):
                    graph.validate()

    def test_validation_rejects_noncanonical_owner_path(self):
        for path in (".", "./src/lib.rs", "src//lib.rs", "src/./lib.rs"):
            with self.subTest(path=path):
                graph = Graph(
                    nodes=[Node("file:bad", "file", "bad", path, {})],
                    edges=[],
                    warnings=[],
                )
                with self.assertRaisesRegex(GraphValidationError, "repository-relative"):
                    graph.validate()

    def test_validation_rejects_noncanonical_evidence_path(self):
        source = Node(stable_id("file", "src/lib.rs"), "file", "source", "src/lib.rs", {})
        target = Node(stable_id("file", "src/main.rs"), "file", "target", "src/main.rs", {})
        for path in (".", "./src/lib.rs", "src//lib.rs", "src/./lib.rs"):
            with self.subTest(path=path):
                edge = Edge(
                    "edge:imports",
                    "imports",
                    source.id,
                    target.id,
                    "exact",
                    (Evidence(path, 1, "use declaration"),),
                )
                graph = Graph([source, target], [edge], [])
                with self.assertRaisesRegex(GraphValidationError, "repository-relative"):
                    graph.validate()

    def test_document_round_trips_graph_fixture(self):
        file_node = Node(
            stable_id("file", "src/lib.rs"),
            "file",
            "src/lib.rs",
            "src/lib.rs",
            {},
        )
        crate_node = Node(
            stable_id("crate", "Cargo.toml", "demo"),
            "crate",
            "demo",
            "Cargo.toml",
            {"manifestPath": "Cargo.toml"},
        )
        edge = Edge(
            stable_id("edge", "contains", crate_node.id, file_node.id),
            "contains",
            crate_node.id,
            file_node.id,
            "exact",
            (Evidence("Cargo.toml", 1, "workspace target"),),
        )
        graph = Graph([file_node, crate_node], [edge], ["generated from manifest"])

        restored = Graph.from_document(
            graph.to_document("abc", "2026-07-21T00:00:00Z")
        )

        self.assertEqual(graph, restored)

    def test_validation_rejects_duplicate_node_id(self):
        node = Node(
            stable_id("file", "src/lib.rs"),
            "file",
            "src/lib.rs",
            "src/lib.rs",
            {},
        )
        graph = Graph([node, node], [], [])

        with self.assertRaisesRegex(GraphValidationError, "duplicate node id"):
            graph.validate()

    def test_validation_rejects_noncanonical_stable_ids(self):
        bad_node = Node("file:not-a-stable-hash", "file", "bad", "src/lib.rs", {})
        with self.assertRaisesRegex(GraphValidationError, "stable id"):
            Graph([bad_node], [], []).validate()

        source = Node(stable_id("file", "src/lib.rs"), "file", "source", "src/lib.rs", {})
        target = Node(stable_id("file", "src/main.rs"), "file", "target", "src/main.rs", {})
        bad_edge = Edge(
            "imports:not-an-edge-id",
            "imports",
            source.id,
            target.id,
            "exact",
            (Evidence("src/lib.rs", 1, "use declaration"),),
        )
        with self.assertRaisesRegex(GraphValidationError, "stable id"):
            Graph([source, target], [bad_edge], []).validate()

    def test_validation_rejects_correctly_shaped_but_wrong_node_digest(self):
        bad_node = Node("file:" + "0" * 20, "file", "src/lib.rs", "src/lib.rs", {})

        with self.assertRaisesRegex(GraphValidationError, "canonical stable id"):
            Graph([bad_node], [], []).validate()

    def test_validation_rejects_correctly_shaped_but_wrong_edge_digest(self):
        source = Node(stable_id("file", "src/lib.rs"), "file", "source", "src/lib.rs", {})
        target = Node(stable_id("file", "src/main.rs"), "file", "target", "src/main.rs", {})
        bad_edge = Edge(
            "edge:" + "0" * 20,
            "imports",
            source.id,
            target.id,
            "exact",
            (Evidence("src/lib.rs", 1, "use declaration"),),
        )

        with self.assertRaisesRegex(GraphValidationError, "canonical stable id"):
            Graph([source, target], [bad_edge], []).validate()

    def test_every_phase_one_node_kind_round_trips_with_canonical_identity(self):
        nodes = [
            Node(stable_id("file", "src/lib.rs"), "file", "src/lib.rs", "src/lib.rs", {}),
            Node(
                stable_id("crate", "Cargo.toml", "demo"),
                "crate",
                "demo",
                "Cargo.toml",
                {"manifestPath": "Cargo.toml"},
            ),
            Node(stable_id("rust_module", "src/lib.rs"), "rust_module", "src/lib.rs", "src/lib.rs", {}),
            Node(stable_id("rust_symbol", "src/lib.rs", "run"), "rust_symbol", "run", "src/lib.rs", {}),
            Node(stable_id("javascript_module", "web/app.js"), "javascript_module", "web/app.js", "web/app.js", {}),
            Node(
                stable_id("api_route", "src/api.rs", "GET", "/health"),
                "api_route",
                "GET /health",
                "src/api.rs",
                {"handler": "health", "method": "GET", "path": "/health"},
            ),
            Node(stable_id("database_table", "users"), "database_table", "users", "migrations/1.sql", {}),
            Node(stable_id("migration", "migrations/1.sql"), "migration", "1.sql", "migrations/1.sql", {}),
            Node(stable_id("test", "tests/api.rs"), "test", "tests/api.rs", "tests/api.rs", {}),
        ]
        edges = [
            Edge(
                stable_id("edge", "contains", nodes[1].id, nodes[0].id),
                "contains",
                nodes[1].id,
                nodes[0].id,
                "exact",
                (Evidence("Cargo.toml", 1, "workspace target"),),
            )
        ]
        before = {node.kind + ":" + node.label: node.id for node in nodes}
        document = Graph(nodes, edges, []).to_document("abc", "2026-07-22T00:00:00Z")

        restored = Graph.from_document(document)

        self.assertEqual(before, {node.kind + ":" + node.label: node.id for node in restored.nodes})
        self.assertEqual({edge.id for edge in edges}, {edge.id for edge in restored.edges})

    def test_every_lineage_node_kind_round_trips_with_canonical_identity(self):
        rows = (
            ("candle_contract", "Candle", "market_domain::Candle"),
            ("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi"),
            ("market_snapshot", "CanonicalMarketSnapshot", "analysis_domain::CanonicalMarketSnapshot"),
            ("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi"),
            ("evaluation_contract", "PlanEvaluation", "analysis_plans::PlanEvaluation"),
            ("signal_contract", "SignalDefinition", "analysis_domain::SignalDefinition"),
            ("directive_contract", "ManagementDirective", "analysis_domain::ManagementDirective"),
            ("virtual_trade_contract", "VirtualTrade", "execution_domain::VirtualTrade"),
        )
        nodes = [lineage_node(kind, label, key, "src/domain.rs") for kind, label, key in rows]

        restored = Graph.from_document(
            Graph(nodes, [], []).to_document("abc", "2026-07-22T00:00:00Z")
        )

        self.assertEqual(tuple(sorted(nodes, key=lambda item: item.id)), restored.nodes)

    def test_lineage_edge_requires_exact_context_and_typed_evidence(self):
        source = lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        edge = Edge(
            stable_id("edge", "consumes_fact", source.id, target.id),
            "consumes_fact",
            source.id,
            target.id,
            "exact",
            (Evidence("plans/rsi.rs", 12, "FactKind::Rsi", "literal"),),
            {"executionContext": "shared", "layer": "trading_lineage", "plan": "rsi"},
        )

        Graph([source, target], [edge], []).validate()
        for invalid in (
            replace(edge, confidence="inferred"),
            replace(edge, attributes={"executionContext": "invalid", "layer": "trading_lineage"}),
            replace(edge, evidence=(Evidence("plans/rsi.rs", 12, "FactKind::Rsi"),)),
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(GraphValidationError):
                    Graph([source, target], [invalid], []).validate()

    def test_validation_rejects_invalid_evidence_line_and_detail(self):
        source = lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        edge = Edge(
            stable_id("edge", "consumes_fact", source.id, target.id),
            "consumes_fact",
            source.id,
            target.id,
            "exact",
            (Evidence("plans/rsi.rs", 12, "FactKind::Rsi", "literal"),),
            {"executionContext": "shared", "layer": "trading_lineage", "plan": "rsi"},
        )

        for invalid_line in (-7, 0, True, 1.0, "1"):
            with self.subTest(line=invalid_line):
                invalid = replace(
                    edge,
                    evidence=(
                        Evidence(
                            "plans/rsi.rs",
                            invalid_line,
                            "FactKind::Rsi",
                            "literal",
                        ),
                    ),
                )
                with self.assertRaisesRegex(GraphValidationError, "evidence line"):
                    Graph([source, target], [invalid], []).validate()

        for invalid_detail in ("", None, 7):
            with self.subTest(detail=invalid_detail):
                invalid = replace(
                    edge,
                    evidence=(
                        Evidence(
                            "plans/rsi.rs",
                            12,
                            invalid_detail,
                            "literal",
                        ),
                    ),
                )
                with self.assertRaisesRegex(GraphValidationError, "evidence detail"):
                    Graph([source, target], [invalid], []).validate()

    def test_lineage_edge_requires_an_allowed_kind(self):
        source = lineage_node("fact_kind", "Rsi", "analysis_domain::FactKind::Rsi", "domain/fact.rs")
        target = lineage_node("plan_evaluator", "RSI", "analysis_plans::PlanKind::Rsi", "plans/rsi.rs")
        edge = Edge(
            stable_id("edge", "future_lineage", source.id, target.id),
            "future_lineage",
            source.id,
            target.id,
            "exact",
            (Evidence("plans/rsi.rs", 12, "FactKind::Rsi", "literal"),),
            {"executionContext": "shared", "layer": "trading_lineage"},
        )

        with self.assertRaisesRegex(GraphValidationError, "unsupported lineage edge kind"):
            Graph([source, target], [edge], []).validate()

    def test_validation_rejects_unsupported_kind_and_missing_identity_attribute(self):
        unsupported = Node(
            stable_id("future_kind", "src/lib.rs"),
            "future_kind",
            "future",
            "src/lib.rs",
            {},
        )
        with self.assertRaisesRegex(GraphValidationError, "unsupported node kind"):
            Graph([unsupported], [], []).validate()

        malformed_route = Node(
            stable_id("api_route", "src/api.rs", "GET", "/health"),
            "api_route",
            "GET /health",
            "src/api.rs",
            {"path": "/health"},
        )
        with self.assertRaisesRegex(GraphValidationError, "required attribute: method"):
            Graph([malformed_route], [], []).validate()

    def test_from_document_normalizes_missing_fields_to_graph_validation_error(self):
        node = Node(stable_id("file", "src/lib.rs"), "file", "src/lib.rs", "src/lib.rs", {})
        document = Graph([node], [], []).to_document(
            "abc", "2026-07-22T00:00:00Z"
        )
        del document["nodes"][0]["ownerFile"]

        with self.assertRaisesRegex(GraphValidationError, "ownerFile"):
            Graph.from_document(document)

    def test_from_document_normalizes_invalid_collections_to_graph_validation_error(self):
        node = Node(stable_id("file", "src/lib.rs"), "file", "src/lib.rs", "src/lib.rs", {})
        document = Graph([node], [], []).to_document(
            "abc", "2026-07-22T00:00:00Z"
        )
        document["nodes"] = None

        with self.assertRaisesRegex(GraphValidationError, "nodes.*array"):
            Graph.from_document(document)

    def test_from_document_identifies_invalid_row_location(self):
        node = Node(stable_id("file", "src/lib.rs"), "file", "src/lib.rs", "src/lib.rs", {})
        document = Graph([node], [], []).to_document(
            "abc", "2026-07-22T00:00:00Z"
        )
        document["nodes"] = ["not-an-object"]

        with self.assertRaisesRegex(GraphValidationError, r"nodes\[0\].*object"):
            Graph.from_document(document)

    def test_edge_rejects_non_mapping_attributes_as_graph_validation_error(self):
        with self.assertRaisesRegex(GraphValidationError, "edge attributes.*object"):
            Edge(
                stable_id("edge", "imports", "source", "target"),
                "imports",
                "source",
                "target",
                "exact",
                (Evidence("src/lib.rs", 1, "use declaration"),),
                "bad",
            )

    def test_validation_rejects_edges_without_evidence(self):
        source = Node(stable_id("file", "src/lib.rs"), "file", "source", "src/lib.rs", {})
        target = Node(stable_id("file", "src/main.rs"), "file", "target", "src/main.rs", {})
        edge = Edge(
            stable_id("edge", "imports", source.id, target.id),
            "imports",
            source.id,
            target.id,
            "exact",
            (),
        )

        with self.assertRaisesRegex(GraphValidationError, "evidence"):
            Graph([source, target], [edge], []).validate()


if __name__ == "__main__":
    unittest.main()
