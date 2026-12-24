import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import scripts.code_graph.extractors as extractors
from scripts.code_graph.model import Node, stable_id


SourceFragment = extractors.SourceFragment
extract_text = extractors.extract_text


class FragmentAssertions:
    def assertNode(self, fragment, **expected):
        matches = [
            node
            for node in fragment.nodes
            if all(getattr(node, key) == value for key, value in expected.items())
        ]
        self.assertTrue(matches, "missing node {!r} in {!r}".format(expected, fragment.nodes))
        return matches[0]

    def assertEdge(self, fragment, **expected):
        matches = [
            edge
            for edge in fragment.edges
            if all(getattr(edge, key) == value for key, value in expected.items())
        ]
        self.assertTrue(matches, "missing edge {!r} in {!r}".format(expected, fragment.edges))
        return matches[0]


class ExtractorContractTest(FragmentAssertions, unittest.TestCase):
    def test_empty_source_returns_an_empty_deterministic_fragment(self):
        fragment = extract_text("src/lib.rs", "")

        self.assertIsInstance(fragment, SourceFragment)
        self.assertEqual((), fragment.nodes)
        self.assertEqual((), fragment.edges)
        self.assertEqual((), fragment.warnings)
        self.assertEqual((), fragment.lineage_nodes)
        self.assertEqual((), fragment.lineage_relations)

    def test_source_fragment_keeps_three_argument_construction_compatible(self):
        fragment = SourceFragment((), (), ())

        self.assertEqual((), fragment.lineage_nodes)
        self.assertEqual((), fragment.lineage_relations)

    def test_rust_extraction_includes_sorted_lineage_observations_and_warnings(self):
        source = (
            "pub enum FactKind { Rsi, Atr }\n"
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Experimental }\n"
            "}\n"
        )

        fragment = extract_text("crates/analysis-plans/src/rsi.rs", source)

        self.assertEqual(
            [
                "analysis_domain::FactKind::Atr",
                "analysis_domain::FactKind::Rsi",
            ],
            [node.semantic_key for node in fragment.lineage_nodes],
        )
        self.assertEqual((), fragment.lineage_relations)
        self.assertEqual("unsupported_plan_evaluator", fragment.warnings[0].code)

    def test_lineage_scanner_preserves_evaluator_after_block_comment_delimiter_string(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { let _ = \"/*\"; PlanKind::Rsi }\n"
            "    fn evaluate(&self, snapshot: &CanonicalMarketSnapshot) "
            "-> Result<PlanEvaluation, PlanError> { unreachable!() }\n"
            "}\n"
        )

        fragment = extract_text("crates/analysis-plans/src/rsi.rs", source)

        self.assertEqual(
            ["analysis_plans::PlanKind::Rsi"],
            [node.semantic_key for node in fragment.lineage_nodes],
        )
        self.assertEqual(
            {"consumes_snapshot", "produces_evaluation"},
            {relation.kind for relation in fragment.lineage_relations},
        )
        self.assertEqual((), fragment.warnings)

    def test_lineage_scanner_preserves_evaluator_after_line_comment_delimiter_string(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { let _ = \"//\"; PlanKind::Rsi }\n"
            "    fn evaluate(&self, snapshot: &CanonicalMarketSnapshot) "
            "-> Result<PlanEvaluation, PlanError> { unreachable!() }\n"
            "}\n"
        )

        fragment = extract_text("crates/analysis-plans/src/rsi.rs", source)

        self.assertEqual(
            ["analysis_plans::PlanKind::Rsi"],
            [node.semantic_key for node in fragment.lineage_nodes],
        )
        self.assertEqual(
            {"consumes_snapshot", "produces_evaluation"},
            {relation.kind for relation in fragment.lineage_relations},
        )
        self.assertEqual((), fragment.warnings)

    def test_extract_file_reads_only_a_tracked_repository_relative_source(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        root = Path(temporary_directory.name) / "repo"
        shutil.copytree(Path(__file__).parent / "fixtures" / "repo", root)
        subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
        subprocess.run(
            ["git", "add", "web/src/app.js", "web/src/store.js"],
            cwd=str(root),
            check=True,
        )
        (root / ".env").write_text("SECRET=must-not-be-read\n", encoding="utf-8")

        fragment = extractors.extract_file(root, "web/src/app.js", ())

        self.assertNode(fragment, kind="javascript_module", label="web/src/app.js")
        with self.assertRaisesRegex(ValueError, "not tracked"):
            extractors.extract_file(root, ".env", ())

    def test_duplicate_relationships_are_deduplicated_with_sorted_evidence(self):
        first = extract_text(
            "apps/server/src/query.rs",
            "fn load() {\n"
            "    let first = \"SELECT id FROM parents\";\n"
            "    let second = \"SELECT id FROM parents\";\n"
            "}\n",
        )
        second = extract_text(
            "apps/server/src/query.rs",
            "fn load() {\n"
            "    let first = \"SELECT id FROM parents\";\n"
            "    let second = \"SELECT id FROM parents\";\n"
            "}\n",
        )

        reads = [edge for edge in first.edges if edge.kind == "reads_table"]
        self.assertEqual(1, len(reads))
        self.assertEqual([2, 3], [item.line for item in reads[0].evidence])
        self.assertEqual(first, second)


class CoreLanguageExtractorTest(FragmentAssertions, unittest.TestCase):
    def test_extracts_supported_top_level_rust_symbols_and_literal_axum_route(self):
        rust = extract_text(
            "apps/server/src/api.rs",
            "mod nested;\n"
            "use crate::state::AppState;\n"
            "pub struct Request;\n"
            "enum State { Ready }\n"
            "trait Handler {}\n"
            "type ResultAlias = ();\n"
            "const LIMIT: usize = 1;\n"
            "static ENABLED: bool = true;\n"
            "pub fn router() { Router::new().route(\"/api/v1/demo\", get(show)); }\n",
        )

        for label in (
            "nested",
            "Request",
            "State",
            "Handler",
            "ResultAlias",
            "LIMIT",
            "ENABLED",
            "router",
        ):
            self.assertNode(rust, kind="rust_symbol", label=label)
        self.assertNode(rust, kind="rust_module", label="apps/server/src/api.rs")
        self.assertNode(rust, kind="api_route", label="GET /api/v1/demo")
        route_edge = self.assertEdge(rust, kind="defines_route", confidence="exact")
        self.assertEqual("apps/server/src/api.rs", route_edge.evidence[0].path)
        self.assertEqual(9, route_edge.evidence[0].line)

    def test_static_rust_use_resolves_to_known_repository_file(self):
        target = Node(
            stable_id("file", "apps/server/src/state.rs"),
            "file",
            "apps/server/src/state.rs",
            "apps/server/src/state.rs",
            {},
        )

        fragment = extract_text(
            "apps/server/src/api.rs",
            "use crate::state::AppState;\n",
            (target,),
        )

        edge = self.assertEdge(fragment, kind="imports", confidence="exact")
        self.assertEqual(target.id, edge.target)
        self.assertEqual(1, edge.evidence[0].line)

    def test_static_rust_mod_resolves_to_known_repository_file(self):
        target = Node(
            stable_id("file", "apps/server/src/api/nested.rs"),
            "file",
            "apps/server/src/api/nested.rs",
            "apps/server/src/api/nested.rs",
            {},
        )

        fragment = extract_text(
            "apps/server/src/api.rs",
            "mod nested;\n",
            (target,),
        )

        edge = self.assertEdge(fragment, kind="imports", confidence="exact")
        self.assertEqual(target.id, edge.target)
        self.assertEqual(1, edge.evidence[0].line)

    def test_extracts_each_supported_axum_route_method(self):
        fragment = extract_text(
            "apps/server/src/api.rs",
            "pub fn router() {\n"
            "    Router::new()\n"
            "        .route(\"/get\", get(show))\n"
            "        .route(\"/post\", post(create))\n"
            "        .route(\"/put\", put(replace))\n"
            "        .route(\"/patch\", patch(update))\n"
            "        .route(\"/delete\", delete(remove));\n"
            "}\n",
        )

        labels = {node.label for node in fragment.nodes if node.kind == "api_route"}
        self.assertEqual(
            {"GET /get", "POST /post", "PUT /put", "PATCH /patch", "DELETE /delete"},
            labels,
        )
        route_edges = [edge for edge in fragment.edges if edge.kind == "defines_route"]
        self.assertEqual(5, len(route_edges))
        self.assertTrue(all(edge.confidence == "exact" for edge in route_edges))

    def test_extracts_static_javascript_imports_and_reexports(self):
        javascript = extract_text(
            "web/src/app.js",
            "import { createStore } from \"./store.js\";\n"
            "import \"./setup.js\";\n"
            "export { reset } from \"./reset.js\";\n"
            "export function start() {}\n",
        )

        self.assertNode(javascript, kind="javascript_module", label="web/src/app.js")
        edges = [edge for edge in javascript.edges if edge.kind == "imports"]
        self.assertEqual(3, len(edges))
        self.assertTrue(all(edge.confidence == "exact" for edge in edges))
        self.assertEqual([1, 2, 3], sorted(edge.evidence[0].line for edge in edges))

    def test_extracts_migration_tables_alter_tables_and_foreign_keys(self):
        sql = extract_text(
            "migrations/0001_demo.sql",
            "CREATE TABLE parents (id UUID PRIMARY KEY);\n"
            "CREATE TABLE children (id UUID PRIMARY KEY, parent_id UUID REFERENCES parents(id));\n"
            "ALTER TABLE children ADD COLUMN owner_id UUID REFERENCES parents(id);\n",
        )

        self.assertNode(sql, kind="migration", label="0001_demo.sql")
        self.assertNode(sql, kind="database_table", label="parents")
        self.assertNode(sql, kind="database_table", label="children")
        references = [edge for edge in sql.edges if edge.kind == "references"]
        self.assertEqual(1, len(references))
        self.assertEqual("exact", references[0].confidence)
        self.assertEqual([2, 3], [item.line for item in references[0].evidence])

    def test_comment_masking_preserves_literal_route_evidence_line(self):
        fragment = extract_text(
            "apps/server/src/api.rs",
            "// .route(dynamic_path, get(fake))\n"
            "pub fn router() {\n"
            "    Router::new().route(\"/health\", get(show));\n"
            "}\n",
        )

        route = self.assertEdge(fragment, kind="defines_route", confidence="exact")
        self.assertEqual(3, route.evidence[0].line)
        self.assertEqual((), fragment.warnings)

    def test_async_rust_function_with_safe_qualifiers_owns_its_route(self):
        fragment = extract_text(
            "apps/server/src/api.rs",
            "pub(crate) const fn version() -> u8 { 1 }\n"
            "pub(crate) async fn router() {\n"
            "    Router::new().route(\"/async\", get(show));\n"
            "}\n",
        )

        self.assertNode(fragment, kind="rust_symbol", label="version")
        router = self.assertNode(fragment, kind="rust_symbol", label="router")
        route = self.assertEdge(fragment, kind="defines_route", confidence="exact")
        self.assertEqual(router.id, route.source)
        self.assertEqual(3, route.evidence[0].line)

    def test_multiline_grouped_rust_use_expands_explicit_module_targets(self):
        state = Node(
            stable_id("file", "apps/server/src/state.rs"),
            "file",
            "apps/server/src/state.rs",
            "apps/server/src/state.rs",
            {},
        )
        dto = Node(
            stable_id("file", "apps/server/src/dto.rs"),
            "file",
            "apps/server/src/dto.rs",
            "apps/server/src/dto.rs",
            {},
        )

        fragment = extract_text(
            "apps/server/src/api.rs",
            "use crate::{\n"
            "    state::AppState,\n"
            "    dto::{ApiErrorDto, MarketDto},\n"
            "};\n",
            (dto, state),
        )

        imports = [edge for edge in fragment.edges if edge.kind == "imports"]
        self.assertEqual({state.id, dto.id}, {edge.target for edge in imports})
        lines_by_target = {
            edge.target: [item.line for item in edge.evidence]
            for edge in imports
        }
        self.assertEqual([2], lines_by_target[state.id])
        self.assertEqual([3], lines_by_target[dto.id])

    def test_super_import_from_named_nested_module_uses_module_directory(self):
        state = Node(
            stable_id("file", "crates/demo/src/api/state.rs"),
            "file",
            "crates/demo/src/api/state.rs",
            "crates/demo/src/api/state.rs",
            {},
        )

        fragment = extract_text(
            "crates/demo/src/api/routes.rs",
            "use super::state::AppState;\n",
            (state,),
        )

        edge = self.assertEdge(fragment, kind="imports", confidence="exact")
        self.assertEqual(state.id, edge.target)

    def test_multiline_javascript_declarations_ignore_from_text_in_const_string(self):
        fragment = extract_text(
            "web/src/app.js",
            "const ignored = \"from './fake.js'\";\n"
            "import {\n"
            "    createStore,\n"
            "} from \"./store.js\";\n"
            "export {\n"
            "    reset,\n"
            "} from \"./reset.js\";\n",
        )

        imports = [edge for edge in fragment.edges if edge.kind == "imports"]
        self.assertEqual(2, len(imports))
        self.assertEqual([2, 5], sorted(edge.evidence[0].line for edge in imports))
        fake_id = stable_id("file", "web/src/fake.js")
        self.assertNotIn(fake_id, {edge.target for edge in imports})

    def test_migration_ignores_schema_syntax_in_comments_and_strings(self):
        fragment = extract_text(
            "migrations/0002_masked.sql",
            "-- CREATE TABLE line_comment (id UUID);\n"
            "/* ALTER TABLE block_comment ADD COLUMN parent UUID "
            "REFERENCES ghost(id); */\n"
            "CREATE TABLE parents (id UUID PRIMARY KEY);\n"
            "CREATE TABLE children (\n"
            "    id UUID PRIMARY KEY,\n"
            "    note TEXT DEFAULT 'REFERENCES string_ghost(id)',\n"
            "    \"REFERENCES identifier_ghost(id)\" TEXT,\n"
            "    parent_id UUID REFERENCES parents(id)\n"
            ");\n",
        )

        labels = {node.label for node in fragment.nodes if node.kind == "database_table"}
        self.assertEqual({"parents", "children"}, labels)
        references = [edge for edge in fragment.edges if edge.kind == "references"]
        self.assertEqual(1, len(references))
        self.assertEqual(8, references[0].evidence[0].line)

    def test_production_javascript_exports_do_not_treat_method_from_as_reexport(self):
        fragment = extract_text(
            "web/src/app.js",
            "export function build() {\n"
            "    return source.from(\"./function-fake.js\");\n"
            "}\n"
            "export class Builder {\n"
            "    load() { return source.from(\"./class-fake.js\"); }\n"
            "}\n"
            "export const value = source.from(\"./const-fake.js\");\n",
        )

        self.assertNode(fragment, kind="javascript_module", label="web/src/app.js")
        self.assertFalse([edge for edge in fragment.edges if edge.kind == "imports"])

    def test_postgresql_masker_handles_nested_comments_and_string_forms(self):
        fragment = extract_text(
            "migrations/0003_postgres_masked.sql",
            "/* outer comment\n"
            "   /* CREATE TABLE nested_ghost (id UUID); */\n"
            "   ALTER TABLE outer_ghost ADD parent UUID REFERENCES comment_ghost(id);\n"
            "*/\n"
            "-- CREATE TABLE line_ghost (id UUID);\n"
            "CREATE TABLE parents (id UUID PRIMARY KEY);\n"
            "CREATE TABLE children (\n"
            "    id UUID PRIMARY KEY,\n"
            "    escaped TEXT DEFAULT E'it\\'s REFERENCES escaped_ghost(id)',\n"
            "    doubled TEXT DEFAULT 'it''s REFERENCES doubled_ghost(id)',\n"
            "    dollar TEXT DEFAULT $$REFERENCES dollar_ghost(id)$$,\n"
            "    parent_id UUID REFERENCES parents(id)\n"
            ");\n",
        )

        labels = {node.label for node in fragment.nodes if node.kind == "database_table"}
        self.assertEqual({"parents", "children"}, labels)
        references = [edge for edge in fragment.edges if edge.kind == "references"]
        self.assertEqual(1, len(references))
        self.assertEqual(12, references[0].evidence[0].line)


class DynamicConstructWarningTest(FragmentAssertions, unittest.TestCase):
    def test_dynamic_axum_route_warns_without_inventing_a_route(self):
        fragment = extract_text(
            "apps/server/src/api.rs",
            "pub fn router() {\n"
            "    Router::new().route(route_path, get(show));\n"
            "}\n",
        )

        self.assertFalse([node for node in fragment.nodes if node.kind == "api_route"])
        self.assertEqual(1, len(fragment.warnings))
        warning = fragment.warnings[0]
        self.assertEqual("dynamic_axum_route", warning.code)
        self.assertEqual("apps/server/src/api.rs", warning.path)
        self.assertEqual(2, warning.line)
        self.assertTrue(warning.detail)

    def test_dynamic_javascript_import_warns_without_inventing_an_import(self):
        fragment = extract_text(
            "web/src/app.js",
            "const moduleName = \"./store.js\";\n"
            "export async function start() {\n"
            "    return import(moduleName);\n"
            "}\n",
        )

        self.assertFalse([edge for edge in fragment.edges if edge.kind == "imports"])
        self.assertEqual(1, len(fragment.warnings))
        warning = fragment.warnings[0]
        self.assertEqual("dynamic_javascript_import", warning.code)
        self.assertEqual("web/src/app.js", warning.path)
        self.assertEqual(3, warning.line)

    def test_javascript_import_that_escapes_repository_is_rejected(self):
        fragment = extract_text(
            "web/src/app.js",
            "import value from \"../../../outside.js\";\n",
        )

        self.assertFalse(fragment.edges)
        self.assertEqual("module_path_outside_repository", fragment.warnings[0].code)
        self.assertEqual(1, fragment.warnings[0].line)

    def test_route_and_import_like_text_inside_strings_is_ignored(self):
        rust = extract_text(
            "apps/server/src/api.rs",
            "pub fn message() {\n"
            "    let text = r#\".route(dynamic_path, get(show))\"#;\n"
            "}\n",
        )
        javascript = extract_text(
            "web/src/app.js",
            "const text = `fixture text\n"
            "import value from \"./fake.js\";\n"
            "import(dynamicName);\n"
            "`;\n"
            "export function start() {}\n",
        )

        self.assertFalse([node for node in rust.nodes if node.kind == "api_route"])
        self.assertEqual((), rust.warnings)
        self.assertFalse([edge for edge in javascript.edges if edge.kind == "imports"])
        self.assertEqual((), javascript.warnings)

    def test_dynamic_import_inside_nested_template_interpolation_warns(self):
        fragment = extract_text(
            "web/src/app.js",
            "const message = `prefix ${condition\n"
            "    ? { load: import(moduleName) }\n"
            "    : null} suffix`;\n"
            "export function render() { return message; }\n",
        )

        self.assertEqual(1, len(fragment.warnings))
        warning = fragment.warnings[0]
        self.assertEqual("dynamic_javascript_import", warning.code)
        self.assertEqual(2, warning.line)

    def test_template_text_and_escaped_backtick_do_not_warn_as_dynamic_import(self):
        fragment = extract_text(
            "web/src/app.js",
            "const message = `literal import(fake) and escaped \\` import(other)`;\n"
            "export function render() { return message; }\n",
        )

        self.assertEqual((), fragment.warnings)
        self.assertFalse([edge for edge in fragment.edges if edge.kind == "imports"])


class SqlLiteralExtractorTest(FragmentAssertions, unittest.TestCase):
    def test_select_masks_quoted_data_and_comments_before_read_classification(self):
        fragment = extract_text(
            "apps/server/src/query.rs",
            "pub fn load() {\n"
            "    let query = r#\"SELECT 'FROM string_ghost' AS note FROM real "
            "-- JOIN comment_ghost\"#;\n"
            "}\n",
        )

        reads = [edge for edge in fragment.edges if edge.kind == "reads_table"]
        tables = {node.id: node.label for node in fragment.nodes if node.kind == "database_table"}
        self.assertEqual(["real"], [tables[edge.target] for edge in reads])
        self.assertEqual([2], [edge.evidence[0].line for edge in reads])

    def test_select_from_and_join_produce_inferred_reads_with_stable_lines(self):
        fragment = extract_text(
            "apps/server/src/query.rs",
            "pub fn load() {\n"
            "    let query = r#\"SELECT p.id\n"
            "FROM parents p\n"
            "JOIN children c ON c.parent_id = p.id\"#;\n"
            "}\n",
        )

        reads = [edge for edge in fragment.edges if edge.kind == "reads_table"]
        self.assertEqual(2, len(reads))
        self.assertTrue(all(edge.confidence == "inferred" for edge in reads))
        self.assertEqual([3, 4], sorted(edge.evidence[0].line for edge in reads))

    def test_insert_update_and_delete_produce_inferred_writes(self):
        fragment = extract_text(
            "apps/server/src/write.rs",
            "fn write() {\n"
            "    execute(\"INSERT INTO children (id) VALUES (1)\");\n"
            "    execute(\"UPDATE parents SET id = id\");\n"
            "    execute(\"DELETE FROM children WHERE id = 1\");\n"
            "}\n",
        )

        writes = [edge for edge in fragment.edges if edge.kind == "writes_table"]
        self.assertEqual(2, len(writes))
        self.assertTrue(all(edge.confidence == "inferred" for edge in writes))
        children = next(edge for edge in writes if len(edge.evidence) == 2)
        self.assertEqual([2, 4], [item.line for item in children.evidence])

    def test_delete_and_non_sql_from_text_do_not_produce_read_edges(self):
        fragment = extract_text(
            "apps/server/src/write.rs",
            "fn write() {\n"
            "    execute(\"DELETE FROM children WHERE id = 1\");\n"
            "    let message = \"load from parents later\";\n"
            "}\n",
        )

        self.assertFalse([edge for edge in fragment.edges if edge.kind == "reads_table"])

    def test_upsert_writes_only_the_leading_insert_target(self):
        fragment = extract_text(
            "crates/execution-storage/src/tracker_repository.rs",
            "async fn upsert() {\n"
            "    let query = \"INSERT INTO tracker_states (symbol, cursor) "
            "VALUES ($1, $2) ON CONFLICT (symbol) DO UPDATE SET cursor = EXCLUDED.cursor\";\n"
            "}\n",
        )

        writes = [edge for edge in fragment.edges if edge.kind == "writes_table"]
        self.assertEqual(1, len(writes))
        tables = {node.id: node.label for node in fragment.nodes if node.kind == "database_table"}
        self.assertEqual("tracker_states", tables[writes[0].target])


class TestAssociationExtractorTest(FragmentAssertions, unittest.TestCase):
    def test_explicit_test_import_produces_exact_tested_by_edge(self):
        production = Node(
            stable_id("file", "web/src/app.js"),
            "file",
            "web/src/app.js",
            "web/src/app.js",
            {},
        )

        fragment = extract_text(
            "web/tests/app.test.js",
            "import { start } from \"../src/app.js\";\nstart();\n",
            (production,),
        )

        test_node = self.assertNode(fragment, kind="test", label="web/tests/app.test.js")
        edge = self.assertEdge(fragment, kind="tested_by", confidence="exact")
        self.assertEqual(production.id, edge.source)
        self.assertEqual(test_node.id, edge.target)
        self.assertEqual(1, edge.evidence[0].line)

    def test_tested_by_is_not_emitted_for_a_missing_production_target(self):
        fragment = extract_text(
            "web/tests/missing.test.js",
            "import { missing } from \"../src/missing.js\";\n",
        )

        self.assertNode(fragment, kind="test", label="web/tests/missing.test.js")
        self.assertFalse([edge for edge in fragment.edges if edge.kind == "tested_by"])

    def test_filename_match_produces_only_inferred_test_association(self):
        production = Node(
            stable_id("file", "web/src/app.js"),
            "file",
            "web/src/app.js",
            "web/src/app.js",
            {},
        )

        fragment = extract_text(
            "web/src/app.test.js",
            "test(\"starts\", () => {});\n",
            (production,),
        )

        edge = self.assertEdge(fragment, kind="tested_by", confidence="inferred")
        self.assertEqual(production.id, edge.source)

    def test_supported_test_path_patterns_and_cfg_test_module_create_test_nodes(self):
        examples = (
            ("crates/demo/tests/api.rs", "fn works() {}\n"),
            ("crates/demo/src/api_test.rs", "fn works() {}\n"),
            ("tests/test_api.py", "def test_api():\n    pass\n"),
            ("web/src/app.test.js", "test(\"app\", () => {});\n"),
            (
                "crates/demo/src/lib.rs",
                "#[cfg(test)]\nmod tests {\n    fn works() {}\n}\n",
            ),
        )

        for path, content in examples:
            with self.subTest(path=path):
                fragment = extract_text(path, content)
                self.assertNode(fragment, kind="test", label=path)

    def test_embedded_cfg_test_module_links_existing_production_file(self):
        production = Node(
            stable_id("file", "crates/demo/src/lib.rs"),
            "file",
            "crates/demo/src/lib.rs",
            "crates/demo/src/lib.rs",
            {},
        )

        fragment = extract_text(
            "crates/demo/src/lib.rs",
            "pub fn production() {}\n"
            "#[cfg(test)]\n"
            "mod tests {\n"
            "    fn works() {}\n"
            "}\n",
            (production,),
        )

        test_node = self.assertNode(fragment, kind="test", label="crates/demo/src/lib.rs")
        edge = self.assertEdge(fragment, kind="tested_by", confidence="inferred")
        self.assertEqual(production.id, edge.source)
        self.assertEqual(test_node.id, edge.target)
        self.assertEqual(2, edge.evidence[0].line)

    def test_embedded_cfg_test_module_without_production_node_has_no_association(self):
        fragment = extract_text(
            "crates/demo/src/lib.rs",
            "#[cfg(test)]\nmod tests {}\n",
        )

        self.assertFalse([edge for edge in fragment.edges if edge.kind == "tested_by"])

    def test_embedded_cfg_test_module_requires_a_production_file_node(self):
        module = Node(
            stable_id("rust_module", "crates/demo/src/lib.rs"),
            "rust_module",
            "crates/demo/src/lib.rs",
            "crates/demo/src/lib.rs",
            {},
        )

        fragment = extract_text(
            "crates/demo/src/lib.rs",
            "#[cfg(test)]\nmod tests {}\n",
            (module,),
        )

        self.assertFalse([edge for edge in fragment.edges if edge.kind == "tested_by"])


class JavascriptResolutionExtractorTest(FragmentAssertions, unittest.TestCase):
    @staticmethod
    def _file(path):
        return Node(stable_id("file", path), "file", path, path, {})

    def test_unique_extensionless_resolution_is_inferred(self):
        store = self._file("web/src/store.js")

        fragment = extract_text(
            "web/src/app.js",
            "import { createStore } from \"./store\";\n",
            (store,),
        )

        edge = self.assertEdge(fragment, kind="imports", confidence="inferred")
        self.assertEqual(store.id, edge.target)

    def test_ambiguous_extensionless_resolution_warns_without_guessing(self):
        store_js = self._file("web/src/store.js")
        store_ts = self._file("web/src/store.ts")

        fragment = extract_text(
            "web/src/app.js",
            "import { createStore } from \"./store\";\n",
            (store_ts, store_js),
        )

        self.assertFalse([edge for edge in fragment.edges if edge.kind == "imports"])
        self.assertEqual(1, len(fragment.warnings))
        self.assertEqual("ambiguous_javascript_module", fragment.warnings[0].code)
        self.assertEqual(1, fragment.warnings[0].line)

    def test_unique_extensionless_index_resolution_is_inferred(self):
        store = self._file("web/src/store/index.js")

        fragment = extract_text(
            "web/src/app.js",
            "import { createStore } from \"./store\";\n",
            (store,),
        )

        edge = self.assertEdge(fragment, kind="imports", confidence="inferred")
        self.assertEqual(store.id, edge.target)


if __name__ == "__main__":
    unittest.main()
