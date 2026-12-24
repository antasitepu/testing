import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .model import (
    EXECUTION_CONTEXTS,
    LINEAGE_EDGE_KINDS,
    LINEAGE_NODE_KINDS,
    Edge,
    Evidence,
    Node,
    _validate_repository_path,
    stable_id,
)


@dataclass(frozen=True, order=True)
class LineageNodeObservation:
    kind: str
    semantic_key: str
    label: str
    owner_file: str
    symbol: str
    line: int
    detail: str


@dataclass(frozen=True, order=True)
class LineageRelationObservation:
    kind: str
    source_kind: str
    source_key: str
    target_kind: str
    target_key: str
    execution_context: str
    path: str
    line: int
    detail: str
    evidence_kind: str
    plan: str = ""


@dataclass(frozen=True, order=True)
class LineageWarning:
    code: str
    path: str
    line: int
    detail: str


@dataclass(frozen=True)
class LineageResolution:
    nodes: Tuple[Node, ...]
    edges: Tuple[Edge, ...]
    warnings: Tuple[str, ...]


CONTRACTS = {
    "Candle": ("candle_contract", "market_domain::Candle"),
    "CanonicalMarketSnapshot": (
        "market_snapshot",
        "analysis_domain::CanonicalMarketSnapshot",
    ),
    "PlanEvaluation": ("evaluation_contract", "analysis_plans::PlanEvaluation"),
    "EvaluationCommit": (
        "evaluation_contract",
        "analysis_service::EvaluationCommit",
    ),
    "SignalDefinition": (
        "signal_contract",
        "analysis_domain::SignalDefinition",
    ),
    "ManagementDirective": (
        "directive_contract",
        "analysis_domain::ManagementDirective",
    ),
    "VirtualTrade": (
        "virtual_trade_contract",
        "execution_domain::VirtualTrade",
    ),
    "BacktestTrade": (
        "virtual_trade_contract",
        "backtest_engine::BacktestTrade",
    ),
}
PLAN_EVALUATORS = {
    "IctEvaluator": ("Ict", "ict"),
    "SmcEvaluator": ("Smc", "smc"),
    "RsiEvaluator": ("Rsi", "rsi"),
    "QuasimodoEvaluator": ("Quasimodo", "quasimodo"),
    "TrendBreakoutEvaluator": ("TrendBreakout", "trend-breakout"),
    "MeanReversionEvaluator": ("MeanReversion", "mean-reversion"),
}

_RELATION_ENDPOINT_PAIRS = {
    "produces_fact": {("candle_contract", "fact_kind")},
    "included_in_snapshot": {("fact_kind", "market_snapshot")},
    "consumes_snapshot": {("market_snapshot", "plan_evaluator")},
    "consumes_fact": {("fact_kind", "plan_evaluator")},
    "produces_evaluation": {
        ("plan_evaluator", "evaluation_contract"),
        ("evaluation_contract", "evaluation_contract"),
    },
    "emits_signal": {("evaluation_contract", "signal_contract")},
    "emits_directive": {("evaluation_contract", "directive_contract")},
    "opens_trade": {("signal_contract", "virtual_trade_contract")},
    "manages_trade": {("directive_contract", "virtual_trade_contract")},
    "persisted_in": {
        ("candle_contract", "database_table"),
        ("evaluation_contract", "database_table"),
        ("signal_contract", "database_table"),
        ("directive_contract", "database_table"),
        ("virtual_trade_contract", "database_table"),
    },
}


_FACT_PREFIX = "analysis_domain::FactKind::"
_PLAN_PREFIX = "analysis_plans::PlanKind::"
_PLAN_LABELS = {
    "Ict": "ICT",
    "Smc": "SMC",
    "Rsi": "RSI",
    "Quasimodo": "Quasimodo",
    "TrendBreakout": "Trend Breakout",
    "MeanReversion": "Mean Reversion",
}
_DECLARATION_RE = re.compile(
    r"(?m)^[ \t]*(?:pub(?:\([^\n)]*\))?[ \t]+)?"
    r"(?P<declaration>struct|enum)[ \t]+(?P<symbol>[A-Za-z_][A-Za-z0-9_]*)"
)
_PLAN_IMPL_RE = re.compile(
    r"(?m)^[ \t]*impl(?:[ \t]*<[^>{}\n]*>)?[ \t]+PlanEvaluator[ \t]+for[ \t]+"
    r"(?P<symbol>[A-Za-z_][A-Za-z0-9_]*)[^{;]*\{"
)
_FUNCTION_RE = re.compile(
    r"(?m)^[ \t]*(?:pub(?:\([^\n)]*\))?[ \t]+)?"
    r"(?:(?:async|const|unsafe)[ \t]+)*fn[ \t]+"
    r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\b"
)
_CFG_TEST_MODULE_RE = re.compile(
    r"(?ms)^[ \t]*#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]\s*"
    r"(?:#\s*\[[^\]]*\]\s*)*"
    r"(?:pub(?:\([^\n)]*\))?[ \t]+)?mod[ \t]+"
    r"[A-Za-z_][A-Za-z0-9_]*[ \t]*\{"
)
_FACT_LITERAL_RE = re.compile(r"\bFactKind::(?P<variant>[A-Za-z_][A-Za-z0-9_]*)\b")


@dataclass(frozen=True)
class _Block:
    name: str
    start: int
    open_brace: int
    close_brace: int

    @property
    def end(self) -> int:
        return self.close_brace + 1


