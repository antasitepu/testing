import errno
import os
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Sequence, Tuple

from .repository import tracked_files


_REDACTED = "[REDACTED]"
_SENSITIVE_FILENAMES = frozenset({
    "id_rsa", "id_ed25519", "credentials", "credentials.json",
})
_SENSITIVE_SUFFIXES = frozenset({".key", ".pem", ".p12", ".pfx", ".crt", ".cer"})
_AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_GITHUB_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
_BEARER_TOKEN = re.compile(
    r"\bBearer[ \t]+[A-Za-z0-9._~+/-]+={0,2}(?=$|[\s\"',;])", re.IGNORECASE
)
_QUOTED_SECRET_ASSIGNMENT = re.compile(
    r"(?im)(\b(?=[A-Za-z_][A-Za-z0-9_.-]*\b\s*(?::|=))(?=[A-Za-z0-9_.-]*(?:password|secret|token|api_key))[A-Za-z_][A-Za-z0-9_.-]*\b\s*(?::\s*[^=\r\n]+)?\s*=\s*)([\"'])(?:\\.|(?!\2)[^\r\n])*\2"
)
_QUOTED_SECRET_KEY = re.compile(
    r"(?im)(([\"'])(?=[A-Za-z0-9_.-]*(?:password|secret|token|api_key))[A-Za-z_][A-Za-z0-9_.-]*\2\s*:\s*)([\"'])(?:\\.|(?!\3)[^\r\n])*\3"
)


class ContextSourceError(ValueError):
    def __init__(self, code: str, message: str, details=None):
        self.code = code
        self.details = dict(details or {})
        super().__init__(message)


def redact_secrets(text):
    redacted = _AWS_ACCESS_KEY.sub(_REDACTED, text)
    redacted = _GITHUB_TOKEN.sub(_REDACTED, redacted)
    redacted = _BEARER_TOKEN.sub("Bearer " + _REDACTED, redacted)
    redacted = _QUOTED_SECRET_ASSIGNMENT.sub(
        lambda match: "{}{}{}{}".format(
            match.group(1), match.group(2), _REDACTED, match.group(2)
        ),
        redacted,
    )
    return _QUOTED_SECRET_KEY.sub(
        lambda match: "{}{}{}{}".format(
            match.group(1), match.group(3), _REDACTED, match.group(3)
        ),
        redacted,
    )


def collect_source_snippets(
    root: Path, items: Sequence[Mapping[str, Any]], max_lines: int = 24
) -> List[Dict[str, Any]]:
    if not isinstance(max_lines, int) or isinstance(max_lines, bool) or max_lines < 1:
        raise ContextSourceError(
            "invalid_limit", "max_lines must be a positive integer", {"maxLines": max_lines}
        )

    resolved_root = Path(root).resolve()
    try:
        allowed_paths = set(tracked_files(resolved_root))
    except ValueError as error:
        raise ContextSourceError(
            "path_escape", "a tracked source path escapes the repository root"
        ) from error

    validated = []
    for item in items:
        node = item.get("node") if isinstance(item, Mapping) else None
        owner_file = node.get("ownerFile") if isinstance(node, Mapping) else None
        path = _validated_repository_path(owner_file)
        _reject_sensitive_path(path)
        if path not in allowed_paths:
            raise ContextSourceError(
                "invalid_path", "source path is not a tracked repository file", {"path": path}
            )
        validated.append((item, node, path))

    source_texts = {}
    for _, _, path in validated:
        if path not in source_texts:
            source_texts[path] = _read_source_snapshot(resolved_root, path)
    ranges = []
    for item, node, path in validated:
        text = source_texts[path]
        start_line, end_line = _snippet_range(text, item, node, path, max_lines)
        ranges.append((path, start_line, end_line, node.get("id", ""), text))

    return _merged_snippets(ranges)


def _validated_repository_path(path):
    if not isinstance(path, str) or not path:
        raise ContextSourceError("invalid_path", "source path must be a non-empty string")
    candidate = PurePosixPath(path)
    if (
        "\\" in path
        or path != candidate.as_posix()
        or candidate.is_absolute()
        or any(part in {".", ".."} for part in candidate.parts)
    ):
        raise ContextSourceError(
            "invalid_path", "source path must be repository-relative POSIX", {"path": path}
        )
    return path


def _reject_sensitive_path(path):
    candidate = PurePosixPath(path)
    if any(part.startswith(".env") for part in candidate.parts):
        raise ContextSourceError(
            "sensitive_path", "source path is sensitive", {"path": path}
        )
    if candidate.name in _SENSITIVE_FILENAMES or candidate.suffix.lower() in _SENSITIVE_SUFFIXES:
        raise ContextSourceError(
            "sensitive_path", "source path is sensitive", {"path": path}
        )


