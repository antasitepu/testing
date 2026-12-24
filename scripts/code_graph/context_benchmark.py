import json
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, Mapping, Sequence

from .cache import refresh, validate_cache
from .context_pack import build_context_pack
from .context_retrieval import ContextRequest, retrieve_context
from .context_sources import collect_source_snippets
from .repository import discover_root, tracked_files


_FIXED_REFRESH_TIME = "1970-01-01T00:00:00Z"
_SELECTED_CATEGORIES = ("seeds", "files", "symbols", "relationships", "snippets")


def run_benchmark(
    root: Path, cache_root: Path, cases_path: Path
) -> Dict[str, Any]:
    repository_root = discover_root(Path(root))
    cache_path = Path(cache_root).resolve()
    cases = _load_cases(Path(cases_path))

    refresh(repository_root, cache_path, lambda: _FIXED_REFRESH_TIME)
    graph = validate_cache(cache_path)
    tracked = set(tracked_files(repository_root))
    all_source_paths = sorted({
        node["ownerFile"]
        for node in graph.get("nodes", ())
        if node.get("kind") == "file"
        and isinstance(node.get("ownerFile"), str)
        and node["ownerFile"] in tracked
    })
    all_source_tokens = _tokens_for_paths(
        repository_root, all_source_paths, tracked
    )

    case_rows = []
    for case in cases:
        initial_request = ContextRequest(
            case["query"],
            token_budget=case["tokenBudget"],
        )
        initial_retrieval = retrieve_context(graph, initial_request)
        refinement_applied = bool(case["seedSelectors"] or case["paths"])
        request = ContextRequest(
            case["query"],
            token_budget=case["tokenBudget"],
            seed_selectors=tuple(case["seedSelectors"]),
            paths=tuple(case["paths"]),
        )
        retrieval = (
            retrieve_context(graph, request)
            if refinement_applied
            else initial_retrieval
        )
        snippets = collect_source_snippets(repository_root, retrieval["items"])
        pack = build_context_pack(
            graph=graph,
            request=request,
            retrieval=retrieval,
            snippets=snippets,
            freshness={
                "currentCommit": graph["sourceCommit"],
                "dirty": False,
                "refreshed": True,
            },
        )
        selected_paths = _selected_paths(pack)
        mandatory_paths = set(case["mandatoryPaths"])
        found_paths = sorted(mandatory_paths & set(selected_paths))
        context_tokens = pack["budget"]["estimatedTokens"]
        manual_tokens = _tokens_for_paths(
            repository_root, case["manualBaselinePaths"], tracked
        )
        security_violations = _security_violations(
            pack, selected_paths, case["forbiddenPaths"]
        )
        case_rows.append({
            "id": case["id"],
            "query": case["query"],
            "initialPrimaryEntrypoint": _primary_entrypoint(initial_retrieval),
            "refinementApplied": refinement_applied,
            "expectedPrimaryPath": case["primaryPath"],
            "primaryEntrypoint": (
                pack["seeds"][0].get("path", "") if pack["seeds"] else ""
            ),
            "primaryMatched": (
                bool(pack["seeds"])
                and pack["seeds"][0].get("path", "") == case["primaryPath"]
            ),
            "selectedPaths": selected_paths,
            "selectedItemCount": sum(
                len(pack.get(category, ())) for category in _SELECTED_CATEGORIES
            ),
            "tokenBudget": case["tokenBudget"],
            "estimatedContextTokens": context_tokens,
            "mandatoryFound": len(found_paths),
            "mandatoryRequired": len(mandatory_paths),
            "mandatoryRecall": len(found_paths) / len(mandatory_paths),
            "mandatoryMissingPaths": sorted(mandatory_paths - set(found_paths)),
            "allSourceBaselineTokens": all_source_tokens,
            "manualWorkflowBaselineTokens": manual_tokens,
            "allSourceSaving": _saving(context_tokens, all_source_tokens),
            "manualWorkflowSaving": _saving(context_tokens, manual_tokens),
            "securityViolations": security_violations,
        })

    case_rows.sort(key=lambda row: row["id"])
    mandatory_found = sum(row["mandatoryFound"] for row in case_rows)
    mandatory_required = sum(row["mandatoryRequired"] for row in case_rows)
    context_tokens = sum(row["estimatedContextTokens"] for row in case_rows)
    all_source_baseline_tokens = all_source_tokens * len(case_rows)
    manual_baseline_tokens = sum(
        row["manualWorkflowBaselineTokens"] for row in case_rows
    )
    return {
        "schemaVersion": 1,
        "graphContentHash": graph["contentHash"],
        "cases": case_rows,
        "aggregate": {
            "mandatoryFound": mandatory_found,
            "mandatoryRequired": mandatory_required,
            "mandatoryRecall": mandatory_found / mandatory_required,
            "estimatedContextTokens": context_tokens,
            "allSourceBaselineTokens": all_source_baseline_tokens,
            "manualWorkflowBaselineTokens": manual_baseline_tokens,
            "allSourceSaving": _saving(
                context_tokens, all_source_baseline_tokens
            ),
            "manualWorkflowSaving": _saving(
                context_tokens, manual_baseline_tokens
            ),
        },
    }


