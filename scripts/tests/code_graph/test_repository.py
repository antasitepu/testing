import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.code_graph.repository import (
    CommandError,
    RepositorySnapshot,
    discover_root,
    extract_repository_graph,
    fingerprint_files,
    load_cargo_metadata,
    tracked_files,
)


FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "repo"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


class RepositoryGraphTest(unittest.TestCase):
    def _temporary_repository(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        temporary_root = Path(temporary_directory.name)
        repository_root = temporary_root / "repo"
        shutil.copytree(FIXTURE_ROOT, repository_root, dirs_exist_ok=True)
        subprocess.run(["git", "init"], cwd=str(repository_root), check=True)
        subprocess.run(["git", "add", "Cargo.toml", "crates/demo/Cargo.toml", "crates/demo/src/lib.rs"], cwd=str(repository_root), check=True)
        return repository_root

    def test_discovers_repository_and_lists_supported_tracked_files(self):
        repository_root = self._temporary_repository()
        nested_path = repository_root / "crates" / "demo" / "src"

        root = discover_root(nested_path)

        self.assertEqual(repository_root.resolve(), root)
        self.assertEqual(
            ["Cargo.toml", "crates/demo/Cargo.toml", "crates/demo/src/lib.rs"],
            tracked_files(root),
        )

    def test_fingerprint_is_stable_changes_after_edit_and_excludes_untracked_env(self):
        repository_root = self._temporary_repository()
        paths = tracked_files(repository_root)
        initial = fingerprint_files(repository_root, paths)
        repeated = fingerprint_files(repository_root, paths)
        (repository_root / ".env").write_text("SECRET=do-not-read\n", encoding="utf-8")
        (repository_root / "crates" / "demo" / "src" / "lib.rs").write_text(
            "pub fn demo() -> &'static str {\n    \"changed\"\n}\n",
            encoding="utf-8",
        )

        changed = fingerprint_files(repository_root, paths)

        self.assertEqual(initial, repeated)
        self.assertNotEqual(initial["crates/demo/src/lib.rs"], changed["crates/demo/src/lib.rs"])
        self.assertNotIn(".env", changed)

    def test_load_cargo_metadata_raises_command_error_when_cargo_fails(self):
        repository_root = self._temporary_repository()
        (repository_root / "Cargo.toml").write_text("not valid toml [\n", encoding="utf-8")

        with self.assertRaises(CommandError):
            load_cargo_metadata(repository_root)

    def test_load_cargo_metadata_forbids_network_access(self):
        metadata = {
            "workspace_root": str(PROJECT_ROOT),
            "packages": [],
            "workspace_members": [],
        }
        with mock.patch(
            "scripts.code_graph.repository.CommandRunner.run",
            return_value=json.dumps(metadata),
        ) as run:
            self.assertEqual(metadata, load_cargo_metadata(PROJECT_ROOT))

        run.assert_called_once_with(
            [
                "cargo",
                "metadata",
                "--offline",
                "--no-deps",
                "--format-version",
                "1",
            ],
            PROJECT_ROOT.resolve(),
        )

    def test_extracts_workspace_crate_and_containment_edge(self):
        repository_root = self._temporary_repository()
        paths = tracked_files(repository_root)
        metadata = load_cargo_metadata(repository_root)
        graph = extract_repository_graph(
            RepositorySnapshot(repository_root, paths, fingerprint_files(repository_root, paths)),
            metadata,
        )

        self.assertEqual(1, len([node for node in graph.nodes if node.kind == "crate"]))
        crate_node = next(node for node in graph.nodes if node.kind == "crate")
        file_node = next(
            node
            for node in graph.nodes
            if node.kind == "file" and node.label == "crates/demo/src/lib.rs"
        )
        self.assertTrue(
            any(
                edge.kind == "contains"
                and edge.source == crate_node.id
                and edge.target == file_node.id
                and edge.confidence == "exact"
                and edge.evidence[0].path == "crates/demo/Cargo.toml"
                for edge in graph.edges
            )
        )
        graph.validate()

    def test_fingerprint_rejects_supported_untracked_path(self):
        repository_root = self._temporary_repository()
        untracked_path = "crates/demo/src/untracked.rs"
        (repository_root / untracked_path).write_text("pub fn untracked() {}\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "path is not tracked"):
            fingerprint_files(repository_root, tracked_files(repository_root) + [untracked_path])

    def test_graph_extraction_rejects_supported_untracked_snapshot_path(self):
        repository_root = self._temporary_repository()
        untracked_path = "crates/demo/src/untracked.rs"
        (repository_root / untracked_path).write_text("pub fn untracked() {}\n", encoding="utf-8")
        paths = tracked_files(repository_root)
        snapshot = RepositorySnapshot(
            repository_root,
            paths + [untracked_path],
            fingerprint_files(repository_root, paths),
        )

        with self.assertRaisesRegex(ValueError, "path is not tracked"):
            extract_repository_graph(snapshot, load_cargo_metadata(repository_root))

    def test_extracts_workspace_path_dependency_edge(self):
        repository_root = self._temporary_repository()
        (repository_root / "Cargo.toml").write_text(
            "[workspace]\nmembers = [\"crates/demo\", \"crates/consumer\"]\nresolver = \"2\"\n",
            encoding="utf-8",
        )
        consumer_root = repository_root / "crates" / "consumer"
        consumer_root.joinpath("src").mkdir(parents=True)
        consumer_root.joinpath("Cargo.toml").write_text(
            "[package]\nname = \"consumer\"\nversion = \"0.1.0\"\nedition = \"2021\"\n\n[dependencies]\ndemo = { path = \"../demo\" }\n",
            encoding="utf-8",
        )
        consumer_root.joinpath("src", "lib.rs").write_text("pub fn consumer() {}\n", encoding="utf-8")
        subprocess.run(
            ["git", "add", "Cargo.toml", "crates/consumer/Cargo.toml", "crates/consumer/src/lib.rs"],
            cwd=str(repository_root),
            check=True,
        )
        paths = tracked_files(repository_root)
        graph = extract_repository_graph(
            RepositorySnapshot(repository_root, paths, fingerprint_files(repository_root, paths)),
            load_cargo_metadata(repository_root),
        )
        crate_ids = {node.label: node.id for node in graph.nodes if node.kind == "crate"}

        self.assertTrue(
            any(
                edge.kind == "depends_on"
                and edge.source == crate_ids["consumer"]
                and edge.target == crate_ids["demo"]
                and edge.confidence == "exact"
                and edge.evidence[0].path == "crates/consumer/Cargo.toml"
                for edge in graph.edges
            )
        )

    def test_rejects_tracked_symlink_that_escapes_repository(self):
        repository_root = self._temporary_repository()
        external_file = repository_root.parent / "outside.rs"
        external_file.write_text("pub fn outside() {}\n", encoding="utf-8")
        os.symlink(external_file, repository_root / "crates" / "demo" / "src" / "outside.rs")
        subprocess.run(
            ["git", "add", "crates/demo/src/outside.rs"],
            cwd=str(repository_root),
            check=True,
        )

        with self.assertRaisesRegex(ValueError, "escapes repository root"):
            tracked_files(repository_root)

    def test_rejects_tracked_non_posix_path(self):
        repository_root = self._temporary_repository()
        non_posix_path = repository_root / "crates" / "demo" / "src" / "noncanonical\\path.rs"
        non_posix_path.write_text("pub fn noncanonical() {}\n", encoding="utf-8")
        subprocess.run(
            ["git", "add", "crates/demo/src/noncanonical\\path.rs"],
            cwd=str(repository_root),
            check=True,
        )

        with self.assertRaisesRegex(ValueError, "not repository-relative"):
            tracked_files(repository_root)

    def test_real_workspace_has_expected_member_count(self):
        metadata = load_cargo_metadata(PROJECT_ROOT)

        self.assertEqual(15, len(metadata["workspace_members"]))


if __name__ == "__main__":
    unittest.main()
