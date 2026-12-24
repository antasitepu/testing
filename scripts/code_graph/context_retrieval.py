from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from typing import Any, Dict, Mapping, Tuple

from .query import (
    AmbiguousSelector,
    HARD_MAX_DEPTH,
    HARD_MAX_RESULTS,
    NodeNotFound,
    impact,
    lineage,
    resolve_node,
)


DEFAULT_TOKEN_BUDGET = 8000
MIN_TOKEN_BUDGET = 512
HARD_MAX_TOKEN_BUDGET = 32000
DEFAULT_CONTEXT_DEPTH = 3
DEFAULT_CONTEXT_RESULTS = 100
MAX_CONTEXT_HINTS = 8
MAX_CONTEXT_SEEDS = 8
_TEST_SOURCE_SEED_PENALTY = 160

_STOP_WORDS = frozenset({
    "a", "an", "and", "atau", "dan", "dari", "di", "for", "in",
    "ke", "of", "on", "the", "to", "untuk", "yang",
})


class ContextInputError(ValueError):
    def __init__(self, code: str, message: str, details=None):
        self.code = code
        self.details = dict(details or {})
        super().__init__(message)


def _normalized_hints(values, code, label):
    if not isinstance(values, (tuple, list)):
        raise ContextInputError(code, "{} hints must be a tuple or list".format(label))
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ContextInputError(code, "{} hints must be non-empty strings".format(label))
    return tuple(dict.fromkeys(value.strip() for value in values))


def normalize_terms(value: str) -> Tuple[str, ...]:
    separated = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", value)
    separated = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", separated)
    tokens = re.sub(r"[^A-Za-z0-9]+", " ", separated).lower().split()
    return tuple(dict.fromkeys(token for token in tokens if token not in _STOP_WORDS))


def rank_seed_nodes(
    graph: Mapping[str, Any], request: "ContextRequest"
) -> list:
    explicit_seeds = {}
    for selector in request.seed_selectors:
        try:
            selected = resolve_node(graph, selector)
        except AmbiguousSelector:
            raise
        except NodeNotFound as error:
            raise ContextInputError(
                "seed_not_found",
                "context seed is not represented in the code graph",
                {"seed": selector},
            ) from error
        explicit_seeds[selected.get("id")] = selected

    path_nodes = {}
    nodes = tuple(graph.get("nodes", ()))
    for path in request.paths:
        matches = [node for node in nodes if node.get("ownerFile") == path]
        if not matches:
            raise ContextInputError(
                "invalid_path",
                "context path is not represented in the code graph",
                {"path": path},
            )
        for selected in matches:
            path_nodes[selected.get("id")] = selected

    query_terms = normalize_terms(request.query)
    rows = []
    for node in nodes:
        if _is_test_source_node(node) and not request.include_tests:
            continue
        node_id = node.get("id")
        explicit_seed = node_id in explicit_seeds
        explicit_path = node_id in path_nodes
        score, reasons = _lexical_score(node, query_terms)
        if explicit_seed:
            score += 10000
            reasons.add("explicit_seed")
        if explicit_path:
            score += 9000
            reasons.add("explicit_path")
        if score == 0:
            continue
        if reasons - {"explicit_seed", "explicit_path"}:
            kind_score, kind_reason = _kind_score(node.get("kind"))
            score += kind_score
            if kind_reason:
                reasons.add(kind_reason)
            if node.get("ownerFile"):
                score += 20
                reasons.add("owner_file")
        if _is_test_source_node(node):
            score -= _TEST_SOURCE_SEED_PENALTY
            reasons.add("test_source:-{}".format(_TEST_SOURCE_SEED_PENALTY))
        rows.append({
            "node": node,
            "score": score,
            "reasons": sorted(reasons),
            "explicit": explicit_seed or explicit_path,
        })
    rows.sort(key=_seed_rank_key)
    selected = _bounded_seed_rows(rows)
    selected.sort(key=_seed_rank_key)
    return selected


def _seed_rank_key(row):
    return (
        -row["score"],
        row["node"].get("kind", ""),
        row["node"].get("ownerFile", ""),
        row["node"].get("id", ""),
    )


def _bounded_seed_rows(rows):
    selected = []
    selected_ids = set()
    covered_owners = set()

    def retain(row):
        selected.append(row)
        selected_ids.add(row["node"]["id"])
        owner_file = row["node"].get("ownerFile")
        if isinstance(owner_file, str) and owner_file:
            covered_owners.add(owner_file)

    for row in rows:
        if row["explicit"]:
            retain(row)
            if len(selected) == MAX_CONTEXT_SEEDS:
                return selected
    for row in rows:
        node = row["node"]
        owner_file = node.get("ownerFile")
        owner_key = (
            owner_file
            if isinstance(owner_file, str) and owner_file
            else node.get("id")
        )
        if node["id"] in selected_ids or owner_key in covered_owners:
            continue
        retain(row)
        if len(selected) == MAX_CONTEXT_SEEDS:
            return selected
    for row in rows:
        if row["node"]["id"] in selected_ids:
            continue
        retain(row)
        if len(selected) == MAX_CONTEXT_SEEDS:
            break
    return selected


