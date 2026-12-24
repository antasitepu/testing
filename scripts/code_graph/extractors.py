import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .model import Edge, Evidence, Node, stable_id
from .repository import tracked_files
from .trading_lineage import (
    LineageNodeObservation,
    LineageRelationObservation,
    scan_trading_lineage,
)


_JAVASCRIPT_SUFFIXES = {".cjs", ".js", ".jsx", ".mjs", ".ts", ".tsx"}
_RUST_SYMBOL_RE = re.compile(
    r"(?m)^[ \t]*(?:pub(?:\([^\n)]*\))?[ \t]+)?"
    r"(?:"
    r"(?:(?:const|async|unsafe)[ \t]+|extern(?:[ \t]+\"[^\"\n]*\")?[ \t]+)*"
    r"(?P<fn_kind>fn)[ \t]+(?P<fn_label>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<kind>struct|enum|trait|type|const|static)[ \t]+"
    r"(?P<label>[A-Za-z_][A-Za-z0-9_]*)"
    r")"
)
_RUST_MOD_RE = re.compile(
    r"(?m)^[ \t]*(?:pub(?:\([^\n)]*\))?[ \t]+)?mod[ \t]+"
    r"(?P<label>[A-Za-z_][A-Za-z0-9_]*)[ \t]*;"
)
_RUST_USE_RE = re.compile(
    r"(?ms)^[ \t]*(?:pub(?:\([^\n)]*\))?[ \t]+)?use[ \t]+(?P<path>.*?);"
)
_AXUM_ROUTE_RE = re.compile(
    r"\.route\s*\(\s*\"(?P<path>[^\"\n]+)\"\s*,\s*"
    r"(?P<method>get|post|put|patch|delete)\s*\(\s*"
    r"(?P<handler>[A-Za-z_][A-Za-z0-9_:]*)\s*\)\s*\)"
)
_AXUM_ROUTE_CALL_RE = re.compile(r"\.route\s*\(")
_JAVASCRIPT_DECLARATION_RE = re.compile(r"(?m)^[ \t]*(?P<keyword>import|export)\b")
_JAVASCRIPT_DYNAMIC_IMPORT_RE = re.compile(r"\bimport\s*\(")
_SQL_TABLE_RE = re.compile(
    r"\b(?P<operation>CREATE|ALTER)\s+TABLE\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?"
    r"(?P<table>[A-Za-z_][A-Za-z0-9_.$]*)",
    re.IGNORECASE,
)
_SQL_REFERENCE_RE = re.compile(
    r"\bREFERENCES\s+(?P<table>[A-Za-z_][A-Za-z0-9_.$]*)\s*\(",
    re.IGNORECASE,
)
_SQL_READ_RE = re.compile(
    r"\b(?P<operation>FROM|JOIN)\s+(?P<table>[A-Za-z_][A-Za-z0-9_.$]*)",
    re.IGNORECASE,
)
_SQL_LEADING_WRITE_RE = re.compile(
    r"^\s*(?P<operation>INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+"
    r"(?P<table>[A-Za-z_][A-Za-z0-9_.$]*)",
    re.IGNORECASE,
)
_SQL_LEADING_SELECT_RE = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
_RUST_CFG_TEST_MODULE_RE = re.compile(
    r"(?m)^[ \t]*#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]\s*\n"
    r"[ \t]*(?:pub(?:\([^\n)]*\))?[ \t]+)?mod[ \t]+"
    r"[A-Za-z_][A-Za-z0-9_]*[ \t]*\{"
)


@dataclass(frozen=True, order=True)
class ExtractionWarning:
    code: str
    path: str
    line: int
    detail: str


@dataclass(frozen=True)
class SourceFragment:
    nodes: Tuple[Node, ...]
    edges: Tuple[Edge, ...]
    warnings: Tuple[ExtractionWarning, ...]
    lineage_nodes: Tuple[LineageNodeObservation, ...] = ()
    lineage_relations: Tuple[LineageRelationObservation, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "nodes", tuple(sorted(self.nodes, key=lambda node: node.id)))
        object.__setattr__(self, "edges", tuple(sorted(self.edges, key=lambda edge: edge.id)))
        object.__setattr__(self, "warnings", tuple(sorted(self.warnings)))
        object.__setattr__(self, "lineage_nodes", tuple(sorted(self.lineage_nodes)))
        object.__setattr__(self, "lineage_relations", tuple(sorted(self.lineage_relations)))


@dataclass(frozen=True)
class _LiteralSpan:
    start: int
    body_start: int
    body_end: int
    end: int
    kind: str


@dataclass(frozen=True)
class _RustScan:
    comments_masked: str
    code_masked: str
    literals: Tuple[_LiteralSpan, ...]


@dataclass(frozen=True)
class _JavascriptScan:
    comments_masked: str
    code_masked: str
    literals: Tuple[_LiteralSpan, ...]


@dataclass(frozen=True)
class _JavascriptImport:
    specifier: str
    declaration_offset: int


@dataclass(frozen=True)
class _JavascriptResolution:
    path: Optional[str]
    confidence: Optional[str]
    status: str


