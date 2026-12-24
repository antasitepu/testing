import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Any, Dict, Mapping, Optional, Sequence, TextIO

from . import EXTRACTOR_VERSION, SCHEMA_VERSION
from .cache import CachePathError, CachePaths, refresh, validate_cache
from .context_pack import (
    build_context_pack,
    render_context_markdown,
    serialize_context_json,
)
from .context_retrieval import ContextInputError, ContextRequest, retrieve_context
from .context_sources import ContextSourceError, collect_source_snippets
from .context_benchmark import run_benchmark
from .model import GraphValidationError
from .query import (
    AmbiguousSelector,
    InvalidLineageFilter,
    InvalidQueryLimit,
    NodeNotFound,
    explain_node,
    impact,
    lineage,
    resolve_node,
)
from .repository import (
    CommandError,
    CommandRunner,
    discover_root,
    fingerprint_files,
    tracked_files,
)
from .usage import (
    EVENT_TYPES,
    FALLBACK_CODES,
    REASON_CODES,
    RETRIEVAL_STAGES,
    TASK_CATEGORIES,
    VERIFICATION_OUTCOMES,
    UsageInputError,
    append_usage_event,
    build_usage_event,
    digest_query,
    load_usage_events,
    new_usage_id,
)
from .usage_report import build_usage_report


_GENERIC_USAGE_EVENT_TYPES = tuple(sorted(
    EVENT_TYPES - {"context_retrieved", "context_refined"}
))


class CliUsageError(ValueError):
    pass


class CacheMissing(ValueError):
    pass


class CacheInvalid(ValueError):
    pass


class InvalidConfiguration(ValueError):
    pass


class ContextRefreshFailed(ValueError):
    def __init__(self):
        super().__init__("code graph refresh failed")


_REPOSITORY_CONFIGURATION_PREFIXES = (
    "tracked path is not repository-relative:",
    "tracked path escapes repository root:",
    "path is not repository-relative:",
    "path is not tracked:",
    "path escapes repository root:",
    "cargo metadata missing required field:",
)


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliUsageError(message)


