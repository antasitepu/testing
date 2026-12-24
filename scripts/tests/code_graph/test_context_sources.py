import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.code_graph import context_sources
from scripts.code_graph.context_sources import (
    ContextSourceError,
    collect_source_snippets,
    redact_secrets,
)


def ranked_item(node_id, path, line=None, label="readiness", attributes=None):
    evidence = []
    if line is not None:
        evidence.append({"path": path, "line": line, "detail": "test evidence"})
    return {
        "node": {
            "id": node_id,
            "kind": "rust_symbol",
            "label": label,
            "ownerFile": path,
            "attributes": dict(attributes or {}),
        },
        "path": [{"id": "edge:test", "evidence": evidence}],
    }


class SourceBoundaryTest(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.root = Path(temporary_directory.name) / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init"], cwd=self.root, check=True, capture_output=True)
        source = self.root / "src" / "runtime.rs"
        source.parent.mkdir()
        source.write_text(
            "pub fn startup() {}\nfn readiness() {\n    publish_ready();\n}\n",
            encoding="utf-8",
        )
        (self.root / ".env").write_text("API_KEY=do-not-read\n", encoding="utf-8")
        subprocess.run(["git", "add", "src/runtime.rs"], cwd=self.root, check=True)

    def test_reads_only_tracked_supported_repository_source(self):
        snippets = collect_source_snippets(
            self.root,
            [ranked_item("rust_symbol:ready", "src/runtime.rs", line=2)],
        )

        self.assertEqual("src/runtime.rs", snippets[0]["path"])
        self.assertIn("fn readiness", snippets[0]["text"])

    def test_rejects_traversal_and_untracked_secret_before_reading(self):
        cases = (
            ("../outside.rs", "invalid_path"),
            (".env", "sensitive_path"),
        )
        for path, code in cases:
            with self.subTest(path=path):
                if path == ".env":
                    with mock.patch.object(Path, "read_text", side_effect=AssertionError("read")):
                        with self.assertRaises(ContextSourceError) as raised:
                            collect_source_snippets(
                                self.root,
                                [ranked_item("file:x", path, line=1)],
                            )
                else:
                    with self.assertRaises(ContextSourceError) as raised:
                        collect_source_snippets(
                            self.root,
                            [ranked_item("file:x", path, line=1)],
                        )
                self.assertEqual(code, raised.exception.code)

    def test_rejects_tracked_external_symlink(self):
        external_file = self.root.parent / "outside.rs"
        external_file.write_text("pub fn outside() {}\n", encoding="utf-8")
        os.symlink(external_file, self.root / "src" / "external.rs")
        subprocess.run(["git", "add", "src/external.rs"], cwd=self.root, check=True)

        with self.assertRaises(ContextSourceError) as raised:
            collect_source_snippets(
                self.root,
                [ranked_item("file:x", "src/external.rs", line=1)],
            )

        self.assertEqual("path_escape", raised.exception.code)

    def test_rejects_tracked_internal_symlink_before_reading_env(self):
        source = self.root / "src" / "runtime.rs"
        source.unlink()
        os.symlink("../.env", source)
        subprocess.run(["git", "add", "src/runtime.rs"], cwd=self.root, check=True)

        with mock.patch.object(
            context_sources, "_read_all", create=True,
            side_effect=AssertionError("source content must not be read"),
        ):
            with self.assertRaises(ContextSourceError) as raised:
                collect_source_snippets(
                    self.root,
                    [ranked_item("file:runtime", "src/runtime.rs", line=1)],
                )

        self.assertEqual("path_escape", raised.exception.code)

    def test_rejects_tracked_utf8_source_with_nul_byte(self):
        source = self.root / "src" / "runtime.rs"
        source.write_bytes(b"pub fn readiness() {}\x00\n")

        with self.assertRaises(ContextSourceError) as raised:
            collect_source_snippets(
                self.root,
                [ranked_item("file:runtime", "src/runtime.rs", line=1)],
            )

        self.assertEqual("unsupported_source", raised.exception.code)

    def test_rejects_leaf_swapped_to_symlink_before_descriptor_open(self):
        source = self.root / "src" / "runtime.rs"
        original_open = os.open

        def open_with_swap(path, flags, *args, **kwargs):
            if path == "runtime.rs" and kwargs.get("dir_fd") is not None:
                source.unlink()
                os.symlink("../.env", source)
            return original_open(path, flags, *args, **kwargs)

        with mock.patch.object(context_sources.os, "open", side_effect=open_with_swap):
            with mock.patch.object(
                context_sources, "_read_all", side_effect=AssertionError("read"),
            ):
                with self.assertRaises(ContextSourceError) as raised:
                    collect_source_snippets(
                        self.root,
                        [ranked_item("file:runtime", "src/runtime.rs", line=1)],
                    )

        self.assertEqual("path_escape", raised.exception.code)


class SourceSnippetTest(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.root = Path(temporary_directory.name) / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init"], cwd=self.root, check=True, capture_output=True)
        source = self.root / "src" / "runtime.rs"
        source.parent.mkdir()
        source.write_text(
            "pub fn readiness() {\n"
            "    publish_ready();\n"
            "}\n"
            "\n"
            "pub fn later() {}\n"
            "\n"
            "let api_key = \"super-secret\";\n"
            "let bearer = \"Bearer abc.def.ghi\";\n"
            "let github = \"ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef\";\n"
            "let aws = \"AKIA1234567890ABCDEF\";\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "src/runtime.rs"], cwd=self.root, check=True)

    def test_path_evidence_selects_line_before_lexical_label(self):
        snippets = collect_source_snippets(
            self.root,
            [ranked_item("rust_symbol:later", "src/runtime.rs", line=5, label="readiness")],
        )

        self.assertEqual(5, snippets[0]["startLine"])
        self.assertIn("pub fn later", snippets[0]["text"])

    def test_lexical_anchor_uses_label_handler_then_route_and_falls_back_to_first_line(self):
        cases = (
            (ranked_item("rust_symbol:ready", "src/runtime.rs", label="later"), 5),
            (ranked_item("handler:x", "src/runtime.rs", label="missing", attributes={"handler": "publish_ready"}), 2),
            (ranked_item("route:x", "src/runtime.rs", label="missing", attributes={"path": "/missing"}), 1),
        )

        snippets = [
            collect_source_snippets(self.root, [item])[0]
            for item, _ in cases
        ]

        self.assertEqual([expected for _, expected in cases], [row["startLine"] for row in snippets])

    def test_caps_ranges_merges_adjacent_ranges_and_sorts_unique_node_ids(self):
        snippets = collect_source_snippets(
            self.root,
            [
                ranked_item("rust_symbol:z", "src/runtime.rs", line=1),
                ranked_item("rust_symbol:a", "src/runtime.rs", line=2),
            ],
            max_lines=2,
        )

        self.assertEqual(1, len(snippets))
        self.assertEqual(["rust_symbol:a", "rust_symbol:z"], snippets[0]["nodeIds"])
        self.assertEqual(1, snippets[0]["startLine"])
        self.assertEqual(3, snippets[0]["endLine"])

    def test_redacts_known_secret_forms_without_changing_line_count(self):
        source = (self.root / "src" / "runtime.rs").read_text(encoding="utf-8")

        redacted = redact_secrets(source)
        snippets = collect_source_snippets(
            self.root,
            [ranked_item("rust_symbol:ready", "src/runtime.rs", line=1)],
            max_lines=24,
        )

        self.assertNotIn("super-secret", redacted)
        self.assertNotIn("abc.def.ghi", redacted)
        self.assertNotIn("ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef", redacted)
        self.assertNotIn("AKIA1234567890ABCDEF", redacted)
        self.assertIn('let bearer = "Bearer [REDACTED]";', redacted)
        self.assertEqual(source.count("\n"), redacted.count("\n"))
        self.assertTrue(snippets[0]["redacted"])
        self.assertNotIn("super-secret", snippets[0]["text"])

    def test_redacts_typed_and_quoted_sensitive_assignments(self):
        source = (
            'const API_KEY: &str = "opaque-value";\n'
            'const token: string = "opaque-token";\n'
            '"password": "opaque-password"\n'
        )

        redacted = redact_secrets(source)

        self.assertNotIn("opaque-value", redacted)
        self.assertNotIn("opaque-token", redacted)
        self.assertNotIn("opaque-password", redacted)
        self.assertEqual(source.count("\n"), redacted.count("\n"))

    def test_duplicate_items_reuse_one_source_snapshot(self):
        with mock.patch.object(
            context_sources, "_read_source_snapshot", create=True,
            wraps=getattr(context_sources, "_read_source_snapshot", None),
        ) as read_snapshot:
            collect_source_snippets(
                self.root,
                [
                    ranked_item("rust_symbol:one", "src/runtime.rs", line=1),
                    ranked_item("rust_symbol:two", "src/runtime.rs", line=2),
                ],
            )

        self.assertEqual(1, read_snapshot.call_count)


if __name__ == "__main__":
    unittest.main()
