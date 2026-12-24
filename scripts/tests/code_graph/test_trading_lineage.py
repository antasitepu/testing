import unittest

from scripts.code_graph.model import Node, stable_id
from scripts.code_graph.trading_lineage import (
    LineageNodeObservation,
    LineageRelationObservation,
    resolve_trading_lineage,
    scan_trading_lineage,
)


class TradingLineageResolverTest(unittest.TestCase):
    def _observation(self, kind, key, label, owner, symbol, line=1):
        return LineageNodeObservation(
            kind,
            key,
            label,
            owner,
            symbol,
            line,
            "{} declaration".format(symbol),
        )

    def _relation(
        self,
        kind,
        source_kind,
        source_key,
        target_kind,
        target_key,
        context="shared",
        path="crates/demo/src/flow.rs",
        line=10,
        detail="structural flow",
        evidence_kind="structural",
        plan="",
    ):
        return LineageRelationObservation(
            kind,
            source_kind,
            source_key,
            target_kind,
            target_key,
            context,
            path,
            line,
            detail,
            evidence_kind,
            plan,
        )

    def _rust_symbol(self, observation):
        return Node(
            stable_id("rust_symbol", observation.owner_file, observation.symbol),
            "rust_symbol",
            observation.symbol,
            observation.owner_file,
            {"symbolKind": "struct"},
        )

    def test_resolves_canonical_nodes_and_exact_typed_edges(self):
        fact = self._observation(
            "fact_kind",
            "analysis_domain::FactKind::Rsi",
            "Rsi",
            "crates/analysis-domain/src/fact.rs",
            "FactKind",
        )
        snapshot = self._observation(
            "market_snapshot",
            "analysis_domain::CanonicalMarketSnapshot",
            "CanonicalMarketSnapshot",
            "crates/analysis-domain/src/snapshot.rs",
            "CanonicalMarketSnapshot",
        )
        evaluator = self._observation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            "RsiEvaluator",
        )
        relations = (
            self._relation(
                "included_in_snapshot",
                "fact_kind",
                "analysis_domain::FactKind::*",
                "market_snapshot",
                snapshot.semantic_key,
            ),
            self._relation(
                "consumes_snapshot",
                "market_snapshot",
                snapshot.semantic_key,
                "plan_evaluator",
                evaluator.semantic_key,
                detail="CanonicalMarketSnapshot evaluator input",
            ),
            self._relation(
                "consumes_fact",
                "fact_kind",
                fact.semantic_key,
                "plan_evaluator",
                evaluator.semantic_key,
                detail="FactKind::Rsi",
                evidence_kind="literal",
                plan="rsi",
            ),
        )

        resolution = resolve_trading_lineage(
            tuple(self._rust_symbol(item) for item in (fact, snapshot, evaluator)),
            (fact, snapshot, evaluator),
            relations,
        )

        self.assertEqual(
            {"fact_kind", "market_snapshot", "plan_evaluator"},
            {node.kind for node in resolution.nodes},
        )
        self.assertTrue(all(edge.confidence == "exact" for edge in resolution.edges))
        self.assertTrue(
            all(edge.attributes["layer"] == "trading_lineage" for edge in resolution.edges)
        )
        self.assertTrue(
            all(
                item.evidence_kind in {"literal", "structural"}
                for edge in resolution.edges
                for item in edge.evidence
            )
        )
        evaluator_node = next(
            node for node in resolution.nodes if node.kind == "plan_evaluator"
        )
        self.assertEqual("rsi", evaluator_node.attributes["plan"])

    def test_expands_snapshot_wildcard_to_every_declared_fact_kind(self):
        facts = tuple(
            self._observation(
                "fact_kind",
                "analysis_domain::FactKind::{}".format(label),
                label,
                "crates/analysis-domain/src/fact.rs",
                "FactKind",
            )
            for label in ("Atr", "Rsi")
        )
        snapshot = self._observation(
            "market_snapshot",
            "analysis_domain::CanonicalMarketSnapshot",
            "CanonicalMarketSnapshot",
            "crates/analysis-domain/src/snapshot.rs",
            "CanonicalMarketSnapshot",
        )
        relation = self._relation(
            "included_in_snapshot",
            "fact_kind",
            "analysis_domain::FactKind::*",
            "market_snapshot",
            snapshot.semantic_key,
        )

        resolution = resolve_trading_lineage(
            tuple(self._rust_symbol(item) for item in facts + (snapshot,)),
            facts + (snapshot,),
            (relation,),
        )

        included = [
            edge for edge in resolution.edges if edge.kind == "included_in_snapshot"
        ]
        self.assertEqual(2, len(included))
        self.assertEqual(
            {stable_id("fact_kind", item.semantic_key) for item in facts},
            {edge.source for edge in included},
        )

    def test_connects_each_domain_node_to_its_exact_rust_symbol(self):
        observations = (
            self._observation(
                "fact_kind",
                "analysis_domain::FactKind::Rsi",
                "Rsi",
                "crates/analysis-domain/src/fact.rs",
                "FactKind",
            ),
            self._observation(
                "market_snapshot",
                "analysis_domain::CanonicalMarketSnapshot",
                "CanonicalMarketSnapshot",
                "crates/analysis-domain/src/snapshot.rs",
                "CanonicalMarketSnapshot",
            ),
        )
        base_nodes = tuple(self._rust_symbol(item) for item in observations)

        resolution = resolve_trading_lineage(base_nodes, observations, ())

        implemented = [edge for edge in resolution.edges if edge.kind == "implemented_by"]
        self.assertEqual(2, len(implemented))
        self.assertEqual({node.id for node in base_nodes}, {edge.target for edge in implemented})

    def test_persistence_requires_an_existing_database_table(self):
        candle = self._observation(
            "candle_contract",
            "market_domain::Candle",
            "Candle",
            "crates/market-domain/src/lib.rs",
            "Candle",
        )
        table = Node(
            stable_id("database_table", "candles"),
            "database_table",
            "candles",
            "migrations/0001.sql",
            {},
        )
        relations = (
            self._relation(
                "persisted_in",
                "candle_contract",
                candle.semantic_key,
                "database_table",
                "candles",
                context="live",
                detail="literal table candles",
            ),
            self._relation(
                "persisted_in",
                "candle_contract",
                candle.semantic_key,
                "database_table",
                "missing_table",
                context="live",
                line=11,
                detail="literal table missing_table",
            ),
        )

        resolution = resolve_trading_lineage(
            (self._rust_symbol(candle), table),
            (candle,),
            relations,
        )

        persisted = [edge for edge in resolution.edges if edge.kind == "persisted_in"]
        self.assertEqual(1, len(persisted))
        self.assertEqual(table.id, persisted[0].target)
        self.assertTrue(
            any(item.startswith("unresolved_lineage_endpoint:") for item in resolution.warnings)
        )

    def test_omits_dangling_relations_and_sorts_endpoint_warnings(self):
        fact = self._observation(
            "fact_kind",
            "analysis_domain::FactKind::Rsi",
            "Rsi",
            "crates/analysis-domain/src/fact.rs",
            "FactKind",
        )
        relations = (
            self._relation(
                "consumes_fact",
                "fact_kind",
                fact.semantic_key,
                "plan_evaluator",
                "analysis_plans::PlanKind::MissingZ",
                path="z.rs",
            ),
            self._relation(
                "consumes_fact",
                "fact_kind",
                fact.semantic_key,
                "plan_evaluator",
                "analysis_plans::PlanKind::MissingA",
                path="a.rs",
            ),
        )

        resolution = resolve_trading_lineage(
            (self._rust_symbol(fact),), (fact,), relations
        )

        self.assertFalse([edge for edge in resolution.edges if edge.kind == "consumes_fact"])
        endpoint_warnings = tuple(
            item
            for item in resolution.warnings
            if item.startswith("unresolved_lineage_endpoint:")
        )
        self.assertEqual(tuple(sorted(endpoint_warnings)), endpoint_warnings)
        self.assertEqual(2, len(endpoint_warnings))

    def test_merges_duplicate_evidence_deterministically(self):
        fact = self._observation(
            "fact_kind",
            "analysis_domain::FactKind::Rsi",
            "Rsi",
            "crates/analysis-domain/src/fact.rs",
            "FactKind",
        )
        evaluator = self._observation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            "RsiEvaluator",
        )
        later = self._relation(
            "consumes_fact",
            "fact_kind",
            fact.semantic_key,
            "plan_evaluator",
            evaluator.semantic_key,
            line=20,
            detail="later FactKind::Rsi",
            evidence_kind="literal",
            plan="rsi",
        )
        earlier = self._relation(
            "consumes_fact",
            "fact_kind",
            fact.semantic_key,
            "plan_evaluator",
            evaluator.semantic_key,
            line=10,
            detail="earlier FactKind::Rsi",
            evidence_kind="literal",
            plan="rsi",
        )

        resolution = resolve_trading_lineage(
            (self._rust_symbol(fact), self._rust_symbol(evaluator)),
            (fact, evaluator),
            (later, earlier, earlier),
        )

        consumes = [edge for edge in resolution.edges if edge.kind == "consumes_fact"]
        self.assertEqual(1, len(consumes))
        self.assertEqual(
            ("earlier FactKind::Rsi", "later FactKind::Rsi"),
            tuple(item.detail for item in consumes[0].evidence),
        )

    def test_merges_live_and_backtest_to_shared_but_keeps_live_only(self):
        candle = self._observation(
            "candle_contract",
            "market_domain::Candle",
            "Candle",
            "crates/market-domain/src/lib.rs",
            "Candle",
        )
        fact = self._observation(
            "fact_kind",
            "analysis_domain::FactKind::Rsi",
            "Rsi",
            "crates/analysis-domain/src/fact.rs",
            "FactKind",
        )
        evaluator = self._observation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            "RsiEvaluator",
        )
        shared_pair = tuple(
            self._relation(
                "consumes_fact",
                "fact_kind",
                fact.semantic_key,
                "plan_evaluator",
                evaluator.semantic_key,
                context=context,
                path="{}.rs".format(context),
                detail="{} FactKind::Rsi".format(context),
                evidence_kind="literal",
                plan="rsi",
            )
            for context in ("live", "backtest")
        )
        live_only = self._relation(
            "produces_fact",
            "candle_contract",
            candle.semantic_key,
            "fact_kind",
            fact.semantic_key,
            context="live",
        )

        resolution = resolve_trading_lineage(
            (
                self._rust_symbol(candle),
                self._rust_symbol(fact),
                self._rust_symbol(evaluator),
            ),
            (candle, fact, evaluator),
            shared_pair + (live_only,),
        )

        contexts = {edge.kind: edge.attributes["executionContext"] for edge in resolution.edges}
        self.assertEqual("shared", contexts["consumes_fact"])
        self.assertEqual("live", contexts["produces_fact"])

    def test_conflicting_node_observations_are_omitted_with_one_warning(self):
        fact = self._observation(
            "fact_kind",
            "analysis_domain::FactKind::Rsi",
            "Rsi",
            "crates/analysis-domain/src/fact.rs",
            "FactKind",
        )
        rsi = self._observation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            "RsiEvaluator",
            3,
        )
        conflicting = self._observation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "ICT",
            "crates/analysis-plans/src/ict.rs",
            "IctEvaluator",
            2,
        )
        relation = self._relation(
            "consumes_fact",
            "fact_kind",
            fact.semantic_key,
            "plan_evaluator",
            rsi.semantic_key,
            evidence_kind="literal",
            plan="rsi",
        )
        observations = (fact, rsi, conflicting)

        resolution = resolve_trading_lineage(
            tuple(self._rust_symbol(item) for item in observations),
            observations,
            (relation,),
        )

        evaluator_id = stable_id("plan_evaluator", rsi.semantic_key)
        self.assertNotIn(evaluator_id, {node.id for node in resolution.nodes})
        self.assertFalse(
            [
                edge
                for edge in resolution.edges
                if edge.kind == "implemented_by" and edge.source == evaluator_id
            ]
        )
        self.assertFalse([edge for edge in resolution.edges if edge.kind == "consumes_fact"])
        ambiguity = tuple(
            item
            for item in resolution.warnings
            if item.startswith("ambiguous_lineage_node:")
        )
        self.assertEqual(1, len(ambiguity))
        self.assertTrue(
            ambiguity[0].startswith(
                "ambiguous_lineage_node:crates/analysis-plans/src/ict.rs:2:"
            )
        )

    def test_identical_node_observations_are_deduplicated_normally(self):
        evaluator = self._observation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            "RsiEvaluator",
        )

        resolution = resolve_trading_lineage(
            (self._rust_symbol(evaluator),),
            (evaluator, evaluator),
            (),
        )

        self.assertEqual(1, len(resolution.nodes))
        self.assertEqual(
            1, len([edge for edge in resolution.edges if edge.kind == "implemented_by"])
        )
        self.assertFalse(
            [
                warning
                for warning in resolution.warnings
                if warning.startswith("ambiguous_lineage_node:")
            ]
        )

    def test_conflicting_relation_plans_omit_edge_with_deterministic_warning(self):
        fact = self._observation(
            "fact_kind",
            "analysis_domain::FactKind::Rsi",
            "Rsi",
            "crates/analysis-domain/src/fact.rs",
            "FactKind",
        )
        evaluator = self._observation(
            "plan_evaluator",
            "analysis_plans::PlanKind::Rsi",
            "RSI",
            "crates/analysis-plans/src/rsi.rs",
            "RsiEvaluator",
        )
        relations = tuple(
            self._relation(
                "consumes_fact",
                "fact_kind",
                fact.semantic_key,
                "plan_evaluator",
                evaluator.semantic_key,
                path=path,
                line=line,
                detail="{} plan evidence".format(plan),
                evidence_kind="literal",
                plan=plan,
            )
            for path, line, plan in (("z.rs", 10, "rsi"), ("a.rs", 9, "ict"))
        )

        resolution = resolve_trading_lineage(
            (self._rust_symbol(fact), self._rust_symbol(evaluator)),
            (fact, evaluator),
            relations,
        )

        self.assertFalse([edge for edge in resolution.edges if edge.kind == "consumes_fact"])
        ambiguity = tuple(
            item
            for item in resolution.warnings
            if item.startswith("ambiguous_lineage_relation_plan:")
        )
        self.assertEqual(1, len(ambiguity))
        self.assertTrue(
            ambiguity[0].startswith("ambiguous_lineage_relation_plan:a.rs:9:")
        )


