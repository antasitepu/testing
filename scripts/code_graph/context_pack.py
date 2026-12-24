import json
import re
from typing import Any, Mapping

from .context_retrieval import ContextInputError


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text.encode("utf-8")) + 3) // 4)


def serialize_context_json(pack: Mapping[str, Any]) -> str:
    """Serialize the exact token-budgeted JSON representation written by the CLI."""
    return _canonical_json(pack) + "\n"


def build_context_pack(
    *,
    graph: Mapping[str, Any],
    request: Any,
    retrieval: Mapping[str, Any],
    snippets: Any,
    freshness: Mapping[str, Any],
) -> dict:
    base = _envelope(graph, request, freshness)
    seeds = list(retrieval.get("seeds", ()))
    seed_ids = {
        row.get("node", {}).get("id")
        for row in seeds
        if isinstance(row, Mapping) and isinstance(row.get("node"), Mapping)
    }
    if seeds:
        primary = _seed_item(seeds[0])
        base["seeds"].append(primary)
    base["warnings"] = [_warning_item(row) for row in retrieval.get("warnings", ())]

    mandatory = _compose(base, (), (), False)
    if not _fits(mandatory, request.token_budget):
        raise ContextInputError(
            "invalid_token_budget",
            "token budget cannot hold the mandatory context envelope",
            {"tokenBudget": request.token_budget},
        )

    ranked_items = list(retrieval.get("items", ()))
    item_by_id = {
        row.get("node", {}).get("id"): row
        for row in ranked_items
        if isinstance(row, Mapping) and isinstance(row.get("node"), Mapping)
    }
    candidates = []
    for row in seeds[1:]:
        candidates.append(("seeds", _seed_item(row)))
    for row in ranked_items:
        node = row.get("node") if isinstance(row, Mapping) else None
        node_id = node.get("id") if isinstance(node, Mapping) else None
        if not node_id or node_id in seed_ids:
            continue
        if node.get("kind") == "test":
            continue
        candidates.append((_node_category(node), _node_item(row)))
    for row in retrieval.get("relationships", ()):
        candidates.append(("relationships", _relationship_item(row, item_by_id)))
    candidates.extend(_snippet_candidates(snippets, item_by_id))
    for row in ranked_items:
        node = row.get("node") if isinstance(row, Mapping) else None
        if isinstance(node, Mapping) and node.get("kind") == "test":
            candidates.append(("symbols", _node_item(row)))

    selected = []
    omitted = []
    truncated = False
    for category, item in candidates:
        if category == "relationships" and not _relationship_endpoints_selected(
            base, selected, item
        ):
            truncated = True
            _record_omission(base, selected, omitted, category, item, request.token_budget)
            continue
        if category == "snippets" and not _snippet_nodes_selected(base, selected, item):
            truncated = True
            _record_omission(base, selected, omitted, category, item, request.token_budget)
            continue
        proposed = _compose(base, selected + [(category, item)], omitted, truncated)
        if _fits(proposed, request.token_budget):
            selected.append((category, item))
            continue
        truncated = True
        _record_omission(base, selected, omitted, category, item, request.token_budget)
    final = _compose(base, selected, omitted, truncated)
    if not _fits(final, request.token_budget):
        raise ContextInputError(
            "invalid_token_budget",
            "token budget cannot hold the mandatory context envelope",
            {"tokenBudget": request.token_budget},
        )
    return final


def render_context_markdown(pack: Mapping[str, Any]) -> str:
    """Render a deterministic human view from the already-selected context pack."""
    graph = pack.get("graph", {})
    budget = pack.get("budget", {})
    lines = [
        "# Static source-backed context",
        "",
        "This is static source-backed context, not runtime truth.",
        "",
        "- Query: {}".format(_escape_prose(pack.get("query", ""))),
        "- Graph: sourceCommit={} currentCommit={} dirty={} refreshed={}".format(
            _inline_code(graph.get("sourceCommit", "")),
            _inline_code(graph.get("currentCommit", "")),
            graph.get("dirty", False),
            graph.get("refreshed", False),
        ),
        "- Estimated tokens: {}/{}".format(
            budget.get("estimatedTokens", 0), budget.get("requestedTokens", 0)
        ),
    ]
    summary = pack.get("summary", "")
    if summary:
        lines.extend(["", "## Summary", "", _escape_prose(summary)])
    _render_nodes(lines, "Primary entrypoints", pack.get("seeds", ()))
    _render_nodes(lines, "Files", pack.get("files", ()))
    symbols = list(pack.get("symbols", ()))
    _render_nodes(lines, "Symbols", [row for row in symbols if row.get("kind") != "test"])
    _render_relationships(lines, pack.get("relationships", ()))
    _render_snippets(lines, pack.get("snippets", ()))
    _render_nodes(lines, "Related tests", [row for row in symbols if row.get("kind") == "test"])
    _render_warnings(lines, pack.get("warnings", ()))
    if budget.get("truncated") or pack.get("omitted"):
        lines.extend([
            "",
            "## Budget",
            "",
            "- Truncated: {}".format(bool(budget.get("truncated"))),
            "- Omitted items: {}".format(len(pack.get("omitted", ()))),
        ])
    return "\n".join(lines).rstrip("\n") + "\n"