class _FragmentBuilder:
    def __init__(self) -> None:
        self.nodes: Dict[str, Node] = {}
        self.edges: Dict[Tuple[str, str, str], Tuple[str, set]] = {}
        self.warnings = set()

    def add_node(self, node: Node) -> Node:
        self.nodes.setdefault(node.id, node)
        return self.nodes[node.id]

    def add_edge(
        self,
        kind: str,
        source: str,
        target: str,
        confidence: str,
        evidence: Evidence,
    ) -> None:
        key = (kind, source, target)
        current_confidence, current_evidence = self.edges.get(key, (confidence, set()))
        if confidence == "exact":
            current_confidence = "exact"
        current_evidence.add(evidence)
        self.edges[key] = (current_confidence, current_evidence)

    def add_warning(self, code: str, path: str, line: int, detail: str) -> None:
        self.warnings.add(ExtractionWarning(code, path, line, detail))

    def build(
        self,
        lineage_nodes: Tuple[LineageNodeObservation, ...] = (),
        lineage_relations: Tuple[LineageRelationObservation, ...] = (),
    ) -> SourceFragment:
        edges = []
        for (kind, source, target), (confidence, evidence) in self.edges.items():
            edges.append(
                Edge(
                    stable_id("edge", kind, source, target),
                    kind,
                    source,
                    target,
                    confidence,
                    tuple(sorted(evidence, key=lambda item: (item.path, item.line, item.detail))),
                )
            )
        return SourceFragment(
            tuple(self.nodes.values()),
            tuple(edges),
            tuple(self.warnings),
            lineage_nodes,
            lineage_relations,
        )


def extract_text(
    path: str,
    content: str,
    known_nodes: Iterable[Node] = (),
) -> SourceFragment:
    _validate_repository_path(path)
    builder = _FragmentBuilder()
    nodes_by_path = _nodes_by_owner_path(known_nodes)
    suffix = PurePosixPath(path).suffix.lower()
    rust_scan = _lex_rust(content) if suffix == ".rs" else None
    javascript_scan = _lex_javascript(content) if suffix in _JAVASCRIPT_SUFFIXES else None
    cfg_test_offsets = (
        _rust_cfg_test_offsets(rust_scan)
        if rust_scan is not None
        else ()
    )
    test_node = None
    lineage_nodes: Tuple[LineageNodeObservation, ...] = ()
    lineage_relations: Tuple[LineageRelationObservation, ...] = ()
    if _is_test_path(path) or cfg_test_offsets:
        test_node = builder.add_node(
            Node(stable_id("test", path), "test", path, path, {})
        )
    if rust_scan is not None:
        lineage_nodes, lineage_relations, lineage_warnings = scan_trading_lineage(
            path, content, rust_scan.comments_masked
        )
        for warning in lineage_warnings:
            builder.add_warning(warning.code, warning.path, warning.line, warning.detail)
        _extract_rust(builder, path, content, rust_scan, nodes_by_path, test_node)
    elif javascript_scan is not None:
        _extract_javascript(
            builder,
            path,
            content,
            javascript_scan,
            nodes_by_path,
            test_node,
        )
    elif suffix == ".sql":
        _extract_sql_migration(builder, path, content)
    if test_node is not None:
        _add_inferred_test_associations(builder, path, test_node, nodes_by_path)
        _add_embedded_rust_test_association(
            builder,
            path,
            test_node,
            nodes_by_path,
            cfg_test_offsets,
            content,
        )
    return builder.build(lineage_nodes, lineage_relations)


def extract_file(
    root: Path,
    path: str,
    known_nodes: Iterable[Node] = (),
) -> SourceFragment:
    _validate_repository_path(path)
    resolved_root = Path(root).resolve()
    if path not in set(tracked_files(resolved_root)):
        raise ValueError("path is not tracked: {}".format(path))
    candidate = (resolved_root / Path(path)).resolve()
    try:
        candidate.relative_to(resolved_root)
    except ValueError:
        raise ValueError("path escapes repository root: {}".format(path))
    return extract_text(path, candidate.read_text(encoding="utf-8"), known_nodes)