def main() -> int:
    repository_root = Path(__file__).resolve().parents[2]
    cases_path = (
        repository_root
        / "scripts"
        / "tests"
        / "code_graph"
        / "fixtures"
        / "context_cases.json"
    )
    with tempfile.TemporaryDirectory(
        prefix="gold-monitoring-context-benchmark-"
    ) as temporary_directory:
        report = run_benchmark(
            repository_root,
            Path(temporary_directory) / "cache",
            cases_path,
        )
    sys.stdout.write(_canonical_json(report) + "\n")
    aggregate = report["aggregate"]
    failed = (
        aggregate["mandatoryRecall"] < 0.90
        or any(
            row["estimatedContextTokens"] > row["tokenBudget"]
            or row["securityViolations"]
            or not row["primaryMatched"]
            for row in report["cases"]
        )
    )
    return 1 if failed else 0


def _load_cases(path: Path) -> list:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, list) or not document:
        raise ValueError("context benchmark cases must be a non-empty array")
    required_fields = {
        "id",
        "query",
        "primaryPath",
        "seedSelectors",
        "paths",
        "mandatoryPaths",
        "forbiddenPaths",
        "manualBaselinePaths",
        "tokenBudget",
    }
    cases = []
    seen_ids = set()
    for index, case in enumerate(document):
        if not isinstance(case, Mapping):
            raise ValueError("context benchmark case {} must be an object".format(index))
        missing = sorted(required_fields - set(case))
        if missing:
            raise ValueError(
                "context benchmark case {} is missing fields: {}".format(
                    index, ", ".join(missing)
                )
            )
        case_id = case["id"]
        if not isinstance(case_id, str) or not case_id or case_id in seen_ids:
            raise ValueError("context benchmark case IDs must be unique strings")
        if not isinstance(case["primaryPath"], str) or not case["primaryPath"]:
            raise ValueError("context benchmark primaryPath must be a non-empty string")
        for field in (
            "seedSelectors",
            "paths",
            "mandatoryPaths",
            "forbiddenPaths",
            "manualBaselinePaths",
        ):
            values = case[field]
            if (
                not isinstance(values, list)
                or any(not isinstance(value, str) or not value for value in values)
            ):
                raise ValueError(
                    "context benchmark {} must be an array of strings".format(field)
                )
        if not case["mandatoryPaths"] or not case["manualBaselinePaths"]:
            raise ValueError(
                "context benchmark mandatory and manual baseline paths cannot be empty"
            )
        seen_ids.add(case_id)
        cases.append(dict(case))
    return sorted(cases, key=lambda case: case["id"])


def _primary_entrypoint(retrieval: Mapping[str, Any]) -> str:
    seeds = retrieval.get("seeds", ())
    if not seeds:
        return ""
    node = seeds[0].get("node", {})
    path = node.get("ownerFile", "") if isinstance(node, Mapping) else ""
    return path if isinstance(path, str) else ""


def _selected_paths(pack: Mapping[str, Any]) -> list:
    paths = set()
    for category in ("seeds", "files", "symbols", "snippets"):
        for row in pack.get(category, ()):
            path = row.get("path") if isinstance(row, Mapping) else None
            if isinstance(path, str) and path:
                paths.add(path)
    for relationship in pack.get("relationships", ()):
        if not isinstance(relationship, Mapping):
            continue
        for evidence in relationship.get("evidence", ()):
            path = evidence.get("path") if isinstance(evidence, Mapping) else None
            if isinstance(path, str) and path:
                paths.add(path)
    return sorted(paths)


def _security_violations(
    pack: Mapping[str, Any],
    selected_paths: Sequence[str],
    forbidden_values: Sequence[str],
) -> list:
    violations = []
    for path in selected_paths:
        candidate = PurePosixPath(path)
        if (
            "\\" in path
            or candidate.is_absolute()
            or candidate.as_posix() != path
            or any(part in {".", ".."} for part in candidate.parts)
        ):
            violations.append("non_repository_relative_path:{}".format(path))
    serialized_pack = _canonical_json(pack)
    for forbidden in forbidden_values:
        if forbidden in serialized_pack:
            violations.append("forbidden_content:{}".format(forbidden))
    return sorted(set(violations))


def _tokens_for_paths(
    root: Path, paths: Iterable[str], tracked: set
) -> int:
    total_bytes = 0
    for path in sorted(set(paths)):
        candidate = PurePosixPath(path)
        if (
            "\\" in path
            or candidate.is_absolute()
            or candidate.as_posix() != path
            or any(part in {".", ".."} for part in candidate.parts)
            or path not in tracked
        ):
            raise ValueError(
                "benchmark baseline path is not tracked repository-relative source: "
                + path
            )
        total_bytes += len((root / Path(path)).read_bytes())
    return (total_bytes + 3) // 4


def _saving(context_tokens: int, baseline_tokens: int) -> float:
    if baseline_tokens <= 0:
        raise ValueError("benchmark token baseline must be positive")
    return 1 - context_tokens / baseline_tokens


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


if __name__ == "__main__":
    sys.exit(main())