def scan_trading_lineage(
    path: str,
    content: str,
    masked_rust: str,
) -> Tuple[
    Tuple[LineageNodeObservation, ...],
    Tuple[LineageRelationObservation, ...],
    Tuple[LineageWarning, ...],
]:
    if not _is_production_path(path):
        return (), (), ()
    comments_masked = masked_rust
    code_masked = _mask_rust_literals(comments_masked)
    production_code, production_comments = _exclude_cfg_test_modules(
        code_masked, comments_masked
    )
    nodes: List[LineageNodeObservation] = []
    relations: List[LineageRelationObservation] = []
    warnings: List[LineageWarning] = []

    declarations = _top_level_declarations(production_code)
    for match in declarations:
        symbol = match.group("symbol")
        if symbol in CONTRACTS:
            contract_kind, semantic_key = CONTRACTS[symbol]
            nodes.append(
                LineageNodeObservation(
                    contract_kind,
                    semantic_key,
                    symbol,
                    path,
                    symbol,
                    _line_number(content, match.start("symbol")),
                    "{} {}".format(match.group("declaration"), symbol),
                )
            )

    _scan_fact_kind_declarations(
        path, content, production_code, declarations, nodes, warnings
    )
    _scan_contract_structure(
        path, content, production_code, declarations, relations, warnings
    )
    _scan_plan_evaluators(
        path, content, production_code, nodes, relations, warnings
    )

    _scan_fact_orchestration(path, content, production_code, relations)
    _scan_worker_orchestration(path, content, production_code, relations)
    _scan_replay_orchestration(path, content, production_code, relations)
    _scan_tracker_orchestration(path, content, production_code, relations)
    _scan_persistence(
        path,
        content,
        production_code,
        production_comments,
        relations,
    )

    return (
        tuple(sorted(set(nodes))),
        tuple(sorted(set(relations))),
        tuple(sorted(set(warnings))),
    )


def resolve_trading_lineage(
    base_nodes: Iterable[Node],
    node_observations: Iterable[LineageNodeObservation],
    relation_observations: Iterable[LineageRelationObservation],
) -> LineageResolution:
    base_nodes_by_id = {node.id: node for node in base_nodes}
    unique_node_observations = tuple(sorted(set(node_observations)))
    observations_by_identity: Dict[
        Tuple[str, str], Tuple[LineageNodeObservation, ...]
    ] = {}
    for observation in unique_node_observations:
        identity = (observation.kind, observation.semantic_key)
        observations_by_identity[identity] = (
            observations_by_identity.get(identity, ()) + (observation,)
        )
    ambiguous_node_identities = {
        identity
        for identity, observations in observations_by_identity.items()
        if len(observations) > 1
    }
    resolved_observations_by_identity = {
        identity: observations
        for identity, observations in observations_by_identity.items()
        if identity not in ambiguous_node_identities
    }

    nodes = tuple(
        _resolved_lineage_node(observations[0])
        for _, observations in sorted(resolved_observations_by_identity.items())
    )
    endpoints = {
        (node.kind, node.attributes["semanticKey"]): node.id for node in nodes
    }
    edge_groups: Dict[Tuple[str, str, str], Dict[str, object]] = {}
    warnings = {
        _ambiguous_node_warning(observations)
        for identity, observations in observations_by_identity.items()
        if identity in ambiguous_node_identities
    }

    for observations in resolved_observations_by_identity.values():
        observation = observations[0]
        source = stable_id(observation.kind, observation.semantic_key)
        target = stable_id(
            "rust_symbol", observation.owner_file, observation.symbol
        )
        if target not in base_nodes_by_id:
            warnings.add(
                _unresolved_endpoint_warning(
                    observation.owner_file,
                    observation.line,
                    "implemented_by",
                    "rust_symbol",
                    "{}::{}".format(observation.owner_file, observation.symbol),
                )
            )
            continue
        _add_resolved_edge_observation(
            edge_groups,
            "implemented_by",
            source,
            target,
            "shared",
            "",
            Evidence(
                observation.owner_file,
                observation.line,
                observation.detail,
                "structural",
            ),
        )

    for observation in sorted(set(relation_observations)):
        source_identity = (observation.source_kind, observation.source_key)
        target_identity = (observation.target_kind, observation.target_key)
        if (
            source_identity in ambiguous_node_identities
            or target_identity in ambiguous_node_identities
        ):
            continue
        source_ids = _resolve_observation_endpoint(
            observation.source_kind,
            observation.source_key,
            endpoints,
            base_nodes_by_id,
        )
        target_ids = _resolve_observation_endpoint(
            observation.target_kind,
            observation.target_key,
            endpoints,
            base_nodes_by_id,
        )
        if not source_ids:
            warnings.add(
                _unresolved_endpoint_warning(
                    observation.path,
                    observation.line,
                    observation.kind,
                    observation.source_kind,
                    observation.source_key,
                )
            )
        if not target_ids:
            warnings.add(
                _unresolved_endpoint_warning(
                    observation.path,
                    observation.line,
                    observation.kind,
                    observation.target_kind,
                    observation.target_key,
                )
            )
        if not source_ids or not target_ids:
            continue
        evidence = Evidence(
            observation.path,
            observation.line,
            observation.detail,
            observation.evidence_kind,
        )
        for source in source_ids:
            for target in target_ids:
                _add_resolved_edge_observation(
                    edge_groups,
                    observation.kind,
                    source,
                    target,
                    observation.execution_context,
                    observation.plan,
                    evidence,
                )

    edges = []
    for key, group in sorted(
        edge_groups.items(),
        key=lambda item: stable_id("edge", *item[0]),
    ):
        if len(group["plans"]) > 1:
            warnings.add(_ambiguous_relation_plan_warning(key, group))
            continue
        edges.append(_resolved_lineage_edge(key, group))
    return LineageResolution(nodes, tuple(edges), tuple(sorted(warnings)))


def _resolved_lineage_node(observation: LineageNodeObservation) -> Node:
    attributes = {
        "executionContext": "shared",
        "layer": "trading_lineage",
        "semanticKey": observation.semantic_key,
    }
    if observation.kind == "plan_evaluator":
        plan = PLAN_EVALUATORS.get(observation.symbol, ("", ""))[1]
        if not plan:
            raise ValueError("unknown plan evaluator observation: {}".format(observation.symbol))
        attributes["plan"] = plan
    return Node(
        stable_id(observation.kind, observation.semantic_key),
        observation.kind,
        observation.label,
        observation.owner_file,
        attributes,
    )


