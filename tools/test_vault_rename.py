"""Tests for vault_rename: safe note renames, wikilink rewriting, and frontmatter related updates.

Run: python -m unittest discover -s tools -p "test_vault_rename.py"
"""
import contextlib
import io
import unittest
from pathlib import Path

import vault_lint
import vault_profile
import vault_rename
from test_vault_lint import VaultCase, STRICT, note_text


class TestRewriteText(unittest.TestCase):
    def test_rewrites_plain_embed_heading_block_and_alias_links(self):
        text = (
            "---\ntype: note\nsummary: Ref.\ncreated: 2026-12-01\nrelated: [Old Note, Keep Me]\n---\n\n"
            "See [[Old Note]], ![[old note]], [[Old Note#Part]], [[Old Note^blk]], and [[Old Note|Custom]].\n"
        )
        out, count = vault_rename.rewrite_text(text, "Old Note", "New Note")
        self.assertEqual(count, 6)
        self.assertIn("related: [New Note, Keep Me]", out)
        self.assertIn("[[New Note]]", out)
        self.assertIn("![[New Note]]", out)
        self.assertIn("[[New Note#Part]]", out)
        self.assertIn("[[New Note^blk]]", out)
        self.assertIn("[[New Note|Custom]]", out)

    def test_ignores_inline_code_and_fenced_code_blocks(self):
        text = (
            "---\ntype: note\nsummary: Code.\ncreated: 2026-12-01\n---\n\n"
            "Inline `[[Old Note]]` stays.\n"
            "```md\n[[Old Note]]\n```\n"
            "Live [[Old Note]] changes.\n"
        )
        out, count = vault_rename.rewrite_text(text, "Old Note", "New Note")
        self.assertEqual(count, 1)
        self.assertIn("Inline `[[Old Note]]` stays.", out)
        self.assertIn("```md\n[[Old Note]]\n```", out)
        self.assertIn("Live [[New Note]] changes.", out)

    def test_preserves_quoted_related_entries(self):
        text = "---\ntype: note\nsummary: Q.\ncreated: 2026-12-01\nrelated: ['Old Note', \"Other\"]\n---\n\nBody.\n"
        out, count = vault_rename.rewrite_text(text, "Old Note", "New Note")
        self.assertEqual(count, 1)
        self.assertIn("related: ['New Note', \"Other\"]", out)


class TestVaultRename(VaultCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vault_rename.main(["--vault", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_renames_file_and_rewrites_all_references_and_stays_lint_clean(self):
        self.put("notes/Alpha Note.md", note_text(summary="Alpha note."))
        self.put("notes/Beta Note.md", note_text(summary="Points to alpha.", extra="related: [Alpha Note]\n",
                                                 body="See [[Alpha Note]] and [[Alpha Note#Top]].\n"))
        code, out, err = self.run_cli("Alpha Note", "Gamma Note")
        self.assertEqual(code, 0, err)
        self.assertIn("renamed notes/Alpha Note.md -> notes/Gamma Note.md", out)
        self.assertFalse((self.root / "notes/Alpha Note.md").exists())
        self.assertTrue((self.root / "notes/Gamma Note.md").exists())
        beta = (self.root / "notes/Beta Note.md").read_text(encoding="utf-8")
        self.assertIn("related: [Gamma Note]", beta)
        self.assertIn("[[Gamma Note]]", beta)
        self.assertIn("[[Gamma Note#Top]]", beta)
        self.assertClean(self.lint(STRICT))

    def test_dry_run_changes_nothing(self):
        self.put("notes/Alpha Note.md", note_text())
        self.put("notes/Beta Note.md", note_text(body="See [[Alpha Note]].\n"))
        code, out, _ = self.run_cli("Alpha Note", "Gamma Note", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would rename", out)
        self.assertTrue((self.root / "notes/Alpha Note.md").exists())
        self.assertFalse((self.root / "notes/Gamma Note.md").exists())
        self.assertIn("[[Alpha Note]]", (self.root / "notes/Beta Note.md").read_text(encoding="utf-8"))

    def test_refuses_collision_missing_and_invalid_target_names(self):
        self.put("notes/Alpha Note.md", note_text())
        self.put("notes/Beta Note.md", note_text())
        for old, new, expected in (
            ("Missing", "Gamma Note", "no note named"),
            ("Alpha Note", "beta note", "already uses the name"),
            ("Alpha Note", "Bad:Name", "forbidden character"),
            ("Alpha Note", "Alpha Note", "already named"),
        ):
            with self.subTest(old=old, new=new):
                code, _, err = self.run_cli(old, new)
                self.assertEqual(code, 2)
                self.assertIn(expected, err)

    def test_case_only_rename_succeeds(self):
        self.put("notes/Alpha note.md", note_text())
        code, _, err = self.run_cli("Alpha note", "Alpha Note")
        self.assertEqual(code, 0, err)
        names = [p.name for p in (self.root / "notes").iterdir()]
        self.assertEqual(names, ["Alpha Note.md"])


if __name__ == "__main__":
    unittest.main()