def _read_source_snapshot(root, path):
    try:
        descriptor = _open_source_descriptor(root, path)
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise ContextSourceError(
                "path_escape", "source path contains a symlink or is not a file", {"path": path}
            ) from error
        raise ContextSourceError(
            "unsupported_source", "source file cannot be opened safely", {"path": path}
        ) from error
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ContextSourceError(
                "unsupported_source", "source path is not a regular file", {"path": path}
            )
        content = _read_all(descriptor)
    finally:
        os.close(descriptor)
    if _contains_binary_control_bytes(content):
        raise ContextSourceError(
            "unsupported_source", "source file contains binary control bytes", {"path": path}
        )
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ContextSourceError(
            "unsupported_source", "source file is not valid UTF-8", {"path": path}
        ) from error


def _open_source_descriptor(root, path):
    no_follow = getattr(os, "O_NOFOLLOW", None)
    directory = getattr(os, "O_DIRECTORY", None)
    if no_follow is None or directory is None:
        raise OSError(errno.ENOTSUP, "safe descriptor traversal is unavailable")
    directory_flags = os.O_RDONLY | directory | no_follow
    directory_descriptors = []
    try:
        current = os.open(str(root), directory_flags)
        directory_descriptors.append(current)
        parts = PurePosixPath(path).parts
        for part in parts[:-1]:
            current = os.open(part, directory_flags, dir_fd=current)
            directory_descriptors.append(current)
        return os.open(parts[-1], os.O_RDONLY | no_follow, dir_fd=current)
    finally:
        for descriptor in reversed(directory_descriptors):
            os.close(descriptor)


def _read_all(descriptor):
    chunks = []
    while True:
        chunk = os.read(descriptor, 65536)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _contains_binary_control_bytes(content):
    return any(
        byte == 127 or byte < 32 and byte not in {9, 10, 13}
        for byte in content
    )


def _snippet_range(text, item, node, path, max_lines):
    lines = text.splitlines()
    start_line = _evidence_line(item, path)
    if start_line is None:
        start_line = _lexical_anchor(lines, node)
    if start_line is None:
        start_line = 1
    start_line = max(1, min(start_line, max(1, len(lines))))
    return start_line, min(len(lines), start_line + max_lines - 1)


def _evidence_line(item, owner_file):
    path_steps = item.get("path", ()) if isinstance(item, Mapping) else ()
    if not isinstance(path_steps, (tuple, list)):
        return None
    for step in path_steps:
        evidence_rows = step.get("evidence", ()) if isinstance(step, Mapping) else ()
        if not isinstance(evidence_rows, (tuple, list)):
            continue
        for evidence in evidence_rows:
            if (
                isinstance(evidence, Mapping)
                and evidence.get("path") == owner_file
                and isinstance(evidence.get("line"), int)
                and not isinstance(evidence.get("line"), bool)
                and evidence["line"] > 0
            ):
                return evidence["line"]
    return None


def _lexical_anchor(lines, node):
    anchors = [node.get("label")]
    attributes = node.get("attributes", {})
    if isinstance(attributes, Mapping):
        anchors.extend((attributes.get("handler"), attributes.get("path")))
    for anchor in anchors:
        if not isinstance(anchor, str) or not anchor:
            continue
        for number, line in enumerate(lines, start=1):
            if anchor in line:
                return number
    return None


def _merged_snippets(ranges: Sequence[Tuple[str, int, int, str, str]]) -> List[Dict[str, Any]]:
    merged = []
    for path, start_line, end_line, node_id, text in sorted(ranges, key=lambda row: row[:3]):
        if merged and path == merged[-1]["path"] and start_line <= merged[-1]["endLine"] + 1:
            merged[-1]["endLine"] = max(merged[-1]["endLine"], end_line)
            merged[-1]["nodeIds"].add(node_id)
            continue
        merged.append({
            "path": path,
            "startLine": start_line,
            "endLine": end_line,
            "nodeIds": {node_id},
            "source": text,
        })

    snippets = []
    for row in merged:
        lines = row.pop("source").splitlines()
        source_text = "\n".join(lines[row["startLine"] - 1:row["endLine"]])
        redacted_text = redact_secrets(source_text)
        snippets.append({
            "nodeIds": sorted(node_id for node_id in row.pop("nodeIds") if node_id),
            "path": row["path"],
            "startLine": row["startLine"],
            "endLine": row["endLine"],
            "text": redacted_text,
            "redacted": redacted_text != source_text,
        })
    return snippets