def _render_nodes(lines, heading, rows):
    if not rows:
        return
    lines.extend(["", "## {}".format(heading), ""])
    for row in rows:
        location = row.get("path", "")
        suffix = " ({})".format(_inline_code(location)) if location else ""
        lines.append("- {} — {}{}".format(
            _inline_code(row.get("id", "")), _escape_prose(row.get("label", "")), suffix
        ))


def _render_relationships(lines, rows):
    if not rows:
        return
    lines.extend(["", "## Relationships", ""])
    for row in rows:
        lines.append("- {}: {} → {} ({})".format(
            _inline_code(row.get("id", "")),
            _inline_code(row.get("from", "")),
            _inline_code(row.get("to", "")),
            _escape_prose(row.get("kind", "")),
        ))


def _render_snippets(lines, rows):
    if not rows:
        return
    lines.extend(["", "## Source snippets", ""])
    for row in rows:
        location = "{}:{}".format(row.get("path", ""), row.get("startLine", ""))
        text = row.get("text", "")
        fence = "`" * max(3, _longest_backtick_run(text) + 1)
        node_ids = ", ".join(_inline_code(node_id) for node_id in row.get("nodeIds", ()))
        lines.extend([
            "### {}".format(_inline_code(location)),
            "- Nodes: {}".format(node_ids),
            "{}text".format(fence),
            text.rstrip("\n"),
            fence,
            "",
        ])
    while lines and not lines[-1]:
        lines.pop()


def _render_warnings(lines, rows):
    if not rows:
        return
    lines.extend(["", "## Warnings", ""])
    for row in rows:
        code = row.get("code", "warning")
        message = row.get("message", "")
        lines.append("- {}: {}".format(_inline_code(code), _escape_prose(message)))


def _escape_prose(value):
    text = " ".join(str(value).split())
    html_escapes = {"&": "&amp;", "<": "&lt;", ">": "&gt;"}
    markdown_controls = frozenset("\\`*_{}[]()#+-.!|~")
    return "".join(
        html_escapes.get(character, "\\" + character if character in markdown_controls else character)
        for character in text
    )


def _inline_code(value):
    text = str(value)
    fence = "`" * (_longest_backtick_run(text) + 1)
    return "{}{}{}".format(fence, text, fence)


def _longest_backtick_run(text):
    return max((len(run) for run in re.findall(r"`+", str(text))), default=0)


def _envelope(graph, request, freshness):
    return {
        "schemaVersion": 1,
        "query": request.query,
        "options": {
            "maxDepth": request.max_depth,
            "maxResults": request.max_results,
            "includeTests": request.include_tests,
            "seedSelectors": list(request.seed_selectors),
            "paths": list(request.paths),
        },
        "graph": {
            "schemaVersion": graph["schemaVersion"],
            "sourceCommit": graph["sourceCommit"],
            "currentCommit": freshness["currentCommit"],
            "contentHash": graph["contentHash"],
            "dirty": freshness["dirty"],
            "refreshed": freshness["refreshed"],
        },
        "budget": {
            "requestedTokens": request.token_budget,
            "estimatedTokens": 0,
            "truncated": False,
        },
        "summary": "",
        "seeds": [],
        "files": [],
        "symbols": [],
        "relationships": [],
        "snippets": [],
        "warnings": [],
        "omitted": [],
    }


def _seed_item(row):
    node = row["node"]
    return _item_with_estimate({
        "id": node["id"],
        "kind": node.get("kind", ""),
        "label": node.get("label", ""),
        "path": node.get("ownerFile", ""),
        "score": row.get("score", 0),
        "reasons": list(row.get("reasons", ())),
        "provenancePath": [],
        "explicit": bool(row.get("explicit", False)),
    })


def _node_category(node):
    return "files" if node.get("kind") == "file" else "symbols"