def _resolve_observation_endpoint(
    kind: str,
    semantic_key: str,
    endpoints: Dict[Tuple[str, str], str],
    base_nodes_by_id: Dict[str, Node],
) -> Tuple[str, ...]:
    if kind == "fact_kind" and semantic_key == _FACT_PREFIX + "*":
        return tuple(
            sorted(
                node_id
                for (node_kind, _), node_id in endpoints.items()
                if node_kind == "fact_kind"
            )
        )
    if kind == "database_table":
        node_id = stable_id("database_table", semantic_key)
        return (node_id,) if node_id in base_nodes_by_id else ()
    node_id = endpoints.get((kind, semantic_key))
    return (node_id,) if node_id is not None else ()


def _add_resolved_edge_observation(
    groups: Dict[Tuple[str, str, str], Dict[str, object]],
    kind: str,
    source: str,
    target: str,
    execution_context: str,
    plan: str,
    evidence: Evidence,
) -> None:
    key = (kind, source, target)
    group = groups.setdefault(
        key,
        {"contexts": set(), "plans": set(), "evidence": set()},
    )
    group["contexts"].add(execution_context)
    group["plans"].add(plan)
    group["evidence"].add(evidence)


def _resolved_lineage_edge(
    key: Tuple[str, str, str], group: Dict[str, object]
) -> Edge:
    kind, source, target = key
    contexts = group["contexts"]
    plans = group["plans"]
    if "shared" in contexts or {"live", "backtest"}.issubset(contexts):
        execution_context = "shared"
    else:
        execution_context = next(iter(contexts))
    attributes = {
        "executionContext": execution_context,
        "layer": "trading_lineage",
    }
    plan = next(iter(plans))
    if plan:
        attributes["plan"] = plan
    evidence = tuple(
        sorted(
            group["evidence"],
            key=lambda item: (
                item.path,
                item.line,
                item.detail,
                item.evidence_kind or "",
            ),
        )
    )
    return Edge(
        stable_id("edge", kind, source, target),
        kind,
        source,
        target,
        "exact",
        evidence,
        attributes,
    )


def _unresolved_endpoint_warning(
    path: str, line: int, relation_kind: str, endpoint_kind: str, endpoint_key: str
) -> str:
    return (
        "unresolved_lineage_endpoint:{}:{}: {} endpoint {}:{} is not declared"
    ).format(path, line, relation_kind, endpoint_kind, endpoint_key)


def _ambiguous_node_warning(
    observations: Sequence[LineageNodeObservation],
) -> str:
    first = min(observations)
    return (
        "ambiguous_lineage_node:{}:{}: {}:{} has conflicting observations"
    ).format(first.owner_file, first.line, first.kind, first.semantic_key)


def _ambiguous_relation_plan_warning(
    key: Tuple[str, str, str], group: Dict[str, object]
) -> str:
    first = min(
        group["evidence"],
        key=lambda item: (
            item.path,
            item.line,
            item.detail,
            item.evidence_kind or "",
        ),
    )
    return (
        "ambiguous_lineage_relation_plan:{}:{}: {} has conflicting plans {}"
    ).format(
        first.path,
        first.line,
        stable_id("edge", *key),
        ", ".join(sorted(group["plans"])),
    )


def validate_lineage_node_observation(observation: LineageNodeObservation) -> None:
    if observation.kind not in LINEAGE_NODE_KINDS:
        raise ValueError("unsupported lineage node kind")
    _validate_repository_path(observation.owner_file)
    if observation.kind == "fact_kind":
        if (
            observation.symbol != "FactKind"
            or observation.semantic_key != _FACT_PREFIX + observation.label
            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", observation.label) is None
        ):
            raise ValueError("invalid FactKind lineage observation")
        return
    if observation.kind == "plan_evaluator":
        evaluator = PLAN_EVALUATORS.get(observation.symbol)
        if evaluator is None:
            raise ValueError("unsupported plan evaluator observation")
        variant, _ = evaluator
        if (
            observation.semantic_key != _PLAN_PREFIX + variant
            or observation.label != _PLAN_LABELS[variant]
        ):
            raise ValueError("invalid plan evaluator lineage observation")
        return
    if CONTRACTS.get(observation.label) != (
        observation.kind,
        observation.semantic_key,
    ):
        raise ValueError("invalid contract lineage observation")


def validate_lineage_relation_observation(
    observation: LineageRelationObservation,
) -> None:
    if observation.kind not in LINEAGE_EDGE_KINDS or observation.kind == "implemented_by":
        raise ValueError("unsupported lineage relation kind")
    if (observation.source_kind, observation.target_kind) not in _RELATION_ENDPOINT_PAIRS.get(
        observation.kind, set()
    ):
        raise ValueError("invalid lineage relation endpoints")
    if observation.execution_context not in EXECUTION_CONTEXTS:
        raise ValueError("unsupported lineage execution context")
    if observation.evidence_kind not in {"literal", "structural"}:
        raise ValueError("unsupported lineage evidence kind")
    _validate_repository_path(observation.path)
    _validate_relation_semantic_key(
        observation.source_kind,
        observation.source_key,
        observation.kind == "included_in_snapshot",
    )
    _validate_relation_semantic_key(observation.target_kind, observation.target_key)
    evaluator_keys = (
        key
        for kind, key in (
            (observation.source_kind, observation.source_key),
            (observation.target_kind, observation.target_key),
        )
        if kind == "plan_evaluator"
    )
    evaluator_plans = {
        _plan_slug_for_semantic_key(key) for key in evaluator_keys
    }
    if evaluator_plans:
        if not observation.plan or observation.plan not in {
            plan for _, plan in PLAN_EVALUATORS.values()
        }:
            raise ValueError("invalid lineage relation plan")
        if observation.plan not in evaluator_plans:
            raise ValueError("lineage relation plan does not match evaluator")
    elif observation.plan:
        raise ValueError("lineage relation plan requires a plan evaluator")


