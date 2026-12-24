import json
import unittest

from scripts.code_graph.context_pack import (
    build_context_pack,
    estimate_tokens,
    render_context_markdown,
)
from scripts.code_graph.context_retrieval import ContextInputError, ContextRequest


def node(node_id, kind, label, owner_file):
    return {
        "id": node_id,
        "kind": kind,
        "label": label,
        "ownerFile": owner_file,
        "attributes": {},
    }


def relationship(edge_id, source, target):
    return {
        "id": edge_id,
        "kind": "defines_route",
        "from": source,
        "to": target,
        "confidence": "exact",
        "evidence": [{"path": "src/graph.rs", "line": 4, "detail": edge_id}],
    }


class ContextPackTest(unittest.TestCase):
    def setUp(self):
        self.primary = node(
            "api_route:readiness", "api_route", "readiness", "src/routes.rs"
        )
        self.graph = {
            "schemaVersion": 2,
            "sourceCommit": "abc123",
            "contentHash": "content-hash",
        }
        self.retrieval = {
            "seeds": [{
                "node": self.primary,
                "score": 900,
                "reasons": ["exact_token:readiness"],
                "explicit": False,
            }],
            "items": [],
            "relationships": [],
            "warnings": [],
        }
        self.snippets = []
        self.freshness = {
            "currentCommit": "def456",
            "dirty": False,
            "refreshed": True,
        }

    def _budget_inputs(self):
        file_node = node("file:runtime", "file", "runtime", "src/runtime.rs")
        symbol = node(
            "rust_symbol:publish", "rust_symbol", "publish readiness", "src/runtime.rs"
        )
        test_node = node(
            "test:readiness", "test", "readiness test", "tests/readiness.rs"
        )
        retrieval = {
            "seeds": [{
                "node": self.primary,
                "score": 900,
                "reasons": ["exact_token:readiness"],
                "explicit": False,
            }],
            "items": [
                {
                    "node": file_node,
                    "score": 800,
                    "reasons": ["source:20"],
                    "depth": 1,
                    "path": [],
                },
                {
                    "node": symbol,
                    "score": 700,
                    "reasons": ["distance:320"],
                    "depth": 1,
                    "path": [],
                },
                {
                    "node": test_node,
                    "score": 600,
                    "reasons": ["verification:40"],
                    "depth": 2,
                    "path": [],
                },
            ],
            "relationships": [
                relationship("edge:publish", self.primary["id"], symbol["id"])
            ],
            "warnings": [{
                "code": "graph_dirty",
                "message": "graph needs refresh",
            }],
        }
        snippets = [
            {
                "nodeIds": [file_node["id"]],
                "path": "src/runtime.rs",
                "startLine": 1,
                "endLine": 1,
                "text": "high priority source\n" * 30,
                "redacted": False,
            },
            {
                "nodeIds": [symbol["id"]],
                "path": "src/runtime.rs",
                "startLine": 2,
                "endLine": 2,
                "text": "middle priority source\n" * 70,
                "redacted": False,
            },
            {
                "nodeIds": [test_node["id"]],
                "path": "tests/readiness.rs",
                "startLine": 3,
                "endLine": 3,
                "text": "low priority source\n" * 160,
                "redacted": False,
            },
        ]
        return retrieval, snippets

    def test_estimator_is_deterministic_and_never_zero_for_nonempty_text(self):
        self.assertEqual(1, estimate_tokens("x"))
        self.assertEqual(2, estimate_tokens("12345"))
        self.assertEqual(
            estimate_tokens("readiness"),
            estimate_tokens("readiness"),
        )

    def test_pack_has_versioned_provenance_and_no_volatile_fields(self):
        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest("readiness", token_budget=8000),
            retrieval=self.retrieval,
            snippets=self.snippets,
            freshness=self.freshness,
        )

        self.assertEqual(1, pack["schemaVersion"])
        self.assertEqual(self.graph["sourceCommit"], pack["graph"]["sourceCommit"])
        self.assertEqual(self.graph["contentHash"], pack["graph"]["contentHash"])
        self.assertNotIn("generatedAt", pack)
        self.assertNotIn("durationMs", pack)

    def test_budget_keeps_mandatory_context_and_omits_low_priority_items_whole(self):
        retrieval, snippets = self._budget_inputs()
        request = ContextRequest("readiness", token_budget=1100)

        pack = build_context_pack(
            graph=self.graph,
            request=request,
            retrieval=retrieval,
            snippets=snippets,
            freshness=self.freshness,
        )

        self.assertLessEqual(
            pack["budget"]["estimatedTokens"], pack["budget"]["requestedTokens"]
        )
        self.assertTrue(pack["budget"]["truncated"])
        self.assertEqual(self.primary["id"], pack["seeds"][0]["id"])
        self.assertEqual("graph_dirty", pack["warnings"][0]["code"])
        self.assertNotIn(
            "tests/readiness.rs",
            [snippet["path"] for snippet in pack["snippets"]],
        )
        omitted = next(
            row for row in pack["omitted"] if row["category"] == "snippets"
        )
        self.assertEqual("token_budget", omitted["reason"])
        self.assertTrue(omitted["identity"])

    def test_budgeting_is_deterministic_and_final_metadata_is_counted(self):
        retrieval, snippets = self._budget_inputs()
        request = ContextRequest("readiness", token_budget=1100)

        first = build_context_pack(
            graph=self.graph, request=request, retrieval=retrieval,
            snippets=snippets, freshness=self.freshness,
        )
        second = build_context_pack(
            graph=self.graph, request=request, retrieval=retrieval,
            snippets=snippets, freshness=self.freshness,
        )

        self.assertEqual(first, second)
        self.assertEqual(
            first["budget"]["estimatedTokens"],
            estimate_tokens(json.dumps(
                first, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )),
        )

    def test_too_small_budget_for_mandatory_envelope_is_a_structured_input_error(self):
        with self.assertRaises(ContextInputError) as raised:
            build_context_pack(
                graph=self.graph,
                request=ContextRequest("x" * 4000, token_budget=512),
                retrieval=self.retrieval,
                snippets=self.snippets,
                freshness=self.freshness,
            )

        self.assertEqual("invalid_token_budget", raised.exception.code)
        self.assertEqual(
            "token budget cannot hold the mandatory context envelope",
            str(raised.exception),
        )
        self.assertEqual({"tokenBudget": 512}, raised.exception.details)

    def test_markdown_renders_only_selected_pack_identities_with_safe_fences(self):
        retrieval, snippets = self._budget_inputs()
        retrieval["items"][1]["node"]["label"] = "publish `readiness`"
        snippets[0]["text"] = "``` embedded fence\nsource text\n"
        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest("readiness", token_budget=1100),
            retrieval=retrieval,
            snippets=snippets,
            freshness=self.freshness,
        )

        markdown = render_context_markdown(pack)

        self.assertIn("Static source-backed context", markdown)
        self.assertIn("readiness", markdown)
        self.assertIn("abc123", markdown)
        self.assertIn("def456", markdown)
        self.assertIn("Primary entrypoints", markdown)
        self.assertIn("src/runtime.rs", markdown)
        self.assertIn("publish \\`readiness\\`", markdown)
        self.assertIn("edge:publish", markdown)
        self.assertIn("src/runtime.rs:1", markdown)
        self.assertIn("Nodes: `file:runtime`", markdown)
        self.assertIn("````text", markdown)
        self.assertIn("Warnings", markdown)
        self.assertIn("Omitted items: 1", markdown)
        self.assertTrue(markdown.endswith("\n"))
        self.assertFalse(markdown.endswith("\n\n"))

        selected_node_ids = {
            row["id"]
            for category in ("seeds", "files", "symbols")
            for row in pack[category]
        }
        selected_node_ids.update(
            node_id for snippet in pack["snippets"] for node_id in snippet["nodeIds"]
        )
        stable_ids = set(__import__("re").findall(
            r"(?:api_route|file|rust_symbol|test):[A-Za-z0-9_./-]+", markdown
        ))
        self.assertEqual(selected_node_ids, stable_ids)

    def test_relationships_with_unselected_endpoints_are_omitted_for_markdown_parity(self):
        unselected = node(
            "rust_symbol:unselected", "rust_symbol", "x" * 2000, "src/large.rs"
        )
        retrieval = {
            "seeds": self.retrieval["seeds"],
            "items": [{
                "node": unselected,
                "score": 1,
                "reasons": [],
                "depth": 1,
                "path": [],
            }],
            "relationships": [
                relationship("edge:large", self.primary["id"], unselected["id"])
            ],
            "warnings": [],
        }
        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest("readiness", token_budget=512),
            retrieval=retrieval,
            snippets=[],
            freshness=self.freshness,
        )

        markdown = render_context_markdown(pack)

        self.assertNotIn(unselected["id"], markdown)
        self.assertFalse(pack["relationships"])

    def test_seed_identity_is_not_duplicated_in_the_selected_symbol_rows(self):
        secondary = node(
            "rust_symbol:secondary", "rust_symbol", "secondary", "src/secondary.rs"
        )
        secondary_seed = {
            "node": secondary,
            "score": 800,
            "reasons": ["exact_token:secondary"],
            "explicit": False,
        }
        retrieval = {
            "seeds": self.retrieval["seeds"] + [secondary_seed],
            "items": [{
                "node": secondary,
                "score": 800,
                "reasons": ["exact_token:secondary"],
                "depth": 0,
                "path": [],
            }],
            "relationships": [],
            "warnings": [],
        }

        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest("readiness", token_budget=8000),
            retrieval=retrieval,
            snippets=[],
            freshness=self.freshness,
        )

        self.assertEqual(
            [self.primary["id"], secondary["id"]],
            [row["id"] for row in pack["seeds"]],
        )
        self.assertNotIn(secondary["id"], [row["id"] for row in pack["symbols"]])

    def test_rejected_items_evict_lower_priority_selection_to_record_every_omission(self):
        small = node("rust_symbol:small", "rust_symbol", "small", "src/s.rs")
        large = node(
            "rust_symbol:large", "rust_symbol", "x" * 2000, "src/large.rs"
        )
        retrieval = {
            "seeds": self.retrieval["seeds"],
            "items": [
                {"node": small, "score": 2, "reasons": [], "depth": 1, "path": []},
                {"node": large, "score": 1, "reasons": [], "depth": 1, "path": []},
            ],
            "relationships": [],
            "warnings": [],
        }

        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest("x" * 1200, token_budget=512),
            retrieval=retrieval,
            snippets=[],
            freshness=self.freshness,
        )

        self.assertTrue(pack["budget"]["truncated"])
        self.assertLessEqual(pack["budget"]["estimatedTokens"], 512)
        self.assertFalse(pack["symbols"])
        self.assertEqual(
            {small["id"], large["id"]},
            {row["identity"] for row in pack["omitted"]},
        )
        self.assertTrue(all(row["reason"] == "token_budget" for row in pack["omitted"]))

    def test_snippet_with_omitted_node_is_omitted_and_never_breaks_identity_parity(self):
        large = node(
            "rust_symbol:large", "rust_symbol", "x" * 2000, "src/large.rs"
        )
        retrieval = {
            "seeds": self.retrieval["seeds"],
            "items": [{
                "node": large,
                "score": 1,
                "reasons": [],
                "depth": 1,
                "path": [],
            }],
            "relationships": [],
            "warnings": [],
        }
        snippets = [{
            "nodeIds": [large["id"]],
            "path": "src/large.rs",
            "startLine": 1,
            "endLine": 1,
            "text": "large source\n",
            "redacted": False,
        }]

        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest("readiness", token_budget=512),
            retrieval=retrieval,
            snippets=snippets,
            freshness=self.freshness,
        )
        markdown = render_context_markdown(pack)

        self.assertFalse(pack["snippets"])
        self.assertNotIn(large["id"], markdown)
        self.assertEqual(
            {large["id"], "snippet:src/large.rs:1"},
            {row["identity"] for row in pack["omitted"]},
        )
        self.assertEqual(
            {self.primary["id"]},
            set(__import__("re").findall(
                r"(?:api_route|file|rust_symbol|test):[A-Za-z0-9_./-]+", markdown
            )),
        )

    def test_required_omission_metadata_that_cannot_fit_is_a_structured_input_error(self):
        large = node(
            "rust_symbol:large", "rust_symbol", "x" * 2000, "src/large.rs"
        )
        retrieval = {
            "seeds": self.retrieval["seeds"],
            "items": [{
                "node": large,
                "score": 1,
                "reasons": [],
                "depth": 1,
                "path": [],
            }],
            "relationships": [],
            "warnings": [],
        }

        with self.assertRaises(ContextInputError) as raised:
            build_context_pack(
                graph=self.graph,
                request=ContextRequest("x" * 1350, token_budget=512),
                retrieval=retrieval,
                snippets=[],
                freshness=self.freshness,
            )

        self.assertEqual("invalid_token_budget", raised.exception.code)
        self.assertEqual({"tokenBudget": 512}, raised.exception.details)

    def test_renderer_escapes_multiline_markdown_and_html_prose(self):
        query = "line\n## Forged heading\n<script>alert(1)</script>"
        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest(query, token_budget=8000),
            retrieval=self.retrieval,
            snippets=self.snippets,
            freshness=self.freshness,
        )

        markdown = render_context_markdown(pack)

        self.assertNotIn("\n## Forged heading", markdown)
        self.assertNotIn("<script>", markdown)
        self.assertIn(
            "line \\#\\# Forged heading &lt;script&gt;alert\\(1\\)&lt;/script&gt;",
            markdown,
        )

    def test_renderer_escapes_gfm_strikethrough_in_all_rendered_prose_fields(self):
        retrieval = {
            "seeds": [{
                "node": node(
                    "api_route:styled", "api_route", "~~label~~", "src/routes.rs"
                ),
                "score": 900,
                "reasons": [],
                "explicit": False,
            }],
            "items": [],
            "relationships": [{
                "id": "edge:styled",
                "kind": "~~relationship~~",
                "from": "api_route:styled",
                "to": "api_route:styled",
                "confidence": "exact",
                "evidence": [],
            }],
            "warnings": [{"code": "notice", "message": "~~warning~~"}],
        }
        pack = build_context_pack(
            graph=self.graph,
            request=ContextRequest("~~query~~", token_budget=8000),
            retrieval=retrieval,
            snippets=[],
            freshness=self.freshness,
        )
        pack["summary"] = "~~summary~~"

        markdown = render_context_markdown(pack)

        for value in ("query", "summary", "label", "relationship", "warning"):
            self.assertIn("\\~\\~{}\\~\\~".format(value), markdown)
        self.assertNotIn("~~", markdown)


if __name__ == "__main__":
    unittest.main()