def _node_item(row):
    node = row["node"]
    return _item_with_estimate({
        "id": node["id"],
        "kind": node.get("kind", ""),
        "label": node.get("label", ""),
        "path": node.get("ownerFile", ""),
        "score": row.get("score", 0),
        "reasons": list(row.get("reasons", ())),
        "depth": row.get("depth", 0),
        "provenancePath": [
            edge.get("id", "") for edge in row.get("path", ())
            if isinstance(edge, Mapping) and edge.get("id")
        ],
    })


def _relationship_item(row, item_by_id):
    source = row.get("from", "")
    target = row.get("to", "")
    related = [item_by_id.get(node_id, {}) for node_id in (source, target)]
    score = max((item.get("score", 0) for item in related), default=0)
    return _item_with_estimate({
        "id": row.get("id", ""),
        "kind": row.get("kind", ""),
        "from": source,
        "to": target,
        "confidence": row.get("confidence", ""),
        "score": score,
        "reasons": [],
        "provenancePath": [],
        "evidence": list(row.get("evidence", ())),
    })


def _snippet_candidates(snippets, item_by_id):
    candidates = []
    indexed = []
    for index, row in enumerate(snippets):
        node_ids = tuple(row.get("nodeIds", ()))
        matching = [item_by_id[node_id] for node_id in node_ids if node_id in item_by_id]
        rank = min(
            (position for position, item in enumerate(item_by_id.values()) if item in matching),
            default=len(item_by_id),
        )
        indexed.append((rank, index, row, matching))
    for _, _, row, matching in sorted(indexed, key=lambda value: value[:2]):
        score = max((item.get("score", 0) for item in matching), default=0)
        reasons = list(matching[0].get("reasons", ())) if matching else []
        candidates.append(("snippets", _item_with_estimate({
            "id": "snippet:{}:{}".format(row.get("path", ""), row.get("startLine", "")),
            "nodeIds": list(row.get("nodeIds", ())),
            "path": row.get("path", ""),
            "startLine": row.get("startLine", 0),
            "endLine": row.get("endLine", 0),
            "text": row.get("text", ""),
            "redacted": bool(row.get("redacted", False)),
            "score": score,
            "reasons": reasons,
            "provenancePath": [],
        })))
    return candidates


def _warning_item(row):
    return _item_with_estimate(dict(row))


def _item_with_estimate(item):
    item = dict(item)
    item["estimatedTokens"] = estimate_tokens(_canonical_json(item))
    return item


def _omitted_item(category, item):
    return {
        "identity": item.get("id", ""),
        "category": category,
        "reason": "token_budget",
    }


def _record_omission(base, selected, omitted, category, item, budget):
    pending = [(category, item)]
    while True:
        proposed = omitted + [_omitted_item(*candidate) for candidate in pending]
        if _fits(_compose(base, selected, proposed, True), budget):
            omitted.extend(proposed[len(omitted):])
            return
        if not selected:
            raise ContextInputError(
                "invalid_token_budget",
                "token budget cannot hold the mandatory context envelope",
                {"tokenBudget": budget},
            )
        pending.append(selected.pop())


def _relationship_endpoints_selected(base, selected, item):
    selected_ids = _selected_node_ids(base, selected)
    return {item.get("from"), item.get("to")} <= selected_ids


def _snippet_nodes_selected(base, selected, item):
    return set(item.get("nodeIds", ())) <= _selected_node_ids(base, selected)


def _selected_node_ids(base, selected):
    selected_ids = {row.get("id") for row in base["seeds"]}
    selected_ids.update(
        row.get("id")
        for category, row in selected
        if category in {"seeds", "files", "symbols"}
    )
    return selected_ids


def _compose(base, selected, omitted, truncated):
    pack = dict(base)
    for category in ("seeds", "files", "symbols", "relationships", "snippets"):
        pack[category] = list(base[category])
    pack["warnings"] = list(base["warnings"])
    for category, item in selected:
        pack[category].append(item)
    pack["omitted"] = list(omitted)
    pack["budget"] = dict(base["budget"])
    pack["budget"]["truncated"] = truncated
    return _with_final_estimate(pack)


def _with_final_estimate(pack):
    for _ in range(16):
        estimate = estimate_tokens(serialize_context_json(pack))
        if pack["budget"]["estimatedTokens"] == estimate:
            return pack
        pack["budget"]["estimatedTokens"] = estimate
    return pack


def _fits(pack, budget):
    return pack["budget"]["estimatedTokens"] <= budget


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