class TradingLineageScannerTest(unittest.TestCase):
    def test_scans_contracts_and_fact_variants_with_source_evidence(self):
        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-domain/src/fact.rs",
            "pub enum FactKind { Rsi, Atr, MarketClose }\n",
            "pub enum FactKind { Rsi, Atr, MarketClose }\n",
        )

        self.assertEqual(
            {
                "analysis_domain::FactKind::Atr",
                "analysis_domain::FactKind::MarketClose",
                "analysis_domain::FactKind::Rsi",
            },
            {node.semantic_key for node in nodes},
        )
        self.assertEqual((), relations)
        self.assertEqual((), warnings)
        self.assertTrue(all(node.line == 1 for node in nodes))

    def test_scans_known_evaluator_contract_and_file_local_fact_consumption(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self, snapshot: &CanonicalMarketSnapshot) "
            "-> Result<PlanEvaluation, PlanError> {\n"
            "        let rsi = FactKind::Rsi;\n"
            "        let atr = FactKind::Atr;\n"
            "        evaluate_rsi(snapshot, rsi, atr)\n"
            "    }\n"
            "}\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, source
        )

        evaluators = [node for node in nodes if node.kind == "plan_evaluator"]
        self.assertEqual(1, len(evaluators))
        self.assertEqual("analysis_plans::PlanKind::Rsi", evaluators[0].semantic_key)
        by_kind = {}
        for relation in relations:
            by_kind.setdefault(relation.kind, []).append(relation)
        self.assertEqual(1, len(by_kind["consumes_snapshot"]))
        self.assertEqual(1, len(by_kind["produces_evaluation"]))
        self.assertEqual(
            {
                "analysis_domain::FactKind::Atr",
                "analysis_domain::FactKind::Rsi",
            },
            {relation.source_key for relation in by_kind["consumes_fact"]},
        )
        self.assertTrue(
            all(relation.plan == "rsi" for relation in by_kind["consumes_fact"])
        )
        self.assertTrue(
            all(
                relation.source_key == "analysis_domain::CanonicalMarketSnapshot"
                and relation.target_key == "analysis_plans::PlanKind::Rsi"
                and relation.evidence_kind == "structural"
                for relation in by_kind["consumes_snapshot"]
            )
        )
        self.assertTrue(
            all(
                relation.source_key == "analysis_plans::PlanKind::Rsi"
                and relation.target_key == "analysis_plans::PlanEvaluation"
                and relation.evidence_kind == "structural"
                for relation in by_kind["produces_evaluation"]
            )
        )
        self.assertEqual((), warnings)

    def test_masks_comments_strings_and_cfg_test_modules_from_fact_consumption(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self, snapshot: &CanonicalMarketSnapshot) "
            "-> Result<PlanEvaluation, PlanError> { unreachable!() }\n"
            "}\n"
            "// FactKind::Atr\n"
            "const TEXT: &str = \"FactKind::MarketClose\";\n"
            "#[cfg(test)]\n"
            "#[allow(dead_code)]\n"
            "mod tests {\n"
            "    fn fixture() { let _ = FactKind::Rsi; }\n"
            "}\n"
        )

        comments_masked = source.replace(
            "// FactKind::Atr", "                "
        )
        _, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, comments_masked
        )

        self.assertFalse([item for item in relations if item.kind == "consumes_fact"])
        self.assertEqual((), warnings)

    def test_evaluator_edges_require_evaluate_input_and_return_contracts(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self, prior: PlanEvaluation) "
            "-> CanonicalMarketSnapshot { unreachable!() }\n"
            "}\n"
        )

        _, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, source
        )

        self.assertFalse(
            [
                relation
                for relation in relations
                if relation.kind in {"consumes_snapshot", "produces_evaluation"}
            ]
        )
        self.assertEqual((), warnings)

    def test_standalone_test_paths_do_not_emit_trading_lineage(self):
        source = (
            "pub enum FactKind { Fake }\n"
            "pub struct ExperimentalEvaluator;\n"
            "impl PlanEvaluator for ExperimentalEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Experimental }\n"
            "}\n"
        )

        result = scan_trading_lineage(
            "crates/analysis-plans/tests/fake.rs", source, source
        )

        self.assertEqual(((), (), ()), result)

    def test_unknown_plan_kind_warns_without_creating_an_evaluator_node(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Experimental }\n"
            "}\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, source
        )

        self.assertFalse([node for node in nodes if node.kind == "plan_evaluator"])
        self.assertEqual((), relations)
        self.assertEqual(1, len(warnings))
        self.assertEqual("unsupported_plan_evaluator", warnings[0].code)
        self.assertEqual(3, warnings[0].line)

    def test_duplicate_fact_literals_preserve_sorted_evidence_observations(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "}\n"
            "fn first() { let _ = FactKind::Rsi; }\n"
            "fn second() { let _ = FactKind::Rsi; }\n"
        )

        _, relations, _ = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, source
        )

        evidence = [
            relation.line
            for relation in relations
            if relation.kind == "consumes_fact"
            and relation.source_key == "analysis_domain::FactKind::Rsi"
        ]
        self.assertEqual([5, 6], evidence)

    def test_multiple_evaluators_do_not_cross_attribute_impl_local_facts(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self) { let _ = FactKind::Rsi; }\n"
            "}\n"
            "pub struct SmcEvaluator;\n"
            "impl PlanEvaluator for SmcEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Smc }\n"
            "    fn evaluate(&self) { let _ = FactKind::Atr; }\n"
            "}\n"
        )

        _, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/combined.rs", source, source
        )

        facts = {
            (relation.source_key, relation.target_key)
            for relation in relations
            if relation.kind == "consumes_fact"
        }
        self.assertEqual(
            {
                (
                    "analysis_domain::FactKind::Rsi",
                    "analysis_plans::PlanKind::Rsi",
                ),
                (
                    "analysis_domain::FactKind::Atr",
                    "analysis_plans::PlanKind::Smc",
                ),
            },
            facts,
        )
        self.assertEqual((), warnings)

    def test_invalid_known_evaluator_range_does_not_leak_facts_to_valid_evaluator(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self) { let _ = FactKind::Rsi; }\n"
            "}\n"
            "pub struct SmcEvaluator;\n"
            "impl PlanEvaluator for SmcEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self) { let _ = FactKind::Atr; }\n"
            "}\n"
            "fn helper() { let _ = FactKind::MarketClose; }\n"
        )

        _, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/combined.rs", source, source
        )

        self.assertEqual(
            {
                "analysis_domain::FactKind::MarketClose",
                "analysis_domain::FactKind::Rsi",
            },
            {
                relation.source_key
                for relation in relations
                if relation.kind == "consumes_fact"
            },
        )
        self.assertFalse(
            [
                relation
                for relation in relations
                if relation.source_key == "analysis_domain::FactKind::Atr"
            ]
        )
        self.assertEqual(1, len(warnings))
        self.assertEqual("unsupported_plan_evaluator", warnings[0].code)
        self.assertEqual(8, warnings[0].line)
        self.assertEqual(
            "SmcEvaluator must declare PlanKind::Smc; found Rsi",
            warnings[0].detail,
        )

    def test_balanced_unsupported_evaluator_range_does_not_leak_facts_to_valid_evaluator(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self) { let _ = FactKind::Rsi; }\n"
            "}\n"
            "pub struct ExperimentalEvaluator;\n"
            "impl PlanEvaluator for ExperimentalEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Experimental }\n"
            "    fn evaluate(&self) { let _ = FactKind::Atr; }\n"
            "}\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/combined.rs", source, source
        )

        self.assertEqual(
            {"analysis_plans::PlanKind::Rsi"},
            {node.semantic_key for node in nodes if node.kind == "plan_evaluator"},
        )
        self.assertEqual(
            {"analysis_domain::FactKind::Rsi"},
            {
                relation.source_key
                for relation in relations
                if relation.kind == "consumes_fact"
            },
        )
        self.assertEqual(1, len(warnings))
        self.assertEqual("unsupported_plan_evaluator", warnings[0].code)
        self.assertEqual(7, warnings[0].line)
        self.assertEqual(
            "unsupported PlanEvaluator implementation: ExperimentalEvaluator",
            warnings[0].detail,
        )

    def test_unbalanced_unsupported_evaluator_range_does_not_leak_facts_to_valid_evaluator(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self) { let _ = FactKind::Rsi; }\n"
            "}\n"
            "pub struct ExperimentalEvaluator;\n"
            "impl PlanEvaluator for ExperimentalEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Experimental }\n"
            "    fn evaluate(&self) { let _ = FactKind::Atr; }\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/combined.rs", source, source
        )

        self.assertEqual(
            {"analysis_plans::PlanKind::Rsi"},
            {node.semantic_key for node in nodes if node.kind == "plan_evaluator"},
        )
        self.assertEqual(
            {"analysis_domain::FactKind::Rsi"},
            {
                relation.source_key
                for relation in relations
                if relation.kind == "consumes_fact"
            },
        )
        self.assertEqual(1, len(warnings))
        self.assertEqual("unresolved_lineage_contract", warnings[0].code)
        self.assertEqual(7, warnings[0].line)
        self.assertEqual(
            "PlanEvaluator implementation does not have a balanced body",
            warnings[0].detail,
        )

    def test_unbalanced_known_evaluator_range_does_not_leak_facts_to_valid_evaluator(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Rsi }\n"
            "    fn evaluate(&self) { let _ = FactKind::Rsi; }\n"
            "}\n"
            "pub struct SmcEvaluator;\n"
            "impl PlanEvaluator for SmcEvaluator {\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Smc }\n"
            "    fn evaluate(&self) { let _ = FactKind::Atr; }\n"
        )

        _, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/combined.rs", source, source
        )

        self.assertEqual(
            {"analysis_domain::FactKind::Rsi"},
            {
                relation.source_key
                for relation in relations
                if relation.kind == "consumes_fact"
            },
        )
        self.assertEqual(1, len(warnings))
        self.assertEqual("unresolved_lineage_contract", warnings[0].code)
        self.assertEqual(7, warnings[0].line)
        self.assertEqual(
            "PlanEvaluator implementation does not have a balanced body",
            warnings[0].detail,
        )

    def test_ambiguous_kind_variants_warn_without_exact_evaluator_observations(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind { let _ = PlanKind::Rsi; PlanKind::Smc }\n"
            "    fn evaluate(&self, snapshot: &CanonicalMarketSnapshot) "
            "-> Result<PlanEvaluation, PlanError> { let _ = FactKind::Rsi; unreachable!() }\n"
            "}\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, source
        )

        self.assertFalse([node for node in nodes if node.kind == "plan_evaluator"])
        self.assertEqual((), relations)
        self.assertEqual(1, len(warnings))
        self.assertEqual("unsupported_plan_evaluator", warnings[0].code)
        self.assertEqual(3, warnings[0].line)
        self.assertEqual(
            "RsiEvaluator must declare exactly one PlanKind variant; found Rsi, Smc",
            warnings[0].detail,
        )

    def test_nested_kind_helper_cannot_override_direct_trait_kind_contract(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn helper() {\n"
            "        fn kind() -> PlanKind { PlanKind::Rsi }\n"
            "    }\n"
            "    fn kind(&self) -> PlanKind { PlanKind::Smc }\n"
            "    fn evaluate(&self, snapshot: &CanonicalMarketSnapshot) "
            "-> Result<PlanEvaluation, PlanError> { let _ = FactKind::Rsi; unreachable!() }\n"
            "}\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, source
        )

        self.assertFalse([node for node in nodes if node.kind == "plan_evaluator"])
        self.assertEqual((), relations)
        self.assertEqual(1, len(warnings))
        self.assertEqual("unsupported_plan_evaluator", warnings[0].code)
        self.assertEqual(6, warnings[0].line)
        self.assertEqual(
            "RsiEvaluator must declare PlanKind::Rsi; found Smc",
            warnings[0].detail,
        )

    def test_kind_declaration_cannot_borrow_the_next_method_body(self):
        source = (
            "pub struct RsiEvaluator;\n"
            "impl PlanEvaluator for RsiEvaluator {\n"
            "    fn kind(&self) -> PlanKind;\n"
            "    fn evaluate(&self, snapshot: &CanonicalMarketSnapshot) "
            "-> Result<PlanEvaluation, PlanError> {\n"
            "        let _ = PlanKind::Rsi;\n"
            "        let _ = FactKind::Rsi;\n"
            "        unreachable!()\n"
            "    }\n"
            "}\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/analysis-plans/src/rsi.rs", source, source
        )

        self.assertFalse([node for node in nodes if node.kind == "plan_evaluator"])
        self.assertEqual((), relations)
        self.assertEqual(1, len(warnings))
        self.assertEqual("unsupported_plan_evaluator", warnings[0].code)
        self.assertEqual(2, warnings[0].line)
        self.assertEqual(
            "RsiEvaluator must declare PlanKind::Rsi; found missing",
            warnings[0].detail,
        )

    def test_scans_structural_contract_relations(self):
        source = (
            "pub struct CanonicalMarketSnapshot {\n"
            "    pub target: TimeframeFacts,\n"
            "}\n"
            "pub struct SignalDefinition;\n"
            "pub struct ManagementDirective;\n"
            "pub struct PlanEvaluation {\n"
            "    pub signal: Option<SignalDefinition>,\n"
            "    pub directives: Vec<ManagementDirective>,\n"
            "}\n"
            "pub struct EvaluationCommit {\n"
            "    pub signals: Vec<SignalDefinition>,\n"
            "    pub directives: Vec<ManagementDirective>,\n"
            "}\n"
        )

        nodes, relations, warnings = scan_trading_lineage(
            "crates/demo/src/contracts.rs", source, source
        )

        self.assertEqual(
            {
                "analysis_domain::CanonicalMarketSnapshot",
                "analysis_domain::ManagementDirective",
                "analysis_domain::SignalDefinition",
                "analysis_plans::PlanEvaluation",
                "analysis_service::EvaluationCommit",
            },
            {node.semantic_key for node in nodes},
        )
        signatures = {
            (
                relation.kind,
                relation.source_key,
                relation.target_key,
                relation.execution_context,
            )
            for relation in relations
        }
        self.assertIn(
            (
                "included_in_snapshot",
                "analysis_domain::FactKind::*",
                "analysis_domain::CanonicalMarketSnapshot",
                "shared",
            ),
            signatures,
        )
        self.assertIn(
            (
                "emits_signal",
                "analysis_plans::PlanEvaluation",
                "analysis_domain::SignalDefinition",
                "shared",
            ),
            signatures,
        )
        self.assertIn(
            (
                "emits_directive",
                "analysis_service::EvaluationCommit",
                "analysis_domain::ManagementDirective",
                "live",
            ),
            signatures,
        )
        self.assertEqual((), warnings)

    def test_facts_orchestration_is_exact_path_and_anchor_scoped(self):
        source = (
            "pub fn build_facts(candles: &[Candle]) {\n"
            "    push(FactKind::Rsi);\n"
            "}\n"
        )

        _, relations, _ = scan_trading_lineage(
            "apps/server/src/runtime/facts.rs", source, source
        )
        _, generic_relations, _ = scan_trading_lineage(
            "crates/demo/src/facts.rs", source, source
        )

        produced = [item for item in relations if item.kind == "produces_fact"]
        self.assertEqual(1, len(produced))
        self.assertEqual("market_domain::Candle", produced[0].source_key)
        self.assertEqual("analysis_domain::FactKind::Rsi", produced[0].target_key)
        self.assertEqual("live", produced[0].execution_context)
        self.assertFalse([item for item in generic_relations if item.kind == "produces_fact"])

    def test_worker_and_replay_emit_context_specific_observations(self):
        worker = (
            "fn run(evaluator: &dyn PlanEvaluator) {\n"
            "    let evaluation: PlanEvaluation = evaluator.evaluate();\n"
            "    let commit = EvaluationCommit { evaluation };\n"
            "}\n"
        )
        replay = (
            "pub struct ReplayFrame {\n"
            "    pub snapshot: CanonicalMarketSnapshot,\n"
            "    pub directives: Vec<ManagementDirective>,\n"
            "}\n"
            "fn process(evaluator: &dyn PlanEvaluator, frame: &ReplayFrame) {\n"
            "    let evaluation: PlanEvaluation = "
            "evaluator.evaluate(&frame.snapshot);\n"
            "    execution.on_candle(&frame.candle, &due_directives);\n"
            "}\n"
            "struct OpenTrade { signal: SignalDefinition }\n"
            "impl OpenTrade {\n"
            "    fn new(signal: SignalDefinition) -> Self { Self { signal } }\n"
            "    fn close(self) -> BacktestTrade {\n"
            "        BacktestTrade { signal_id: self.signal.signal_id }\n"
            "    }\n"
            "}\n"
        )

        _, worker_relations, _ = scan_trading_lineage(
            "crates/analysis-service/src/worker.rs", worker, worker
        )
        _, replay_relations, _ = scan_trading_lineage(
            "crates/backtest-engine/src/replay.rs", replay, replay
        )

        worker_edges = [
            item
            for item in worker_relations
            if item.kind == "produces_evaluation"
            and item.source_key == "analysis_plans::PlanEvaluation"
        ]
        self.assertEqual(1, len(worker_edges))
        self.assertEqual("analysis_service::EvaluationCommit", worker_edges[0].target_key)
        self.assertEqual("live", worker_edges[0].execution_context)
        evaluator_edges = [
            item
            for item in replay_relations
            if item.kind == "produces_evaluation"
            and item.target_key == "analysis_plans::PlanEvaluation"
        ]
        self.assertEqual(6, len(evaluator_edges))
        self.assertTrue(all(item.execution_context == "backtest" for item in evaluator_edges))
        opens = [item for item in replay_relations if item.kind == "opens_trade"]
        manages = [item for item in replay_relations if item.kind == "manages_trade"]
        self.assertEqual(2, len(opens))
        self.assertEqual(2, len(manages))
        self.assertEqual({"backtest_engine::BacktestTrade"}, {item.target_key for item in opens})

    def test_tracker_live_rules_require_named_signal_and_directive_flows(self):
        source = (
            "fn virtual_trade_from_entry(signal: &SignalDefinition) "
            "-> Result<VirtualTrade, Error> {\n"
            "    Ok(VirtualTrade { signal_id: signal.signal_id })\n"
            "}\n"
            "fn apply_directive(&mut self, directive: ManagementDirective) {\n"
            "    let trade: &mut VirtualTrade = self.trades.iter();\n"
            "    writes.push(VirtualTradeWrite { trade: trade.clone() });\n"
            "}\n"
        )

        _, relations, _ = scan_trading_lineage(
            "crates/execution-service/src/tracker.rs", source, source
        )

        signatures = {
            (item.kind, item.source_key, item.target_key, item.execution_context)
            for item in relations
        }
        self.assertIn(
            (
                "opens_trade",
                "analysis_domain::SignalDefinition",
                "execution_domain::VirtualTrade",
                "live",
            ),
            signatures,
        )
        self.assertIn(
            (
                "manages_trade",
                "analysis_domain::ManagementDirective",
                "execution_domain::VirtualTrade",
                "live",
            ),
            signatures,
        )

    def test_persistence_uses_fixed_contract_to_table_mapping(self):
        source = (
            "async fn complete_evaluation(commit: EvaluationCommit) {\n"
            "    for evaluation in &commit.evaluations { query(\"INSERT INTO analysis_evaluations\"); }\n"
            "    for signal in &commit.signals { query(\"INSERT INTO signals\"); }\n"
            "    for directive in &commit.directives { "
            "query(\"INSERT INTO trade_management_directives\"); }\n"
            "}\n"
        )

        _, relations, _ = scan_trading_lineage(
            "crates/analysis-storage/src/work_repository.rs", source, source
        )

        persisted = {
            (item.source_key, item.target_key)
            for item in relations
            if item.kind == "persisted_in"
        }
        self.assertEqual(
            {
                ("analysis_service::EvaluationCommit", "analysis_evaluations"),
                ("analysis_domain::SignalDefinition", "signals"),
                (
                    "analysis_domain::ManagementDirective",
                    "trade_management_directives",
                ),
            },
            persisted,
        )
        self.assertNotIn(
            ("analysis_service::EvaluationCommit", "signals"), persisted
        )


if __name__ == "__main__":
    unittest.main()
