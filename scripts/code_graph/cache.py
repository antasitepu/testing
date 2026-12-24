import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from . import EXTRACTOR_VERSION, SCHEMA_VERSION
from .extractors import ExtractionWarning, SourceFragment, extract_file
from .model import (
    LINEAGE_EDGE_KINDS,
    Edge,
    Evidence,
    Graph,
    GraphValidationError,
    Node,
    _validate_edge_intrinsic,
    stable_id,
)
from .repository import (
    CommandRunner,
    RepositorySnapshot,
    discover_root,
    extract_repository_graph,
    fingerprint_files,
    load_cargo_metadata,
    tracked_files,
)
from .trading_lineage import (
    LineageNodeObservation,
    LineageRelationObservation,
    LineageResolution,
    resolve_trading_lineage,
    validate_lineage_node_observation,
    validate_lineage_relation_observation,
)


class CachePathError(ValueError):
    pass


@dataclass(frozen=True)
class CachePaths:
    cache_root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "cache_root", _canonical_cache_root(self.cache_root))

    def validate(self) -> None:
        self.graph
        self.file_state
        self.fragments
        self.refresh_report

    @property
    def graph(self) -> Path:
        return _cache_target(self.cache_root, "graph.json")

    @property
    def file_state(self) -> Path:
        return _cache_target(self.cache_root, "file-state.json")

    @property
    def fragments(self) -> Path:
        return _cache_target(self.cache_root, "fragments")

    @property
    def refresh_report(self) -> Path:
        return _cache_target(self.cache_root, "refresh-report.json")


@dataclass(frozen=True)
class RefreshReport:
    tracked_files: int
    changed_files: int
    removed_files: int
    node_count: int
    edge_count: int
    warning_count: int
    content_hash: str
    source_commit: str

    def to_document(self) -> Dict[str, Any]:
        return {
            "trackedFiles": self.tracked_files,
            "changedFiles": self.changed_files,
            "removedFiles": self.removed_files,
            "nodeCount": self.node_count,
            "edgeCount": self.edge_count,
            "warningCount": self.warning_count,
            "contentHash": self.content_hash,
            "sourceCommit": self.source_commit,
        }