def _validate_relation_semantic_key(
    kind: str, semantic_key: str, wildcard_allowed: bool = False
) -> None:
    if kind == "fact_kind":
        if wildcard_allowed and semantic_key == _FACT_PREFIX + "*":
            return
        variant = semantic_key.removeprefix(_FACT_PREFIX)
        if (
            semantic_key == variant
            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variant) is None
        ):
            raise ValueError("invalid FactKind semantic key")
        return
    if kind == "plan_evaluator":
        _plan_slug_for_semantic_key(semantic_key)
        return
    if kind == "database_table":
        return
    if (kind, semantic_key) not in set(CONTRACTS.values()):
        raise ValueError("invalid contract semantic key")


def _plan_slug_for_semantic_key(semantic_key: str) -> str:
    for variant, plan in PLAN_EVALUATORS.values():
        if semantic_key == _PLAN_PREFIX + variant:
            return plan
    raise ValueError("invalid plan evaluator semantic key")


def _scan_fact_kind_declarations(
    path: str,
    content: str,
    code: str,
    declarations: Sequence[re.Match],
    nodes: List[LineageNodeObservation],
    warnings: List[LineageWarning],
) -> None:
    for match in declarations:
        if match.group("declaration") != "enum" or match.group("symbol") != "FactKind":
            continue
        block = _declaration_block(code, match)
        if block is None:
            warnings.append(
                LineageWarning(
                    "unresolved_lineage_contract",
                    path,
                    _line_number(content, match.start()),
                    "FactKind enum does not have a balanced body",
                )
            )
            continue
        body_start = block.open_brace + 1
        for segment_start, segment in _top_level_comma_segments(
            code[body_start:block.close_brace]
        ):
            candidate = segment.strip()
            if not candidate:
                continue
            identifier = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", candidate)
            absolute = body_start + segment_start + len(segment) - len(segment.lstrip())
            if identifier is None:
                warnings.append(
                    LineageWarning(
                        "unresolved_lineage_contract",
                        path,
                        _line_number(content, absolute),
                        "FactKind variant is not an identifier-only variant",
                    )
                )
                continue
            variant = identifier.group(0)
            nodes.append(
                LineageNodeObservation(
                    "fact_kind",
                    _FACT_PREFIX + variant,
                    variant,
                    path,
                    "FactKind",
                    _line_number(content, absolute),
                    "FactKind::{}".format(variant),
                )
            )


def _scan_contract_structure(
    path: str,
    content: str,
    code: str,
    declarations: Sequence[re.Match],
    relations: List[LineageRelationObservation],
    warnings: List[LineageWarning],
) -> None:
    for match in declarations:
        symbol = match.group("symbol")
        if symbol not in {
            "CanonicalMarketSnapshot",
            "PlanEvaluation",
            "EvaluationCommit",
        }:
            continue
        block = _declaration_block(code, match)
        if block is None:
            warnings.append(
                LineageWarning(
                    "unresolved_lineage_contract",
                    path,
                    _line_number(content, match.start()),
                    "{} declaration does not have a balanced body".format(symbol),
                )
            )
            continue
        body = code[block.open_brace + 1:block.close_brace]
        body_offset = block.open_brace + 1
        if symbol == "CanonicalMarketSnapshot":
            anchor = re.search(r"\bTimeframeFacts\b", body)
            if anchor is not None:
                relations.append(
                    _relation(
                        "included_in_snapshot",
                        "fact_kind",
                        _FACT_PREFIX + "*",
                        "market_snapshot",
                        CONTRACTS[symbol][1],
                        "shared",
                        path,
                        content,
                        body_offset + anchor.start(),
                        "TimeframeFacts snapshot field",
                        "structural",
                    )
                )
        elif symbol == "PlanEvaluation":
            _append_typed_field_relations(
                relations,
                path,
                content,
                body,
                body_offset,
                "analysis_plans::PlanEvaluation",
                "shared",
            )
        else:
            _append_typed_field_relations(
                relations,
                path,
                content,
                body,
                body_offset,
                "analysis_service::EvaluationCommit",
                "live",
            )


def _append_typed_field_relations(
    relations: List[LineageRelationObservation],
    path: str,
    content: str,
    body: str,
    body_offset: int,
    source_key: str,
    execution_context: str,
) -> None:
    for contract, relation_kind in (
        ("SignalDefinition", "emits_signal"),
        ("ManagementDirective", "emits_directive"),
    ):
        match = re.search(r"\b{}\b".format(contract), body)
        if match is None:
            continue
        target_kind, target_key = CONTRACTS[contract]
        relations.append(
            _relation(
                relation_kind,
                "evaluation_contract",
                source_key,
                target_kind,
                target_key,
                execution_context,
                path,
                content,
                body_offset + match.start(),
                "{} typed field".format(contract),
                "structural",
            )
        )


