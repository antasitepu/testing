import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Dict, Mapping, Optional, Tuple

from . import EXTRACTOR_VERSION, SCHEMA_VERSION


_STABLE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*:[0-9a-f]{20}$")

LINEAGE_NODE_KINDS = {
    "candle_contract", "fact_kind", "market_snapshot", "plan_evaluator",
    "evaluation_contract", "signal_contract", "directive_contract",
    "virtual_trade_contract",
}
LINEAGE_EDGE_KINDS = {
    "produces_fact", "included_in_snapshot", "consumes_snapshot",
    "consumes_fact", "produces_evaluation", "emits_signal",
    "emits_directive", "opens_trade", "manages_trade", "implemented_by",
    "persisted_in",
}
EXECUTION_CONTEXTS = {"shared", "live", "backtest"}


def stable_id(kind: str, *parts: str) -> str:
    normalized = "\x1f".join(part.replace("\\", "/") for part in parts)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:20]
    return "{}:{}".format(kind, digest)


class GraphValidationError(ValueError):
    pass


@dataclass(frozen=True)
class Evidence:
    path: str
    line: int
    detail: str
    evidence_kind: Optional[str] = None


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    label: str
    owner_file: str
    attributes: Dict[str, Any]


@dataclass(frozen=True)
class Edge:
    id: str
    kind: str
    source: str
    target: str
    confidence: str
    evidence: Tuple[Evidence, ...]
    attributes: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence", tuple(self.evidence))
        if not isinstance(self.attributes, Mapping):
            raise GraphValidationError(
                "edge attributes must be an object: {}".format(self.kind)
            )
        object.__setattr__(self, "attributes", dict(self.attributes))