def refresh(root: Path, cache_root: Path, clock: Callable[[], Any]) -> RefreshReport:
    repository_root = discover_root(Path(root))
    cache_paths = CachePaths(Path(cache_root))
    cache_paths.validate()
    paths = tracked_files(repository_root)
    fingerprints = fingerprint_files(repository_root, paths)
    snapshot = RepositorySnapshot(repository_root, paths, fingerprints)
    repository_graph = extract_repository_graph(snapshot, load_cargo_metadata(repository_root))
    source_commit = _source_commit(repository_root)
    generated_at = _generated_at(clock)

    previous_state = _load_file_state(cache_paths.file_state, cache_paths.cache_root)
    committed_content_hash = _load_committed_content_hash(cache_paths)
    versions_match = (
        previous_state.get("schemaVersion") == SCHEMA_VERSION
        and previous_state.get("extractorVersion") == EXTRACTOR_VERSION
        and previous_state.get("contentHash") == committed_content_hash
        and committed_content_hash is not None
    )
    stored_files = previous_state.get("files", {})
    if not isinstance(stored_files, dict):
        stored_files = {}
    stored_files = {
        path: fingerprint
        for path, fingerprint in stored_files.items()
        if isinstance(path, str) and isinstance(fingerprint, str)
    }
    reusable_files = stored_files if versions_match else {}

    current_paths = set(paths)
    removed_paths = sorted(set(stored_files) - current_paths)
    fragment_documents: Dict[str, Dict[str, Any]] = {}
    changed_paths = []
    for path in paths:
        fragment_path = _fragment_path(cache_paths, path)
        fragment_document = None
        if reusable_files.get(path) == fingerprints[path]:
            fragment_document = _load_fragment(
                fragment_path,
                owner_path=path,
                fingerprint=fingerprints[path],
                cache_root=cache_paths.cache_root,
            )
        if fragment_document is None:
            changed_paths.append(path)
        else:
            fragment_documents[path] = fragment_document

    for path in changed_paths:
        fragment = extract_file(repository_root, path, repository_graph.nodes)
        warnings = list(fragment.warnings)
        after_fingerprint = fingerprint_files(repository_root, [path])[path]
        if after_fingerprint != fingerprints[path]:
            warnings.append(
                ExtractionWarning(
                    "file_changed_during_refresh",
                    path,
                    1,
                    "Source changed while its code graph fragment was extracted",
                )
            )
        fragment_documents[path] = _fragment_document(
            path,
            fingerprints[path],
            SourceFragment(
                fragment.nodes,
                fragment.edges,
                tuple(warnings),
                fragment.lineage_nodes,
                fragment.lineage_relations,
            ),
        )

    current_fragments = tuple(fragment_documents[path] for path in paths)
    phase_one_nodes = []
    lineage_nodes = []
    lineage_relations = []
    for document in current_fragments:
        fragment_nodes, _, _ = _fragment_parts(document)
        node_observations, relation_observations = _fragment_observations(document)
        phase_one_nodes.extend(fragment_nodes)
        lineage_nodes.extend(node_observations)
        lineage_relations.extend(relation_observations)
    lineage_resolution = resolve_trading_lineage(
        repository_graph.nodes + tuple(phase_one_nodes),
        lineage_nodes,
        lineage_relations,
    )
    graph = _merge_graph(repository_graph, current_fragments, lineage_resolution)
    graph.validate()
    graph_document = graph.to_document(source_commit, generated_at)
    state_document = {
        "schemaVersion": SCHEMA_VERSION,
        "extractorVersion": EXTRACTOR_VERSION,
        "contentHash": graph_document["contentHash"],
        "files": {path: fingerprints[path] for path in paths},
    }
    report = RefreshReport(
        tracked_files=len(paths),
        changed_files=len(changed_paths),
        removed_files=len(removed_paths),
        node_count=len(graph.nodes),
        edge_count=len(graph.edges),
        warning_count=len(graph.warnings),
        content_hash=graph_document["contentHash"],
        source_commit=source_commit,
    )
    report_document = report.to_document()

    documents_to_serialize = [
        fragment_documents[path] for path in changed_paths
    ] + [state_document, report_document, graph_document]
    for document in documents_to_serialize:
        _serialize_json(document)

    for path in changed_paths:
        atomic_write_json(
            _fragment_path(cache_paths, path),
            fragment_documents[path],
            cache_paths.cache_root,
        )
    for path in removed_paths:
        _unlink_cache_file(cache_paths.cache_root, _fragment_path(cache_paths, path))
    atomic_write_json(cache_paths.file_state, state_document, cache_paths.cache_root)
    atomic_write_json(cache_paths.refresh_report, report_document, cache_paths.cache_root)
    atomic_write_json(cache_paths.graph, graph_document, cache_paths.cache_root)
    return report


def load_graph(cache_root: Path) -> Dict[str, Any]:
    cache_paths = CachePaths(Path(cache_root))
    graph_path = _validate_cache_target(cache_paths.cache_root, cache_paths.graph)
    with graph_path.open("r", encoding="utf-8") as graph_file:
        document = json.load(graph_file)
    if not isinstance(document, dict):
        raise GraphValidationError("code graph cache document must be an object")
    return document


def validate_cache(cache_root: Path) -> Dict[str, Any]:
    document = load_graph(cache_root)
    graph = Graph.from_document(document)
    try:
        expected = graph.to_document(document["sourceCommit"], document["generatedAt"])
    except KeyError as error:
        raise GraphValidationError("code graph cache missing field: {}".format(error.args[0]))
    if document.get("contentHash") != expected["contentHash"]:
        raise GraphValidationError("code graph cache content hash does not match its content")
    if document != expected:
        raise GraphValidationError("code graph cache is not canonical")
    return document


def atomic_write_json(
    path: Path,
    document: Mapping[str, Any],
    cache_root: Optional[Path] = None,
) -> None:
    boundary = _canonical_cache_root(
        Path(cache_root) if cache_root is not None else Path(path).parent
    )
    destination = _validate_cache_target(boundary, Path(path))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination = _validate_cache_target(boundary, destination)
    serialized = _serialize_json(document)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(destination.parent),
            prefix=".{}-".format(destination.name),
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = _validate_cache_target(
                boundary, Path(temporary_file.name)
            )
            temporary_file.write(serialized)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        temporary_path = _validate_cache_target(boundary, temporary_path)
        destination = _validate_cache_target(boundary, destination)
        os.replace(str(temporary_path), str(destination))
        temporary_path = None
    finally:
        if temporary_path is not None:
            _unlink_cache_file(boundary, temporary_path)


