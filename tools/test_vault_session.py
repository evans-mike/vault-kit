"""Tests for vault_session: the SessionStart hook that briefs the agent on the vault.

Every test builds its own vault (and, where git matters, a real temporary repository) in a temporary folder
and runs the script as a real subprocess with a JSON payload. HOME and USERPROFILE point at a temporary
folder, so no real home, config or vault is read.

Run: python -m unittest test_vault_session   (from tools/, or `discover -s tools -p "test_*.py"` from the root)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

import vault_profile
import vault_session as session

TOOLS = Path(__file__).resolve().parent
SCRIPT = TOOLS / "vault_session.py"
PROFILES = TOOLS.parent / "profiles"
SAMPLE = TOOLS.parent / "examples" / "sample-vault"
HAS_GIT = shutil.which("git") is not None
STRICT = (PROFILES / "strict.yml").read_text(encoding="utf-8")
LIGHT = (PROFILES / "light.yml").read_text(encoding="utf-8")


def note_text(repos=None, summary="A short summary.", created="2026-12-01", extra=""):
    head = f"---\ntype: note\nsummary: {summary}\ncreated: {created}\n"
    if repos is not None:
        head += f"repos: {repos}\n"
    return head + extra + "---\n\n# Title\n\n- a fact\n"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=Test", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", *args], capture_output=True, check=True, timeout=60)


class SessionCase(unittest.TestCase):
    profile_text = STRICT

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.vault = self.base / "Acme" / "Sample Vault"
        (self.vault / ".obsidian").mkdir(parents=True)
        (self.vault / ".vault-kit.yml").write_text(self.profile_text, encoding="utf-8")
        self.work = self.base / "work"
        self.work.mkdir()

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("VAULT_") and k not in ("HOME", "USERPROFILE")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), VAULT_KIT_VAULT=str(self.vault))
        env.update(extra)
        for key in [k for k, v in env.items() if v is None]:
            del env[key]
        return env

    def run_raw(self, stdin, env=None, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPT)], input=stdin, capture_output=True, timeout=60,
                              env=env or self.env(), cwd=str(cwd or self.work))

    def brief(self, cwd=None, env=None, raw=None):
        """Runs the hook; returns (exit code, context text or None, completed process)."""
        stdin = raw if raw is not None else json.dumps({"hook_event_name": "SessionStart", "source": "startup",
                                                        "cwd": str(cwd or self.work)}).encode()
        done = self.run_raw(stdin, env=env)
        out = done.stdout.decode()
        if not out.strip():
            return done.returncode, None, done
        body = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(body["hookEventName"], "SessionStart")
        return done.returncode, body["additionalContext"], done

    def text(self, **kw):
        code, text, done = self.brief(**kw)
        self.assertEqual(code, 0)
        self.assertIsNotNone(text, done.stderr)
        return text

    def put(self, rel, text):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def init_vault_repo(self):
        git(self.vault, "init", "-q")
        (self.vault / ".gitignore").write_text(".obsidian/\n", encoding="utf-8")
        git(self.vault, "add", ".")
        git(self.vault, "commit", "-q", "-m", "start", "--allow-empty")

    def make_repo(self, name="widget-service"):
        repo = self.base / name
        repo.mkdir()
        git(repo, "init", "-q")
        (repo / "a.txt").write_text("x", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "first")
        return repo


class TestVaultState(SessionCase):
    def test_it_names_the_vault_and_the_inbox(self):
        text = self.text()
        self.assertIn(str(self.vault), text)
        self.assertIn("Inbox: empty", text)

    def test_the_output_is_one_json_object_and_exit_zero(self):
        done = self.run_raw(json.dumps({"cwd": str(self.work)}).encode())
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stderr, b"")
        self.assertEqual(list(json.loads(done.stdout)), ["hookSpecificOutput"])

    def test_it_counts_the_inbox(self):
        self.put("inbox/Idea One.md", note_text())
        self.put("inbox/Idea Two.md", note_text())
        self.assertIn("Inbox: 2 unsorted", self.text())

    def test_inbox_files_one_folder_down_count_but_not_deeper(self):
        self.put("inbox/sub/Idea One.md", note_text())
        self.put("inbox/sub/deeper/Idea Two.md", note_text())
        self.assertIn("Inbox: 1 unsorted", self.text())

    def test_non_markdown_and_hidden_files_do_not_count(self):
        self.put("inbox/photo.png", "x")
        self.put("inbox/_Draft.md", "x")
        self.put("inbox/.Hidden.md", "x")
        self.assertIn("Inbox: empty", self.text())

    def test_the_light_profile_reads_its_own_inbox_folder(self):
        (self.vault / ".vault-kit.yml").write_text(LIGHT, encoding="utf-8")
        self.put("Inbox/Idea One.md", note_text())
        self.put("inbox-not-a-zone/Idea Two.md", note_text())
        self.assertIn("Inbox: 1 unsorted", self.text())

    def test_a_profile_without_an_inbox_says_nothing_about_one(self):
        (self.vault / ".vault-kit.yml").write_text("profile: light\nzones:\n  notes: Reference\n", encoding="utf-8")
        self.assertNotIn("Inbox", self.text())

    def test_the_sample_vault_is_briefed(self):
        text = self.text(env=self.env(VAULT_KIT_VAULT=str(SAMPLE)))
        self.assertIn("Inbox: 1 unsorted", text)
        self.assertNotIn("audit due", text.lower())

    def test_a_vault_that_is_not_a_repository_reports_no_change_line(self):
        text = self.text()
        self.assertNotIn("Changed since", text)
        self.assertNotIn("No changes", text)
        self.assertNotIn("Git unavailable", text)

    def test_the_briefing_is_plain_ascii_safe_json(self):
        self.put("notes/Caf\u00e9 Notes.md", note_text())
        done = self.run_raw(json.dumps({"cwd": str(self.work)}).encode())
        done.stdout.decode("ascii")


@unittest.skipUnless(HAS_GIT, "git is not installed")
class TestChangedFiles(SessionCase):
    def setUp(self):
        super().setUp()
        self.init_vault_repo()

    def test_a_clean_vault_reports_no_changes(self):
        self.assertIn("No changes since the last commit", self.text())

    def test_an_untracked_file_is_listed(self):
        self.put("notes/New Note.md", note_text())
        text = self.text()
        self.assertIn("Changed since the last commit: 1 file", text)
        self.assertIn("`notes/New Note.md`", text)

    def test_an_edited_file_is_listed(self):
        self.put("notes/Old Note.md", note_text())
        git(self.vault, "add", "notes/Old Note.md")
        git(self.vault, "commit", "-q", "-m", "add")
        self.put("notes/Old Note.md", note_text(summary="Changed."))
        self.assertIn("`notes/Old Note.md`", self.text())

    def test_a_renamed_file_shows_its_new_path(self):
        self.put("notes/Old Name.md", note_text())
        git(self.vault, "add", "notes/Old Name.md")
        git(self.vault, "commit", "-q", "-m", "add")
        git(self.vault, "mv", "notes/Old Name.md", "notes/New Name.md")
        text = self.text()
        self.assertIn("`notes/New Name.md`", text)

    def test_obsidian_settings_are_ignored(self):
        (self.vault / ".gitignore").write_text("", encoding="utf-8")
        git(self.vault, "add", ".gitignore")
        git(self.vault, "commit", "-q", "-m", "stop ignoring")
        (self.vault / ".obsidian" / "workspace.json").write_text("{}", encoding="utf-8")
        text = self.text()
        self.assertNotIn(".obsidian", text.split("Search the vault")[0].replace(str(self.vault), ""))
        self.assertIn("No changes since the last commit", text)

    def test_a_long_list_is_capped_with_a_count_of_the_rest(self):
        for n in range(12):
            self.put(f"notes/Note {n:02d}.md", note_text())
        text = self.text()
        self.assertIn("12 files", text)
        self.assertIn("and 4 more", text)

    def test_a_non_ascii_file_name_is_shown_as_is(self):
        self.put("notes/Caf\u00e9 Notes.md", note_text())
        self.assertIn("Caf\u00e9 Notes.md", self.text())

    def test_the_changes_line_says_to_leave_the_owners_edits(self):
        self.put("notes/New Note.md", note_text())
        self.assertIn("leave them uncommitted", self.text())

    def test_a_vault_folder_inside_a_larger_repository_is_scoped_to_the_folder(self):
        outer = self.base / "outer"
        inner = outer / "vault"
        (inner / ".obsidian").mkdir(parents=True)
        (inner / ".vault-kit.yml").write_text(STRICT, encoding="utf-8")
        (outer / "code.py").write_text("x", encoding="utf-8")
        git(outer, "init", "-q")
        git(outer, "add", ".")
        git(outer, "commit", "-q", "-m", "start")
        (outer / "code.py").write_text("changed", encoding="utf-8")
        text = self.text(env=self.env(VAULT_KIT_VAULT=str(inner)))
        self.assertIn("No changes since the last commit", text)


class TestAuditDue(SessionCase):
    def log(self, *dates):
        rows = "".join(f"| {d} | note | summary |\n" for d in dates)
        self.put("_meta/audit-log.md", "# Audit log\n\n| Date | Scope | Result |\n| --- | --- | --- |\n" + rows)

    def setUp(self):
        super().setUp()
        self.put("notes/Backup Routine.md", note_text())

    def days_ago(self, n):
        return (date.today() - timedelta(days=n)).isoformat()

    def test_an_audit_never_recorded_is_due(self):
        self.assertIn("none recorded yet", self.text())

    def test_an_old_audit_is_due_and_says_how_many_days_ago(self):
        self.log(self.days_ago(45))
        text = self.text()
        self.assertIn("Vault audit due", text)
        self.assertIn("45 days ago", text)
        self.assertIn(self.days_ago(45), text)

    def test_the_newest_row_counts(self):
        self.log(self.days_ago(200), self.days_ago(10), self.days_ago(90))
        self.assertNotIn("audit due", self.text().lower())

    def test_a_recent_audit_is_not_due(self):
        self.log(self.days_ago(3))
        self.assertNotIn("audit due", self.text().lower())

    def test_exactly_at_the_window_is_not_yet_due(self):
        self.log(self.days_ago(30))
        self.assertNotIn("audit due", self.text().lower())

    def test_one_day_past_the_window_is_due(self):
        self.log(self.days_ago(31))
        self.assertIn("31 days ago", self.text())

    def test_the_window_is_the_profiles_not_a_fixed_number(self):
        (self.vault / ".vault-kit.yml").write_text(STRICT.replace("audit_days: 30", "audit_days: 90"),
                                                   encoding="utf-8")
        self.log(self.days_ago(45))
        self.assertNotIn("audit due", self.text().lower())

    def test_a_profile_without_an_audit_window_never_asks(self):
        (self.vault / ".vault-kit.yml").write_text(STRICT.replace("audit_days: 30", "audit_days: null"),
                                                   encoding="utf-8")
        self.assertNotIn("audit due", self.text().lower())

    def test_the_light_profile_never_asks(self):
        (self.vault / ".vault-kit.yml").write_text(LIGHT, encoding="utf-8")
        self.put("Reference/Bread Recipe.md", note_text())
        self.assertNotIn("audit due", self.text().lower())

    def test_a_vault_with_no_notes_has_nothing_to_audit(self):
        (self.vault / "notes" / "Backup Routine.md").unlink()
        self.assertNotIn("audit due", self.text().lower())

    def test_rows_that_are_not_dates_are_ignored(self):
        self.put("_meta/audit-log.md", "| Date | x |\n| --- | --- |\n| soon | x |\n| 2026-13-45 | x |\n")
        self.assertIn("none recorded yet", self.text())

    def test_an_unreadable_log_is_the_same_as_no_log(self):
        (self.vault / "_meta").mkdir()
        (self.vault / "_meta" / "audit-log.md").mkdir()
        self.assertIn("none recorded yet", self.text())

    def test_the_audit_line_names_the_kit_skill_only(self):
        self.assertIn("audit skill", self.text())


class TestRepoNotes(SessionCase):
    def setUp(self):
        super().setUp()
        if not HAS_GIT:
            self.skipTest("git is not installed")
        self.repo = self.make_repo()

    def test_notes_naming_the_current_repo_are_listed_with_their_summary(self):
        self.put("notes/Service Design.md", note_text(repos="[widget-service]", summary="How the widget works."))
        self.put("notes/Unrelated.md", note_text(repos="[other-repo]"))
        text = self.text(cwd=self.repo)
        self.assertIn("Notes for this repo (widget-service):", text)
        self.assertIn("- [[Service Design]]: How the widget works.", text)
        self.assertNotIn("Unrelated", text)

    def test_a_note_naming_two_repos_matches_either(self):
        self.put("notes/Shared Design.md", note_text(repos="[other-repo, widget-service]"))
        self.assertIn("[[Shared Design]]", self.text(cwd=self.repo))

    def test_a_quoted_name_and_a_scalar_value_match(self):
        self.put("notes/Quoted.md", note_text(repos='["widget-service"]'))
        self.put("notes/Scalar.md", note_text(repos="widget-service"))
        text = self.text(cwd=self.repo)
        self.assertIn("[[Quoted]]", text)
        self.assertIn("[[Scalar]]", text)

    def test_a_partial_name_does_not_match(self):
        self.put("notes/Partial.md", note_text(repos="[widget]"))
        self.assertNotIn("Notes for this repo", self.text(cwd=self.repo))

    def test_an_archived_note_is_not_listed(self):
        self.put("archive/Retired Design.md", note_text(repos="[widget-service]"))
        self.assertNotIn("Notes for this repo", self.text(cwd=self.repo))

    def test_the_inbox_is_listed_as_a_live_zone(self):
        self.put("inbox/Quick Idea.md", note_text(repos="[widget-service]"))
        self.assertIn("[[Quick Idea]]", self.text(cwd=self.repo))

    def test_a_worktree_resolves_to_its_main_checkouts_name(self):
        self.put("notes/Service Design.md", note_text(repos="[widget-service]"))
        tree = self.base / "elsewhere" / "feature-tree"
        git(self.repo, "worktree", "add", "-q", "-b", "feature", str(tree))
        text = self.text(cwd=tree)
        self.assertIn("Notes for this repo (widget-service):", text)
        self.assertIn("[[Service Design]]", text)

    def test_a_subfolder_of_the_repo_resolves_to_the_repo(self):
        self.put("notes/Service Design.md", note_text(repos="[widget-service]"))
        sub = self.repo / "src" / "deep"
        sub.mkdir(parents=True)
        self.assertIn("[[Service Design]]", self.text(cwd=sub))

    def test_many_matching_notes_are_capped(self):
        for n in range(11):
            self.put(f"notes/Design {n:02d}.md", note_text(repos="[widget-service]"))
        text = self.text(cwd=self.repo)
        self.assertEqual(text.count("- [[Design"), 8)
        self.assertIn("and 3 more notes name this repo", text)

    def test_notes_are_listed_in_name_order(self):
        self.put("notes/Zebra.md", note_text(repos="[widget-service]"))
        self.put("notes/Aardvark.md", note_text(repos="[widget-service]"))
        text = self.text(cwd=self.repo)
        self.assertLess(text.index("[[Aardvark]]"), text.index("[[Zebra]]"))

    def test_outside_any_repository_there_is_no_repo_section(self):
        self.put("notes/Service Design.md", note_text(repos="[widget-service]"))
        self.assertNotIn("Notes for this repo", self.text(cwd=self.work))

    def test_no_matching_note_adds_no_section(self):
        self.put("notes/Other.md", note_text(repos="[different]"))
        self.assertNotIn("Notes for this repo", self.text(cwd=self.repo))

    def test_the_session_inside_the_vault_names_no_repo_notes(self):
        self.init_vault_repo()
        self.put("notes/Sample Vault Note.md", note_text(repos="[Sample Vault]"))
        self.assertNotIn("Notes for this repo", self.text(cwd=self.vault))
        self.assertNotIn("Notes for this repo", self.text(cwd=self.vault / "notes"))

    def test_a_vault_whose_git_folder_is_kept_elsewhere_is_still_itself(self):
        gitdir = self.base / "Sample Vault.git"
        subprocess.run(["git", "init", "-q", f"--separate-git-dir={gitdir}", str(self.vault)],
                       capture_output=True, check=True)
        self.put("notes/Sample Vault Note.md", note_text(repos="[Sample Vault]"))
        self.assertNotIn("Notes for this repo", self.text(cwd=self.vault))

    def test_a_bare_name_style_repo_is_named_without_dot_git(self):
        session.start_clock()
        self.assertEqual(session.repo_identity(str(self.repo))[0], "widget-service")

    def test_repo_identity_of_a_separate_git_folder(self):
        gitdir = self.base / "notes-repo.git"
        tree = self.base / "tree"
        tree.mkdir()
        subprocess.run(["git", "init", "-q", f"--separate-git-dir={gitdir}", str(tree)],
                       capture_output=True, check=True)
        session.start_clock()
        self.assertEqual(session.repo_identity(str(tree)), ("notes-repo", self.base))

    def test_a_note_with_a_broken_frontmatter_is_skipped_not_fatal(self):
        self.put("notes/Broken.md", "---\ntype: note\nrepos: [widget-service\n---\n\nbody\n")
        self.put("notes/Fine.md", note_text(repos="[widget-service]"))
        self.assertIn("[[Fine]]", self.text(cwd=self.repo))

    def test_a_session_folder_that_does_not_exist_is_survived(self):
        text = self.text(cwd=self.base / "missing")
        self.assertIn(str(self.vault), text)

    def test_the_light_profile_lists_its_reference_notes(self):
        (self.vault / ".vault-kit.yml").write_text(LIGHT, encoding="utf-8")
        self.put("Reference/Service Design.md", note_text(repos="[widget-service]"))
        self.assertIn("[[Service Design]]", self.text(cwd=self.repo))


class TestUsageLine(SessionCase):
    def test_it_says_to_search_the_index_and_keys_first(self):
        text = self.text()
        self.assertIn("index.md", text)
        self.assertIn("grep `keys:`", text)

    def test_it_says_to_stage_by_name(self):
        text = self.text()
        self.assertIn("Stage vault files by name", text)
        self.assertIn("git add -A", text)

    def test_it_names_the_kit_skills_the_profile_uses(self):
        text = self.text()
        self.assertIn("file-cabinet", text)
        self.assertIn("vault-fact-check", text)
        self.assertIn("audit", text)

    def test_the_light_profile_does_not_name_checks_it_has_off(self):
        (self.vault / ".vault-kit.yml").write_text(LIGHT, encoding="utf-8")
        text = self.text()
        self.assertIn("file-cabinet", text)
        self.assertNotIn("vault-fact-check", text)
        self.assertNotIn("periodic condense", text)

    def test_it_names_no_employer_system_or_default_path(self):
        text = self.text()
        for word in ("F" "DR", "Mar" "kel", "One" "Drive", "Data" "bricks", "knowledge base", "make-note", "doc-arch"):
            self.assertNotIn(word, text)

    def test_the_script_has_no_employer_names_or_default_vault_path(self):
        source = SCRIPT.read_text(encoding="utf-8")
        for word in ("F" "DR", "Mar" "kel", "One" "Drive", "F" "DR_Knowledge_Base", "VAULT_ROOT"):
            self.assertNotIn(word, source)


class TestNeverFails(SessionCase):
    def test_no_vault_prints_nothing_and_exits_zero(self):
        code, text, done = self.brief(env=self.env(VAULT_KIT_VAULT=None))
        self.assertEqual((code, text, done.stdout), (0, None, b""))

    def test_a_missing_vault_folder_prints_nothing(self):
        code, text, done = self.brief(env=self.env(VAULT_KIT_VAULT=str(self.base / "missing")))
        self.assertEqual((code, done.stdout), (0, b""))

    def test_a_session_in_an_unrelated_folder_with_no_config_is_untouched(self):
        code, text, done = self.brief(env=self.env(VAULT_KIT_VAULT=None), cwd=self.work)
        self.assertEqual((code, done.stdout), (0, b""))

    def test_a_session_folder_with_obsidian_is_the_vault(self):
        self.assertIn(str(self.vault), self.text(cwd=self.vault, env=self.env(VAULT_KIT_VAULT=None)))

    def test_the_user_config_names_the_vault(self):
        config = self.home / ".config" / "vault-kit"
        config.mkdir(parents=True)
        (config / "config.yml").write_text(f'vault: "{self.vault.as_posix()}"\n', encoding="utf-8")
        self.assertIn(str(self.vault), self.text(env=self.env(VAULT_KIT_VAULT=None)))

    def test_a_broken_user_config_prints_nothing(self):
        config = self.home / ".config" / "vault-kit"
        config.mkdir(parents=True)
        (config / "config.yml").write_text("\t-bad\n", encoding="utf-8")
        code, text, done = self.brief(env=self.env(VAULT_KIT_VAULT=None))
        self.assertEqual((code, done.stdout), (0, b""))

    def test_a_broken_profile_prints_nothing_and_exits_zero(self):
        (self.vault / ".vault-kit.yml").write_text("profile: nonsense\n", encoding="utf-8")
        code, text, done = self.brief()
        self.assertEqual((code, done.stdout, done.stderr), (0, b"", b""))

    def test_an_unreadable_payload_still_describes_the_vault(self):
        for raw in (b"", b"not json", b"[1]", b"\xff"):
            with self.subTest(raw=raw):
                code, text, _ = self.brief(raw=raw)
                self.assertEqual(code, 0)
                self.assertIsNotNone(text)

    def test_a_non_string_cwd_is_survived(self):
        code, text, _ = self.brief(raw=json.dumps({"cwd": 5}).encode())
        self.assertEqual(code, 0)
        self.assertIsNotNone(text)

    def test_the_hooks_switch_turns_it_off(self):
        code, text, done = self.brief(env=self.env(VAULT_HOOKS="off"))
        self.assertEqual((code, done.stdout), (0, b""))

    def test_a_payload_with_a_byte_order_mark_is_read(self):
        raw = b"\xef\xbb\xbf" + json.dumps({"cwd": str(self.work)}).encode()
        self.assertIn(str(self.vault), self.brief(raw=raw)[1])

    def test_an_internal_error_prints_nothing_and_exits_zero(self):
        import vault_write_guard
        from unittest import mock
        with mock.patch.object(session, "vault_lines", side_effect=RuntimeError("boom")), \
                mock.patch.object(vault_write_guard, "find_vault", return_value=self.vault), \
                mock.patch("sys.stdin") as stdin, mock.patch("builtins.print") as shown:
            stdin.buffer.read.return_value = b"{}"
            self.assertEqual(session.main(), 0)
        shown.assert_not_called()

    def test_a_failing_repo_lookup_keeps_the_vault_lines(self):
        import vault_write_guard
        from unittest import mock
        with mock.patch.object(session, "repo_lines", side_effect=RuntimeError("boom")), \
                mock.patch.object(vault_write_guard, "find_vault", return_value=self.vault), \
                mock.patch("sys.stdin") as stdin, mock.patch("builtins.print") as shown:
            stdin.buffer.read.return_value = b"{}"
            self.assertEqual(session.main(), 0)
        self.assertIn("Vault:", shown.call_args[0][0])


class TestGitDeadline(SessionCase):
    def setUp(self):
        super().setUp()
        self.saved = (session.GIT, session.TOTAL_BUDGET, session.PER_CALL)
        self.addCleanup(self.restore)

    def restore(self):
        session.GIT, session.TOTAL_BUDGET, session.PER_CALL = self.saved
        session.start_clock()

    def fake_git(self, body):
        script = self.base / "fakegit.py"
        script.write_text(body, encoding="utf-8")
        return (sys.executable, str(script))

    def test_a_stuck_git_with_a_child_process_is_cut_off(self):
        session.GIT = self.fake_git("import subprocess, sys, time\n"
                                    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                                    "time.sleep(60)\n")
        session.TOTAL_BUDGET = 1.5
        session.start_clock()
        began = time.monotonic()
        self.assertIsNone(session.changed_files(self.vault))
        self.assertIsNone(session.repo_identity(str(self.work)))
        self.assertLess(time.monotonic() - began, 6)
        self.assertTrue(session.git_gave_up())

    def test_the_briefing_says_git_is_unavailable_when_it_timed_out(self):
        session.GIT = self.fake_git("import time\ntime.sleep(60)\n")
        session.TOTAL_BUDGET = 1
        session.start_clock()
        profile = vault_profile.load_profile(self.vault / ".vault-kit.yml")
        text = "\n".join(session.vault_lines(self.vault, profile))
        self.assertIn("Git unavailable", text)
        self.assertIn("Stage vault files by name", text)

    def test_a_git_that_fails_quickly_is_not_a_timeout(self):
        session.GIT = self.fake_git("import sys\nsys.exit(128)\n")
        session.start_clock()
        self.assertIsNone(session.changed_files(self.vault))
        self.assertFalse(session.git_gave_up())

    def test_a_missing_git_is_survived(self):
        session.GIT = ("definitely-not-a-git-program",)
        session.start_clock()
        self.assertIsNone(session.changed_files(self.vault))
        self.assertFalse(session.git_gave_up())

    def test_a_spent_budget_stops_further_calls_without_starting_them(self):
        session.GIT = self.fake_git("raise SystemExit('should not run')\n")
        session.TOTAL_BUDGET = -1
        session.start_clock()
        self.assertIsNone(session._git(self.vault, "status"))
        self.assertTrue(session.git_gave_up())

    def test_a_stuck_git_still_ends_the_whole_hook_in_time(self):
        # A real subprocess run, with git replaced by a script that never answers, through a PATH shim.
        shim = self.base / "shim"
        shim.mkdir()
        if os.name == "nt":
            (shim / "git.cmd").write_text(f'@"{sys.executable}" -c "import time; time.sleep(60)"\n')
        else:
            (shim / "git").write_text(f'#!/bin/sh\nexec "{sys.executable}" -c "import time; time.sleep(60)"\n')
            (shim / "git").chmod(0o755)
        env = self.env(PATH=str(shim) + os.pathsep + os.environ.get("PATH", ""))
        began = time.monotonic()
        code, text, done = self.brief(env=env)
        self.assertEqual(code, 0)
        self.assertLess(time.monotonic() - began, 30)
        self.assertIsNotNone(text)

    def test_every_git_call_is_read_only_with_no_locks_and_unquoted_paths(self):
        log = self.base / "args.txt"
        session.GIT = self.fake_git(f"import sys\nopen(r'{log}', 'a').write(' '.join(sys.argv[1:]) + '\\n')\n")
        session.start_clock()
        session.changed_files(self.vault)
        session.repo_identity(str(self.work))
        lines = log.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertIn("--no-optional-locks", line)
            self.assertIn("core.quotepath=false", line)
            self.assertTrue(any(word in line for word in ("status", "rev-parse")))
            for write in (" add ", " commit ", " checkout ", " reset ", " stash "):
                self.assertNotIn(write, line)
        self.assertIn("--porcelain -uall", lines[0])


class TestEdgeCases(SessionCase):
    """Pins the git time budget, the listing limits and the note matching one rule at a time."""

    def setUp(self):
        super().setUp()
        self.saved = (session.GIT, session.TOTAL_BUDGET, session.PER_CALL, session._deadline, session._gave_up)
        self.addCleanup(self.restore)
        self.profile = vault_profile.load_profile(self.vault / ".vault-kit.yml")

    def restore(self):
        session.GIT, session.TOTAL_BUDGET, session.PER_CALL, session._deadline, session._gave_up = self.saved

    def fake_git(self, body):
        script = self.base / "fakegit.py"
        script.write_text(body, encoding="utf-8")
        return (sys.executable, str(script))

    # the git time budget
    def test_one_call_is_cut_off_at_the_per_call_limit_not_the_whole_budget(self):
        session.GIT = self.fake_git("import time\ntime.sleep(60)\n")
        session.TOTAL_BUDGET, session.PER_CALL = 40, 1
        session.start_clock()
        began = time.monotonic()
        self.assertIsNone(session._git(self.vault, "status"))
        self.assertLess(time.monotonic() - began, 15)
        self.assertTrue(session.git_gave_up())

    def test_a_spent_budget_starts_no_git_at_all(self):
        marker = self.base / "ran.txt"
        session.GIT = self.fake_git(f"open(r'{marker}', 'w').write('x')\n")
        session.TOTAL_BUDGET = -1
        session.start_clock()
        self.assertIsNone(session._git(self.vault, "status"))
        self.assertTrue(session.git_gave_up())
        time.sleep(0.5)
        self.assertFalse(marker.exists())

    def test_a_budget_with_exactly_nothing_left_starts_no_git(self):
        from unittest import mock
        marker = self.base / "ran2.txt"
        session.GIT = self.fake_git(f"open(r'{marker}', 'w').write('x')\n")
        session._deadline, session._gave_up = 100.0, False
        with mock.patch.object(session.time, "monotonic", return_value=100.0):
            self.assertIsNone(session._git(self.vault, "status"))
        self.assertTrue(session.git_gave_up())
        time.sleep(0.5)
        self.assertFalse(marker.exists())

    def test_a_timed_out_git_is_killed(self):
        marker = self.base / "survived.txt"
        session.GIT = self.fake_git(f"import time\ntime.sleep(2)\nopen(r'{marker}', 'w').write('x')\n")
        session.TOTAL_BUDGET, session.PER_CALL = 10, 0.5
        session.start_clock()
        self.assertIsNone(session._git(self.vault, "status"))
        time.sleep(3.5)
        self.assertFalse(marker.exists())

    def test_git_never_inherits_standard_input(self):
        from unittest import mock
        session.GIT = self.fake_git("raise SystemExit(0)\n")
        session.start_clock()
        with mock.patch.object(session.subprocess, "Popen", wraps=subprocess.Popen) as popen:
            session._git(self.vault, "status")
        self.assertEqual(popen.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_starting_the_clock_clears_an_earlier_give_up(self):
        session._gave_up = True
        session.start_clock()
        self.assertFalse(session.git_gave_up())

    def test_a_call_with_no_clock_started_starts_one(self):
        session.GIT = self.fake_git("print('hello')\n")
        session._deadline = None
        self.assertEqual(session._git(self.vault, "status").strip(), "hello")

    # parsing git's answer
    def test_blank_lines_in_the_status_are_not_files(self):
        from unittest import mock
        with mock.patch.object(session, "_git", return_value=" M a.md\n\n   \n?? b.md\n"):
            self.assertEqual(session.changed_files(self.vault), ["a.md", "b.md"])

    def test_a_session_folder_that_is_not_a_folder_never_runs_git(self):
        from unittest import mock
        plain = self.base / "plain.txt"
        plain.write_text("x", encoding="utf-8")
        with mock.patch.object(session, "_git", side_effect=AssertionError("ran git")):
            self.assertIsNone(session.repo_identity(str(plain)))
            self.assertIsNone(session.repo_identity(str(self.base / "missing")))

    # counting markdown files
    def test_only_real_markdown_files_count_one_folder_down_and_at_the_top(self):
        folder = self.vault / "inbox"
        for rel in ("Note.MD", ".hid.md", "_draft.md", "sub/Good.md", "sub/.h.md", "sub/_d.md", "sub/x.txt",
                    "sub/Other.MD", "_skip/Hidden.md", "deep/er/Too Deep.md", "pic.png"):
            self.put(f"inbox/{rel}", "x")
        names = sorted(p.relative_to(folder).as_posix() for p in session._markdown_in(folder))
        self.assertEqual(names, ["Note.MD", "sub/Good.md", "sub/Other.MD"])

    # when an audit is due
    def test_notes_only_in_the_inbox_or_only_in_the_archive_are_nothing_to_audit(self):
        self.put("inbox/Idea One.md", note_text())
        self.assertIsNone(session.audit_line(self.vault, self.profile))
        (self.vault / "inbox" / "Idea One.md").unlink()
        self.put("archive/Old Plan.md", note_text())
        self.assertIsNone(session.audit_line(self.vault, self.profile))
        self.put("notes/Live Note.md", note_text())
        self.assertIn("none recorded yet", session.audit_line(self.vault, self.profile))

    # the changed-files line
    def lines_for(self, count):
        from unittest import mock
        paths = [f"notes/f{n:02d}.md" for n in range(count)]
        with mock.patch.object(session, "changed_files", return_value=paths):
            return "\n".join(session.vault_lines(self.vault, self.profile))

    def test_one_changed_file_is_singular_and_two_are_plural(self):
        self.assertIn("1 file (", self.lines_for(1))
        self.assertNotIn("1 files", self.lines_for(1))
        self.assertIn("2 files (", self.lines_for(2))

    def test_exactly_the_listing_limit_has_no_more_line_and_one_over_has(self):
        self.assertNotIn("more", self.lines_for(session.LISTED).split("Changed since")[1].split("Some may")[0])
        text = self.lines_for(session.LISTED + 1)
        self.assertIn("and 1 more", text)

    def test_only_the_first_files_are_named(self):
        text = self.lines_for(session.LISTED + 1)
        self.assertIn(f"f{session.LISTED - 1:02d}.md", text)
        self.assertNotIn(f"f{session.LISTED:02d}.md", text)

    # which notes name a repository
    def test_a_scalar_repos_value_must_match_exactly_not_as_a_substring(self):
        self.put("notes/Scalar.md", note_text(repos="widget-service"))
        self.assertEqual(session.notes_for_repo(self.vault, self.profile, "widget-service")[0][0], "Scalar")
        self.assertEqual(session.notes_for_repo(self.vault, self.profile, "widget"), [])

    def test_a_summary_that_is_not_text_becomes_empty(self):
        self.put("notes/Listy.md", note_text(summary="[a, b]", repos="[r]"))
        self.assertEqual(session.notes_for_repo(self.vault, self.profile, "r"), [("Listy", "")])

    def test_the_notes_come_back_sorted_by_name_across_zones(self):
        self.put("inbox/Zebra.md", note_text(repos="[r]"))
        self.put("notes/Aardvark.md", note_text(repos="[r]"))
        self.assertEqual([s for s, _ in session.notes_for_repo(self.vault, self.profile, "r")],
                         ["Aardvark", "Zebra"])

    def repo_text(self, count):
        from unittest import mock
        found = [(f"Note {n:02d}", "s") for n in range(count)]
        with mock.patch.object(session, "repo_identity", return_value=("r", self.base)), \
                mock.patch.object(session, "notes_for_repo", return_value=found):
            return "\n".join(session.repo_lines(self.vault, self.profile, str(self.work)))

    def test_exactly_the_listing_limit_of_repo_notes_has_no_more_line(self):
        self.assertNotIn("more notes", self.repo_text(session.LISTED))
        self.assertIn("and 1 more notes name this repo", self.repo_text(session.LISTED + 1))

    @unittest.skipUnless(HAS_GIT, "git is not installed")
    def test_a_worktree_of_the_vaults_own_repository_gets_no_repo_notes(self):
        self.init_vault_repo()
        self.put("notes/Self Note.md", note_text(repos="[Sample Vault]"))
        tree = self.base / "elsewhere" / "vault-tree"
        git(self.vault, "worktree", "add", "-q", "-b", "other", str(tree))
        session.start_clock()
        self.assertEqual(session.repo_lines(self.vault, self.profile, str(tree)), [])

    # main()
    @unittest.skipUnless(HAS_GIT, "git is not installed")
    def test_a_payload_with_a_byte_order_mark_still_gets_the_repo_notes(self):
        repo = self.make_repo()
        self.put("notes/Service Design.md", note_text(repos="[widget-service]"))
        raw = b"\xef\xbb\xbf" + json.dumps({"cwd": str(repo)}).encode()
        self.assertIn("Notes for this repo (widget-service)", self.brief(raw=raw)[1])

    def test_with_no_vault_nothing_is_read_or_printed(self):
        from unittest import mock
        import vault_write_guard
        with mock.patch.object(vault_write_guard, "find_vault", return_value=None), \
                mock.patch.object(vault_profile, "load_profile", side_effect=AssertionError("loaded")) as load, \
                mock.patch("sys.stdin") as stdin, mock.patch("builtins.print") as shown:
            stdin.buffer.read.return_value = b"{}"
            self.assertEqual(session.main(), 0)
        load.assert_not_called()
        shown.assert_not_called()

    def test_the_briefing_has_one_line_per_item(self):
        lines = self.text().splitlines()
        self.assertGreaterEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("Vault:"))
        self.assertTrue(lines[-1].startswith("Search the vault"))


class TestUnits(unittest.TestCase):
    def test_changed_files_strips_quotes_and_rename_arrows(self):
        saved = session._git
        self.addCleanup(setattr, session, "_git", saved)
        session._git = lambda *a: ' M "notes/A B.md"\nR  old.md -> new.md\n?? .obsidian/app.json\n?? x/.obsidian/y\n'
        self.assertEqual(session.changed_files(Path(".")), ["notes/A B.md", "new.md"])

    def test_changed_files_is_none_when_git_cannot_say(self):
        saved = session._git
        self.addCleanup(setattr, session, "_git", saved)
        session._git = lambda *a: None
        self.assertIsNone(session.changed_files(Path(".")))

    def test_repo_identity_needs_an_existing_folder(self):
        self.assertIsNone(session.repo_identity(None))
        self.assertIsNone(session.repo_identity(str(TOOLS / "no-such-folder")))


if __name__ == "__main__":
    unittest.main()