def _extract_rust(
    builder: _FragmentBuilder,
    path: str,
    content: str,
    scan: _RustScan,
    nodes_by_path: Mapping[str, Sequence[Node]],
    test_node: Optional[Node],
) -> None:
    masked = scan.comments_masked
    symbol_matches = [
        match
        for match in list(_RUST_MOD_RE.finditer(masked)) + list(_RUST_SYMBOL_RE.finditer(masked))
        if _is_code_offset(scan.literals, match.start())
        and _brace_depth_at(scan.code_masked, match.start()) == 0
    ]
    use_matches = [
        match
        for match in _RUST_USE_RE.finditer(masked)
        if _is_code_offset(scan.literals, match.start())
        and _brace_depth_at(scan.code_masked, match.start()) == 0
    ]
    route_matches = [
        match
        for match in _AXUM_ROUTE_RE.finditer(masked)
        if _is_code_offset(scan.literals, match.start())
    ]
    route_calls = [
        match
        for match in _AXUM_ROUTE_CALL_RE.finditer(masked)
        if _is_code_offset(scan.literals, match.start())
    ]
    sql_matches = _sql_literal_matches(content, scan.literals)
    if not symbol_matches and not use_matches and not route_calls and not sql_matches:
        return

    module = builder.add_node(
        Node(
            stable_id("rust_module", path),
            "rust_module",
            path,
            path,
            {},
        )
    )
    symbols = []
    for match in sorted(symbol_matches, key=lambda item: item.start()):
        label = match.groupdict().get("fn_label") or match.group("label")
        symbol_kind = match.groupdict().get("fn_kind") or match.groupdict().get("kind") or "module"
        symbol = builder.add_node(
            Node(
                stable_id("rust_symbol", path, label),
                "rust_symbol",
                label,
                path,
                {"symbolKind": symbol_kind},
            )
        )
        symbols.append((match.start(), symbol))

    for match in use_matches:
        declaration_offset = match.start("path")
        for declaration, child_offset in _expand_rust_use_tree(
            match.group("path"), declaration_offset
        ):
            target = _resolve_rust_import(path, declaration, nodes_by_path)
            if target is None:
                continue
            evidence = Evidence(
                path,
                _line_number(masked, child_offset),
                "Rust use declaration",
            )
            builder.add_edge(
                "imports",
                module.id,
                target.id,
                "exact",
                evidence,
            )
            _add_exact_test_association(
                builder,
                test_node,
                target,
                Evidence(path, evidence.line, "Rust test import"),
            )

    for match in route_matches:
        method = match.group("method").upper()
        route_path = match.group("path")
        route = builder.add_node(
            Node(
                stable_id("api_route", path, method, route_path),
                "api_route",
                "{} {}".format(method, route_path),
                path,
                {"handler": match.group("handler"), "method": method, "path": route_path},
            )
        )
        enclosing = [item for item in symbols if item[0] < match.start()]
        source = enclosing[-1][1] if enclosing else module
        builder.add_edge(
            "defines_route",
            source.id,
            route.id,
            "exact",
            Evidence(path, _line_number(masked, match.start()), "Axum literal route"),
        )

    exact_route_starts = {match.start() for match in route_matches}
    for match in route_calls:
        if match.start() not in exact_route_starts:
            builder.add_warning(
                "dynamic_axum_route",
                path,
                _line_number(masked, match.start()),
                "Axum route path or handler is not a supported literal",
            )

    for match in _RUST_MOD_RE.finditer(masked):
        if (
            not _is_code_offset(scan.literals, match.start())
            or _brace_depth_at(scan.code_masked, match.start()) != 0
        ):
            continue
        target = _resolve_rust_mod(path, match.group("label"), nodes_by_path)
        if target is not None:
            builder.add_edge(
                "imports",
                module.id,
                target.id,
                "exact",
                Evidence(path, _line_number(masked, match.start()), "Rust module declaration"),
            )
            _add_exact_test_association(
                builder,
                test_node,
                target,
                Evidence(path, _line_number(masked, match.start()), "Rust test module import"),
            )

    _add_sql_literal_edges(builder, path, masked, module, symbols, sql_matches)


def _extract_javascript(
    builder: _FragmentBuilder,
    path: str,
    content: str,
    scan: _JavascriptScan,
    nodes_by_path: Mapping[str, Sequence[Node]],
    test_node: Optional[Node],
) -> None:
    masked = scan.comments_masked
    matches = _javascript_static_imports(content, scan)
    dynamic_imports = [
        match
        for match in _JAVASCRIPT_DYNAMIC_IMPORT_RE.finditer(scan.code_masked)
    ]
    sql_matches = _sql_literal_matches(content, scan.literals)
    if (
        not matches
        and not dynamic_imports
        and not sql_matches
        and not re.search(r"(?m)^[ \t]*export\b", scan.code_masked)
        and test_node is None
    ):
        return
    module = builder.add_node(
        Node(stable_id("javascript_module", path), "javascript_module", path, path, {})
    )
    for match in matches:
        resolution = _resolve_javascript_path(path, match.specifier, nodes_by_path)
        if resolution.status == "outside_repository":
            builder.add_warning(
                "module_path_outside_repository",
                path,
                _line_number(masked, match.declaration_offset),
                "Relative JavaScript module path escapes the repository",
            )
            continue
        if resolution.status == "ambiguous":
            builder.add_warning(
                "ambiguous_javascript_module",
                path,
                _line_number(masked, match.declaration_offset),
                "Extensionless JavaScript module matches multiple tracked files",
            )
            continue
        if resolution.path is None or resolution.confidence is None:
            continue
        target_nodes = nodes_by_path.get(resolution.path, ())
        target_id = (
            target_nodes[0].id
            if target_nodes
            else stable_id("file", resolution.path)
        )
        evidence_line = _line_number(masked, match.declaration_offset)
        builder.add_edge(
            "imports",
            module.id,
            target_id,
            resolution.confidence,
            Evidence(
                path,
                evidence_line,
                "JavaScript static module specifier",
            ),
        )
        target = _production_node_for_path(nodes_by_path, resolution.path)
        if target is not None:
            _add_test_association(
                builder,
                test_node,
                target,
                resolution.confidence,
                Evidence(path, evidence_line, "JavaScript test import"),
            )

    for match in dynamic_imports:
        builder.add_warning(
            "dynamic_javascript_import",
            path,
            _line_number(scan.code_masked, match.start()),
            "Dynamic JavaScript import is not resolved",
        )

    _add_sql_literal_edges(builder, path, masked, module, (), sql_matches)