def _canonical_cache_root(cache_root: Path) -> Path:
    try:
        return Path(cache_root).resolve(strict=False)
    except (OSError, RuntimeError) as error:
        raise CachePathError("cannot resolve configured cache root: {}".format(error))


def _cache_target(cache_root: Path, *parts: str) -> Path:
    return _validate_cache_target(
        cache_root,
        Path(cache_root).joinpath(*parts),
    )


def _validate_cache_target(cache_root: Path, path: Path) -> Path:
    boundary = _canonical_cache_root(cache_root)
    candidate = Path(os.path.abspath(str(path)))
    try:
        relative = candidate.relative_to(boundary)
    except ValueError:
        raise CachePathError(
            "cache path escapes configured cache root: {}".format(candidate)
        )

    current = boundary
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise CachePathError(
                "cache path contains a symlinked child component: {}".format(current)
            )

    try:
        current.resolve(strict=False).relative_to(boundary)
    except (OSError, RuntimeError, ValueError):
        raise CachePathError(
            "cache path escapes configured cache root: {}".format(current)
        )
    return current


def _unlink_cache_file(cache_root: Path, path: Path) -> None:
    safe_path = _validate_cache_target(cache_root, path)
    try:
        safe_path.unlink()
    except FileNotFoundError:
        pass


def _source_commit(root: Path) -> str:
    return CommandRunner().run(["git", "rev-parse", "HEAD"], root).strip()


def _generated_at(clock: Callable[[], Any]) -> str:
    value = clock()
    if isinstance(value, datetime):
        value = value.isoformat()
        if value.endswith("+00:00"):
            value = value[:-6] + "Z"
    if not isinstance(value, str) or not value:
        raise ValueError("clock must return a non-empty timestamp string or datetime")
    return value


def _load_file_state(path: Path, cache_root: Path) -> Dict[str, Any]:
    safe_path = _validate_cache_target(cache_root, path)
    try:
        with safe_path.open("r", encoding="utf-8") as state_file:
            document = json.load(state_file)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return document if isinstance(document, dict) else {}


def _load_committed_content_hash(cache_paths: CachePaths) -> Optional[str]:
    try:
        document = validate_cache(cache_paths.cache_root)
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
        return None
    content_hash = document.get("contentHash")
    return content_hash if isinstance(content_hash, str) else None


def _fragment_path(cache_paths: CachePaths, owner_path: str) -> Path:
    return _cache_target(
        cache_paths.cache_root,
        "fragments",
        stable_id("file", owner_path) + ".json",
    )


def _load_fragment(
    path: Path,
    owner_path: str,
    fingerprint: str,
    cache_root: Path,
) -> Optional[Dict[str, Any]]:
    safe_path = _validate_cache_target(cache_root, path)
    try:
        with safe_path.open("r", encoding="utf-8") as fragment_file:
            document = json.load(fragment_file)
        if not isinstance(document, dict):
            return None
        if document.get("ownerPath") != owner_path:
            return None
        if document.get("fingerprint") != fingerprint:
            return None
        if set(document) != {
            "ownerPath",
            "fingerprint",
            "nodes",
            "edges",
            "warnings",
            "lineageNodes",
            "lineageRelations",
        }:
            return None
        _fragment_parts(document)
        lineage_nodes, lineage_relations = _fragment_observations(document)
        if any(item.owner_file != owner_path for item in lineage_nodes):
            return None
        if any(item.path != owner_path for item in lineage_relations):
            return None
        return document
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError, ValueError, OSError):
        return None


def _fragment_document(
    owner_path: str,
    fingerprint: str,
    fragment: SourceFragment,
) -> Dict[str, Any]:
    return {
        "ownerPath": owner_path,
        "fingerprint": fingerprint,
        "nodes": [_node_document(node) for node in fragment.nodes],
        "edges": [_edge_document(edge) for edge in fragment.edges],
        "warnings": [_warning_document(warning) for warning in fragment.warnings],
        "lineageNodes": [
            _lineage_node_document(observation)
            for observation in fragment.lineage_nodes
        ],
        "lineageRelations": [
            _lineage_relation_document(observation)
            for observation in fragment.lineage_relations
        ],
    }


