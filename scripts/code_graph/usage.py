"""Privacy-safe, aggregate-only Code Graph usage event contract."""

import datetime as _datetime
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


USAGE_SCHEMA_VERSION = 1
EVENT_TYPES = frozenset({
    "task_bypassed",
    "context_retrieved",
    "context_refined",
    "context_fallback",
    "task_verified",
    "task_completed",
})
RETRIEVAL_STAGES = frozenset({
    "pre_task",
    "refinement",
    "post_change",
})
FALLBACK_CODES = frozenset({
    "no_relevant_context",
    "pack_unusable",
    "refresh_failed",
    "retrieval_failed",
})
_LEGACY_LOADED_FALLBACK_CODES = frozenset({"path_not_represented"})
TASK_CATEGORIES = frozenset({
    "diagnosis",
    "bugfix",
    "feature",
    "refactor",
    "review",
    "analysis",
    "test_discovery",
    "trivial_git",
    "trivial_text",
    "trivial_exact_file",
    "outside_codebase",
})
REASON_CODES = frozenset({
    "diagnosis",
    "bugfix",
    "feature_change",
    "refactor",
    "code_review",
    "impact_analysis",
    "dependency_trace",
    "lineage_trace",
    "provenance_trace",
    "test_discovery",
    "code_flow",
    "cross_module_change",
    "git_status",
    "non_code_text",
    "trivial_exact_file",
    "outside_codebase",
    "explicit_graph_use",
    "explicit_graph_skip",
})
VERIFICATION_OUTCOMES = frozenset({
    "not_applicable",
    "passed",
    "failed",
    "partial",
    "blocked",
})
SELECTED_COUNT_KEYS = (
    "files", "symbols", "relationships", "snippets", "tests",
)
_USAGE_EVENT_FIELDS = frozenset({
    "schemaVersion", "usageId", "eventType", "taskCategory", "reasonCode",
    "timestamp", "queryDigest", "graph", "context", "retrievalStage", "fallbackCode",
    "verificationOutcome",
})
_USAGE_CONTEXT_FIELDS = frozenset({
    "requestedTokens", "estimatedTokens", "selectedCounts", "truncated",
    "refinementCount", "retrievalDurationMs",
})
_MAX_USAGE_EVENT_BYTES = 4096
_HMAC_KEY_BYTES = 32


class UsageInputError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class UsagePaths:
    root: Path

    @property
    def directory(self) -> Path:
        return self.root / "usage"

    @property
    def events(self) -> Path:
        return self.directory / "events.jsonl"

    @property
    def key(self) -> Path:
        return self.directory / "hmac.key"

    @property
    def key_lock(self) -> Path:
        return self.directory / "hmac.key.lock"


def new_usage_id() -> str:
    return str(uuid.uuid4())


def digest_query(cache_root: Path, query: str) -> str:
    if not isinstance(query, str) or not query:
        raise UsageInputError("invalid_query_digest", "query cannot be empty")
    key = _load_or_create_key(UsagePaths(Path(cache_root)).key)
    return hmac.new(key, query.encode("utf-8"), hashlib.sha256).hexdigest()


def append_usage_event(cache_root: Path, event: Mapping[str, Any]) -> None:
    """Append one validated, privacy-safe event as a single JSONL row."""
    serialized_event = _serialize_usage_event(event)
    if len(serialized_event) > _MAX_USAGE_EVENT_BYTES:
        raise UsageInputError(
            "usage_event_too_large", "usage event exceeds 4096 UTF-8 bytes"
        )
    validated_event = _validate_loaded_event(event)
    payload = _serialize_usage_event(validated_event)
    paths = UsagePaths(Path(cache_root))
    _ensure_usage_directory(paths.directory)
    descriptor = os.open(
        os.fspath(paths.events), os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600
    )
    try:
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            existing_events = _decode_usage_events(_read_all(descriptor))
            _validate_usage_identity(existing_events, validated_event)
            if os.write(descriptor, payload) != len(payload):
                raise UsageInputError(
                    "usage_write_failed", "usage event append was incomplete"
                )
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def load_usage_events(cache_root: Path) -> list:
    """Load every non-empty JSONL row after exact contract revalidation."""
    paths = UsagePaths(Path(cache_root))
    if not paths.events.exists():
        return []
    descriptor = os.open(os.fspath(paths.events), os.O_RDONLY)
    try:
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        try:
            contents = _read_all(descriptor)
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)

    events = _decode_usage_events(contents)
    _validate_usage_identities(events)
    return events