def _extract_sql_migration(builder: _FragmentBuilder, path: str, content: str) -> None:
    masked = _mask_sql_non_schema(content)
    table_matches = list(_SQL_TABLE_RE.finditer(masked))
    if not table_matches:
        return
    builder.add_node(
        Node(
            stable_id("migration", path),
            "migration",
            PurePosixPath(path).name,
            path,
            {},
        )
    )
    for index, match in enumerate(table_matches):
        source_name = _normalize_table(match.group("table"))
        source = _database_table_node(path, source_name)
        builder.add_node(source)
        statement_end = masked.find(";", match.end())
        if statement_end < 0:
            statement_end = len(masked)
        next_start = (
            table_matches[index + 1].start()
            if index + 1 < len(table_matches)
            else len(masked)
        )
        statement_end = min(statement_end + 1, next_start)
        statement = masked[match.start():statement_end]
        for reference in _SQL_REFERENCE_RE.finditer(statement):
            target_name = _normalize_table(reference.group("table"))
            target = builder.add_node(_database_table_node(path, target_name))
            absolute_offset = match.start() + reference.start()
            builder.add_edge(
                "references",
                source.id,
                target.id,
                "exact",
                Evidence(path, _line_number(content, absolute_offset), "SQL REFERENCES constraint"),
            )


def _sql_literal_matches(
    content: str,
    literals: Sequence[_LiteralSpan],
) -> List[Tuple[int, str, str, str]]:
    matches = []
    for span in literals:
        if span.kind not in {"string", "template"}:
            continue
        literal = content[span.body_start:span.body_end]
        literal_offset = span.body_start
        for statement, statement_offset in _iter_sql_statements(literal):
            masked_statement = _mask_sql_non_schema(statement)
            write = _SQL_LEADING_WRITE_RE.search(masked_statement)
            if write is not None:
                operation = " ".join(write.group("operation").upper().split())
                matches.append(
                    (
                        literal_offset + statement_offset + write.start(),
                        "writes_table",
                        operation,
                        _normalize_table(write.group("table")),
                    )
                )
                continue
            if _SQL_LEADING_SELECT_RE.search(masked_statement) is None:
                continue
            for read in _SQL_READ_RE.finditer(masked_statement):
                operation = read.group("operation").upper()
                matches.append(
                    (
                        literal_offset + statement_offset + read.start(),
                        "reads_table",
                        operation,
                        _normalize_table(read.group("table")),
                    )
                )
    return sorted(matches)


def _iter_sql_statements(literal: str) -> Iterable[Tuple[str, int]]:
    start = 0
    for index, character in enumerate(literal):
        if character == ";":
            yield literal[start:index + 1], start
            start = index + 1
    if start < len(literal):
        yield literal[start:], start


def _add_sql_literal_edges(
    builder: _FragmentBuilder,
    path: str,
    content: str,
    module: Node,
    symbols: Sequence[Tuple[int, Node]],
    matches: Sequence[Tuple[int, str, str, str]],
) -> None:
    for offset, edge_kind, operation, table_name in matches:
        table = builder.add_node(_database_table_node(path, table_name))
        enclosing = [item for item in symbols if item[0] < offset]
        source = enclosing[-1][1] if enclosing else module
        builder.add_edge(
            edge_kind,
            source.id,
            table.id,
            "inferred",
            Evidence(path, _line_number(content, offset), "SQL literal {}".format(operation)),
        )


def _lex_rust(content: str) -> _RustScan:
    comments_masked = list(content)
    literals = []
    index = 0
    while index < len(content):
        following = content[index + 1] if index + 1 < len(content) else ""
        if content[index] == "/" and following == "/":
            end = content.find("\n", index + 2)
            if end < 0:
                end = len(content)
            _mask_range(comments_masked, index, end)
            index = end
            continue
        if content[index] == "/" and following == "*":
            end = _rust_block_comment_end(content, index)
            _mask_range(comments_masked, index, end)
            index = end
            continue
        if content[index] == "r":
            cursor = index + 1
            while cursor < len(content) and content[cursor] == "#":
                cursor += 1
            if cursor < len(content) and content[cursor] == '"':
                hashes = content[index + 1:cursor]
                body_start = cursor + 1
                closing = '"' + hashes
                body_end = content.find(closing, body_start)
                if body_end < 0:
                    body_end = len(content)
                    end = len(content)
                else:
                    end = body_end + len(closing)
                literals.append(_LiteralSpan(index, body_start, body_end, end, "string"))
                index = end
                continue
        if content[index] == '"':
            body_end, end = _rust_quoted_literal_end(content, index, '"')
            literals.append(_LiteralSpan(index, index + 1, body_end, end, "string"))
            index = end
            continue
        if content[index] == "'" and _looks_like_rust_char(content, index):
            body_end, end = _rust_quoted_literal_end(content, index, "'")
            literals.append(_LiteralSpan(index, index + 1, body_end, end, "char"))
            index = end
            continue
        index += 1

    code_masked = list("".join(comments_masked))
    for literal in literals:
        _mask_range(code_masked, literal.start, literal.end)
    return _RustScan(
        "".join(comments_masked),
        "".join(code_masked),
        tuple(literals),
    )


def _lex_javascript(content: str) -> _JavascriptScan:
    comments_masked = list(content)
    code_masked = list(content)
    literals = []
    _scan_javascript_code(
        content,
        0,
        comments_masked,
        code_masked,
        literals,
        False,
    )
    return _JavascriptScan(
        "".join(comments_masked),
        "".join(code_masked),
        tuple(literals),
    )