def _fragment_parts(
    document: Mapping[str, Any],
) -> Tuple[Tuple[Node, ...], Tuple[Edge, ...], Tuple[str, ...]]:
    nodes = tuple(
        Node(
            id=row["id"],
            kind=row["kind"],
            label=row["label"],
            owner_file=row["ownerFile"],
            attributes=row["attributes"],
        )
        for row in document["nodes"]
    )
    edges = tuple(
        Edge(
            id=row["id"],
            kind=row["kind"],
            source=row["from"],
            target=row["to"],
            confidence=row["confidence"],
            evidence=tuple(
                Evidence(
                    item["path"],
                    item["line"],
                    item["detail"],
                    item.get("evidenceKind"),
                )
                for item in row["evidence"]
            ),
            attributes=row["attributes"],
        )
        for row in document["edges"]
    )
    warnings = tuple(_warning_text(row) for row in document["warnings"])
    return nodes, edges, warnings


def _fragment_observations(
    document: Mapping[str, Any],
) -> Tuple[
    Tuple[LineageNodeObservation, ...],
    Tuple[LineageRelationObservation, ...],
]:
    node_rows = document["lineageNodes"]
    relation_rows = document["lineageRelations"]
    if not isinstance(node_rows, list) or not isinstance(relation_rows, list):
        raise ValueError("fragment lineage observations must be arrays")
    return (
        tuple(_lineage_node_observation(row) for row in node_rows),
        tuple(_lineage_relation_observation(row) for row in relation_rows),
    )


def _merge_graph(
    repository_graph: Graph,
    fragment_documents: Sequence[Mapping[str, Any]],
    lineage_resolution: Optional[LineageResolution] = None,
) -> Graph:
    node_candidates = list(repository_graph.nodes)
    edge_candidates = list(repository_graph.edges)
    warnings = list(repository_graph.warnings)
    for document in fragment_documents:
        nodes, edges, fragment_warnings = _fragment_parts(document)
        node_candidates.extend(nodes)
        edge_candidates.extend(edges)
        warnings.extend(fragment_warnings)
    if lineage_resolution is not None:
        node_candidates.extend(lineage_resolution.nodes)
        edge_candidates.extend(lineage_resolution.edges)
        warnings.extend(lineage_resolution.warnings)

    nodes_by_id: Dict[str, Node] = {}
    for node in node_candidates:
        current = nodes_by_id.get(node.id)
        if current is None or _node_sort_key(node) < _node_sort_key(current):
            nodes_by_id[node.id] = node

    edge_groups: Dict[str, Tuple[str, str, str, str, Dict[str, Any], set, set]] = {}
    for edge in edge_candidates:
        _validate_edge_intrinsic(edge)
        existing = edge_groups.get(edge.id)
        identity = (edge.kind, edge.source, edge.target)
        attributes, contexts = _edge_group_attributes(edge)
        if existing is None:
            edge_groups[edge.id] = (
                edge.kind,
                edge.source,
                edge.target,
                edge.confidence,
                attributes,
                contexts,
                set(edge.evidence),
            )
            continue
        if identity != existing[:3]:
            raise GraphValidationError("conflicting edge identity: {}".format(edge.id))
        if attributes != existing[4]:
            raise GraphValidationError("conflicting edge attributes: {}".format(edge.id))
        confidence = "exact" if "exact" in {existing[3], edge.confidence} else "inferred"
        evidence = set(existing[6])
        evidence.update(edge.evidence)
        edge_groups[edge.id] = existing[:3] + (confidence, attributes, existing[5] | contexts, evidence)

    node_ids = set(nodes_by_id)
    edges = []
    for edge_id, (kind, source, target, confidence, attributes, contexts, evidence) in edge_groups.items():
        if source not in node_ids or target not in node_ids:
            continue
        edges.append(
            Edge(
                edge_id,
                kind,
                source,
                target,
                confidence,
                tuple(
                    sorted(
                        evidence,
                        key=lambda item: (item.path, item.line, item.detail, item.evidence_kind or ""),
                    )
                ),
                _resolved_edge_attributes(kind, attributes, contexts),
            )
        )
    return Graph(tuple(nodes_by_id.values()), tuple(edges), tuple(sorted(set(warnings))))


def _edge_group_attributes(edge: Edge) -> Tuple[Dict[str, Any], set]:
    if edge.kind not in LINEAGE_EDGE_KINDS:
        return dict(edge.attributes), set()
    return (
        {
            key: value
            for key, value in edge.attributes.items()
            if key != "executionContext"
        },
        {edge.attributes.get("executionContext")},
    )