def main(argv: Optional[Sequence[str]] = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    json_requested = _json_was_requested(arguments)
    try:
        namespace = _parser().parse_args(arguments)
        if namespace.command == "context" and namespace.format == "json":
            namespace.json_output = True
        json_requested = namespace.json_output
        started_at = monotonic()
        document = _execute(namespace)
        duration_ms = int((monotonic() - started_at) * 1000)
        if namespace.command == "context" and namespace.usage_id is not None:
            try:
                _record_context_usage(namespace, document, duration_ms)
            except Exception:
                sys.stderr.write(
                    "warning [usage_record_failed]: local usage event was not recorded\n"
                )
        _write_success(
            document,
            namespace.command,
            namespace.json_output,
            duration_ms,
            sys.stdout,
        )
        return 0
    except CliUsageError as error:
        return _write_error(
            "invalid_arguments", str(error), {}, json_requested, 2, sys.stderr
        )
    except ContextInputError as error:
        return _write_error(
            error.code,
            str(error),
            error.details,
            json_requested,
            2,
            sys.stderr,
        )
    except UsageInputError as error:
        return _write_error(
            error.code,
            str(error),
            {},
            json_requested,
            2,
            sys.stderr,
        )
    except ContextSourceError as error:
        return _write_error(
            error.code,
            str(error),
            error.details,
            json_requested,
            2,
            sys.stderr,
        )
    except ContextRefreshFailed as error:
        return _write_error(
            "refresh_failed", str(error), {}, json_requested, 2, sys.stderr
        )
    except CacheMissing:
        return _write_error(
            "cache_missing",
            "code graph cache does not exist; run refresh first",
            {},
            json_requested,
            2,
            sys.stderr,
        )
    except CacheInvalid as error:
        return _write_error(
            "cache_invalid", str(error), {}, json_requested, 2, sys.stderr
        )
    except AmbiguousSelector as error:
        return _write_error(
            "ambiguous_selector",
            str(error),
            {"selector": error.selector, "candidates": error.candidates},
            json_requested,
            2,
            sys.stderr,
        )
    except NodeNotFound as error:
        return _write_error(
            "node_not_found",
            str(error),
            {"selector": error.selector},
            json_requested,
            2,
            sys.stderr,
        )
    except InvalidQueryLimit as error:
        return _write_error(
            "invalid_limit", str(error), {}, json_requested, 2, sys.stderr
        )
    except InvalidLineageFilter as error:
        return _write_error(
            "invalid_lineage_filter", str(error), {}, json_requested, 2, sys.stderr
        )
    except InvalidConfiguration as error:
        return _write_error(
            "invalid_configuration", str(error), {}, json_requested, 2, sys.stderr
        )
    except GraphValidationError as error:
        code = (
            "schema_incompatible"
            if str(error).startswith("unsupported schema version:")
            or str(error).startswith("unsupported extractor version:")
            else "cache_invalid"
        )
        return _write_error(code, str(error), {}, json_requested, 2, sys.stderr)
    except CachePathError as error:
        return _write_error(
            "cache_invalid", str(error), {}, json_requested, 2, sys.stderr
        )
    except CommandError as error:
        return _write_error(
            "repository_error", str(error), {}, json_requested, 2, sys.stderr
        )
    except OSError as error:
        return _write_error("io_error", str(error), {}, json_requested, 2, sys.stderr)
    except Exception:
        return _write_error(
            "internal_error",
            "unexpected internal error",
            {},
            json_requested,
            1,
            sys.stderr,
        )


def _parser() -> _ArgumentParser:
    parser = _ArgumentParser(prog="code-graph")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("refresh", "stats", "validate"):
        subparser = subparsers.add_parser(command)
        _common_arguments(subparser)

    usage_id_parser = subparsers.add_parser("usage-id")
    usage_id_parser.add_argument("--json", action="store_true", dest="json_output")

    usage_record_parser = subparsers.add_parser("usage-record")
    _common_arguments(usage_record_parser)
    usage_record_parser.add_argument("--usage-id", required=True)
    usage_record_parser.add_argument(
        "--event-type", required=True, choices=_GENERIC_USAGE_EVENT_TYPES
    )
    usage_record_parser.add_argument(
        "--task-category", required=True, choices=TASK_CATEGORIES
    )
    usage_record_parser.add_argument("--reason-code", required=True, choices=REASON_CODES)
    usage_record_parser.add_argument("--fallback-code", choices=FALLBACK_CODES)
    usage_record_parser.add_argument(
        "--verification-outcome", choices=VERIFICATION_OUTCOMES
    )
    usage_record_parser.add_argument("--refinement-count", type=int, default=0)

    usage_report_parser = subparsers.add_parser("usage-report")
    _common_arguments(usage_report_parser)
    usage_report_parser.add_argument("--minimum-eligible", type=int, default=20)

    impact_parser = subparsers.add_parser("impact")
    _common_arguments(impact_parser)
    impact_parser.add_argument("selector")
    impact_parser.add_argument("--max-depth", type=int, default=3)
    impact_parser.add_argument("--max-results", type=int, default=100)

    lineage_parser = subparsers.add_parser("lineage")
    _common_arguments(lineage_parser)
    lineage_parser.add_argument("selector")
    lineage_parser.add_argument(
        "--direction", choices=("upstream", "downstream", "both"), default="both"
    )
    lineage_parser.add_argument(
        "--context", choices=("shared", "live", "backtest", "all"), default="all"
    )
    lineage_parser.add_argument(
        "--plan",
        choices=(
            "ict",
            "smc",
            "rsi",
            "quasimodo",
            "trend-breakout",
            "mean-reversion",
        ),
    )
    lineage_parser.add_argument("--max-depth", type=int, default=4)
    lineage_parser.add_argument("--max-results", type=int, default=100)
    lineage_parser.add_argument("--explain", action="store_true")

    explain_parser = subparsers.add_parser("explain")
    _common_arguments(explain_parser)
    explain_parser.add_argument("node_id")

    context_parser = subparsers.add_parser("context")
    _common_arguments(context_parser)
    context_parser.add_argument("query")
    context_parser.add_argument("--format", default="markdown")
    context_parser.add_argument("--token-budget", type=int, default=8000)
    context_parser.add_argument("--seed", action="append", default=[])
    context_parser.add_argument("--path", dest="paths", action="append", default=[])
    context_parser.add_argument("--depth", type=int, default=3)
    context_parser.add_argument("--max-results", type=int, default=100)
    context_parser.add_argument("--no-refresh", action="store_true")
    context_parser.add_argument("--usage-id")
    context_parser.add_argument("--task-category", choices=TASK_CATEGORIES)
    context_parser.add_argument("--reason-code", choices=REASON_CODES)
    context_parser.add_argument("--retrieval-stage", choices=RETRIEVAL_STAGES)
    context_parser.add_argument("--refinement-count", type=int, default=0)
    context_parser.add_argument("--digest-query", action="store_true")
    tests_group = context_parser.add_mutually_exclusive_group()
    tests_group.add_argument("--include-tests", dest="include_tests", action="store_true")
    tests_group.add_argument("--exclude-tests", dest="include_tests", action="store_false")
    context_parser.set_defaults(include_tests=True)
    return parser


def _common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", default=".")
    parser.add_argument("--cache")
    parser.add_argument("--json", action="store_true", dest="json_output")


def _json_was_requested(arguments: Sequence[str]) -> bool:
    return "--json" in arguments or any(
        argument == "--format" and value == "json"
        for argument, value in zip(arguments, arguments[1:])
    )


def _execute(namespace: argparse.Namespace) -> Dict[str, Any]:
    if namespace.command == "usage-id":
        return {"usageId": new_usage_id()}

    root = Path(namespace.root)
    if namespace.command == "usage-record":
        repository_root = discover_root(root)
        cache_root = (
            Path(namespace.cache)
            if namespace.cache
            else repository_root / ".code-graph"
        )
        event = build_usage_event(
            usage_id=namespace.usage_id,
            event_type=namespace.event_type,
            task_category=namespace.task_category,
            reason_code=namespace.reason_code,
            timestamp=_utc_now(),
            refinement_count=namespace.refinement_count,
            fallback_code=namespace.fallback_code,
            verification_outcome=namespace.verification_outcome,
        )
        append_usage_event(cache_root, event)
        return {
            "recorded": True,
            "usageId": event["usageId"],
            "eventType": event["eventType"],
        }
    if namespace.command == "usage-report":
        if not 1 <= namespace.minimum_eligible <= 10000:
            raise CliUsageError(
                "minimum-eligible must be an integer from 1 through 10000"
            )
        repository_root = discover_root(root)
        cache_root = (
            Path(namespace.cache)
            if namespace.cache
            else repository_root / ".code-graph"
        )
        benchmark_cases = (
            repository_root
            / "scripts"
            / "tests"
            / "code_graph"
            / "fixtures"
            / "context_cases.json"
        )
        with tempfile.TemporaryDirectory(
            prefix="gold-monitoring-usage-report-"
        ) as temporary_directory:
            benchmark = run_benchmark(
                repository_root,
                Path(temporary_directory) / "cache",
                benchmark_cases,
            )
        return build_usage_report(
            load_usage_events(cache_root),
            benchmark["aggregate"],
            minimum_eligible=namespace.minimum_eligible,
        )
    if namespace.command == "context":
        if namespace.format not in ("markdown", "json"):
            raise ContextInputError(
                "unsupported_format",
                "unsupported context format: {}".format(namespace.format),
                {"format": namespace.format},
            )
        _validate_context_usage_options(namespace)
        cache_root = Path(namespace.cache) if namespace.cache else None
        return _context(namespace, root, cache_root)

    cache_root = Path(namespace.cache) if namespace.cache else root / ".code-graph"
    if namespace.command == "refresh":
        report = _refresh(root, cache_root)
        return report.to_document()

    graph = _validated_graph(cache_root)
    if namespace.command == "validate":
        return {
            "valid": True,
            "schemaVersion": graph["schemaVersion"],
            "contentHash": graph["contentHash"],
        }
    if namespace.command == "stats":
        return _stats(root, cache_root, graph)
    if namespace.command == "impact":
        selected = resolve_node(graph, namespace.selector)
        return impact(
            graph,
            selected["id"],
            max_depth=namespace.max_depth,
            max_results=namespace.max_results,
        )
    if namespace.command == "lineage":
        selected = resolve_node(graph, namespace.selector)
        return lineage(
            graph,
            selected["id"],
            direction=namespace.direction,
            context=namespace.context,
            plan=namespace.plan,
            max_depth=namespace.max_depth,
            max_results=namespace.max_results,
            explain=namespace.explain,
        )
    if namespace.command == "explain":
        return explain_node(graph, namespace.node_id)
    raise CliUsageError("unknown command: {}".format(namespace.command))


def _validate_context_usage_options(namespace: argparse.Namespace) -> None:
    if namespace.refinement_count not in (0, 1):
        raise ContextInputError(
            "invalid_usage_options",
            "refinement-count must be 0 or 1",
            {},
        )
    required_values = (
        namespace.usage_id,
        namespace.task_category,
        namespace.reason_code,
        namespace.retrieval_stage,
    )
    has_complete_usage = all(value is not None for value in required_values)
    has_partial_usage = any(value is not None for value in required_values)
    if has_partial_usage and not has_complete_usage:
        raise ContextInputError(
            "invalid_usage_options",
            "usage-id, task-category, reason-code, and retrieval-stage "
            "must be provided together",
            {},
        )
    if not has_complete_usage and (
        namespace.digest_query or namespace.refinement_count != 0
    ):
        raise ContextInputError(
            "invalid_usage_options",
            "usage metrics require usage-id, task-category, and reason-code",
            {},
        )
    if has_complete_usage:
        build_usage_event(
            usage_id=namespace.usage_id,
            event_type=(
                "context_refined"
                if namespace.retrieval_stage == "refinement"
                else "context_retrieved"
            ),
            task_category=namespace.task_category,
            reason_code=namespace.reason_code,
            timestamp=_utc_now(),
            refinement_count=namespace.refinement_count,
            retrieval_stage=namespace.retrieval_stage,
        )


def _record_context_usage(
    namespace: argparse.Namespace,
    document: Mapping[str, Any],
    duration_ms: int,
) -> None:
    graph = document.get("graph", {})
    graph_fields = (
        "sourceCommit",
        "currentCommit",
        "contentHash",
        "dirty",
        "refreshed",
    )
    allowlisted_graph = {
        field: graph[field] for field in graph_fields if field in graph
    }
    selected_counts = _selected_context_counts(document)
    budget = document.get("budget", {})
    repository_root = discover_root(Path(namespace.root))
    cache_root = (
        Path(namespace.cache) if namespace.cache else repository_root / ".code-graph"
    )
    event = build_usage_event(
        usage_id=namespace.usage_id,
        event_type=(
            "context_refined"
            if namespace.retrieval_stage == "refinement"
            else "context_retrieved"
        ),
        task_category=namespace.task_category,
        reason_code=namespace.reason_code,
        timestamp=_utc_now(),
        query_digest=(
            digest_query(cache_root, namespace.query) if namespace.digest_query else None
        ),
        graph=allowlisted_graph,
        requested_tokens=budget.get("requestedTokens"),
        estimated_tokens=budget.get("estimatedTokens"),
        selected_counts=selected_counts,
        truncated=budget.get("truncated"),
        refinement_count=namespace.refinement_count,
        retrieval_duration_ms=duration_ms,
        retrieval_stage=namespace.retrieval_stage,
    )
    append_usage_event(cache_root, event)


def _selected_context_counts(document: Mapping[str, Any]) -> Dict[str, int]:
    file_ids = set()
    symbol_ids = set()
    test_ids = set()
    for collection in ("seeds", "files", "symbols"):
        for node in document.get(collection, ()):
            node_id = node.get("id")
            if not isinstance(node_id, str):
                continue
            if node.get("kind") == "file":
                file_ids.add(node_id)
            else:
                symbol_ids.add(node_id)
                if node.get("kind") == "test":
                    test_ids.add(node_id)
    return {
        "files": len(file_ids),
        "symbols": len(symbol_ids),
        "relationships": len(document.get("relationships", ())),
        "snippets": len(document.get("snippets", ())),
        "tests": len(test_ids),
    }


def _context(
    namespace: argparse.Namespace, root: Path, cache_root: Optional[Path]
) -> Dict[str, Any]:
    repository_root = discover_root(root)
    if cache_root is None:
        cache_root = repository_root / ".code-graph"
    if not namespace.no_refresh:
        try:
            _refresh(repository_root, cache_root)
        except Exception as error:
            raise ContextRefreshFailed() from error
    graph = _validated_graph(cache_root)
    stats = _stats(repository_root, cache_root, graph)
    request = ContextRequest(
        namespace.query,
        token_budget=namespace.token_budget,
        seed_selectors=tuple(namespace.seed),
        paths=tuple(namespace.paths),
        max_depth=namespace.depth,
        max_results=namespace.max_results,
        include_tests=namespace.include_tests,
    )
    retrieval = retrieve_context(graph, request)
    snippets = collect_source_snippets(repository_root, retrieval["items"])
    freshness = {
        "currentCommit": _current_commit(repository_root),
        "dirty": stats["dirty"],
        "refreshed": not namespace.no_refresh,
    }
    if namespace.no_refresh and freshness["dirty"]:
        retrieval["warnings"].append({
            "code": "stale_graph",
            "message": "Code graph differs from the current tracked source",
            "suggestion": "Run context without --no-refresh",
        })
    return build_context_pack(
        graph=graph,
        request=request,
        retrieval=retrieval,
        snippets=snippets,
        freshness=freshness,
    )


def _refresh(root: Path, cache_root: Path) -> Any:
    try:
        return refresh(root, cache_root, _utc_now)
    except ValueError as error:
        if str(error).startswith(_REPOSITORY_CONFIGURATION_PREFIXES):
            raise InvalidConfiguration(str(error))
        raise


def _validated_graph(cache_root: Path) -> Dict[str, Any]:
    try:
        return validate_cache(cache_root)
    except FileNotFoundError:
        raise CacheMissing()
    except (json.JSONDecodeError, UnicodeError):
        raise CacheInvalid("code graph cache is not valid JSON")
    except GraphValidationError as error:
        if str(error).startswith(
            ("unsupported schema version:", "unsupported extractor version:")
        ):
            raise
        raise CacheInvalid(str(error))
    except (AttributeError, IndexError, KeyError, TypeError):
        raise CacheInvalid("code graph cache structure is invalid")


def _stats(
    root: Path,
    cache_root: Path,
    graph: Mapping[str, Any],
) -> Dict[str, Any]:
    repository_root = discover_root(root)
    state = _load_state_for_stats(cache_root)
    return {
        "schemaVersion": graph["schemaVersion"],
        "sourceCommit": graph["sourceCommit"],
        "contentHash": graph["contentHash"],
        "nodeCounts": _counts(graph.get("nodes", ()), "kind"),
        "edgeCounts": _counts(graph.get("edges", ()), "kind"),
        "warningCount": len(graph.get("warnings", ())),
        "dirty": _is_dirty(repository_root, state, graph.get("contentHash")),
    }


def _load_state_for_stats(cache_root: Path) -> Optional[Dict[str, Any]]:
    path = CachePaths(cache_root).file_state
    try:
        with path.open("r", encoding="utf-8") as state_file:
            state = json.load(state_file)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return state if isinstance(state, dict) else None


def _is_dirty(
    root: Path,
    state: Optional[Mapping[str, Any]],
    committed_content_hash: Any,
) -> bool:
    if not state:
        return True
    cached_files = state.get("files")
    if (
        state.get("schemaVersion") != SCHEMA_VERSION
        or state.get("extractorVersion") != EXTRACTOR_VERSION
        or not isinstance(committed_content_hash, str)
        or state.get("contentHash") != committed_content_hash
        or not isinstance(cached_files, dict)
        or not all(
            isinstance(path, str) and isinstance(fingerprint, str)
            for path, fingerprint in cached_files.items()
        )
    ):
        return True

    try:
        paths = tracked_files(root)
        current_files = fingerprint_files(root, paths)
    except (OSError, ValueError):
        return True
    return current_files != cached_files


def _counts(rows: Sequence[Mapping[str, Any]], field: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in rows:
        value = row[field]
        counts[value] = counts.get(value, 0) + 1
    return {key: counts[key] for key in sorted(counts)}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _current_commit(repository_root: Path) -> str:
    return CommandRunner().run(["git", "rev-parse", "HEAD"], repository_root).strip()


def _write_success(
    document: Mapping[str, Any],
    command: str,
    json_output: bool,
    duration_ms: int,
    stream: TextIO,
) -> None:
    if json_output:
        if command == "context":
            stream.write(serialize_context_json(document))
        else:
            stream.write(_inline_json(document) + "\n")
        return
    if command == "refresh":
        stream.write(
            "trackedFiles={trackedFiles} changedFiles={changedFiles} "
            "removedFiles={removedFiles} nodeCount={nodeCount} edgeCount={edgeCount} "
            "warningCount={warningCount} durationMs={duration_ms} "
            "contentHash={contentHash}\n".format(duration_ms=duration_ms, **document)
        )
    elif command == "stats":
        stream.write(
            "schemaVersion={schemaVersion} sourceCommit={sourceCommit} "
            "contentHash={contentHash} nodeCounts={node_counts} edgeCounts={edge_counts} "
            "warningCount={warningCount} dirty={dirty_value}\n".format(
                node_counts=_inline_json(document["nodeCounts"]),
                edge_counts=_inline_json(document["edgeCounts"]),
                dirty_value=_inline_json(document["dirty"]),
                **document
            )
        )
    elif command == "validate":
        stream.write("code graph cache is valid\n")
    elif command == "context":
        stream.write(render_context_markdown(document))
    elif command == "usage-report":
        stream.write(
            "eligibleCompleted={eligible_completed} "
            "retrievalBeforeCompletion={retrieval_before_completion} "
            "observedRate={observed_rate} "
            "readyForDecision={ready_for_decision}\n".format(
                eligible_completed=document["tasks"]["eligibleCompleted"],
                retrieval_before_completion=(
                    document["tasks"]["retrievalBeforeCompletion"]
                ),
                observed_rate=document["adoption"]["observedRate"],
                ready_for_decision=document["pilot"]["readyForDecision"],
            )
        )
    else:
        stream.write(json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n")


def _inline_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _write_error(
    code: str,
    message: str,
    details: Mapping[str, Any],
    json_output: bool,
    exit_code: int,
    stream: TextIO,
) -> int:
    document = {"error": {"code": code, "message": message, "details": dict(details)}}
    if json_output:
        stream.write(json.dumps(document, ensure_ascii=False, sort_keys=True) + "\n")
    else:
        stream.write("error [{}]: {}\n".format(code, message))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