def _ensure_usage_directory(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)


def _load_or_create_key(key_path: Path) -> bytes:
    _ensure_usage_directory(key_path.parent)
    lock_descriptor = _acquire_key_lock(key_path.with_name(key_path.name + ".lock"))
    try:
        try:
            descriptor = os.open(
                os.fspath(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
        except FileExistsError:
            return _read_usage_key(key_path)

        key = secrets.token_bytes(_HMAC_KEY_BYTES)
        try:
            os.fchmod(descriptor, 0o600)
            if os.write(descriptor, key) != len(key):
                raise UsageInputError(
                    "usage_key_invalid", "usage key could not be written"
                )
        finally:
            os.close(descriptor)
        return key
    finally:
        fcntl.flock(lock_descriptor, fcntl.LOCK_UN)
        os.close(lock_descriptor)


def _acquire_key_lock(lock_path: Path) -> int:
    descriptor = os.open(
        os.fspath(lock_path), os.O_RDWR | os.O_CREAT, 0o600
    )
    try:
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
    except Exception:
        os.close(descriptor)
        raise
    return descriptor


def _read_usage_key(key_path: Path) -> bytes:
    descriptor = os.open(os.fspath(key_path), os.O_RDONLY)
    try:
        os.fchmod(descriptor, 0o600)
        key = _read_all(descriptor)
    finally:
        os.close(descriptor)
    if len(key) != _HMAC_KEY_BYTES:
        raise UsageInputError("usage_key_invalid", "usage key must contain exactly 32 bytes")
    return key


def _read_all(descriptor: int) -> bytes:
    chunks = []
    while True:
        chunk = os.read(descriptor, 65536)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _serialize_usage_event(event: Mapping[str, Any]) -> bytes:
    if not isinstance(event, Mapping):
        raise UsageInputError("usage_log_invalid", "usage event contains invalid data")
    try:
        serialized = json.dumps(
            dict(event), ensure_ascii=True, separators=(",", ":"), sort_keys=True
        )
    except (TypeError, ValueError):
        raise UsageInputError("usage_log_invalid", "usage event contains invalid data")
    return (serialized + "\n").encode("utf-8")


def _validate_loaded_event(event: Any) -> dict:
    if not isinstance(event, Mapping) or set(event) - _USAGE_EVENT_FIELDS:
        return _invalid_usage_log_event()
    context = event.get("context")
    if context is not None and (
        not isinstance(context, Mapping) or set(context) - _USAGE_CONTEXT_FIELDS
    ):
        return _invalid_usage_log_event()
    if event.get("schemaVersion") != USAGE_SCHEMA_VERSION:
        return _invalid_usage_log_event()

    required = {
        "schemaVersion", "usageId", "eventType", "taskCategory", "reasonCode",
        "timestamp",
    }
    if not required.issubset(event):
        return _invalid_usage_log_event()

    try:
        event_type = event["eventType"]
        legacy_retrieval = (
            event_type in ("context_retrieved", "context_refined")
            and "retrievalStage" not in event
        )
        validation_stage = event.get("retrievalStage")
        if legacy_retrieval:
            validation_stage = (
                "refinement" if event_type == "context_refined" else "pre_task"
            )
        legacy_refinement_count = 1 if event_type == "context_refined" else 0
        fallback_code = event.get("fallbackCode")
        legacy_fallback = (
            event_type == "context_fallback"
            and isinstance(fallback_code, str)
            and fallback_code in _LEGACY_LOADED_FALLBACK_CODES
        )
        validated = build_usage_event(
            usage_id=event["usageId"],
            event_type=event_type,
            task_category=event["taskCategory"],
            reason_code=event["reasonCode"],
            timestamp=event["timestamp"],
            query_digest=event.get("queryDigest"),
            graph=event.get("graph"),
            requested_tokens=_context_value(context, "requestedTokens"),
            estimated_tokens=_context_value(context, "estimatedTokens"),
            selected_counts=_context_value(context, "selectedCounts"),
            truncated=_context_value(context, "truncated"),
            refinement_count=_context_value(
                context, "refinementCount", legacy_refinement_count
            ),
            retrieval_duration_ms=_context_value(context, "retrievalDurationMs"),
            fallback_code=None if legacy_fallback else fallback_code,
            verification_outcome=event.get("verificationOutcome"),
            retrieval_stage=validation_stage,
        )
    except UsageInputError:
        return _invalid_usage_log_event()
    if legacy_fallback:
        validated["fallbackCode"] = fallback_code
    if legacy_retrieval:
        validated.pop("retrievalStage", None)
        if (
            isinstance(validated.get("context"), Mapping)
            and (
                not isinstance(context, Mapping)
                or "refinementCount" not in context
            )
        ):
            validated["context"].pop("refinementCount", None)
            if not validated["context"]:
                validated.pop("context")
    if dict(event) != validated:
        return _invalid_usage_log_event()
    return validated


def _context_value(context: Any, key: str, default=None):
    if context is None:
        return default
    return context.get(key, default)


def _invalid_usage_log_event():
    raise UsageInputError("usage_log_invalid", "usage log contains invalid event")


_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$"
)
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,64}$")
_GRAPH_FIELDS = (
    "sourceCommit", "currentCommit", "contentHash", "dirty", "refreshed",
)