def _resolved_edge_attributes(
    kind: str, attributes: Mapping[str, Any], contexts: set
) -> Dict[str, Any]:
    if kind not in LINEAGE_EDGE_KINDS:
        return dict(attributes)
    if "shared" in contexts or {"live", "backtest"}.issubset(contexts):
        context = "shared"
    else:
        context = next(iter(contexts))
    return dict(attributes, executionContext=context)


def _node_sort_key(node: Node) -> Tuple[str, str, str, str]:
    return (
        node.owner_file,
        node.kind,
        node.label,
        json.dumps(node.attributes, sort_keys=True, separators=(",", ":")),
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


def _warning_document(warning: ExtractionWarning) -> Dict[str, Any]:
    return {
        "code": warning.code,
        "path": warning.path,
        "line": warning.line,
        "detail": warning.detail,
    }


def _warning_text(document: Mapping[str, Any]) -> str:
    return "{}:{}:{}: {}".format(
        document["code"],
        document["path"],
        document["line"],
        document["detail"],
    )


def _lineage_node_document(
    observation: LineageNodeObservation,
) -> Dict[str, Any]:
    return {
        "kind": observation.kind,
        "semanticKey": observation.semantic_key,
        "label": observation.label,
        "ownerFile": observation.owner_file,
        "symbol": observation.symbol,
        "line": observation.line,
        "detail": observation.detail,
    }


def _lineage_relation_document(
    observation: LineageRelationObservation,
) -> Dict[str, Any]:
    return {
        "kind": observation.kind,
        "sourceKind": observation.source_kind,
        "sourceKey": observation.source_key,
        "targetKind": observation.target_kind,
        "targetKey": observation.target_key,
        "executionContext": observation.execution_context,
        "path": observation.path,
        "line": observation.line,
        "detail": observation.detail,
        "evidenceKind": observation.evidence_kind,
        "plan": observation.plan,
    }


def _lineage_node_observation(row: Mapping[str, Any]) -> LineageNodeObservation:
    fields = {
        "kind",
        "semanticKey",
        "label",
        "ownerFile",
        "symbol",
        "line",
        "detail",
    }
    _validate_observation_row(row, fields, "lineage node")
    _validate_nonempty_strings(
        row,
        fields - {"line"},
        "lineage node",
    )
    _validate_observation_line(row["line"], "lineage node")
    observation = LineageNodeObservation(
        row["kind"],
        row["semanticKey"],
        row["label"],
        row["ownerFile"],
        row["symbol"],
        row["line"],
        row["detail"],
    )
    validate_lineage_node_observation(observation)
    return observation


def _lineage_relation_observation(
    row: Mapping[str, Any],
) -> LineageRelationObservation:
    fields = {
        "kind",
        "sourceKind",
        "sourceKey",
        "targetKind",
        "targetKey",
        "executionContext",
        "path",
        "line",
        "detail",
        "evidenceKind",
        "plan",
    }
    _validate_observation_row(row, fields, "lineage relation")
    _validate_nonempty_strings(
        row,
        fields - {"line", "plan"},
        "lineage relation",
    )
    if not isinstance(row["plan"], str):
        raise ValueError("lineage relation plan must be a string")
    _validate_observation_line(row["line"], "lineage relation")
    observation = LineageRelationObservation(
        row["kind"],
        row["sourceKind"],
        row["sourceKey"],
        row["targetKind"],
        row["targetKey"],
        row["executionContext"],
        row["path"],
        row["line"],
        row["detail"],
        row["evidenceKind"],
        row["plan"],
    )
    validate_lineage_relation_observation(observation)
    return observation


def _validate_observation_row(
    row: Mapping[str, Any], expected_fields: set, label: str
) -> None:
    if not isinstance(row, Mapping) or set(row) != expected_fields:
        raise ValueError("malformed {} observation".format(label))


def _validate_nonempty_strings(
    row: Mapping[str, Any], fields: set, label: str
) -> None:
    if any(not isinstance(row[field], str) or not row[field] for field in fields):
        raise ValueError("{} fields must be non-empty strings".format(label))


def _validate_observation_line(line: Any, label: str) -> None:
    if type(line) is not int or line < 1:
        raise ValueError("{} line must be a positive integer".format(label))


def _serialize_json(document: Mapping[str, Any]) -> str:
    return json.dumps(
        document,
        ensure_ascii=False,
        separators=(",", ":"),
    ) + "\n"