@dataclass(frozen=True)
class Graph:
    nodes: Tuple[Node, ...]
    edges: Tuple[Edge, ...]
    warnings: Tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "nodes", tuple(sorted(self.nodes, key=lambda node: node.id)))
        object.__setattr__(self, "edges", tuple(sorted(self.edges, key=lambda edge: edge.id)))
        object.__setattr__(self, "warnings", tuple(sorted(self.warnings)))

    def validate(self) -> None:
        node_ids = set()
        for node in self.nodes:
            if not isinstance(node.id, str):
                raise GraphValidationError("node id must be a string")
            if node.id in node_ids:
                raise GraphValidationError("duplicate node id: {}".format(node.id))
            node_ids.add(node.id)
            _validate_repository_path(node.owner_file)
            _validate_node_identity(node)

        edge_ids = set()
        for edge in self.edges:
            if not isinstance(edge.id, str):
                raise GraphValidationError("edge id must be a string")
            if edge.id in edge_ids:
                raise GraphValidationError("duplicate edge id: {}".format(edge.id))
            edge_ids.add(edge.id)
            _validate_edge_intrinsic(edge)
            if edge.source not in node_ids or edge.target not in node_ids:
                raise GraphValidationError("edge has missing endpoint: {}".format(edge.id))

    def to_document(self, source_commit: str, generated_at: str) -> Dict[str, Any]:
        self.validate()
        nodes = sorted((_node_document(node) for node in self.nodes), key=lambda row: row["id"])
        edges = sorted((_edge_document(edge) for edge in self.edges), key=lambda row: row["id"])
        warnings = sorted(self.warnings)
        content = {
            "schemaVersion": SCHEMA_VERSION,
            "extractorVersion": EXTRACTOR_VERSION,
            "sourceCommit": source_commit,
            "nodes": nodes,
            "edges": edges,
            "warnings": warnings,
        }
        content_hash = hashlib.sha256(
            json.dumps(content, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        document = dict(content)
        document["generatedAt"] = generated_at
        document["contentHash"] = content_hash
        return document

    @classmethod
    def from_document(cls, document: Dict[str, Any]) -> "Graph":
        if not isinstance(document, Mapping):
            raise GraphValidationError("malformed code graph document")
        if document.get("schemaVersion") != SCHEMA_VERSION:
            raise GraphValidationError("unsupported schema version: {}".format(document.get("schemaVersion")))
        if document.get("extractorVersion") != EXTRACTOR_VERSION:
            raise GraphValidationError(
                "unsupported extractor version: {}".format(document.get("extractorVersion"))
            )
        try:
            node_rows = _document_object_rows(document, "nodes", "graph")
            edge_rows = _document_object_rows(document, "edges", "graph")
            warnings = _document_string_rows(document, "warnings", "graph")
            graph = cls(
                nodes=tuple(
                    _node_from_document(row, index)
                    for index, row in enumerate(node_rows)
                ),
                edges=tuple(
                    _edge_from_document(row, index)
                    for index, row in enumerate(edge_rows)
                ),
                warnings=tuple(warnings),
            )
            graph.validate()
        except GraphValidationError:
            raise
        except (AttributeError, IndexError, KeyError, TypeError) as error:
            raise GraphValidationError("malformed code graph document") from error
        return graph


def _document_object_rows(
    document: Mapping[str, Any], field: str, location: str
) -> Tuple[Mapping[str, Any], ...]:
    value = _required_document_field(document, field, location)
    if not isinstance(value, list):
        raise GraphValidationError(
            "malformed code graph document: {}.{} must be an array".format(
                location, field
            )
        )
    for index, row in enumerate(value):
        if not isinstance(row, Mapping):
            raise GraphValidationError(
                "malformed code graph document: {}.{}[{}] must be an object".format(
                    location, field, index
                )
            )
    return tuple(value)


def _document_string_rows(
    document: Mapping[str, Any], field: str, location: str
) -> Tuple[str, ...]:
    value = _required_document_field(document, field, location)
    if not isinstance(value, list):
        raise GraphValidationError(
            "malformed code graph document: {}.{} must be an array".format(
                location, field
            )
        )
    if not all(isinstance(row, str) for row in value):
        raise GraphValidationError(
            "malformed code graph document: {}.{} entries must be strings".format(
                location, field
            )
        )
    return tuple(value)


def _required_document_field(
    document: Mapping[str, Any], field: str, location: str
) -> Any:
    if field not in document:
        raise GraphValidationError(
            "malformed code graph document: {} missing field {}".format(
                location, field
            )
        )
    return document[field]


def _node_from_document(row: Mapping[str, Any], index: int) -> Node:
    location = "nodes[{}]".format(index)
    return Node(
        id=_required_document_field(row, "id", location),
        kind=_required_document_field(row, "kind", location),
        label=_required_document_field(row, "label", location),
        owner_file=_required_document_field(row, "ownerFile", location),
        attributes=_required_document_field(row, "attributes", location),
    )


def _edge_from_document(row: Mapping[str, Any], index: int) -> Edge:
    location = "edges[{}]".format(index)
    evidence_rows = _document_object_rows(row, "evidence", location)
    return Edge(
        id=_required_document_field(row, "id", location),
        kind=_required_document_field(row, "kind", location),
        source=_required_document_field(row, "from", location),
        target=_required_document_field(row, "to", location),
        confidence=_required_document_field(row, "confidence", location),
        evidence=tuple(
            _evidence_from_document(item, location, evidence_index)
            for evidence_index, item in enumerate(evidence_rows)
        ),
        attributes=_required_document_field(row, "attributes", location),
    )


def _evidence_from_document(
    row: Mapping[str, Any], edge_location: str, index: int
) -> Evidence:
    location = "{}.evidence[{}]".format(edge_location, index)
    return Evidence(
        path=_required_document_field(row, "path", location),
        line=_required_document_field(row, "line", location),
        detail=_required_document_field(row, "detail", location),
        evidence_kind=row.get("evidenceKind"),
    )


def _validate_repository_path(path: str) -> None:
    if not isinstance(path, str):
        raise GraphValidationError("repository path must be a string")
    posix_path = PurePosixPath(path)
    if (
        not path
        or "\\" in path
        or PureWindowsPath(path).drive
        or path.startswith("/")
        or PureWindowsPath(path).is_absolute()
        or path != posix_path.as_posix()
        or posix_path == PurePosixPath(".")
        or any(part == ".." for part in posix_path.parts)
    ):
        raise GraphValidationError("path must be repository-relative: {}".format(path))


def _validate_stable_id(value: str, expected_kind: str) -> None:
    if (
        not isinstance(value, str)
        or _STABLE_ID_RE.fullmatch(value) is None
        or not value.startswith(expected_kind + ":")
    ):
        raise GraphValidationError("invalid stable id: {}".format(value))


def _validate_node_identity(node: Node) -> None:
    if not isinstance(node.kind, str) or not node.kind:
        raise GraphValidationError("node kind must be a non-empty string")
    _validate_stable_id(node.id, node.kind)
    expected_id = _expected_node_id(node)
    if node.id != expected_id:
        raise GraphValidationError(
            "node does not use canonical stable id: {}".format(node.id)
        )


def _expected_node_id(node: Node) -> str:
    if not isinstance(node.label, str) or not node.label:
        raise GraphValidationError(
            "node identity label must be a non-empty string: {}".format(node.kind)
        )
    if not isinstance(node.attributes, Mapping):
        raise GraphValidationError(
            "node attributes must be an object: {}".format(node.kind)
        )

    if node.kind in LINEAGE_NODE_KINDS:
        semantic_key = _required_identity_attribute(node, "semanticKey")
        _validate_lineage_attributes(node.attributes, "node", node.kind)
        return stable_id(node.kind, semantic_key)
    if node.kind in {
        "file",
        "rust_module",
        "javascript_module",
        "migration",
        "test",
    }:
        parts = (node.owner_file,)
    elif node.kind in {"crate", "rust_symbol"}:
        parts = (node.owner_file, node.label)
    elif node.kind == "database_table":
        parts = (node.label,)
    elif node.kind == "api_route":
        method = _required_identity_attribute(node, "method")
        path = _required_identity_attribute(node, "path")
        parts = (node.owner_file, method, path)
    else:
        raise GraphValidationError("unsupported node kind: {}".format(node.kind))
    return stable_id(node.kind, *parts)


def _validate_edge_attributes(edge: Edge) -> None:
    if _is_lineage_edge(edge):
        if edge.kind not in LINEAGE_EDGE_KINDS:
            raise GraphValidationError("unsupported lineage edge kind: {}".format(edge.kind))
        if edge.confidence != "exact":
            raise GraphValidationError("lineage edge confidence must be exact: {}".format(edge.id))
        _validate_lineage_attributes(edge.attributes, "edge", edge.kind)


def _validate_edge_intrinsic(edge: Edge) -> None:
    if edge.confidence not in {"exact", "inferred"}:
        raise GraphValidationError("invalid edge confidence: {}".format(edge.confidence))
    if not isinstance(edge.source, str) or not isinstance(edge.target, str):
        raise GraphValidationError("edge endpoints must be stable id strings")
    if not edge.evidence:
        raise GraphValidationError("edge must have evidence: {}".format(edge.id))
    _validate_edge_attributes(edge)
    for evidence in edge.evidence:
        _validate_evidence(evidence, edge.id)
        if edge.kind in LINEAGE_EDGE_KINDS and evidence.evidence_kind not in {
            "literal", "structural"
        }:
            raise GraphValidationError(
                "lineage evidence must have a supported evidence kind: {}".format(edge.id)
            )
    _validate_edge_identity(edge)


def _validate_evidence(evidence: Evidence, edge_id: str) -> None:
    _validate_repository_path(evidence.path)
    if type(evidence.line) is not int or evidence.line < 1:
        raise GraphValidationError(
            "evidence line must be a positive integer: {}".format(edge_id)
        )
    if not isinstance(evidence.detail, str) or not evidence.detail:
        raise GraphValidationError(
            "evidence detail must be a non-empty string: {}".format(edge_id)
        )


def _validate_lineage_attributes(
    attributes: Mapping[str, Any], item_type: str, kind: str
) -> None:
    if not isinstance(attributes, Mapping):
        raise GraphValidationError("{} attributes must be an object: {}".format(item_type, kind))
    if attributes.get("layer") != "trading_lineage":
        raise GraphValidationError(
            "{} required attribute: layer for kind {}".format(item_type, kind)
        )
    context = attributes.get("executionContext")
    if context not in EXECUTION_CONTEXTS:
        raise GraphValidationError(
            "{} required attribute: executionContext for kind {}".format(item_type, kind)
        )


def _is_lineage_edge(edge: Edge) -> bool:
    return (
        edge.kind in LINEAGE_EDGE_KINDS
        or edge.attributes.get("layer") == "trading_lineage"
    )


def _required_identity_attribute(node: Node, name: str) -> str:
    value = node.attributes.get(name)
    if not isinstance(value, str) or not value:
        raise GraphValidationError(
            "node required attribute: {} for kind {}".format(name, node.kind)
        )
    return value


def _validate_edge_identity(edge: Edge) -> None:
    _validate_stable_id(edge.id, "edge")
    if not isinstance(edge.kind, str) or not edge.kind:
        raise GraphValidationError("edge kind must be a non-empty string")
    if not isinstance(edge.source, str) or not isinstance(edge.target, str):
        raise GraphValidationError("edge endpoints must be stable id strings")
    expected_id = stable_id("edge", edge.kind, edge.source, edge.target)
    if edge.id != expected_id:
        raise GraphValidationError(
            "edge does not use canonical stable id: {}".format(edge.id)
        )


def _node_document(node: Node) -> Dict[str, Any]:
    return {
        "id": node.id,
        "kind": node.kind,
        "label": node.label,
        "ownerFile": node.owner_file,
        "attributes": node.attributes,
    }


def _edge_document(edge: Edge) -> Dict[str, Any]:
    return {
        "id": edge.id,
        "kind": edge.kind,
        "from": edge.source,
        "to": edge.target,
        "confidence": edge.confidence,
        "attributes": edge.attributes,
        "evidence": [
            {
                "path": item.path,
                "line": item.line,
                "detail": item.detail,
                **(
                    {"evidenceKind": item.evidence_kind}
                    if item.evidence_kind is not None
                    else {}
                ),
            }
            for item in edge.evidence
        ],
    }