def _scan_javascript_code(
    content: str,
    start: int,
    comments_masked: List[str],
    code_masked: List[str],
    literals: List[_LiteralSpan],
    stop_at_interpolation_end: bool,
) -> int:
    index = start
    brace_depth = 1 if stop_at_interpolation_end else 0
    while index < len(content):
        following = content[index + 1] if index + 1 < len(content) else ""
        if stop_at_interpolation_end and content[index] == "{":
            brace_depth += 1
            index += 1
            continue
        if stop_at_interpolation_end and content[index] == "}":
            brace_depth -= 1
            if brace_depth == 0:
                _mask_range(code_masked, index, index + 1)
                return index + 1
            index += 1
            continue
        if content[index] == "/" and following == "/":
            end = content.find("\n", index + 2)
            if end < 0:
                end = len(content)
            _mask_range(comments_masked, index, end)
            _mask_range(code_masked, index, end)
            index = end
            continue
        if content[index] == "/" and following == "*":
            closing = content.find("*/", index + 2)
            end = len(content) if closing < 0 else closing + 2
            _mask_range(comments_masked, index, end)
            _mask_range(code_masked, index, end)
            index = end
            continue
        if content[index] in {'"', "'"}:
            body_end, end = _javascript_string_end(content, index, content[index])
            literals.append(_LiteralSpan(index, index + 1, body_end, end, "string"))
            _mask_range(code_masked, index, end)
            index = end
            continue
        if content[index] == "`":
            index = _scan_javascript_template(
                content,
                index,
                comments_masked,
                code_masked,
                literals,
            )
            continue
        if content[index] == "/" and _looks_like_javascript_regex(content, index):
            body_end, end = _javascript_regex_end(content, index)
            literals.append(_LiteralSpan(index, index + 1, body_end, end, "regex"))
            _mask_range(code_masked, index, end)
            index = end
            continue
        index += 1
    return index


def _scan_javascript_template(
    content: str,
    start: int,
    comments_masked: List[str],
    code_masked: List[str],
    literals: List[_LiteralSpan],
) -> int:
    _mask_range(code_masked, start, start + 1)
    text_start = start + 1
    index = text_start
    while index < len(content):
        if content[index] == "\\":
            index = min(len(content), index + 2)
            continue
        if content[index] == "`":
            _append_javascript_template_text(
                literals,
                code_masked,
                text_start,
                index,
            )
            _mask_range(code_masked, index, index + 1)
            return index + 1
        if content[index:index + 2] == "${":
            _append_javascript_template_text(
                literals,
                code_masked,
                text_start,
                index,
            )
            _mask_range(code_masked, index, index + 2)
            index = _scan_javascript_code(
                content,
                index + 2,
                comments_masked,
                code_masked,
                literals,
                True,
            )
            text_start = index
            continue
        index += 1
    _append_javascript_template_text(
        literals,
        code_masked,
        text_start,
        len(content),
    )
    return len(content)


def _append_javascript_template_text(
    literals: List[_LiteralSpan],
    code_masked: List[str],
    start: int,
    end: int,
) -> None:
    if start < end:
        literals.append(_LiteralSpan(start, start, end, end, "template"))
        _mask_range(code_masked, start, end)


def _javascript_string_end(content: str, start: int, quote: str) -> Tuple[int, int]:
    cursor = start + 1
    escaped = False
    while cursor < len(content):
        character = content[cursor]
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == quote:
            return cursor, cursor + 1
        cursor += 1
    return len(content), len(content)


def _mask_sql_non_schema(content: str) -> str:
    masked = list(content)
    index = 0
    while index < len(content):
        following = content[index + 1] if index + 1 < len(content) else ""
        if content[index] == "-" and following == "-":
            end = content.find("\n", index + 2)
            if end < 0:
                end = len(content)
            _mask_range(masked, index, end)
            index = end
            continue
        if content[index] == "/" and following == "*":
            end = _postgres_block_comment_end(content, index)
            _mask_range(masked, index, end)
            index = end
            continue
        if (
            content[index] in {"E", "e"}
            and following == "'"
            and (index == 0 or not (content[index - 1].isalnum() or content[index - 1] == "_"))
        ):
            end = _postgres_single_quote_end(content, index + 1, True)
            _mask_range(masked, index, end)
            index = end
            continue
        if content[index] == "'":
            end = _postgres_single_quote_end(content, index, False)
            _mask_range(masked, index, end)
            index = end
            continue
        if content[index] == '"':
            end = _postgres_quoted_identifier_end(content, index)
            _mask_range(masked, index, end)
            index = end
            continue
        dollar = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", content[index:])
        if dollar is not None:
            delimiter = dollar.group(0)
            closing = content.find(delimiter, index + len(delimiter))
            end = len(content) if closing < 0 else closing + len(delimiter)
            _mask_range(masked, index, end)
            index = end
            continue
        index += 1
    return "".join(masked)


def _postgres_block_comment_end(content: str, start: int) -> int:
    depth = 1
    cursor = start + 2
    while cursor < len(content) and depth:
        pair = content[cursor:cursor + 2]
        if pair == "/*":
            depth += 1
            cursor += 2
        elif pair == "*/":
            depth -= 1
            cursor += 2
        else:
            cursor += 1
    return cursor