def retrieve_context(
    graph: Mapping[str, Any], request: "ContextRequest"
) -> Dict[str, Any]:
    seeds = rank_seed_nodes(graph, request)
    candidates = {}
    relationships = {}
    if not seeds:
        return {
            "queryTerms": list(normalize_terms(request.query)),
            "seeds": seeds,
            "items": [],
            "relationships": [],
            "warnings": [{
                "code": "no_relevant_context",
                "message": "No relevant code graph nodes matched the query",
                "suggestion": "Provide an exact --seed or --path hint",
            }],
        }

    for seed in seeds:
        seed_id = seed["node"]["id"]
        _retain_context_candidate(
            candidates, seed["node"], 0, (), seed["score"]
        )
        impact_result = impact(
            graph,
            seed_id,
            max_depth=request.max_depth,
            max_results=request.max_results,
        )
        lineage_result = lineage(
            graph,
            seed_id,
            direction="both",
            context="all",
            max_depth=request.max_depth,
            max_results=request.max_results,
            explain=True,
        )
        for result in impact_result["results"] + lineage_result["results"]:
            _retain_context_candidate(
                candidates,
                result["node"],
                result["depth"],
                tuple(result["path"]),
                seed["score"],
            )

    retained = [
        candidate
        for candidate in candidates.values()
        if request.include_tests or not _is_test_source_node(candidate["node"])
    ]
    query_terms = normalize_terms(request.query)
    initial_rows = [
        _score_context_candidate(candidate, query_terms, request.include_tests)
        for candidate in retained
    ]
    initial_rows.sort(key=_context_rank_key)
    covered_owners = set()
    ranked_rows = []
    for row in initial_rows:
        owner_file = row["node"].get("ownerFile")
        has_owner = isinstance(owner_file, str) and bool(owner_file)
        duplicate_owner = has_owner and owner_file in covered_owners
        ranked_rows.append(_score_context_candidate(
            row["candidate"], query_terms, request.include_tests, duplicate_owner
        ))
        if has_owner:
            covered_owners.add(owner_file)
    ranked_rows.sort(key=_context_rank_key)

    items = []
    for row in ranked_rows[:request.max_results]:
        for relationship in row["path"]:
            relationships[relationship["id"]] = relationship
        items.append({key: row[key] for key in (
            "node", "score", "reasons", "depth", "path",
        )})
    return {
        "queryTerms": list(normalize_terms(request.query)),
        "seeds": seeds,
        "items": items,
        "relationships": [relationships[key] for key in sorted(relationships)],
        "warnings": [],
    }


def _retain_context_candidate(candidates, node, depth, path, seed_score):
    candidate = {
        "node": node,
        "depth": depth,
        "path": path,
        "seedScore": seed_score,
    }
    current = candidates.get(node["id"])
    if current is None or _context_candidate_key(candidate) < _context_candidate_key(current):
        candidates[node["id"]] = candidate


def _context_candidate_key(candidate):
    return (
        candidate["depth"],
        not _context_path_is_exact(candidate["path"]),
        -candidate["seedScore"],
        _context_path_ids(candidate["path"]),
    )


def _context_path_is_exact(path):
    return all(edge.get("confidence") == "exact" for edge in path)


def _context_path_ids(path):
    return tuple(edge["id"] for edge in path)


def _score_context_candidate(candidate, query_terms, include_tests, duplicate_owner=False):
    node = candidate["node"]
    lexical_score, _ = _lexical_score(node, query_terms)
    seed_score = candidate["seedScore"] // 10
    distance = max(0, 400 - candidate["depth"] * 80)
    confidence = _context_confidence_bonus(candidate["path"])
    kind_score, _ = _kind_score(node.get("kind"))
    owner_file = node.get("ownerFile")
    source = 20 if isinstance(owner_file, str) and owner_file else 0
    verification = 40 if include_tests and node.get("kind") == "test" else 0
    missing_owner = 40 if not source else 0
    duplicate_owner_penalty = 30 if duplicate_owner else 0
    score = (
        lexical_score
        + seed_score
        + distance
        + confidence
        + kind_score
        + source
        + verification
        - missing_owner
        - duplicate_owner_penalty
    )
    reasons = [
        "confidence:{}".format(confidence),
        "distance:{}".format(distance),
        "kind:{}".format(kind_score),
        "lexical:{}".format(lexical_score),
        "seed:{}".format(seed_score),
        "source:{}".format(source),
    ]
    if verification:
        reasons.append("verification:{}".format(verification))
    if missing_owner:
        reasons.append("missing_owner:-{}".format(missing_owner))
    if duplicate_owner_penalty:
        reasons.append("duplicate_owner:-{}".format(duplicate_owner_penalty))
    return {
        "candidate": candidate,
        "node": node,
        "score": score,
        "reasons": sorted(reasons),
        "depth": candidate["depth"],
        "path": list(candidate["path"]),
    }


