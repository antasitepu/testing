import tempfile
import unittest
from pathlib import Path

from scripts.code_graph.cache import load_graph, refresh
from scripts.code_graph.query import impact, lineage


PROJECT_ROOT = Path(__file__).resolve().parents[3]
FIXED_TIME = "2026-07-22T00:00:00Z"


def count_nodes(graph, kind):
    return sum(1 for node in graph["nodes"] if node["kind"] == kind)


class RepositorySmokeTest(unittest.TestCase):
    def test_real_repository_satisfies_the_code_graph_acceptance_contract(self):
        with tempfile.TemporaryDirectory(prefix="gold-monitoring-code-graph-") as temp:
            temporary_root = Path(temp).resolve()
            first_cache = temporary_root / "first-cache"
            second_cache = temporary_root / "second-cache"
            self.assertNotEqual(PROJECT_ROOT, first_cache)
            self.assertNotIn(PROJECT_ROOT, first_cache.parents)

            first = refresh(PROJECT_ROOT, first_cache, lambda: FIXED_TIME)
            graph = load_graph(first_cache)

            lineage_kinds = {
                "candle_contract",
                "fact_kind",
                "market_snapshot",
                "plan_evaluator",
                "evaluation_contract",
                "signal_contract",
                "directive_contract",
                "virtual_trade_contract",
            }
            self.assertTrue(
                lineage_kinds.issubset({node["kind"] for node in graph["nodes"]})
            )

            plans = {
                node["attributes"]["plan"]
                for node in graph["nodes"]
                if node["kind"] == "plan_evaluator"
            }
            self.assertEqual(
                {
                    "ict",
                    "smc",
                    "rsi",
                    "quasimodo",
                    "trend-breakout",
                    "mean-reversion",
                },
                plans,
            )

            lineage_edges = [
                edge
                for edge in graph["edges"]
                if edge.get("attributes", {}).get("layer") == "trading_lineage"
            ]
            self.assertTrue(lineage_edges)
            self.assertTrue(
                all(edge["confidence"] == "exact" for edge in lineage_edges)
            )
            self.assertTrue(
                all(
                    evidence["evidenceKind"] in {"literal", "structural"}
                    for edge in lineage_edges
                    for evidence in edge["evidence"]
                )
            )

            candle = next(
                node
                for node in graph["nodes"]
                if node["kind"] == "candle_contract"
                and node["label"] == "Candle"
            )
            virtual_trade = next(
                node
                for node in graph["nodes"]
                if node["kind"] == "virtual_trade_contract"
                and node["label"] == "VirtualTrade"
            )
            virtual_trades_table = next(
                node
                for node in graph["nodes"]
                if node["kind"] == "database_table"
                and node["label"] == "virtual_trades"
            )
            live_lineage = lineage(
                graph,
                candle["id"],
                direction="downstream",
                context="live",
                max_depth=8,
                explain=True,
            )
            self.assertTrue(
                any(
                    result["node"]["id"] == virtual_trade["id"]
                    and result["node"]["kind"] == "virtual_trade_contract"
                    and result["node"]["label"] == "VirtualTrade"
                    for result in live_lineage["results"]
                )
            )
            self.assertTrue(
                any(
                    result["node"]["id"] == virtual_trades_table["id"]
                    and result["node"]["kind"] == "database_table"
                    and result["node"]["label"] == "virtual_trades"
                    and result["path"][-1]["kind"] == "persisted_in"
                    and result["path"][-1]["from"] == virtual_trade["id"]
                    and result["path"][-1]["to"] == virtual_trades_table["id"]
                    for result in live_lineage["results"]
                ),
                msg="live lineage must persist VirtualTrade in virtual_trades",
            )

            expected_facts = {
                "ict": {
                    "Atr",
                    "Displacement",
                    "FairValueGap",
                    "Liquidity",
                    "LiquiditySweep",
                    "MarketClose",
                    "Structure",
                    "SwingHigh",
                    "SwingLow",
                },
                "smc": {
                    "Atr",
                    "Displacement",
                    "FairValueGap",
                    "Liquidity",
                    # Since 4a51672 (2026-11-05) SMC reads the latest close to signal only fresh setups.
                    "MarketClose",
                    "Structure",
                    "SwingHigh",
                    "SwingLow",
                },
                "rsi": {
                    "Atr",
                    "MarketClose",
                    "Rsi",
                    "RsiDivergence",
                    "SwingHigh",
                    "SwingLow",
                },
                "quasimodo": {
                    "Atr",
                    "Liquidity",
                    "MarketClose",
                    "Structure",
                    "SwingHigh",
                    "SwingLow",
                },
                "trend-breakout": {
                    "Adx",
                    "Atr",
                    "Chandelier",
                    "Donchian",
                    "Ema",
                    "MarketClose",
                    "SwingHigh",
                    "SwingLow",
                },
                "mean-reversion": {"Adx", "Atr", "Bollinger"},
            }
            nodes_by_id = {node["id"]: node for node in graph["nodes"]}
            for plan, expected in expected_facts.items():
                evaluator = next(
                    node
                    for node in graph["nodes"]
                    if node["kind"] == "plan_evaluator"
                    and node["attributes"]["plan"] == plan
                )
                consumed = {
                    nodes_by_id[edge["from"]]["label"]
                    for edge in lineage_edges
                    if edge["kind"] == "consumes_fact"
                    and edge["to"] == evaluator["id"]
                }
                self.assertEqual(expected, consumed, msg=plan)

            backtest_trade = next(
                node
                for node in graph["nodes"]
                if node["kind"] == "virtual_trade_contract"
                and node["label"] == "BacktestTrade"
            )
            self.assertNotEqual(
                backtest_trade["id"],
                virtual_trade["id"],
            )
            self.assertTrue(
                any(
                    edge["kind"] == "opens_trade"
                    and edge["to"] == backtest_trade["id"]
                    and edge["attributes"]["executionContext"] == "backtest"
                    for edge in lineage_edges
                )
            )
            self.assertFalse(
                any(
                    edge["kind"] == "persisted_in"
                    and edge["attributes"]["executionContext"] == "backtest"
                    for edge in lineage_edges
                )
            )

            self.assertEqual(15, count_nodes(graph, "crate"))
            self.assertGreater(count_nodes(graph, "api_route"), 0)
            self.assertGreater(count_nodes(graph, "database_table"), 0)
            self.assertTrue(
                any(edge["kind"] == "references" for edge in graph["edges"])
            )
            self.assertTrue(
                any(edge["kind"] == "tested_by" for edge in graph["edges"])
            )

            impact_sources = [
                node
                for node in graph["nodes"]
                if node["kind"] == "file"
                and node["ownerFile"] == "crates/analysis-core/src/barrier.rs"
            ]
            self.assertEqual(1, len(impact_sources))
            impacted_source = impact_sources[0]
            impact_result = impact(
                graph,
                impacted_source["id"],
                max_depth=3,
                max_results=50,
            )

            self.assertEqual(impacted_source, impact_result["source"])
            self.assertTrue(impact_result["results"])
            self.assertTrue(
                any(
                    not result["verificationCandidate"]
                    and any(
                        step["traversalDirection"] == "incoming"
                        for step in result["path"]
                    )
                    for result in impact_result["results"]
                ),
                msg="changed dependency file did not reach a consumer",
            )
            self.assertTrue(
                any(
                    result["verificationCandidate"]
                    for result in impact_result["results"]
                )
            )
            for result in impact_result["results"]:
                self.assertTrue(result["path"])
                self.assertTrue(
                    all(edge["evidence"] for edge in result["path"]),
                    msg="impact result has an edge without evidence: {}".format(
                        result["node"]["id"]
                    ),
                )
                self.assertTrue(
                    all(
                        edge["traversalDirection"] in {"incoming", "outgoing"}
                        for edge in result["path"]
                    )
                )

            second = refresh(PROJECT_ROOT, first_cache, lambda: FIXED_TIME)
            independent = refresh(
                PROJECT_ROOT,
                second_cache,
                lambda: "2026-07-22T01:00:00Z",
            )

            self.assertEqual(0, second.changed_files)
            self.assertEqual(first.content_hash, second.content_hash)
            self.assertEqual(first.content_hash, independent.content_hash)


if __name__ == "__main__":
    unittest.main()