def _postgres_single_quote_end(
    content: str,
    start: int,
    allow_backslash_escape: bool,
) -> int:
    cursor = start + 1
    while cursor < len(content):
        character = content[cursor]
        if allow_backslash_escape and character == "\\":
            cursor = min(len(content), cursor + 2)
            continue
        if character == "'":
            if cursor + 1 < len(content) and content[cursor + 1] == "'":
                cursor += 2
                continue
            return cursor + 1
        cursor += 1
    return len(content)


def _postgres_quoted_identifier_end(content: str, start: int) -> int:
    cursor = start + 1
    while cursor < len(content):
        if content[cursor] == '"':
            if cursor + 1 < len(content) and content[cursor + 1] == '"':
                cursor += 2
                continue
            return cursor + 1
        cursor += 1
    return len(content)


def _rust_quoted_literal_end(
    content: str,
    start: int,
    quote: str,
) -> Tuple[int, int]:
    cursor = start + 1
    escaped = False
    while cursor < len(content):
        character = content[cursor]
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == quote:
            return cursor, cursor + 1
        cursor += 1
    return len(content), len(content)


def _rust_block_comment_end(content: str, start: int) -> int:
    depth = 1
    cursor = start + 2
    while cursor < len(content) and depth:
        pair = content[cursor:cursor + 2]
        if pair == "/*":
            depth += 1
            cursor += 2
        elif pair == "*/":
            depth -= 1
            cursor += 2
        else:
            cursor += 1
    return cursor


def _looks_like_rust_char(content: str, start: int) -> bool:
    if start + 2 >= len(content):
        return False
    if content[start + 1] == "\\":
        return content.find("'", start + 3, min(len(content), start + 8)) >= 0
    return content[start + 2] == "'"


def _looks_like_javascript_regex(content: str, start: int) -> bool:
    cursor = start - 1
    while cursor >= 0 and content[cursor].isspace():
        cursor -= 1
    return cursor < 0 or content[cursor] in "=(:,[!&|?{};"


def _javascript_regex_end(content: str, start: int) -> Tuple[int, int]:
    cursor = start + 1
    escaped = False
    in_class = False
    while cursor < len(content):
        character = content[cursor]
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == "[":
            in_class = True
        elif character == "]":
            in_class = False
        elif character == "/" and not in_class:
            end = cursor + 1
            while end < len(content) and content[end].isalpha():
                end += 1
            return cursor, end
        cursor += 1
    return len(content), len(content)


def _mask_range(characters: List[str], start: int, end: int) -> None:
    for index in range(start, min(end, len(characters))):
        if characters[index] != "\n":
            characters[index] = " "


def _is_code_offset(literals: Sequence[_LiteralSpan], offset: int) -> bool:
    return not any(
        literal.start <= offset < literal.end
        for literal in literals
    )


def _database_table_node(owner_file: str, table: str) -> Node:
    return Node(
        stable_id("database_table", table),
        "database_table",
        table,
        owner_file,
        {},
    )


def _nodes_by_owner_path(known_nodes: Iterable[Node]) -> Dict[str, List[Node]]:
    if isinstance(known_nodes, Mapping):
        values = known_nodes.values()
    else:
        values = known_nodes
    result: Dict[str, List[Node]] = {}
    for node in values:
        result.setdefault(node.owner_file, []).append(node)
    for nodes in result.values():
        nodes.sort(key=lambda item: (item.kind != "file", item.id))
    return result


def _is_test_path(path: str) -> bool:
    candidate = PurePosixPath(path)
    name = candidate.name
    if "tests" in candidate.parts[:-1]:
        return True
    if name.endswith("_test.rs"):
        return True
    if candidate.suffix == ".py" and name.startswith("test_"):
        return True
    if name.endswith(".test.js"):
        return True
    return False


def _rust_cfg_test_offsets(scan: _RustScan) -> Tuple[int, ...]:
    return tuple(
        match.start()
        for match in _RUST_CFG_TEST_MODULE_RE.finditer(scan.comments_masked)
        if _is_code_offset(scan.literals, match.start())
        and _brace_depth_at(scan.code_masked, match.start()) == 0
    )


def _add_embedded_rust_test_association(
    builder: _FragmentBuilder,
    path: str,
    test_node: Node,
    nodes_by_path: Mapping[str, Sequence[Node]],
    cfg_test_offsets: Sequence[int],
    content: str,
) -> None:
    if not cfg_test_offsets:
        return
    production_node = _file_node_for_path(nodes_by_path, path)
    if production_node is None:
        return
    for offset in cfg_test_offsets:
        builder.add_edge(
            "tested_by",
            production_node.id,
            test_node.id,
            "inferred",
            Evidence(
                path,
                _line_number(content, offset),
                "Rust #[cfg(test)] module",
            ),
        )


def _add_exact_test_association(
    builder: _FragmentBuilder,
    test_node: Optional[Node],
    production_node: Node,
    evidence: Evidence,
) -> None:
    _add_test_association(
        builder,
        test_node,
        production_node,
        "exact",
        evidence,
    )


def _add_test_association(
    builder: _FragmentBuilder,
    test_node: Optional[Node],
    production_node: Node,
    confidence: str,
    evidence: Evidence,
) -> None:
    if test_node is None or production_node.kind == "test":
        return
    builder.add_edge(
        "tested_by",
        production_node.id,
        test_node.id,
        confidence,
        evidence,
    )