def build_usage_event(
    *,
    usage_id,
    event_type,
    task_category,
    reason_code,
    timestamp,
    query_digest=None,
    graph=None,
    requested_tokens=None,
    estimated_tokens=None,
    selected_counts=None,
    truncated=None,
    refinement_count=0,
    retrieval_duration_ms=None,
    fallback_code=None,
    verification_outcome=None,
    retrieval_stage=None,
    extra_fields=None,
):
    """Build a validated event containing only allowlisted aggregate metadata."""
    _validate_usage_id(usage_id)
    _validate_enum("event_type", event_type, EVENT_TYPES)
    _validate_enum("task_category", task_category, TASK_CATEGORIES)
    _validate_enum("reason_code", reason_code, REASON_CODES)
    _validate_timestamp(timestamp)
    if query_digest is not None:
        _validate_digest(query_digest)
    if graph is not None:
        graph = _validate_graph(graph)
    _validate_optional_metric("requested_tokens", requested_tokens)
    _validate_optional_metric("estimated_tokens", estimated_tokens)
    if selected_counts is not None:
        selected_counts = _validate_selected_counts(selected_counts)
    if truncated is not None and not isinstance(truncated, bool):
        _invalid("invalid_truncated", "truncated must be a boolean")
    _validate_metric("refinement_count", refinement_count)
    if refinement_count not in (0, 1):
        _invalid("invalid_refinement_count", "refinement_count must be 0 or 1")
    _validate_retrieval_stage(event_type, retrieval_stage, refinement_count)
    _validate_optional_metric("retrieval_duration_ms", retrieval_duration_ms)
    if fallback_code is not None:
        _validate_enum("fallback_code", fallback_code, FALLBACK_CODES)
    if verification_outcome is not None:
        _validate_enum("verification_outcome", verification_outcome, VERIFICATION_OUTCOMES)
    if extra_fields:
        _invalid("unexpected_extra_fields", "extra_fields must be empty")

    event = {
        "schemaVersion": USAGE_SCHEMA_VERSION,
        "usageId": usage_id,
        "eventType": event_type,
        "taskCategory": task_category,
        "reasonCode": reason_code,
        "timestamp": timestamp,
    }
    if query_digest is not None:
        event["queryDigest"] = query_digest
    if graph is not None:
        event["graph"] = graph
    if retrieval_stage is not None:
        event["retrievalStage"] = retrieval_stage

    context = {}
    if requested_tokens is not None:
        context["requestedTokens"] = requested_tokens
    if estimated_tokens is not None:
        context["estimatedTokens"] = estimated_tokens
    if selected_counts is not None:
        context["selectedCounts"] = selected_counts
    if truncated is not None:
        context["truncated"] = truncated
    if refinement_count or retrieval_stage is not None:
        context["refinementCount"] = refinement_count
    if retrieval_duration_ms is not None:
        context["retrievalDurationMs"] = retrieval_duration_ms
    if context:
        event["context"] = context
    if fallback_code is not None:
        event["fallbackCode"] = fallback_code
    if verification_outcome is not None:
        event["verificationOutcome"] = verification_outcome
    return event


def _validate_usage_id(value):
    if not isinstance(value, str):
        _invalid("invalid_usage_id", "usage_id must be a canonical UUID string")
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError, TypeError):
        _invalid("invalid_usage_id", "usage_id must be a canonical UUID string")
    if str(parsed) != value:
        _invalid("invalid_usage_id", "usage_id must be a canonical UUID string")