def _scan_plan_evaluators(
    path: str,
    content: str,
    code: str,
    nodes: List[LineageNodeObservation],
    relations: List[LineageRelationObservation],
    warnings: List[LineageWarning],
) -> None:
    valid_evaluators = []
    evaluator_impl_ranges = []
    functions = _function_blocks(code)
    for match in _PLAN_IMPL_RE.finditer(code):
        if _brace_depth_at(code, match.start()) != 0:
            continue
        symbol = match.group("symbol")
        line = _line_number(content, match.start())
        close = _balanced_close(code, match.end() - 1)
        evaluator_impl_ranges.append(
            (match.start(), close if close is not None else len(code))
        )
        if close is None:
            warnings.append(
                LineageWarning(
                    "unresolved_lineage_contract",
                    path,
                    line,
                    "PlanEvaluator implementation does not have a balanced body",
                )
            )
            continue
        if symbol not in PLAN_EVALUATORS:
            warnings.append(
                LineageWarning(
                    "unsupported_plan_evaluator",
                    path,
                    line,
                    "unsupported PlanEvaluator implementation: {}".format(symbol),
                )
            )
            continue
        expected_variant, plan = PLAN_EVALUATORS[symbol]
        impl_body = code[match.end():close]
        impl_offset = match.end()
        kind_variants, kind_offset = _plan_kind_variants(
            impl_body, impl_offset, code
        )
        if len(kind_variants) != 1 or kind_variants[0] != expected_variant:
            warning_offset = (
                kind_offset
                if kind_offset is not None
                else match.start()
            )
            if len(kind_variants) > 1:
                detail = (
                    "{} must declare exactly one PlanKind variant; found {}".format(
                        symbol, ", ".join(kind_variants)
                    )
                )
            else:
                actual = kind_variants[0] if kind_variants else "missing"
                detail = "{} must declare PlanKind::{}; found {}".format(
                    symbol, expected_variant, actual
                )
            warnings.append(
                LineageWarning(
                    "unsupported_plan_evaluator",
                    path,
                    _line_number(content, warning_offset),
                    detail,
                )
            )
            continue
        semantic_key = _PLAN_PREFIX + expected_variant
        nodes.append(
            LineageNodeObservation(
                "plan_evaluator",
                semantic_key,
                _PLAN_LABELS[expected_variant],
                path,
                symbol,
                line,
                "impl PlanEvaluator for {}".format(symbol),
            )
        )
        valid_evaluators.append((semantic_key, plan, match.start(), close))

        evaluate_method = next(
            (
                function
                for function in functions
                if function.name == "evaluate"
                and match.start() <= function.start
                and function.end <= close + 1
            ),
            None,
        )
        evaluate_signature = (
            code[evaluate_method.start:evaluate_method.open_brace]
            if evaluate_method is not None
            else ""
        )
        signature_offset = evaluate_method.start if evaluate_method is not None else 0
        parameter_start, parameter_end = _function_parameter_span(evaluate_signature)
        parameters = evaluate_signature[parameter_start:parameter_end]
        return_tail = evaluate_signature[parameter_end + 1:]
        return_arrow = return_tail.find("->")
        if return_arrow >= 0:
            return_offset = parameter_end + 1 + return_arrow + 2
            return_type = evaluate_signature[return_offset:]
        else:
            return_offset = 0
            return_type = ""
        snapshot = re.search(r"\bCanonicalMarketSnapshot\b", parameters)
        if snapshot is not None:
            relations.append(
                _relation(
                    "consumes_snapshot",
                    "market_snapshot",
                    CONTRACTS["CanonicalMarketSnapshot"][1],
                    "plan_evaluator",
                    semantic_key,
                    "shared",
                    path,
                    content,
                    signature_offset + parameter_start + snapshot.start(),
                    "CanonicalMarketSnapshot evaluator input",
                    "structural",
                    plan,
                )
            )
        return_contract = re.search(r"\bPlanEvaluation\b", return_type)
        if return_contract is not None:
            relations.append(
                _relation(
                    "produces_evaluation",
                    "plan_evaluator",
                    semantic_key,
                    "evaluation_contract",
                    CONTRACTS["PlanEvaluation"][1],
                    "shared",
                    path,
                    content,
                    signature_offset + return_offset + return_contract.start(),
                    "PlanEvaluation evaluator output",
                    "structural",
                    plan,
                )
            )

    fact_literals = tuple(_FACT_LITERAL_RE.finditer(code))
    for fact in fact_literals:
        owners = [
            (semantic_key, plan)
            for semantic_key, plan, start, end in valid_evaluators
            if start <= fact.start() <= end
        ]
        if len(owners) == 1:
            semantic_key, plan = owners[0]
            _append_evaluator_fact(relations, path, content, fact, semantic_key, plan)
            continue
        inside_evaluator_impl = any(
            start <= fact.start() <= end
            for start, end in evaluator_impl_ranges
        )
        if inside_evaluator_impl:
            continue
        if len(valid_evaluators) == 1:
            semantic_key, plan, _, _ = valid_evaluators[0]
            _append_evaluator_fact(relations, path, content, fact, semantic_key, plan)
        elif len(valid_evaluators) > 1:
            warnings.append(
                LineageWarning(
                    "unresolved_lineage_contract",
                    path,
                    _line_number(content, fact.start()),
                    "FactKind literal is ambiguous across multiple PlanEvaluator implementations",
                )
            )


def _append_evaluator_fact(
    relations: List[LineageRelationObservation],
    path: str,
    content: str,
    fact: re.Match,
    semantic_key: str,
    plan: str,
) -> None:
    variant = fact.group("variant")
    relations.append(
        _relation(
            "consumes_fact",
            "fact_kind",
            _FACT_PREFIX + variant,
            "plan_evaluator",
            semantic_key,
            "shared",
            path,
            content,
            fact.start(),
            "FactKind::{}".format(variant),
            "literal",
            plan,
        )
    )


def _plan_kind_variants(
    impl_body: str, impl_offset: int, full_code: str
) -> Tuple[Tuple[str, ...], Optional[int]]:
    impl_depth = _brace_depth_at(full_code, impl_offset)
    kind_method = next(
        (
            match
            for match in re.finditer(r"\bfn[ \t]+kind\b", impl_body)
            if _brace_depth_at(full_code, impl_offset + match.start()) == impl_depth
        ),
        None,
    )
    if kind_method is None:
        return (), None
    absolute = impl_offset + kind_method.start()
    opening = full_code.find("{", absolute)
    terminator = full_code.find(";", absolute)
    if opening < 0 or (terminator >= 0 and terminator < opening):
        return (), None
    closing = _balanced_close(full_code, opening)
    if closing is None:
        return (), None
    literals = tuple(
        re.finditer(
            r"\bPlanKind::(?P<variant>[A-Za-z_][A-Za-z0-9_]*)\b",
            full_code[opening:closing],
        )
    )
    if not literals:
        return (), None
    variants = tuple(sorted({literal.group("variant") for literal in literals}))
    return variants, opening + literals[0].start()


def _function_parameter_span(signature: str) -> Tuple[int, int]:
    opening = signature.find("(")
    if opening < 0:
        return 0, 0
    depth = 0
    for offset in range(opening, len(signature)):
        if signature[offset] == "(":
            depth += 1
        elif signature[offset] == ")":
            depth -= 1
            if depth == 0:
                return opening + 1, offset
    return 0, 0


