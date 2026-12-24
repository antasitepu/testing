from typing import Any, Dict, List, Mapping, Sequence, Tuple


DEFAULT_MAX_DEPTH = 3
DEFAULT_MAX_RESULTS = 100
HARD_MAX_DEPTH = 8
HARD_MAX_RESULTS = 1000

# Impact follows the semantic flow of a change, which is not always the stored
# relationship direction. Dependency-style edges point from consumer to
# dependency and therefore traverse incoming; ownership is intentionally
# bidirectional; definitions and test associations propagate outgoing.
_IMPACT_INCOMING_KINDS = {
    "contains",
    "depends_on",
    "imports",
    "reads_table",
    "references",
    "writes_table",
}
_IMPACT_OUTGOING_KINDS = {"contains", "defines_route", "tested_by"}

LINEAGE_EDGE_KINDS = {
    "produces_fact", "included_in_snapshot", "consumes_snapshot",
    "consumes_fact", "produces_evaluation", "emits_signal",
    "emits_directive", "opens_trade", "manages_trade", "implemented_by",
    "persisted_in",
}
LINEAGE_DIRECTIONS = {"upstream", "downstream", "both"}
LINEAGE_CONTEXTS = {"shared", "live", "backtest", "all"}
LINEAGE_PLANS = {
    "ict", "smc", "rsi", "quasimodo", "trend-breakout", "mean-reversion",
}


class QueryError(ValueError):
    pass


class NodeNotFound(QueryError):
    def __init__(self, selector: str):
        self.selector = selector
        super().__init__("code graph node was not found: {}".format(selector))


class AmbiguousSelector(QueryError):
    def __init__(self, selector: str, candidates: Sequence[str]):
        self.selector = selector
        self.candidates = sorted(candidates)
        super().__init__("code graph selector is ambiguous: {}".format(selector))


class InvalidQueryLimit(QueryError):
    pass


class InvalidLineageFilter(QueryError):
    pass


def resolve_node(graph: Mapping[str, Any], selector: str) -> Dict[str, Any]:
    nodes = graph.get("nodes", ())
    matches = [node for node in nodes if node.get("id") == selector]
    if matches:
        if len(matches) > 1:
            raise AmbiguousSelector(selector, [node["id"] for node in matches])
        return matches[0]
    if ":" in selector:
        kind, label = selector.split(":", 1)
        matches = [
            node
            for node in nodes
            if node.get("kind") == kind and node.get("label") == label
        ]
        if matches:
            if len(matches) > 1:
                raise AmbiguousSelector(selector, [node["id"] for node in matches])
            return matches[0]
    for field in ("ownerFile", "label"):
        matches = [node for node in nodes if node.get(field) == selector]
        if not matches:
            continue
        if len(matches) > 1:
            raise AmbiguousSelector(selector, [node["id"] for node in matches])
        return matches[0]
    raise NodeNotFound(selector)


def explain_node(graph: Mapping[str, Any], node_id: str) -> Dict[str, Any]:
    target = _node_by_id(graph, node_id)
    incoming = sorted(
        (edge for edge in graph.get("edges", ()) if edge.get("to") == node_id),
        key=lambda edge: edge["id"],
    )
    outgoing = sorted(
        (edge for edge in graph.get("edges", ()) if edge.get("from") == node_id),
        key=lambda edge: edge["id"],
    )
    return {
        "node": target,
        "incomingEdges": incoming,
        "outgoingEdges": outgoing,
    }