def _validate_enum(name, value, allowed):
    if not isinstance(value, str) or value not in allowed:
        _invalid("invalid_{}".format(name), "{} is not allowed".format(name))


def _validate_timestamp(value):
    if not isinstance(value, str) or not _TIMESTAMP_RE.fullmatch(value):
        _invalid("invalid_timestamp", "timestamp must be an ISO-8601 UTC value ending in Z")
    try:
        parsed = _datetime.datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        _invalid("invalid_timestamp", "timestamp must be an ISO-8601 UTC value ending in Z")
    if parsed.tzinfo is None or parsed.utcoffset() != _datetime.timedelta(0):
        _invalid("invalid_timestamp", "timestamp must be an ISO-8601 UTC value ending in Z")


def _validate_digest(value):
    if not isinstance(value, str) or not _DIGEST_RE.fullmatch(value):
        _invalid("invalid_query_digest", "query_digest must be 64 lowercase hexadecimal characters")


def _validate_graph(value):
    if not isinstance(value, Mapping):
        _invalid("invalid_graph", "graph must be a mapping")
    unknown_fields = set(value) - set(_GRAPH_FIELDS)
    if unknown_fields:
        _invalid("invalid_graph", "graph contains fields outside the allowlist")
    graph = {}
    for field in _GRAPH_FIELDS:
        if field not in value:
            continue
        field_value = value[field]
        if field in ("dirty", "refreshed"):
            if not isinstance(field_value, bool):
                _invalid("invalid_graph", "graph.{} must be a boolean".format(field))
        elif field in ("sourceCommit", "currentCommit"):
            if not isinstance(field_value, str) or not _COMMIT_RE.fullmatch(field_value):
                _invalid("invalid_graph", "graph.{} must be a lowercase commit hash".format(field))
        elif not isinstance(field_value, str) or not _DIGEST_RE.fullmatch(field_value):
            _invalid("invalid_graph", "graph.contentHash must be a lowercase SHA-256 hash")
        graph[field] = field_value
    return graph


def _validate_selected_counts(value):
    if not isinstance(value, Mapping):
        _invalid("invalid_selected_counts", "selected_counts must be a mapping")
    unknown_fields = set(value) - set(SELECTED_COUNT_KEYS)
    if unknown_fields:
        _invalid("invalid_selected_counts", "selected_counts contains fields outside the allowlist")
    counts = {}
    for field in SELECTED_COUNT_KEYS:
        count = value.get(field, 0)
        _validate_metric("selected_counts.{}".format(field), count)
        counts[field] = count
    return counts


def _validate_optional_metric(name, value):
    if value is not None:
        _validate_metric(name, value)


def _validate_metric(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _invalid("invalid_{}".format(name.replace(".", "_")), "{} must be a non-negative integer".format(name))


def _invalid(code, message):
    raise UsageInputError(code, message)


def _validate_retrieval_stage(event_type, retrieval_stage, refinement_count):
    if event_type == "context_retrieved":
        if retrieval_stage not in ("pre_task", "post_change"):
            _invalid(
                "invalid_retrieval_stage",
                "context_retrieved requires pre_task or post_change retrieval_stage",
            )
        if refinement_count != 0:
            _invalid(
                "invalid_retrieval_stage",
                "context_retrieved requires refinement_count 0",
            )
        return
    if event_type == "context_refined":
        if retrieval_stage != "refinement" or refinement_count != 1:
            _invalid(
                "invalid_retrieval_stage",
                "context_refined requires refinement stage and refinement_count 1",
            )
        return
    if retrieval_stage is not None:
        _invalid(
            "invalid_retrieval_stage",
            "retrieval_stage is allowed only for retrieval events",
        )


def _decode_usage_events(contents):
    try:
        lines = contents.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise UsageInputError("usage_log_invalid", "usage log contains invalid JSON")
    events = []
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            raise UsageInputError("usage_log_invalid", "usage log contains invalid JSON")
        events.append(_validate_loaded_event(event))
    return events


def _validate_usage_identities(events):
    metadata_by_usage_id = {}
    for event in events:
        metadata = (event["taskCategory"], event["reasonCode"])
        existing = metadata_by_usage_id.setdefault(event["usageId"], metadata)
        if existing != metadata:
            raise UsageInputError(
                "usage_identity_conflict",
                "usage ID must retain one task category and reason code",
            )


def _validate_usage_identity(existing_events, event):
    _validate_usage_identities(list(existing_events) + [event])