def _add_inferred_test_associations(
    builder: _FragmentBuilder,
    path: str,
    test_node: Node,
    nodes_by_path: Mapping[str, Sequence[Node]],
) -> None:
    for candidate in _inferred_production_paths(path):
        production_node = _production_node_for_path(nodes_by_path, candidate)
        if production_node is None:
            continue
        builder.add_edge(
            "tested_by",
            production_node.id,
            test_node.id,
            "inferred",
            Evidence(path, 1, "Test filename or location association"),
        )


def _inferred_production_paths(path: str) -> Tuple[str, ...]:
    candidate = PurePosixPath(path)
    name = candidate.name
    if name.endswith("_test.rs"):
        production_name = name[:-8] + ".rs"
    elif candidate.suffix == ".py" and name.startswith("test_"):
        production_name = name[5:]
    elif name.endswith(".test.js"):
        production_name = name[:-8] + ".js"
    else:
        production_name = name

    paths = {candidate.with_name(production_name).as_posix()}
    parts = list(candidate.parts)
    if "tests" in parts[:-1]:
        tests_index = parts.index("tests")
        prefix = parts[:tests_index]
        suffix = parts[tests_index + 1:-1]
        paths.add(PurePosixPath(*prefix, "src", *suffix, production_name).as_posix())
        paths.add(PurePosixPath(*prefix, *suffix, production_name).as_posix())
    paths.discard(path)
    return tuple(sorted(paths))


def _production_node_for_path(
    nodes_by_path: Mapping[str, Sequence[Node]],
    path: str,
) -> Optional[Node]:
    nodes = nodes_by_path.get(path, ())
    for node in nodes:
        if node.kind != "test":
            return node
    return None


def _file_node_for_path(
    nodes_by_path: Mapping[str, Sequence[Node]],
    path: str,
) -> Optional[Node]:
    for node in nodes_by_path.get(path, ()):
        if node.kind == "file":
            return node
    return None


def _expand_rust_use_tree(
    declaration: str,
    declaration_offset: int,
) -> Tuple[Tuple[str, int], ...]:
    expanded = []
    _expand_rust_use_expression(declaration, declaration_offset, (), expanded)
    return tuple(expanded)


def _expand_rust_use_expression(
    expression: str,
    expression_offset: int,
    prefix: Tuple[str, ...],
    expanded: List[Tuple[str, int]],
) -> None:
    leading = len(expression) - len(expression.lstrip())
    expression = expression.strip()
    expression_offset += leading
    if not expression:
        return

    brace_index = _first_top_level_character(expression, "{")
    if brace_index >= 0:
        closing = _matching_brace(expression, brace_index)
        if closing < 0:
            return
        branch = expression[:brace_index].rstrip()
        if branch.endswith("::"):
            branch = branch[:-2]
        branch_segments = _rust_path_segments(branch)
        inner = expression[brace_index + 1:closing]
        inner_offset = expression_offset + brace_index + 1
        for item, item_offset in _split_top_level_rust_items(inner, inner_offset):
            _expand_rust_use_expression(
                item,
                item_offset,
                prefix + branch_segments,
                expanded,
            )
        return

    alias = re.search(r"\s+as\s+[A-Za-z_][A-Za-z0-9_]*\s*$", expression)
    if alias is not None:
        expression = expression[:alias.start()].rstrip()
    segments = _rust_path_segments(expression)
    if segments == ("self",):
        segments = ()
    elif segments and segments[0] == "self":
        segments = segments[1:]
    full_path = prefix + segments
    if full_path:
        expanded.append(("::".join(full_path), expression_offset))


def _rust_path_segments(path: str) -> Tuple[str, ...]:
    compact = re.sub(r"\s+", "", path)
    return tuple(segment for segment in compact.split("::") if segment)


def _first_top_level_character(text: str, character: str) -> int:
    depth = 0
    for index, current in enumerate(text):
        if current == character and depth == 0:
            return index
        if current == "{":
            depth += 1
        elif current == "}":
            depth = max(0, depth - 1)
    return -1