def impact(
    graph: Mapping[str, Any],
    node_id: str,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_results: int = DEFAULT_MAX_RESULTS,
) -> Dict[str, Any]:
    _validate_limits(max_depth, max_results)
    source = _node_by_id(graph, node_id)
    nodes_by_id = {node["id"]: node for node in graph.get("nodes", ())}
    adjacent: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
    for edge in graph.get("edges", ()):
        kind = edge.get("kind")
        if kind in _IMPACT_OUTGOING_KINDS:
            adjacent.setdefault(edge["from"], []).append(
                (edge["to"], _traversal_step(edge, "outgoing"))
            )
        if kind in _IMPACT_INCOMING_KINDS:
            adjacent.setdefault(edge["to"], []).append(
                (edge["from"], _traversal_step(edge, "incoming"))
            )
    for steps in adjacent.values():
        steps.sort(key=_impact_step_key)

    results = []
    visited_depth = {node_id: 0}
    frontier: Dict[str, Tuple[str, Tuple[Dict[str, Any], ...]]] = {
        node_id: ("exact", ())
    }
    depth = 0
    while frontier and depth < max_depth and len(results) < max_results:
        next_depth = depth + 1
        candidates: Dict[str, Tuple[str, Tuple[Dict[str, Any], ...]]] = {}
        for current_id in sorted(frontier):
            confidence, path = frontier[current_id]
            for target_id, edge in adjacent.get(current_id, ()):
                previous_depth = visited_depth.get(target_id)
                if previous_depth is not None and previous_depth < next_depth:
                    continue
                next_confidence = (
                    "exact"
                    if confidence == "exact" and edge["confidence"] == "exact"
                    else "inferred"
                )
                next_path = path + (edge,)
                candidate = (next_confidence, next_path)
                current = candidates.get(target_id)
                if current is None or _path_key(candidate) < _path_key(current):
                    candidates[target_id] = candidate

        ordered_ids = sorted(
            candidates,
            key=lambda candidate_id: (
                candidates[candidate_id][0] != "exact",
                candidate_id,
                _path_ids(candidates[candidate_id][1]),
            ),
        )
        remaining = max_results - len(results)
        retained_ids = ordered_ids[:remaining]
        frontier = {}
        for target_id in retained_ids:
            confidence, path = candidates[target_id]
            visited_depth[target_id] = next_depth
            frontier[target_id] = (confidence, path)
            target = nodes_by_id.get(target_id)
            if target is None:
                continue
            results.append(
                {
                    "node": target,
                    "depth": next_depth,
                    "confidence": confidence,
                    "path": list(path),
                    "verificationCandidate": target.get("kind") == "test",
                }
            )
        depth = next_depth

    return {
        "source": source,
        "maxDepth": max_depth,
        "maxResults": max_results,
        "results": results,
    }


def lineage(
    graph: Mapping[str, Any],
    node_id: str,
    direction: str = "both",
    context: str = "all",
    plan: str = None,
    max_depth: int = 4,
    max_results: int = DEFAULT_MAX_RESULTS,
    explain: bool = False,
) -> Dict[str, Any]:
    _validate_lineage_filters(direction, context, plan)
    _validate_limits(max_depth, max_results)
    source = _node_by_id(graph, node_id)
    nodes_by_id = {node["id"]: node for node in graph.get("nodes", ())}
    adjacent: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
    for edge in graph.get("edges", ()):
        if not _is_selected_lineage_edge(edge, context, plan):
            continue
        if direction in {"downstream", "both"}:
            adjacent.setdefault(edge["from"], []).append(
                (edge["to"], _traversal_step(edge, "downstream"))
            )
        if direction in {"upstream", "both"}:
            adjacent.setdefault(edge["to"], []).append(
                (edge["from"], _traversal_step(edge, "upstream"))
            )
    for steps in adjacent.values():
        steps.sort(key=_lineage_step_key)

    results = []
    visited_depth = {node_id: 0}
    frontier: Dict[str, Tuple[Dict[str, Any], ...]] = {node_id: ()}
    depth = 0
    while frontier and depth < max_depth and len(results) < max_results:
        next_depth = depth + 1
        candidates: Dict[str, Tuple[Dict[str, Any], ...]] = {}
        for current_id in sorted(frontier):
            path = frontier[current_id]
            for target_id, edge in adjacent.get(current_id, ()):
                if target_id in visited_depth:
                    continue
                candidate = path + (edge,)
                current = candidates.get(target_id)
                if current is None or _lineage_path_key(candidate) < _lineage_path_key(current):
                    candidates[target_id] = candidate

        ordered_ids = sorted(
            candidates,
            key=lambda candidate_id: (candidate_id, _path_ids(candidates[candidate_id])),
        )
        remaining = max_results - len(results)
        frontier = {}
        for target_id in ordered_ids[:remaining]:
            path = candidates[target_id]
            target = nodes_by_id.get(target_id)
            if target is None:
                continue
            visited_depth[target_id] = next_depth
            frontier[target_id] = path
            results.append(
                {
                    "node": target,
                    "depth": next_depth,
                    "path": _lineage_path(path, explain),
                    "executionContexts": sorted(
                        {step["attributes"]["executionContext"] for step in path}
                    ),
                }
            )
        depth = next_depth

    return {
        "source": source,
        "direction": direction,
        "context": context,
        "plan": plan,
        "maxDepth": max_depth,
        "maxResults": max_results,
        "explain": explain,
        "results": results,
    }


