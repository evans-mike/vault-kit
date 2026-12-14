"""Tests for leak_scan.py, the pre-commit and pre-publish scan of the kit repository.

Run: python -m unittest discover -s tools -p "test_*.py"
"""
import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import leak_scan

PAT = "dapi" + "0123456789abcdef" * 2
TERM = "acmecorp"


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


class RepoCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        self.deny = Path(tmp.name) / "deny.txt"
        self.deny.write_text(f"# employer\n{TERM}\n\nre:\\bproj-\\d{{3}}\\b\n", encoding="utf-8")
        for key in ("VAULT_KIT_DENYLIST", "VAULT_KIT_NO_DENYLIST", "VAULT_KIT_ALLOW"):
            patcher = mock.patch.dict(os.environ)
            patcher.start()
            self.addCleanup(patcher.stop)
            os.environ.pop(key, None)

    def put(self, name, content, stage=True):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        path.write_bytes(data)
        if stage:
            git(self.repo, "add", "--", name)
        return path

    def run_scan(self, *argv, deny=True):
        args = list(argv) + (["--denylist", str(self.deny)] if deny else [])
        out, err = io.StringIO(), io.StringIO()
        cwd = os.getcwd()
        os.chdir(self.repo)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = leak_scan.main(args)
        finally:
            os.chdir(cwd)
        return code, out.getvalue(), err.getvalue()


class TestStaged(RepoCase):
    def test_a_clean_file_passes(self):
        self.put("docs/a.md", "A plain note about a vault layout.\n")
        code, out, _ = self.run_scan("--staged")
        self.assertEqual(code, 0)
        self.assertIn("clean", out)

    def test_a_deny_term_in_text_fails_case_insensitively_and_is_never_echoed(self):
        self.put("docs/a.md", f"line one\nWorks at {TERM.upper()} on systems.\n")
        code, out, err = self.run_scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("docs/a.md:2", out)
        self.assertIn("deny-list line 2", out)
        self.assertNotIn(TERM, (out + err).lower())

    def test_a_regex_entry_matches_and_a_comment_does_not(self):
        self.put("a.md", "see proj-%d here\n" % 123)
        code, out, _ = self.run_scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("deny-list line 4", out)
        self.put("b.md", "# employer is just a word here\n", stage=True)
        git(self.repo, "rm", "-q", "--cached", "a.md")
        self.assertEqual(self.run_scan("--staged")[0], 0)

    def test_a_deny_term_in_a_file_name_fails(self):
        self.put(f"notes/{TERM} plan.md", "clean text\n")
        code, out, _ = self.run_scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("file name", out)
        self.assertIn("notes/*** plan.md", out)
        self.assertNotIn(TERM, out.lower())

    def test_a_credential_fails_without_echoing_it(self):
        self.put("tools/x.md", f"token {PAT}\n")
        code, out, err = self.run_scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("Databricks personal access token", out)
        self.assertNotIn(PAT, out + err)

    def test_a_personal_email_fails_and_an_example_address_does_not(self):
        self.put("a.md", "write to jane.doe@" + "gmail.com\n")
        self.assertEqual(self.run_scan("--staged")[0], 1)
        git(self.repo, "rm", "-q", "--cached", "a.md")
        self.put("b.md", "write to jane.doe@example.com\n")
        self.assertEqual(self.run_scan("--staged")[0], 0)

    def test_it_scans_the_index_not_the_working_tree(self):
        path = self.put("a.md", f"mentions {TERM}\n")
        path.write_text("now clean\n", encoding="utf-8")
        self.assertEqual(self.run_scan("--staged")[0], 1)
        git(self.repo, "add", "--", "a.md")
        self.assertEqual(self.run_scan("--staged")[0], 0)
        path.write_text(f"dirty again {TERM}\n", encoding="utf-8")
        self.assertEqual(self.run_scan("--staged")[0], 0)

    def test_a_binary_file_is_not_decoded_but_its_name_is_checked(self):
        self.put("img/logo.png", b"\x89PNG\0\0" + TERM.encode() + b"\0")
        self.assertEqual(self.run_scan("--staged")[0], 0)
        self.put(f"img/{TERM}.png", b"\x89PNG\0\0")
        self.assertEqual(self.run_scan("--staged")[0], 1)

    def test_a_file_not_staged_is_not_scanned(self):
        self.put("a.md", f"{TERM}\n", stage=False)
        self.assertEqual(self.run_scan("--staged")[0], 0)


