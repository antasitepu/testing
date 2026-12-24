import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Sequence

from .model import Edge, Evidence, Graph, Node, stable_id


_SUPPORTED_FILENAMES = {
    "Cargo.toml",
    "package.json",
    "pyproject.toml",
    "requirements.txt",
}
_SUPPORTED_SUFFIXES = {".cjs", ".js", ".jsx", ".mjs", ".py", ".rs", ".sql", ".ts", ".tsx"}


class CommandError(RuntimeError):
    def __init__(self, command: Sequence[str], cwd: Path, returncode: int, stderr: str):
        self.command = tuple(command)
        self.cwd = cwd
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(
            "command failed ({}): {}\n{}".format(
                returncode,
                " ".join(command),
                stderr.strip(),
            )
        )


class CommandRunner:
    def run(self, args: Sequence[str], cwd: Path) -> str:
        completed = subprocess.run(
            args,
            cwd=str(cwd),
            text=True,
            capture_output=True,
            check=False,
        )
        if completed.returncode != 0:
            raise CommandError(args, cwd, completed.returncode, completed.stderr)
        return completed.stdout


@dataclass(frozen=True)
class RepositorySnapshot:
    root: Path
    paths: Sequence[str]
    fingerprints: Mapping[str, str]


def discover_root(start: Path) -> Path:
    start_path = Path(start).resolve()
    if start_path.is_file():
        start_path = start_path.parent
    output = CommandRunner().run(["git", "rev-parse", "--show-toplevel"], start_path)
    return Path(output.strip()).resolve()


def tracked_files(root: Path) -> List[str]:
    resolved_root = Path(root).resolve()
    output = CommandRunner().run(["git", "ls-files", "-z"], resolved_root)
    paths = []
    for candidate in output.split("\0"):
        if not candidate or not _is_supported(candidate):
            continue
        _resolve_tracked_path(resolved_root, candidate)
        paths.append(candidate)
    return sorted(set(paths))


def fingerprint_files(root: Path, paths: Iterable[str]) -> Dict[str, str]:
    resolved_root = Path(root).resolve()
    fingerprints = {}
    for path in _validated_tracked_paths(resolved_root, paths):
        candidate = _resolve_tracked_path(resolved_root, path)
        fingerprints[path] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    return fingerprints


def load_cargo_metadata(root: Path) -> Dict[str, Any]:
    resolved_root = Path(root).resolve()
    output = CommandRunner().run(
        ["cargo", "metadata", "--offline", "--no-deps", "--format-version", "1"],
        resolved_root,
    )
    metadata = json.loads(output)
    for key in ("workspace_root", "packages", "workspace_members"):
        if key not in metadata:
            raise ValueError("cargo metadata missing required field: {}".format(key))
    return metadata


def extract_repository_graph(snapshot: RepositorySnapshot, metadata: Mapping[str, Any]) -> Graph:
    root = Path(snapshot.root).resolve()
    file_nodes = {}
    for path in _validated_tracked_paths(root, snapshot.paths):
        _resolve_tracked_path(root, path)
        file_nodes[path] = Node(
            id=stable_id("file", path),
            kind="file",
            label=path,
            owner_file=path,
            attributes={"sha256": snapshot.fingerprints.get(path, "")},
        )

    workspace_member_ids = set(metadata["workspace_members"])
    packages = [
        package
        for package in metadata["packages"]
        if package.get("id") in workspace_member_ids
    ]
    crate_nodes = {}
    crate_by_manifest = {}
    package_by_id = {}
    for package in packages:
        manifest_path = _repository_path(root, Path(package["manifest_path"]))
        package_id = package["id"]
        node = Node(
            id=stable_id("crate", manifest_path, package["name"]),
            kind="crate",
            label=package["name"],
            owner_file=manifest_path,
            attributes={
                "manifestPath": manifest_path,
                "version": package.get("version", ""),
            },
        )
        crate_nodes[package_id] = node
        crate_by_manifest[manifest_path] = node
        package_by_id[package_id] = package

    edges = []
    seen_edge_ids = set()
    for package_id, crate_node in crate_nodes.items():
        package = package_by_id[package_id]
        manifest_path = crate_node.owner_file
        for target in package.get("targets", []):
            source_path = _repository_path(root, Path(target["src_path"]))
            file_node = file_nodes.get(source_path)
            if file_node is not None:
                _append_edge(
                    edges,
                    seen_edge_ids,
                    "contains",
                    crate_node,
                    file_node,
                    Evidence(manifest_path, 1, "Cargo target"),
                )

        manifest_directory = (root / manifest_path).parent
        for dependency in package.get("dependencies", []):
            dependency_path = dependency.get("path")
            if not dependency_path:
                continue
            dependency_directory = Path(dependency_path)
            if not dependency_directory.is_absolute():
                dependency_directory = manifest_directory / dependency_directory
            try:
                dependency_manifest = _repository_path(root, dependency_directory / "Cargo.toml")
            except ValueError:
                continue
            dependency_node = crate_by_manifest.get(dependency_manifest)
            if dependency_node is not None:
                _append_edge(
                    edges,
                    seen_edge_ids,
                    "depends_on",
                    crate_node,
                    dependency_node,
                    Evidence(manifest_path, 1, "Cargo path dependency"),
                )

    graph = Graph(
        nodes=tuple(file_nodes.values()) + tuple(crate_nodes.values()),
        edges=tuple(edges),
        warnings=(),
    )
    graph.validate()
    return graph


def _append_edge(
    edges: List[Edge],
    seen_edge_ids: set,
    kind: str,
    source: Node,
    target: Node,
    evidence: Evidence,
) -> None:
    edge_id = stable_id("edge", kind, source.id, target.id)
    if edge_id not in seen_edge_ids:
        edges.append(Edge(edge_id, kind, source.id, target.id, "exact", (evidence,)))
        seen_edge_ids.add(edge_id)


def _is_supported(path: str) -> bool:
    candidate = PurePosixPath(path)
    return candidate.name in _SUPPORTED_FILENAMES or candidate.suffix in _SUPPORTED_SUFFIXES


def _validated_tracked_paths(root: Path, paths: Iterable[str]) -> List[str]:
    requested_paths = sorted(set(paths))
    tracked_paths = set(tracked_files(root))
    for path in requested_paths:
        _resolve_tracked_path(root, path)
        if path not in tracked_paths:
            raise ValueError("path is not tracked: {}".format(path))
    return requested_paths


def _resolve_tracked_path(root: Path, path: str) -> Path:
    candidate = PurePosixPath(path)
    if (
        not path
        or "\\" in path
        or path != candidate.as_posix()
        or candidate.is_absolute()
        or any(part in {".", ".."} for part in candidate.parts)
    ):
        raise ValueError("tracked path is not repository-relative: {}".format(path))
    resolved_candidate = (root / Path(path)).resolve()
    try:
        resolved_candidate.relative_to(root)
    except ValueError:
        raise ValueError("tracked path escapes repository root: {}".format(path))
    return resolved_candidate


def _repository_path(root: Path, path: Path) -> str:
    resolved_path = path.resolve()
    try:
        return resolved_path.relative_to(root).as_posix()
    except ValueError:
        raise ValueError("path escapes repository root: {}".format(path))