def _node_by_id(graph: Mapping[str, Any], node_id: str) -> Dict[str, Any]:
    for node in graph.get("nodes", ()):
        if node.get("id") == node_id:
            return node
    raise NodeNotFound(node_id)


def _validate_limits(max_depth: int, max_results: int) -> None:
    if (
        not isinstance(max_depth, int)
        or isinstance(max_depth, bool)
        or max_depth < 0
        or max_depth > HARD_MAX_DEPTH
    ):
        raise InvalidQueryLimit(
            "max depth must be between 0 and {}".format(HARD_MAX_DEPTH)
        )
    if (
        not isinstance(max_results, int)
        or isinstance(max_results, bool)
        or max_results < 1
        or max_results > HARD_MAX_RESULTS
    ):
        raise InvalidQueryLimit(
            "max results must be between 1 and {}".format(HARD_MAX_RESULTS)
        )


def _validate_lineage_filters(direction: str, context: str, plan: str) -> None:
    if direction not in LINEAGE_DIRECTIONS:
        raise InvalidLineageFilter("unsupported lineage direction: {}".format(direction))
    if context not in LINEAGE_CONTEXTS:
        raise InvalidLineageFilter("unsupported lineage context: {}".format(context))
    if plan is not None and plan not in LINEAGE_PLANS:
        raise InvalidLineageFilter("unsupported lineage plan: {}".format(plan))


def _is_selected_lineage_edge(
    edge: Mapping[str, Any], context: str, plan: str
) -> bool:
    if edge.get("kind") not in LINEAGE_EDGE_KINDS:
        return False
    attributes = edge.get("attributes", {})
    if edge.get("confidence") != "exact":
        return False
    if attributes.get("layer") != "trading_lineage":
        return False
    edge_context = attributes.get("executionContext")
    allowed_contexts = {
        "shared": {"shared"},
        "live": {"shared", "live"},
        "backtest": {"shared", "backtest"},
    }
    if context != "all" and edge_context not in allowed_contexts[context]:
        return False
    edge_plan = attributes.get("plan")
    return not (plan is not None and edge_plan and edge_plan != plan)


def _lineage_step_key(step: Tuple[str, Mapping[str, Any]]) -> Tuple[str, str, str]:
    target_id, edge = step
    return (target_id, edge.get("id", ""), edge.get("traversalDirection", ""))


def _lineage_path_key(path: Sequence[Mapping[str, Any]]) -> Tuple[str, ...]:
    return _path_ids(path)


def _lineage_path(
    path: Sequence[Mapping[str, Any]], explain: bool
) -> List[Dict[str, Any]]:
    if explain:
        return [dict(step) for step in path]
    return [
        {
            "id": step["id"],
            "kind": step["kind"],
            "from": step["from"],
            "to": step["to"],
            "executionContext": step["attributes"]["executionContext"],
            "traversalDirection": step["traversalDirection"],
        }
        for step in path
    ]


def _impact_step_key(
    step: Tuple[str, Mapping[str, Any]]
) -> Tuple[bool, str, str]:
    target_id, edge = step
    return (edge.get("confidence") != "exact", target_id, edge.get("id", ""))


def _traversal_step(edge: Mapping[str, Any], direction: str) -> Dict[str, Any]:
    step = dict(edge)
    step["traversalDirection"] = direction
    return step


def _path_key(
    candidate: Tuple[str, Tuple[Dict[str, Any], ...]]
) -> Tuple[bool, Tuple[str, ...]]:
    confidence, path = candidate
    return (confidence != "exact", _path_ids(path))


def _path_ids(path: Sequence[Mapping[str, Any]]) -> Tuple[str, ...]:
    return tuple(edge["id"] for edge in path)