class TestAll(RepoCase):
    def test_all_scans_every_tracked_file_from_the_working_tree(self):
        self.put("a.md", "clean\n")
        git(self.repo, "commit", "-q", "-m", "a")
        self.assertEqual(self.run_scan("--all")[0], 0)
        (self.repo / "a.md").write_text(f"{TERM}\n", encoding="utf-8")
        self.assertEqual(self.run_scan("--all")[0], 1)

    def test_an_untracked_file_is_not_scanned_by_all(self):
        self.put("a.md", "clean\n")
        git(self.repo, "commit", "-q", "-m", "a")
        self.put("scratch.md", f"{TERM}\n", stage=False)
        self.assertEqual(self.run_scan("--all")[0], 0)


class TestDenyListConfig(RepoCase):
    def test_no_deny_list_stops_with_exit_3_and_says_how_to_fix_it(self):
        self.put("a.md", "clean\n")
        with mock.patch.object(leak_scan, "DEFAULT_DENYLIST", self.repo / "absent.txt"):
            code, _, err = self.run_scan("--staged", deny=False)
        self.assertEqual(code, 3)
        self.assertIn("VAULT_KIT_DENYLIST", err)
        self.assertIn("VAULT_KIT_NO_DENYLIST", err)

    def test_the_opt_out_runs_the_scanner_alone(self):
        self.put("a.md", f"{TERM} and {PAT}\n")
        os.environ["VAULT_KIT_NO_DENYLIST"] = "1"
        with mock.patch.object(leak_scan, "DEFAULT_DENYLIST", self.repo / "absent.txt"):
            code, out, _ = self.run_scan("--staged", deny=False)
        self.assertEqual(code, 1)
        self.assertIn("Databricks personal access token", out)
        self.assertNotIn("deny-list line", out)

    def test_the_environment_variable_names_a_deny_list(self):
        self.put("a.md", f"{TERM}\n")
        os.environ["VAULT_KIT_DENYLIST"] = str(self.deny)
        with mock.patch.object(leak_scan, "DEFAULT_DENYLIST", self.repo / "absent.txt"):
            self.assertEqual(self.run_scan("--staged", deny=False)[0], 1)

    def test_outside_a_repository_exits_3(self):
        with tempfile.TemporaryDirectory() as plain:
            cwd = os.getcwd()
            os.chdir(plain)
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(leak_scan.main(["--all", "--denylist", str(self.deny)]), 3)
            finally:
                os.chdir(cwd)


class TestExemptions(RepoCase):
    def exempt(self, *paths):
        file = self.repo / "exempt.txt"
        file.write_text("# why\n" + "\n".join(f"{p}   # fixture" for p in paths) + "\n", encoding="utf-8")
        patcher = mock.patch.object(leak_scan, "EXEMPT_FILE", file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_exempt_path_skips_the_scanner(self):
        self.put("tools/fixture.py", f"token = '{PAT}'\n")
        self.exempt("tools/fixture.py")
        self.assertEqual(self.run_scan("--staged")[0], 0)

    def test_an_exempt_path_is_still_checked_against_the_deny_list(self):
        self.put("tools/fixture.py", f"token = '{PAT}'  # {TERM}\n")
        self.exempt("tools/fixture.py")
        code, out, _ = self.run_scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("deny-list line 2", out)
        self.assertNotIn("Databricks", out)

    def test_only_the_exact_path_is_exempt(self):
        self.put("tools/fixture.py", f"token = '{PAT}'\n")
        self.put("tools/other.py", f"token = '{PAT}'\n")
        self.exempt("tools/fixture.py")
        code, out, _ = self.run_scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("tools/other.py", out)
        self.assertNotIn("tools/fixture.py", out)

    def test_a_missing_or_commented_exempt_file_exempts_nothing(self):
        self.assertEqual(leak_scan.load_exempt(self.repo / "absent.txt"), set())
        file = self.repo / "e.txt"
        file.write_text("# only a comment\n\n   \na/b.py  # why\n", encoding="utf-8")
        self.assertEqual(leak_scan.load_exempt(file), {"a/b.py"})

    def test_the_tracked_exemptions_are_exactly_the_scanner_and_its_fixtures(self):
        tracked = leak_scan.load_exempt(Path(__file__).resolve().parent / "scan_exempt.txt")
        self.assertEqual(tracked, {"tools/vault_sensitive.py", "tools/test_vault_sensitive.py"})


class TestParsing(unittest.TestCase):
    def test_load_denylist_skips_comments_and_blank_lines_and_keeps_line_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "d.txt"
            path.write_text("# c\n\nplain term\nre:a.c\n", encoding="utf-8")
            entries = leak_scan.load_denylist(path)
        self.assertEqual([n for n, _ in entries], [3, 4])
        self.assertTrue(entries[0][1].search("A PLAIN TERM here"))
        self.assertFalse(entries[0][1].search("plain.term"))
        self.assertTrue(entries[1][1].search("abc"))


if __name__ == "__main__":
    unittest.main()