def _scan_fact_orchestration(
    path: str,
    content: str,
    code: str,
    relations: List[LineageRelationObservation],
) -> None:
    if path != "apps/server/src/runtime/facts.rs":
        return
    for function in _function_blocks(code):
        if function.name != "build_facts":
            continue
        function_text = code[function.start:function.end]
        if re.search(r"\bCandle\b", function_text) is None:
            continue
        for fact in _FACT_LITERAL_RE.finditer(function_text):
            variant = fact.group("variant")
            relations.append(
                _relation(
                    "produces_fact",
                    "candle_contract",
                    CONTRACTS["Candle"][1],
                    "fact_kind",
                    _FACT_PREFIX + variant,
                    "live",
                    path,
                    content,
                    function.start + fact.start(),
                    "FactKind::{} produced by build_facts".format(variant),
                    "literal",
                )
            )


def _scan_worker_orchestration(
    path: str,
    content: str,
    code: str,
    relations: List[LineageRelationObservation],
) -> None:
    if path != "crates/analysis-service/src/worker.rs":
        return
    evaluation = re.search(r"\.\s*evaluate\s*\(", code)
    commit = re.search(r"\bEvaluationCommit\b", code)
    if evaluation is None or commit is None:
        return
    relations.append(
        _relation(
            "produces_evaluation",
            "evaluation_contract",
            CONTRACTS["PlanEvaluation"][1],
            "evaluation_contract",
            CONTRACTS["EvaluationCommit"][1],
            "live",
            path,
            content,
            evaluation.start(),
            "evaluator.evaluate result collected into EvaluationCommit",
            "structural",
        )
    )


def _scan_replay_orchestration(
    path: str,
    content: str,
    code: str,
    relations: List[LineageRelationObservation],
) -> None:
    if path != "crates/backtest-engine/src/replay.rs":
        return
    replay_frame = _named_declaration_block(code, "ReplayFrame")
    evaluate = re.search(r"\bevaluator\s*\.\s*evaluate\s*\(", code)
    snapshot = None
    directives = None
    if replay_frame is not None:
        frame_body = code[replay_frame.open_brace + 1:replay_frame.close_brace]
        frame_offset = replay_frame.open_brace + 1
        snapshot_match = re.search(
            r"\bsnapshot\s*:\s*CanonicalMarketSnapshot\b", frame_body
        )
        directives_match = re.search(
            r"\bdirectives\s*:\s*Vec\s*<\s*ManagementDirective\s*>", frame_body
        )
        if snapshot_match is not None:
            snapshot = frame_offset + snapshot_match.start()
        if directives_match is not None:
            directives = frame_offset + directives_match.start()

    if evaluate is not None and snapshot is not None:
        for _, (variant, plan) in sorted(PLAN_EVALUATORS.items()):
            evaluator_key = _PLAN_PREFIX + variant
            relations.append(
                _relation(
                    "consumes_snapshot",
                    "market_snapshot",
                    CONTRACTS["CanonicalMarketSnapshot"][1],
                    "plan_evaluator",
                    evaluator_key,
                    "backtest",
                    path,
                    content,
                    evaluate.start(),
                    "replay evaluator.evaluate with ReplayFrame.snapshot",
                    "structural",
                    plan,
                )
            )
            relations.append(
                _relation(
                    "produces_evaluation",
                    "plan_evaluator",
                    evaluator_key,
                    "evaluation_contract",
                    CONTRACTS["PlanEvaluation"][1],
                    "backtest",
                    path,
                    content,
                    evaluate.start(),
                    "replay evaluator.evaluate result",
                    "structural",
                    plan,
                )
            )

    functions = _function_blocks(code)
    open_signal = next(
        (
            function
            for function in functions
            if function.name == "new"
            and re.search(
                r"\bsignal\s*:\s*&?\s*SignalDefinition\b",
                code[function.start:function.open_brace],
            )
        ),
        None,
    )
    close_trade = next(
        (
            function
            for function in functions
            if function.name == "close"
            and re.search(
                r"->\s*BacktestTrade\b", code[function.start:function.open_brace]
            )
            and re.search(
                r"\bBacktestTrade\s*\{", code[function.open_brace:function.end]
            )
        ),
        None,
    )
    if open_signal is not None and close_trade is not None and "OpenTrade" in code:
        signal_anchor = re.search(
            r"\bsignal\s*:\s*&?\s*SignalDefinition\b",
            code[open_signal.start:open_signal.open_brace],
        )
        trade_anchor = re.search(
            r"\bBacktestTrade\s*\{", code[close_trade.open_brace:close_trade.end]
        )
        _append_relation_evidence(
            relations,
            "opens_trade",
            "signal_contract",
            CONTRACTS["SignalDefinition"][1],
            "virtual_trade_contract",
            CONTRACTS["BacktestTrade"][1],
            "backtest",
            path,
            content,
            (
                (
                    open_signal.start + signal_anchor.start(),
                    "OpenTrade::new consumes SignalDefinition",
                ),
                (
                    close_trade.open_brace + trade_anchor.start(),
                    "OpenTrade::close constructs BacktestTrade",
                ),
            ),
        )

    directive_flow = re.search(
        r"(?:self\s*\.)?execution\s*\.\s*on_candle\s*\([^;]*&\s*due_directives",
        code,
        re.DOTALL,
    )
    if directives is not None and directive_flow is not None and close_trade is not None:
        trade_anchor = re.search(
            r"\bBacktestTrade\s*\{", code[close_trade.open_brace:close_trade.end]
        )
        _append_relation_evidence(
            relations,
            "manages_trade",
            "directive_contract",
            CONTRACTS["ManagementDirective"][1],
            "virtual_trade_contract",
            CONTRACTS["BacktestTrade"][1],
            "backtest",
            path,
            content,
            (
                (directive_flow.start(), "ReplayFrame directives flow to execution.on_candle"),
                (
                    close_trade.open_brace + trade_anchor.start(),
                    "OpenTrade::close constructs BacktestTrade",
                ),
            ),
        )