def _matching_brace(text: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _split_top_level_rust_items(
    text: str,
    text_offset: int,
) -> Iterable[Tuple[str, int]]:
    depth = 0
    start = 0
    for index, character in enumerate(text):
        if character == "{":
            depth += 1
        elif character == "}":
            depth = max(0, depth - 1)
        elif character == "," and depth == 0:
            yield text[start:index], text_offset + start
            start = index + 1
    if start < len(text):
        yield text[start:], text_offset + start


def _javascript_static_imports(
    content: str,
    scan: _JavascriptScan,
) -> Tuple[_JavascriptImport, ...]:
    declarations = list(_JAVASCRIPT_DECLARATION_RE.finditer(scan.code_masked))
    imports = []
    for index, declaration in enumerate(declarations):
        keyword = declaration.group("keyword")
        next_start = (
            declarations[index + 1].start()
            if index + 1 < len(declarations)
            else len(content)
        )
        semicolon = scan.code_masked.find(";", declaration.end(), next_start)
        statement_end = semicolon + 1 if semicolon >= 0 else next_start
        following = declaration.end()
        while following < statement_end and scan.code_masked[following].isspace():
            following += 1
        if keyword == "import" and following < statement_end:
            if scan.code_masked[following] == "(":
                continue

        from_search_start = declaration.end()
        if keyword == "export":
            if following >= statement_end or scan.code_masked[following] not in "{*":
                continue
            if scan.code_masked[following] == "{":
                closing = _matching_brace(scan.code_masked, following)
                if closing < 0 or closing >= statement_end:
                    continue
                from_search_start = closing + 1
            else:
                from_search_start = following + 1

        statement_code = scan.code_masked[from_search_start:statement_end]
        from_match = re.search(r"\bfrom\b", statement_code)
        specifier_span = None
        if from_match is not None:
            from_end = from_search_start + from_match.end()
            specifier_span = _first_javascript_string_span(
                scan.literals,
                from_end,
                statement_end,
            )
        elif keyword == "import":
            candidate = _first_javascript_string_span(
                scan.literals,
                declaration.end(),
                statement_end,
            )
            if candidate is not None:
                between = scan.code_masked[declaration.end():candidate.start]
                if not between.strip():
                    specifier_span = candidate
        if specifier_span is None:
            continue
        imports.append(
            _JavascriptImport(
                content[specifier_span.body_start:specifier_span.body_end],
                declaration.start(),
            )
        )
    return tuple(imports)


def _first_javascript_string_span(
    literals: Sequence[_LiteralSpan],
    start: int,
    end: int,
) -> Optional[_LiteralSpan]:
    for literal in literals:
        if literal.kind == "string" and start <= literal.start < end:
            return literal
    return None


def _resolve_rust_import(
    source_path: str,
    declaration: str,
    nodes_by_path: Mapping[str, Sequence[Node]],
) -> Optional[Node]:
    declaration = declaration.strip()
    declaration = declaration.split(" as ", 1)[0].strip()
    segments = [part for part in declaration.split("::") if part]
    source = PurePosixPath(source_path)
    if not segments:
        return None
    if segments[0] == "crate":
        segments.pop(0)
        source_parts = list(source.parts)
        try:
            src_index = len(source_parts) - 1 - source_parts[::-1].index("src")
        except ValueError:
            return None
        base = PurePosixPath(*source_parts[: src_index + 1])
    else:
        base = (
            source.parent
            if source.name in {"lib.rs", "main.rs", "mod.rs"}
            else source.with_suffix("")
        )
        if segments and segments[0] == "self":
            segments.pop(0)
        while segments and segments[0] == "super":
            base = base.parent
            segments.pop(0)
    for size in range(len(segments), 0, -1):
        module = base.joinpath(*segments[:size])
        for candidate in (module.with_suffix(".rs"), module / "mod.rs"):
            nodes = nodes_by_path.get(candidate.as_posix(), ())
            if nodes:
                return nodes[0]
    return None


def _resolve_rust_mod(
    source_path: str,
    label: str,
    nodes_by_path: Mapping[str, Sequence[Node]],
) -> Optional[Node]:
    source = PurePosixPath(source_path)
    base = (
        source.parent
        if source.name in {"lib.rs", "main.rs", "mod.rs"}
        else source.with_suffix("")
    )
    for candidate in (base / (label + ".rs"), base / label / "mod.rs"):
        nodes = nodes_by_path.get(candidate.as_posix(), ())
        if nodes:
            return nodes[0]
    return None


def _resolve_javascript_path(
    source_path: str,
    specifier: str,
    nodes_by_path: Mapping[str, Sequence[Node]],
) -> _JavascriptResolution:
    if not specifier.startswith("."):
        return _JavascriptResolution(None, None, "external")
    parts = list(PurePosixPath(source_path).parent.parts)
    for part in PurePosixPath(specifier).parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                return _JavascriptResolution(None, None, "outside_repository")
            parts.pop()
        else:
            parts.append(part)
    if not parts:
        return _JavascriptResolution(None, None, "outside_repository")
    resolved = PurePosixPath(*parts)
    if resolved.suffix:
        return _JavascriptResolution(resolved.as_posix(), "exact", "resolved")

    candidates = [resolved]
    candidates.extend(
        resolved.with_suffix(suffix)
        for suffix in sorted(_JAVASCRIPT_SUFFIXES)
    )
    candidates.extend(
        resolved / ("index" + suffix)
        for suffix in sorted(_JAVASCRIPT_SUFFIXES)
    )
    matches = sorted(
        candidate.as_posix()
        for candidate in candidates
        if candidate.as_posix() in nodes_by_path
    )
    if len(matches) > 1:
        return _JavascriptResolution(None, None, "ambiguous")
    if len(matches) == 1:
        return _JavascriptResolution(matches[0], "inferred", "resolved")
    return _JavascriptResolution(None, None, "unresolved")


def _normalize_table(table: str) -> str:
    return table.rstrip(";").lower()


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _brace_depth_at(text: str, offset: int) -> int:
    depth = 0
    for character in text[:offset]:
        if character == "{":
            depth += 1
        elif character == "}":
            depth = max(0, depth - 1)
    return depth


def _validate_repository_path(path: str) -> None:
    candidate = PurePosixPath(path)
    if (
        not path
        or "\\" in path
        or candidate.is_absolute()
        or path != candidate.as_posix()
        or any(part in {".", ".."} for part in candidate.parts)
    ):
        raise ValueError("path is not repository-relative: {}".format(path))