def _context_confidence_bonus(path):
    if not path:
        return 0
    return 80 if _context_path_is_exact(path) else 20


def _context_rank_key(row):
    node = row["node"]
    return (
        -row["score"],
        row["depth"],
        node.get("kind", ""),
        node.get("ownerFile", ""),
        node.get("id", ""),
        _context_path_ids(row["path"]),
    )


def _lexical_score(node: Mapping[str, Any], query_terms: Tuple[str, ...]):
    fields = _text_fields(node)
    score = 0
    reasons = set()
    for name, value in fields:
        if query_terms and normalize_terms(value) == query_terms:
            score += 2000
            reasons.add("exact_field:{}".format(name))
    for term in query_terms:
        match = _best_token_match(fields, term)
        if match is None:
            continue
        points, reason = match
        score += points
        reasons.add(reason)
    return score, reasons


def _text_fields(node: Mapping[str, Any]):
    fields = []
    for name in ("id", "kind", "label", "ownerFile"):
        value = node.get(name)
        if isinstance(value, str):
            fields.append((name, value))
    attributes = node.get("attributes", {})
    if isinstance(attributes, Mapping):
        for name, value in attributes.items():
            if isinstance(value, str):
                fields.append(("attributes.{}".format(name), value))
    return tuple(fields)


def _best_token_match(fields, term):
    for name, value in fields:
        if term in normalize_terms(value):
            return 160, "exact_token:{}".format(term)
    for name, value in fields:
        if any(token.startswith(term) for token in normalize_terms(value)):
            return 80, "field_prefix:{}".format(term)
    for name, value in fields:
        if any(term in token for token in normalize_terms(value)):
            return 30, "bounded_substring:{}".format(term)
    return None


def _is_test_source_node(node):
    if node.get("kind") == "test":
        return True
    owner_file = node.get("ownerFile")
    if not isinstance(owner_file, str) or not owner_file:
        return False
    candidate = PurePosixPath(owner_file)
    name = candidate.name
    return (
        "tests" in candidate.parts[:-1]
        or name.endswith(("_test.rs", "_tests.rs"))
        or candidate.suffix == ".py"
        and name.startswith("test_")
        or name.endswith(".test.js")
    )


def _kind_score(kind):
    if kind == "test":
        return 20, "kind:test"
    if kind == "api_route":
        return 90, "kind:api_route"
    if kind == "rust_symbol":
        return 80, "kind:rust_symbol"
    if kind == "database_table":
        return 70, "kind:database_table"
    if kind == "file" or isinstance(kind, str) and kind.endswith("_module"):
        return 60, "kind:file_or_module"
    if kind == "plan_evaluator" or isinstance(kind, str) and kind.endswith("_contract"):
        return 100, "kind:lineage_contract_or_evaluator"
    return 0, None


@dataclass(frozen=True)
class ContextRequest:
    query: str
    token_budget: int = DEFAULT_TOKEN_BUDGET
    seed_selectors: Tuple[str, ...] = ()
    paths: Tuple[str, ...] = ()
    max_depth: int = DEFAULT_CONTEXT_DEPTH
    max_results: int = DEFAULT_CONTEXT_RESULTS
    include_tests: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.query, str) or not self.query.strip():
            raise ContextInputError("invalid_query", "context query cannot be empty")
        if (
            not isinstance(self.token_budget, int)
            or isinstance(self.token_budget, bool)
            or not MIN_TOKEN_BUDGET <= self.token_budget <= HARD_MAX_TOKEN_BUDGET
        ):
            raise ContextInputError(
                "invalid_token_budget",
                "token budget must be between 512 and 32000",
                {"tokenBudget": self.token_budget},
            )
        if (
            not isinstance(self.max_depth, int)
            or isinstance(self.max_depth, bool)
            or not 0 <= self.max_depth <= HARD_MAX_DEPTH
        ):
            raise ContextInputError(
                "invalid_limit",
                "max depth must be between 0 and 8",
                {"maxDepth": self.max_depth},
            )
        if (
            not isinstance(self.max_results, int)
            or isinstance(self.max_results, bool)
            or not 1 <= self.max_results <= HARD_MAX_RESULTS
        ):
            raise ContextInputError(
                "invalid_limit",
                "max results must be between 1 and 1000",
                {"maxResults": self.max_results},
            )
        seed_selectors = _normalized_hints(
            self.seed_selectors, "invalid_seed", "seed"
        )
        paths = _normalized_hints(self.paths, "invalid_path", "path")
        if len(seed_selectors) > MAX_CONTEXT_HINTS:
            raise ContextInputError("invalid_seed", "at most 8 seed hints are allowed")
        if len(paths) > MAX_CONTEXT_HINTS:
            raise ContextInputError("invalid_path", "at most 8 path hints are allowed")
        if not isinstance(self.include_tests, bool):
            raise ContextInputError(
                "invalid_query", "include_tests must be a boolean"
            )
        object.__setattr__(self, "query", self.query.strip())
        object.__setattr__(self, "seed_selectors", seed_selectors)
        object.__setattr__(self, "paths", paths)