def _scan_tracker_orchestration(
    path: str,
    content: str,
    code: str,
    relations: List[LineageRelationObservation],
) -> None:
    if path != "crates/execution-service/src/tracker.rs":
        return
    functions = _function_blocks(code)
    entry = next(
        (function for function in functions if function.name == "virtual_trade_from_entry"),
        None,
    )
    if entry is not None:
        signature = code[entry.start:entry.open_brace]
        body = code[entry.open_brace:entry.end]
        signal = re.search(r"\bsignal\s*:\s*&\s*SignalDefinition\b", signature)
        result = re.search(r"->\s*Result\s*<\s*VirtualTrade\b", signature)
        constructor = re.search(r"\bVirtualTrade\s*\{", body)
        if signal is not None and result is not None and constructor is not None:
            _append_relation_evidence(
                relations,
                "opens_trade",
                "signal_contract",
                CONTRACTS["SignalDefinition"][1],
                "virtual_trade_contract",
                CONTRACTS["VirtualTrade"][1],
                "live",
                path,
                content,
                (
                    (entry.start + signal.start(), "SignalDefinition entry contract"),
                    (
                        entry.open_brace + constructor.start(),
                        "virtual_trade_from_entry constructs VirtualTrade",
                    ),
                ),
            )

    directive_function = next(
        (function for function in functions if function.name == "apply_directive"),
        None,
    )
    if directive_function is not None:
        function_text = code[directive_function.start:directive_function.end]
        directive = re.search(
            r"\bdirective\s*:\s*&?\s*ManagementDirective\b", function_text
        )
        trade_lookup = re.search(r"\b(?:self\s*\.\s*)?trades\s*\.\s*(?:iter|get)", function_text)
        trade_flow = re.search(r"\b(?:VirtualTradeWrite|VirtualTrade)\b", function_text)
        if directive is not None and trade_lookup is not None and trade_flow is not None:
            relations.append(
                _relation(
                    "manages_trade",
                    "directive_contract",
                    CONTRACTS["ManagementDirective"][1],
                    "virtual_trade_contract",
                    CONTRACTS["VirtualTrade"][1],
                    "live",
                    path,
                    content,
                    directive_function.start + trade_flow.start(),
                    "apply_directive mutates an existing VirtualTrade flow",
                    "structural",
                )
            )


def _scan_persistence(
    path: str,
    content: str,
    code: str,
    comments_masked: str,
    relations: List[LineageRelationObservation],
) -> None:
    functions = _function_blocks(code)
    if path == "crates/market-storage/src/candle_repository.rs":
        for function in functions:
            signature = code[function.start:function.open_brace]
            if re.search(r"\bCandle\b", signature) is None:
                continue
            table_offsets = _string_word_offsets(
                "candles", function, code, comments_masked
            )
            if table_offsets:
                _append_persistence_relation(
                    relations,
                    path,
                    content,
                    "candle_contract",
                    CONTRACTS["Candle"][1],
                    "candles",
                    function.start + re.search(r"\bCandle\b", signature).start(),
                    table_offsets,
                )
    elif path == "crates/analysis-storage/src/work_repository.rs":
        complete = next(
            (function for function in functions if function.name == "complete_evaluation"),
            None,
        )
        if complete is None:
            return
        signature = code[complete.start:complete.open_brace]
        if re.search(r"\bcommit\s*:\s*EvaluationCommit\b", signature) is None:
            return
        body = code[complete.open_brace:complete.end]
        mappings = (
            (
                "evaluations",
                "analysis_evaluations",
                "evaluation_contract",
                CONTRACTS["EvaluationCommit"][1],
            ),
            (
                "signals",
                "signals",
                "signal_contract",
                CONTRACTS["SignalDefinition"][1],
            ),
            (
                "directives",
                "trade_management_directives",
                "directive_contract",
                CONTRACTS["ManagementDirective"][1],
            ),
        )
        for field, table, source_kind, source_key in mappings:
            field_anchor = re.search(r"\bcommit\s*\.\s*{}\b".format(field), body)
            table_offsets = _string_word_offsets(table, complete, code, comments_masked)
            if field_anchor is None or not table_offsets:
                continue
            _append_persistence_relation(
                relations,
                path,
                content,
                source_kind,
                source_key,
                table,
                complete.open_brace + field_anchor.start(),
                table_offsets,
            )
    elif path == "crates/execution-storage/src/tracker_repository.rs":
        for function in functions:
            signature = code[function.start:function.open_brace]
            type_anchor = re.search(r"\bVirtualTrade\b", signature)
            if type_anchor is None:
                continue
            table_offsets = _string_word_offsets(
                "virtual_trades", function, code, comments_masked
            )
            if table_offsets:
                _append_persistence_relation(
                    relations,
                    path,
                    content,
                    "virtual_trade_contract",
                    CONTRACTS["VirtualTrade"][1],
                    "virtual_trades",
                    function.start + type_anchor.start(),
                    table_offsets,
                )


def _append_persistence_relation(
    relations: List[LineageRelationObservation],
    path: str,
    content: str,
    source_kind: str,
    source_key: str,
    table: str,
    contract_offset: int,
    table_offsets: Sequence[int],
) -> None:
    evidence = [(contract_offset, "{} repository contract".format(source_key))]
    evidence.extend((offset, "literal table {}".format(table)) for offset in table_offsets)
    _append_relation_evidence(
        relations,
        "persisted_in",
        source_kind,
        source_key,
        "database_table",
        table,
        "live",
        path,
        content,
        evidence,
    )


def _append_relation_evidence(
    relations: List[LineageRelationObservation],
    kind: str,
    source_kind: str,
    source_key: str,
    target_kind: str,
    target_key: str,
    execution_context: str,
    path: str,
    content: str,
    evidence: Sequence[Tuple[int, str]],
) -> None:
    for offset, detail in evidence:
        relations.append(
            _relation(
                kind,
                source_kind,
                source_key,
                target_kind,
                target_key,
                execution_context,
                path,
                content,
                offset,
                detail,
                "structural",
            )
        )


def _relation(
    kind: str,
    source_kind: str,
    source_key: str,
    target_kind: str,
    target_key: str,
    execution_context: str,
    path: str,
    content: str,
    offset: int,
    detail: str,
    evidence_kind: str,
    plan: str = "",
) -> LineageRelationObservation:
    return LineageRelationObservation(
        kind,
        source_kind,
        source_key,
        target_kind,
        target_key,
        execution_context,
        path,
        _line_number(content, offset),
        detail,
        evidence_kind,
        plan,
    )


def _top_level_declarations(code: str) -> Tuple[re.Match, ...]:
    return tuple(
        match
        for match in _DECLARATION_RE.finditer(code)
        if _brace_depth_at(code, match.start()) == 0
    )


def _named_declaration_block(code: str, symbol: str) -> Optional[_Block]:
    for match in _top_level_declarations(code):
        if match.group("symbol") == symbol:
            return _declaration_block(code, match)
    return None


def _declaration_block(code: str, match: re.Match) -> Optional[_Block]:
    opening = code.find("{", match.end())
    terminator = code.find(";", match.end())
    if opening < 0 or (terminator >= 0 and terminator < opening):
        return None
    closing = _balanced_close(code, opening)
    if closing is None:
        return None
    return _Block(match.group("symbol"), match.start(), opening, closing)


def _function_blocks(code: str) -> Tuple[_Block, ...]:
    blocks = []
    for match in _FUNCTION_RE.finditer(code):
        opening = code.find("{", match.end())
        terminator = code.find(";", match.end())
        if opening < 0 or (terminator >= 0 and terminator < opening):
            continue
        closing = _balanced_close(code, opening)
        if closing is not None:
            blocks.append(_Block(match.group("name"), match.start(), opening, closing))
    return tuple(blocks)


def _balanced_close(text: str, opening: int) -> Optional[int]:
    if opening < 0 or opening >= len(text) or text[opening] != "{":
        return None
    depth = 0
    for offset in range(opening, len(text)):
        if text[offset] == "{":
            depth += 1
        elif text[offset] == "}":
            depth -= 1
            if depth == 0:
                return offset
    return None


def _top_level_comma_segments(body: str) -> Tuple[Tuple[int, str], ...]:
    segments = []
    start = 0
    depths = {"(": 0, "[": 0, "{": 0, "<": 0}
    closing = {")": "(", "]": "[", "}": "{", ">": "<"}
    for offset, character in enumerate(body):
        if character in depths:
            depths[character] += 1
        elif character in closing:
            opener = closing[character]
            depths[opener] = max(0, depths[opener] - 1)
        elif character == "," and not any(depths.values()):
            segments.append((start, body[start:offset]))
            start = offset + 1
    segments.append((start, body[start:]))
    return tuple(segments)


def _exclude_cfg_test_modules(code: str, comments: str) -> Tuple[str, str]:
    code_chars = list(code)
    comment_chars = list(comments)
    for match in _CFG_TEST_MODULE_RE.finditer(code):
        opening = match.end() - 1
        closing = _balanced_close(code, opening)
        end = len(code) if closing is None else closing + 1
        _mask_range(code_chars, match.start(), end)
        _mask_range(comment_chars, match.start(), end)
    return "".join(code_chars), "".join(comment_chars)


def _mask_rust_literals(text: str) -> str:
    characters = list(text)
    index = 0
    while index < len(text):
        if text[index] == "r":
            cursor = index + 1
            while cursor < len(text) and text[cursor] == "#":
                cursor += 1
            if cursor < len(text) and text[cursor] == '"':
                delimiter = '"' + text[index + 1:cursor]
                closing = text.find(delimiter, cursor + 1)
                end = len(text) if closing < 0 else closing + len(delimiter)
                _mask_range(characters, index, end)
                index = end
                continue
        if text[index] == '"':
            end = _quoted_literal_end(text, index, '"')
            _mask_range(characters, index, end)
            index = end
            continue
        if text[index] == "'" and _looks_like_char(text, index):
            end = _quoted_literal_end(text, index, "'")
            _mask_range(characters, index, end)
            index = end
            continue
        index += 1
    return "".join(characters)


def _quoted_literal_end(text: str, start: int, quote: str) -> int:
    escaped = False
    cursor = start + 1
    while cursor < len(text):
        if escaped:
            escaped = False
        elif text[cursor] == "\\":
            escaped = True
        elif text[cursor] == quote:
            return cursor + 1
        cursor += 1
    return len(text)


def _looks_like_char(text: str, start: int) -> bool:
    if start + 2 >= len(text):
        return False
    if text[start + 1] == "\\":
        return text.find("'", start + 3, min(len(text), start + 8)) >= 0
    return text[start + 2] == "'"


def _string_word_offsets(
    word: str,
    block: _Block,
    code: str,
    comments_masked: str,
) -> Tuple[int, ...]:
    result = []
    for match in re.finditer(
        r"(?<![A-Za-z0-9_]){}(?![A-Za-z0-9_])".format(re.escape(word)),
        comments_masked[block.start:block.end],
        re.IGNORECASE,
    ):
        absolute = block.start + match.start()
        code_slice = code[absolute:absolute + len(word)]
        if code_slice.strip() == "":
            result.append(absolute)
    return tuple(result)


def _mask_range(characters: List[str], start: int, end: int) -> None:
    for index in range(start, min(end, len(characters))):
        if characters[index] != "\n":
            characters[index] = " "


def _brace_depth_at(text: str, offset: int) -> int:
    depth = 0
    for character in text[:offset]:
        if character == "{":
            depth += 1
        elif character == "}":
            depth = max(0, depth - 1)
    return depth


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _is_production_path(path: str) -> bool:
    candidate = PurePosixPath(path)
    return (
        "tests" not in candidate.parts[:-1]
        and not candidate.name.endswith("_test.rs")
        and not candidate.name.endswith(".test.rs")
    )
