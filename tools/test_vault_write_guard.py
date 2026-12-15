"""Tests for vault_write_guard: the PreToolUse hook that keeps credentials and personal data out of the vault.

Every test builds its own vault in a temporary folder and runs the script as a real subprocess with a JSON
payload, so the exit code and stdout contract is what is checked. HOME and USERPROFILE point at a temporary
folder, so no real home, config or vault is read. The fake token is built at run time, so this file never
holds one.

Run: python -m unittest test_vault_write_guard   (from tools/, or `discover -s tools -p "test_*.py"` from the root)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import vault_profile
import vault_write_guard as guard

TOOLS = Path(__file__).resolve().parent
SCRIPT = TOOLS / "vault_write_guard.py"
PROFILES = TOOLS.parent / "profiles"
SAMPLE = TOOLS.parent / "examples" / "sample-vault"
TOKEN = "gh" + "p_" + "A1b2C3d4E5" * 4  # shaped like a GitHub token; built here so no file holds one
TOKEN_2 = "gh" + "s_" + "Z9y8X7w6V5" * 4
EMAIL = "pat.sample" + "@" + "acme-corp.test"
GUIDANCE_PROFILE = ("profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n"
                    "  guidance: guidance\n")
NOTE = "---\ntype: note\nsummary: A short summary.\ncreated: 2026-12-01\n---\n\n# Title\n\n- a fact\n"


def make_link(link: Path, target: Path) -> None:
    """Links a folder: a symlink, or on Windows a junction when symlinks are refused."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            raise
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if done.returncode != 0:
            raise OSError("cannot create a junction")


def symlinks_work(tmp: Path) -> bool:
    try:
        target = tmp / "_probe_target"
        target.mkdir()
        make_link(tmp / "_probe_link", target)
        return True
    except (OSError, NotImplementedError):
        return False


class GuardCase(unittest.TestCase):
    profile_file = "strict.yml"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.vault = self.base / "Acme" / "Sample Vault"
        (self.vault / ".obsidian").mkdir(parents=True)
        self.set_profile((PROFILES / self.profile_file).read_text(encoding="utf-8"))
        self.outside = self.base / "elsewhere"
        self.outside.mkdir()

    def set_profile(self, text):
        (self.vault / ".vault-kit.yml").write_text(text, encoding="utf-8")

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
                              env=env or self.env(), cwd=str(cwd or self.outside))

    def call(self, tool, tool_input, cwd=None, env=None, event="PreToolUse"):
        payload = {"hook_event_name": event, "tool_name": tool, "tool_input": tool_input,
                   "cwd": str(cwd or self.outside)}
        done = self.run_raw(json.dumps(payload).encode(), env=env, cwd=cwd)
        out = done.stdout.decode()
        return done.returncode, (json.loads(out)["hookSpecificOutput"] if out.strip() else None), done

    def write(self, rel, content=NOTE, tool="Write", **kw):
        path = rel if os.path.isabs(rel) else str(self.vault / rel)
        return self.call(tool, {"file_path": path, "content": content}, **kw)

    def put(self, rel, text):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def assertAllow(self, result):
        code, out, _ = result
        self.assertEqual(code, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["permissionDecision"], "allow")

    def assertDeny(self, result):
        code, out, _ = result
        self.assertEqual(code, 0)
        self.assertIsNotNone(out)
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def assertSilent(self, result):
        code, out, done = result
        self.assertEqual(code, 0, done.stderr)
        self.assertIsNone(out)
        self.assertEqual(done.stdout.strip(), b"")


class TestDecisions(GuardCase):
    def test_a_clean_note_is_allowed(self):
        self.assertAllow(self.write("notes/Backup Routine.md"))

    def test_a_clean_note_in_the_inbox_is_allowed_with_a_working_name(self):
        self.assertAllow(self.write("inbox/quick scribble.md"))

    def test_a_clean_archive_note_is_allowed(self):
        self.assertAllow(self.write("archive/Old Router Notes.md"))

    def test_the_decision_names_the_event(self):
        _, out, _ = self.write("notes/Backup Routine.md")
        self.assertEqual(out["hookEventName"], "PreToolUse")

    def test_a_token_is_denied(self):
        reason = self.assertDeny(self.write("notes/Backup Routine.md", NOTE + f"token {TOKEN}\n"))
        self.assertIn("GitHub token", reason)
        self.assertIn("line", reason)

    def test_the_deny_reason_names_a_policy(self):
        reason = self.assertDeny(self.write("notes/Backup Routine.md", NOTE + f"{TOKEN}\n"))
        self.assertIn("Credentials never belong", reason)

    def test_a_deny_never_prints_the_value_anywhere(self):
        code, _, done = self.write("notes/Backup Routine.md", NOTE + f"{TOKEN}\n")
        self.assertNotIn(TOKEN.encode(), done.stdout + done.stderr)

    def test_an_email_is_denied_and_not_echoed(self):
        code, out, done = self.write("notes/Backup Routine.md", NOTE + f"mail {EMAIL}\n")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn(EMAIL.encode(), done.stdout + done.stderr)
        self.assertIn("email", out["permissionDecisionReason"])

    def test_a_social_security_number_is_denied_and_not_echoed(self):
        ssn = "123-45-" + "6789"
        code, out, done = self.write("notes/Backup Routine.md", NOTE + f"ssn {ssn}\n")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn(ssn.encode(), done.stdout + done.stderr)

    def test_a_filename_that_holds_a_token_is_hidden_in_the_reason(self):
        code, out, done = self.write(f"notes/{TOKEN}.md", NOTE + f"{TOKEN_2}\n")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn(TOKEN.encode(), done.stdout)
        self.assertNotIn(TOKEN_2.encode(), done.stdout)

    def test_a_deny_has_an_empty_stderr(self):
        _, _, done = self.write("notes/Backup Routine.md", NOTE + f"{TOKEN}\n")
        self.assertEqual(done.stderr, b"")

    def test_a_private_key_header_is_denied(self):
        key = "-----BEGIN RSA PRIVATE " + "KEY-----\n"
        self.assertDeny(self.write("notes/Backup Routine.md", NOTE + key))

    def test_a_clean_write_outside_a_note_folder_keeps_the_normal_prompt(self):
        for rel in ("_tools/helper.py", "_templates/Note.md", ".obsidian/app.json", "README.md",
                    "index.md", "notes/sub/Deep Note.md"):
            with self.subTest(rel=rel):
                self.assertSilent(self.write(rel, "plain text\n"))

    def test_a_token_outside_a_note_folder_is_still_denied(self):
        self.assertDeny(self.write("_tools/helper.py", f"KEY = '{TOKEN}'\n"))

    def test_a_token_in_a_subfolder_is_denied(self):
        self.assertDeny(self.write("notes/sub/Deep Note.md", f"{TOKEN}\n"))

    def test_an_instruction_file_name_is_never_allowed_unprompted(self):
        for name in ("claude.md", "CLAUDE.md", "agents.md", "AGENTS.md"):
            with self.subTest(name=name):
                self.assertSilent(self.write(f"notes/{name}"))

    def test_a_lowercase_or_odd_title_is_not_a_filed_note_name(self):
        for name in ("my note.md", "Bad[Name].md", "Trailing .md", "Dotted.Name.md", ".Hidden.md", "Note.txt"):
            with self.subTest(name=name):
                self.assertSilent(self.write(f"notes/{name}"))

    def test_a_dated_name_needs_the_date_title_style(self):
        self.assertSilent(self.write("notes/2026-10-01 Meeting Notes.md"))
        self.set_profile(GUIDANCE_PROFILE.replace("profile: strict", "profile: strict\nnames: date-title"))
        self.assertAllow(self.write("notes/2026-10-01 Meeting Notes.md"))

    def test_a_non_note_extension_in_a_note_folder_is_silent(self):
        self.assertSilent(self.write("notes/Diagram.png", "x"))

    def test_the_vault_root_file_is_silent(self):
        self.assertSilent(self.write(".vault-kit.yml", "profile: strict\n"))


class TestZones(GuardCase):
    def test_strict_has_no_someday_folder_so_it_is_not_a_note_folder(self):
        self.assertSilent(self.write("Someday/Idea.md"))

    def test_strict_has_no_topics_folder_so_it_is_not_a_note_folder(self):
        self.assertSilent(self.write("topics/Hub.md"))

    def test_a_zone_that_is_off_still_gets_scanned(self):
        self.assertDeny(self.write("topics/Hub.md", f"{TOKEN}\n"))

    def test_the_zone_folder_name_is_compared_without_case(self):
        self.assertAllow(self.write("Notes/Backup Routine.md"))

    def test_guidance_is_off_in_the_strict_example(self):
        self.assertSilent(self.write("guidance/Design/Design.md"))

    def test_a_folder_that_only_names_a_role_is_not_it(self):
        self.assertSilent(self.write("systems/Router.md"))


class TestLightProfile(GuardCase):
    profile_file = "light.yml"

    def test_the_light_notes_zone_is_reference(self):
        self.assertAllow(self.write("Reference/Bread Recipe.md"))

    def test_the_light_inbox_and_someday_and_archive_are_note_folders(self):
        for rel in ("Inbox/anything goes.md", "Someday/Learn Piano.md", "Archive/Old Plan.md"):
            with self.subTest(rel=rel):
                self.assertAllow(self.write(rel))

    def test_the_strict_folder_names_are_not_light_zones(self):
        self.assertSilent(self.write("notes/Bread Recipe.md"))
        self.assertSilent(self.write("Projects/Bread Recipe.md"))

    def test_the_light_profile_still_blocks_a_token(self):
        self.assertDeny(self.write("Reference/Bread Recipe.md", f"{TOKEN}\n"))


class TestGuidance(GuardCase):
    def setUp(self):
        super().setUp()
        self.set_profile(GUIDANCE_PROFILE)

    def test_a_document_in_its_own_folder_is_allowed(self):
        self.assertAllow(self.write("guidance/Network Design/Network Design.md"))

    def test_a_file_that_does_not_match_its_folder_is_silent(self):
        self.assertSilent(self.write("guidance/Network Design/Appendix.md"))

    def test_a_document_directly_in_the_zone_is_silent(self):
        self.assertSilent(self.write("guidance/Network Design.md"))

    def test_a_folder_starting_with_an_underscore_is_silent(self):
        self.assertSilent(self.write("guidance/_Draft/_Draft.md"))

    def test_a_document_with_a_token_is_denied(self):
        self.assertDeny(self.write("guidance/Network Design/Network Design.md", f"{TOKEN}\n"))

    def test_guidance_instruction_names_are_silent(self):
        self.assertSilent(self.write("guidance/Claude/Claude.md".replace("Claude", "claude")))

    def test_the_sample_style_notes_zone_still_works_beside_guidance(self):
        self.assertAllow(self.write("notes/Backup Routine.md"))


class TestEditTools(GuardCase):
    def edit(self, rel, old, new, tool="Edit", **extra):
        path = str(self.vault / rel)
        if tool == "MultiEdit":
            return self.call(tool, {"file_path": path, "edits": [{"old_string": old, "new_string": new}]})
        return self.call(tool, {"file_path": path, "old_string": old, "new_string": new, **extra})

    def test_a_clean_edit_to_a_note_is_allowed(self):
        self.put("notes/Backup Routine.md", NOTE)
        self.assertAllow(self.edit("notes/Backup Routine.md", "a fact", "another fact"))

    def test_an_edit_that_adds_a_token_is_denied(self):
        self.put("notes/Backup Routine.md", NOTE)
        self.assertDeny(self.edit("notes/Backup Routine.md", "a fact", f"a fact {TOKEN}"))

    def test_an_edit_that_keeps_an_existing_finding_is_allowed(self):
        self.put("notes/Backup Routine.md", NOTE + f"old {TOKEN}\n")
        self.assertAllow(self.edit("notes/Backup Routine.md", "a fact", "another fact"))

    def test_an_edit_that_adds_a_second_different_finding_is_denied(self):
        self.put("notes/Backup Routine.md", NOTE + f"old {TOKEN}\n")
        self.assertDeny(self.edit("notes/Backup Routine.md", "a fact", f"fact {TOKEN_2}"))

    def test_an_edit_that_moves_an_existing_finding_is_allowed(self):
        self.put("notes/Backup Routine.md", NOTE + f"old {TOKEN}\n")
        self.assertAllow(self.edit("notes/Backup Routine.md", f"old {TOKEN}", f"older {TOKEN}"))

    def test_an_edit_that_removes_a_finding_is_allowed(self):
        self.put("notes/Backup Routine.md", NOTE + f"old {TOKEN}\n")
        self.assertAllow(self.edit("notes/Backup Routine.md", f"old {TOKEN}\n", ""))

    def test_an_old_string_that_is_not_found_still_has_its_new_text_scanned(self):
        self.put("notes/Backup Routine.md", NOTE)
        self.assertDeny(self.edit("notes/Backup Routine.md", "not in the file", f"x {TOKEN}"))

    def test_replace_all_replaces_every_copy(self):
        self.put("notes/Backup Routine.md", NOTE + "a fact again\n")
        self.assertDeny(self.edit("notes/Backup Routine.md", "a fact", f"x {TOKEN}", replace_all=True))

    def test_an_edit_of_a_missing_file_scans_the_new_text(self):
        self.assertDeny(self.edit("notes/Missing Note.md", "a", f"{TOKEN}"))

    def test_a_multiedit_that_adds_a_token_is_denied(self):
        self.put("notes/Backup Routine.md", NOTE)
        self.assertDeny(self.edit("notes/Backup Routine.md", "a fact", f"{TOKEN}", tool="MultiEdit"))

    def test_a_clean_multiedit_is_allowed(self):
        self.put("notes/Backup Routine.md", NOTE)
        self.assertAllow(self.edit("notes/Backup Routine.md", "a fact", "a better fact", tool="MultiEdit"))

    def test_a_multiedit_whose_second_edit_adds_a_token_is_denied(self):
        self.put("notes/Backup Routine.md", NOTE)
        edits = [{"old_string": "a fact", "new_string": "b"}, {"old_string": "b", "new_string": f"b {TOKEN}"}]
        self.assertDeny(self.call("MultiEdit", {"file_path": str(self.vault / "notes/Backup Routine.md"),
                                                 "edits": edits}))

    def test_a_multiedit_with_a_bad_entry_does_not_crash(self):
        self.put("notes/Backup Routine.md", NOTE)
        result = self.call("MultiEdit", {"file_path": str(self.vault / "notes/Backup Routine.md"),
                                         "edits": ["junk", {"old_string": "a fact", "new_string": "ok"}]})
        self.assertAllow(result)

    def test_a_notebook_edit_with_a_token_is_denied(self):
        self.put("notes/Analysis.ipynb", "{}")
        self.assertDeny(self.call("NotebookEdit", {"notebook_path": str(self.vault / "notes/Analysis.ipynb"),
                                                    "new_source": f"x = '{TOKEN}'"}))

    def test_a_clean_notebook_edit_keeps_the_normal_prompt(self):
        self.put("notes/Analysis.ipynb", "{}")
        self.assertSilent(self.call("NotebookEdit", {"notebook_path": str(self.vault / "notes/Analysis.ipynb"),
                                                      "new_source": "x = 1"}))

    def test_a_write_that_replaces_a_file_keeps_only_findings_the_file_had(self):
        self.put("notes/Backup Routine.md", NOTE + f"old {TOKEN}\n")
        self.assertAllow(self.write("notes/Backup Routine.md", NOTE + f"rewritten {TOKEN}\n"))
        self.assertDeny(self.write("notes/Backup Routine.md", NOTE + f"rewritten {TOKEN_2}\n"))

    def test_an_existing_file_that_is_not_utf8_does_not_crash_the_scan(self):
        path = self.vault / "notes" / "Binary Note.md"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"\xff\xfe\x00bad bytes\n")
        self.assertAllow(self.edit("notes/Binary Note.md", "bad bytes", "good bytes"))


class TestPassThrough(GuardCase):
    def test_other_tools_are_ignored(self):
        for tool in ("Read", "Bash", "PowerShell", "Glob", "Grep"):
            with self.subTest(tool=tool):
                self.assertSilent(self.call(tool, {"file_path": str(self.vault / "notes" / "A.md"),
                                                   "command": f"echo {TOKEN}"}))

    def test_other_events_are_ignored(self):
        self.assertSilent(self.call("Write", {"file_path": str(self.vault / "notes" / "A.md"),
                                              "content": TOKEN}, event="PostToolUse"))

    def test_a_missing_event_is_ignored(self):
        payload = {"tool_name": "Write", "tool_input": {"file_path": str(self.vault / "notes/A.md"),
                                                        "content": TOKEN}}
        done = self.run_raw(json.dumps(payload).encode())
        self.assertEqual((done.returncode, done.stdout), (0, b""))

    def test_a_write_outside_the_vault_is_not_touched(self):
        self.assertSilent(self.call("Write", {"file_path": str(self.outside / "x.md"), "content": TOKEN}))

    def test_a_write_with_no_path_is_ignored(self):
        self.assertSilent(self.call("Write", {"content": TOKEN}))

    def test_a_non_string_path_is_ignored(self):
        self.assertSilent(self.call("Write", {"file_path": 7, "content": TOKEN}))

    def test_a_write_to_a_sibling_folder_with_a_similar_name_is_outside(self):
        sibling = self.base / "Acme" / "Sample Vault Backup" / "notes"
        sibling.mkdir(parents=True)
        self.assertSilent(self.call("Write", {"file_path": str(sibling / "A.md"), "content": TOKEN}))

    def test_the_hooks_switch_turns_the_guard_off(self):
        env = self.env(VAULT_HOOKS="off")
        self.assertSilent(self.write("notes/Backup Routine.md", TOKEN, env=env))

    def test_the_hooks_switch_is_read_without_regard_to_case(self):
        self.assertSilent(self.write("notes/Backup Routine.md", TOKEN, env=self.env(VAULT_HOOKS=" OFF ")))

    def test_the_hooks_switch_skips_even_an_unreadable_payload(self):
        done = self.run_raw(b"not json", env=self.env(VAULT_HOOKS="off"))
        self.assertEqual(done.returncode, 0)

    def test_another_hooks_value_leaves_the_guard_on(self):
        self.assertDeny(self.write("notes/Backup Routine.md", TOKEN, env=self.env(VAULT_HOOKS="on")))


class TestAllowLists(GuardCase):
    def test_the_kit_allow_file_lets_its_domains_through(self):
        self.assertAllow(self.write("notes/Backup Routine.md", NOTE + "write to dev@example.com\n"))

    def test_a_profile_allowlist_adds_domains(self):
        self.put("_meta/email-allow.txt", "@acme-corp.test\n")
        self.set_profile(GUIDANCE_PROFILE + "allowlist: _meta/email-allow.txt\n")
        self.assertAllow(self.write("notes/Backup Routine.md", NOTE + f"{EMAIL}\n"))

    def test_without_the_allowlist_the_same_email_is_denied(self):
        self.assertDeny(self.write("notes/Backup Routine.md", NOTE + f"{EMAIL}\n"))

    def test_a_missing_allowlist_file_allows_nothing_extra(self):
        self.set_profile(GUIDANCE_PROFILE + "allowlist: _meta/not-there.txt\n")
        self.assertDeny(self.write("notes/Backup Routine.md", NOTE + f"{EMAIL}\n"))

    def test_the_allowlist_never_lets_a_token_through(self):
        self.put("_meta/email-allow.txt", "@acme-corp.test\n")
        self.set_profile(GUIDANCE_PROFILE + "allowlist: _meta/email-allow.txt\n")
        self.assertDeny(self.write("notes/Backup Routine.md", NOTE + f"{TOKEN}\n"))


class TestPaths(GuardCase):
    def test_a_relative_path_is_joined_to_the_session_folder(self):
        (self.vault / "notes").mkdir()
        self.assertAllow(self.call("Write", {"file_path": "Backup Routine.md", "content": NOTE},
                                   cwd=self.vault / "notes"))

    def test_a_relative_path_from_outside_stays_outside(self):
        self.assertSilent(self.call("Write", {"file_path": "x.md", "content": TOKEN}, cwd=self.outside))

    def test_a_relative_path_with_no_session_folder_is_not_judged(self):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write",
                   "tool_input": {"file_path": "notes/A.md", "content": TOKEN}}
        done = self.run_raw(json.dumps(payload).encode())
        self.assertEqual((done.returncode, done.stdout), (0, b""))

    def test_dotdot_that_stays_inside_the_vault_is_scanned(self):
        self.assertDeny(self.write(str(self.vault / "notes" / ".." / "inbox" / "Idea.md"), TOKEN))

    def test_dotdot_out_of_the_vault_by_its_name_is_denied(self):
        raw = str(self.vault / "notes" / ".." / ".." / "Elsewhere.md")
        reason = self.assertDeny(self.write(raw, NOTE))
        self.assertIn("outside", reason)

    def test_dotdot_out_of_the_vault_without_naming_it_is_not_judged(self):
        raw = str(self.outside / "a" / ".." / ".." / "elsewhere" / "x.md")
        self.assertSilent(self.call("Write", {"file_path": raw, "content": TOKEN}))

    def test_a_path_that_names_the_vault_but_lands_in_another_folder_is_denied(self):
        decoy = self.base / "other" / "Acme" / "Sample Vault" / "notes"
        decoy.mkdir(parents=True)
        reason = self.assertDeny(self.call("Write", {"file_path": str(decoy / "A.md"), "content": NOTE}))
        self.assertIn("names the vault folder", reason)

    def test_a_deny_for_an_outside_spelling_has_no_content_in_it(self):
        decoy = self.base / "other" / "Acme" / "Sample Vault" / "notes"
        decoy.mkdir(parents=True)
        _, _, done = self.call("Write", {"file_path": str(decoy / "A.md"), "content": TOKEN})
        self.assertNotIn(TOKEN.encode(), done.stdout)

    def test_the_vault_names_are_compared_without_case(self):
        decoy = self.base / "other" / "ACME" / "SAMPLE VAULT" / "notes"
        decoy.mkdir(parents=True)
        self.assertDeny(self.call("Write", {"file_path": str(decoy / "A.md"), "content": NOTE}))

    def test_a_home_relative_path_is_expanded(self):
        home_vault = self.home / "Acme" / "Sample Vault"
        (home_vault / ".obsidian").mkdir(parents=True)
        env = self.env(VAULT_KIT_VAULT=str(home_vault))
        (home_vault / "notes").mkdir()
        raw = "~/Acme/Sample Vault/notes/Backup Routine.md"
        self.assertDeny(self.call("Write", {"file_path": raw, "content": TOKEN}, env=env))
        self.assertAllow(self.call("Write", {"file_path": raw, "content": NOTE}, env=env))

    def test_a_write_under_dot_git_is_not_decided(self):
        git_dir = self.vault / ".git" / "hooks"
        git_dir.mkdir(parents=True)
        self.assertSilent(self.call("Write", {"file_path": str(git_dir / "pre-commit"), "content": TOKEN}))
        self.assertSilent(self.call("Write", {"file_path": str(self.vault / ".git" / "config"),
                                              "content": TOKEN}))

    def test_a_dot_git_file_inside_a_note_folder_path_is_not_decided(self):
        self.assertSilent(self.call("Write", {"file_path": str(self.vault / "notes" / ".git" / "x"),
                                              "content": TOKEN}))

    def test_a_dot_gitignore_is_an_ordinary_vault_file(self):
        self.assertDeny(self.write(".gitignore", TOKEN))

    def test_a_git_bash_style_path_is_understood_on_windows(self):
        if os.name != "nt":
            self.skipTest("Git Bash paths only matter on Windows")
        drive, rest = os.path.splitdrive(str(self.vault / "notes" / "Backup Routine.md"))
        raw = "/" + drive[0].lower() + rest.replace("\\", "/")
        self.assertDeny(self.call("Write", {"file_path": raw, "content": TOKEN}))

    def test_a_win32_extended_prefix_is_dropped_on_windows(self):
        if os.name != "nt":
            self.skipTest("the prefix only exists on Windows")
        raw = "\\\\?\\" + str(self.vault / "notes" / "Backup Routine.md")
        self.assertDeny(self.call("Write", {"file_path": raw, "content": TOKEN}))


class TestLinks(GuardCase):
    def setUp(self):
        super().setUp()
        if not symlinks_work(self.base):
            self.skipTest("this OS refuses to create symlinks here")

    def test_a_link_inside_the_vault_that_leads_out_is_denied_by_its_name(self):
        make_link(self.vault / "notes", self.outside)
        self.assertDeny(self.write("notes/Backup Routine.md", NOTE))

    def test_a_link_outside_that_leads_into_the_vault_is_scanned(self):
        (self.vault / "notes").mkdir()
        link = self.outside / "shortcut"
        make_link(link, self.vault / "notes")
        self.assertDeny(self.call("Write", {"file_path": str(link / "A.md"), "content": TOKEN}))
        self.assertAllow(self.call("Write", {"file_path": str(link / "A.md"), "content": NOTE}))

    def test_a_link_to_the_vault_root_is_scanned(self):
        link = self.outside / "vaultlink"
        make_link(link, self.vault)
        self.assertDeny(self.call("Write", {"file_path": str(link / "notes" / "A.md"), "content": TOKEN}))

    def test_a_link_to_dot_git_is_not_decided(self):
        (self.vault / ".git").mkdir()
        link = self.outside / "gitlink"
        make_link(link, self.vault / ".git")
        self.assertSilent(self.call("Write", {"file_path": str(link / "config"), "content": TOKEN}))

    def test_an_ancestor_that_is_the_same_folder_is_found_by_identity(self):
        link = self.outside / "vaultlink"
        make_link(link, self.vault)
        self.assertEqual(guard._parts_by_identity(link / "notes" / "A.md", self.vault), ("notes", "A.md"))

    def test_an_unrelated_folder_is_not_the_vault_by_identity(self):
        self.assertIsNone(guard._parts_by_identity(self.outside / "x.md", self.vault))

    def test_a_link_between_two_outside_folders_is_not_judged(self):
        other = self.base / "third"
        other.mkdir()
        link = self.outside / "tolink"
        make_link(link, other)
        self.assertSilent(self.call("Write", {"file_path": str(link / "x.md"), "content": TOKEN}))


class TestFailClosed(GuardCase):
    def test_a_broken_profile_blocks_a_write_into_the_vault(self):
        self.set_profile("profile: nonsense\n")
        code, out, done = self.write("notes/Backup Routine.md", NOTE + f"{TOKEN}\n")
        self.assertEqual(code, 2)
        self.assertEqual(done.stdout, b"")
        self.assertIn(b"blocked", done.stderr)

    def test_the_failure_message_carries_no_content(self):
        self.set_profile("profile: nonsense\n")
        _, _, done = self.write("notes/Backup Routine.md", NOTE + f"{TOKEN}\n")
        self.assertNotIn(TOKEN.encode(), done.stderr + done.stdout)
        self.assertNotIn(b"nonsense", done.stderr + done.stdout)
        self.assertNotIn(b"Traceback", done.stderr)

    def test_a_broken_profile_does_not_touch_a_write_outside_the_vault(self):
        self.set_profile("profile: nonsense\n")
        self.assertSilent(self.call("Write", {"file_path": str(self.outside / "x.md"), "content": TOKEN}))

    def test_a_scanner_error_blocks_with_exit_two(self):
        import vault_sensitive
        with mock.patch.object(vault_sensitive, "scan", side_effect=RuntimeError(TOKEN)), \
                mock.patch("sys.stderr") as err, mock.patch("builtins.print") as shown:
            code = guard.guard_write("Write", {"file_path": str(self.vault / "notes" / "A.md"), "content": NOTE},
                                     self.vault.resolve(), str(self.outside))
        self.assertEqual(code, 2)
        printed = " ".join(str(c) for c in shown.call_args_list)
        self.assertNotIn(TOKEN, printed)
        self.assertIn("blocked", printed)

    def test_an_unreadable_payload_exits_one(self):
        for raw in (b"", b"not json", b"\xff\xfe", b"[1, 2]", b"42", b'"text"'):
            with self.subTest(raw=raw):
                done = self.run_raw(raw)
                self.assertEqual(done.returncode, 1)
                self.assertEqual(done.stdout, b"")

    def test_a_tool_input_that_is_not_an_object_exits_one(self):
        done = self.run_raw(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write",
                                        "tool_input": "oops"}).encode())
        self.assertEqual(done.returncode, 1)

    def test_a_payload_with_a_byte_order_mark_is_read(self):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write",
                   "tool_input": {"file_path": str(self.vault / "notes" / "A.md"), "content": TOKEN},
                   "cwd": str(self.outside)}
        done = self.run_raw(b"\xef\xbb\xbf" + json.dumps(payload).encode())
        self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")


class TestFindingTheVault(GuardCase):
    def test_no_vault_anywhere_means_no_decision(self):
        env = self.env(VAULT_KIT_VAULT=None)
        self.assertSilent(self.call("Write", {"file_path": str(self.vault / "notes" / "A.md"),
                                              "content": TOKEN}, env=env))

    def test_a_vault_that_does_not_exist_means_no_decision(self):
        env = self.env(VAULT_KIT_VAULT=str(self.base / "missing"))
        self.assertSilent(self.call("Write", {"file_path": str(self.base / "missing" / "notes" / "A.md"),
                                              "content": TOKEN}, env=env))

    def test_a_session_folder_without_obsidian_is_not_a_vault(self):
        cfg = self.home / ".config" / "vault-kit" / "config.yml"
        self.assertIsNone(guard.find_vault(str(self.outside), env={}, config_file=cfg))

    def test_a_session_folder_with_obsidian_is_the_vault(self):
        self.assertEqual(guard.find_vault(str(self.vault), env={}), self.vault.resolve())

    def test_the_environment_variable_names_the_vault_even_without_obsidian(self):
        plain = self.base / "plain"
        plain.mkdir()
        self.assertEqual(guard.find_vault(str(self.outside), env={"VAULT_KIT_VAULT": str(plain)}), plain)

    def test_the_user_config_names_the_vault(self):
        config = self.home / ".config" / "vault-kit"
        config.mkdir(parents=True)
        (config / "config.yml").write_text(f'vault: "{self.vault.as_posix()}"\n', encoding="utf-8")
        env = self.env(VAULT_KIT_VAULT=None)
        self.assertDeny(self.call("Write", {"file_path": str(self.vault / "notes" / "A.md"),
                                            "content": TOKEN}, env=env))

    def test_a_broken_user_config_means_no_decision_not_a_crash(self):
        config = self.home / ".config" / "vault-kit"
        config.mkdir(parents=True)
        (config / "config.yml").write_text("\t-bad\n", encoding="utf-8")
        env = self.env(VAULT_KIT_VAULT=None)
        self.assertSilent(self.call("Write", {"file_path": str(self.vault / "notes" / "A.md"),
                                              "content": TOKEN}, env=env))

    def test_a_session_inside_the_vault_with_no_env_is_guarded(self):
        env = self.env(VAULT_KIT_VAULT=None)
        self.assertDeny(self.call("Write", {"file_path": str(self.vault / "notes" / "A.md"), "content": TOKEN},
                                  cwd=self.vault, env=env))

    def test_a_vault_with_no_profile_file_uses_the_strict_example(self):
        (self.vault / ".vault-kit.yml").unlink()
        self.assertAllow(self.write("notes/Backup Routine.md"))
        self.assertDeny(self.write("notes/Backup Routine.md", TOKEN))

    def test_the_sample_vault_works_as_a_vault(self):
        env = self.env(VAULT_KIT_VAULT=str(SAMPLE))
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": str(self.outside),
                   "tool_input": {"file_path": str(SAMPLE / "notes" / "Brand New Note.md"), "content": NOTE}}
        done = self.run_raw(json.dumps(payload).encode(), env=env)
        self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")
        self.assertFalse((SAMPLE / "notes" / "Brand New Note.md").exists())


class TestUnits(unittest.TestCase):
    def profile(self, text=GUIDANCE_PROFILE):
        return vault_profile.parse_profile(text)

    def test_post_edit_write_replaces_the_text(self):
        self.assertEqual(guard.post_edit("Write", {"content": "new"}, "old"), "new")

    def test_post_edit_edit_replaces_once(self):
        self.assertEqual(guard.post_edit("Edit", {"old_string": "a", "new_string": "b"}, "aa"), "ba")

    def test_post_edit_replace_all(self):
        self.assertEqual(guard.post_edit("Edit", {"old_string": "a", "new_string": "b", "replace_all": True}, "aa"),
                         "bb")

    def test_post_edit_appends_new_text_when_old_is_missing(self):
        self.assertIn("zzz", guard.post_edit("Edit", {"old_string": "q", "new_string": "zzz"}, "abc"))

    def test_post_edit_notebook_appends_the_source(self):
        after = guard.post_edit("NotebookEdit", {"new_source": "cell"}, "before-text")
        self.assertTrue(after.endswith("cell"))
        self.assertIn("before-text", after)

    def test_post_edit_handles_missing_fields(self):
        self.assertEqual(guard.post_edit("Write", {}, "x"), "")
        self.assertIsInstance(guard.post_edit("Edit", {}, "x"), str)

    def test_names_vault_matches_the_last_two_components(self):
        root = Path("/data/Acme/Sample Vault")
        self.assertTrue(guard.names_vault("/x/acme/sample vault/notes/a.md", root))
        self.assertTrue(guard.names_vault("C:\\x\\Acme\\Sample Vault\\a.md", root))
        self.assertFalse(guard.names_vault("/x/Sample Vault/Acme/a.md", root))
        self.assertFalse(guard.names_vault("/x/Other/Sample Vault/a.md", root))

    def test_is_note_for_the_strict_zones(self):
        p = self.profile()
        self.assertTrue(guard.is_note(("notes", "Good Title.md"), p))
        self.assertFalse(guard.is_note(("notes", "bad title.md"), p))
        self.assertFalse(guard.is_note(("notes",), p))
        self.assertFalse(guard.is_note((), p))
        self.assertFalse(guard.is_note(("notes", "a", "B.md"), p))
        self.assertTrue(guard.is_note(("guidance", "Doc", "Doc.md"), p))
        self.assertFalse(guard.is_note(("guidance", "Doc", "Other.md"), p))

    def test_is_note_with_the_light_profile(self):
        p = vault_profile.load_profile(PROFILES / "light.yml")
        self.assertTrue(guard.is_note(("Reference", "Good Title.md"), p))
        self.assertFalse(guard.is_note(("notes", "Good Title.md"), p))
        self.assertFalse(guard.is_note(("Reference", "Good Title.md".replace("Good", "good")), p))

    def test_a_path_with_no_cwd_and_a_relative_name_has_no_landing(self):
        self.assertIsNone(guard.landing("notes/a.md", None))

    def test_the_decision_function_prints_one_json_object(self):
        with mock.patch("builtins.print") as shown:
            self.assertEqual(guard.decision("deny", "why"), 0)
        body = json.loads(shown.call_args[0][0])["hookSpecificOutput"]
        self.assertEqual(body, {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                "permissionDecisionReason": "why"})

    def test_the_script_names_no_employer_or_path(self):
        text = SCRIPT.read_text(encoding="utf-8") + (TOOLS / "vault_session.py").read_text(encoding="utf-8")
        for word in ("One" "Drive", "Mar" "kel", "F" "DR", "Data" "bricks", "VAULT_ROOT"):
            self.assertNotIn(word, text)


def run_main(payload_bytes, root):
    """Runs main() in this process with a payload on stdin and find_vault returning `root`; returns (code, printed)."""
    with mock.patch.object(guard, "find_vault", return_value=root), mock.patch("sys.stdin") as stdin, \
            mock.patch("builtins.print") as shown, mock.patch.dict(os.environ, {"VAULT_HOOKS": ""}):
        stdin.buffer.read.return_value = payload_bytes
        code = guard.main()
    return code, shown


class TestEdgeCases(GuardCase):
    """Pins small branches: input types, the vault pair at the end of a path, links, and error handling."""

    def profile(self):
        return vault_profile.parse_profile(GUIDANCE_PROFILE)

    # main(): input types and the no-vault exit
    def test_no_vault_means_the_write_is_never_looked_at(self):
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write",
                              "tool_input": {"file_path": "x", "content": "y"}}).encode()
        with mock.patch.object(guard, "guard_write", side_effect=AssertionError("looked")):
            code, shown = run_main(payload, None)
        self.assertEqual(code, 0)
        shown.assert_not_called()

    def test_a_tool_input_that_is_not_an_object_exits_one_even_with_no_vault(self):
        env = self.env(VAULT_KIT_VAULT=None)
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": "oops"})
        done = self.run_raw(payload.encode(), env=env)
        self.assertEqual(done.returncode, 1)
        self.assertNotIn(b"Traceback", done.stderr)

    def test_a_tool_input_that_is_not_an_object_has_no_traceback_with_a_vault(self):
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": ["x"]})
        done = self.run_raw(payload.encode())
        self.assertEqual(done.returncode, 1)
        self.assertNotIn(b"Traceback", done.stderr)

    def test_a_cwd_that_is_not_text_does_not_stop_the_guard(self):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": 5,
                   "tool_input": {"file_path": str(self.vault / "notes" / "A.md"), "content": TOKEN}}
        done = self.run_raw(json.dumps(payload).encode())
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_a_cwd_that_is_not_text_is_not_passed_on(self):
        seen = []
        with mock.patch.object(guard, "guard_write", side_effect=lambda t, i, r, c: seen.append(c) or 0):
            run_main(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": 5,
                                 "tool_input": {"file_path": "x"}}).encode(), self.vault)
        self.assertEqual(seen, [None])

    # guard_write(): non-text paths and errors while resolving
    def test_a_path_that_is_not_text_is_never_resolved(self):
        with mock.patch.object(guard, "landing", return_value=None) as resolved:
            self.assertEqual(guard.guard_write("Write", {"file_path": 7, "content": TOKEN}, self.vault, None), 0)
        resolved.assert_not_called()

    def test_a_path_that_cannot_be_resolved_and_names_nothing_gets_no_decision(self):
        with mock.patch.object(guard, "landing", side_effect=OSError("boom")), mock.patch("builtins.print") as shown:
            self.assertEqual(guard.guard_write("Write", {"file_path": str(self.outside / "x.md"),
                                                         "content": TOKEN}, self.vault, None), 0)
        shown.assert_not_called()

    def test_a_path_that_cannot_be_resolved_but_names_the_vault_is_denied(self):
        raw = str(self.vault / "notes" / "A.md")
        with mock.patch.object(guard, "landing", side_effect=OSError("boom")), mock.patch("builtins.print") as shown:
            self.assertEqual(guard.guard_write("Write", {"file_path": raw, "content": TOKEN}, self.vault, None), 0)
        self.assertIn("deny", shown.call_args[0][0])

    def test_a_failure_while_comparing_names_gives_no_decision_not_a_deny(self):
        with mock.patch.object(guard, "names_vault", side_effect=RuntimeError("boom")), \
                mock.patch("builtins.print") as shown:
            self.assertEqual(guard.guard_write("Write", {"file_path": str(self.outside / "x.md"),
                                                         "content": TOKEN}, self.vault, None), 0)
        shown.assert_not_called()

    def test_a_missing_file_is_scanned_against_an_empty_baseline(self):
        seen = []
        real = guard.post_edit
        with mock.patch.object(guard, "post_edit", side_effect=lambda t, i, b: seen.append(b) or real(t, i, b)), \
                mock.patch("builtins.print"):
            path = self.vault / "notes" / "Missing.md"
            guard.scan_write("Edit", {"old_string": "a", "new_string": "b"}, self.vault, path, ("notes", "Missing.md"))
        self.assertEqual(seen, [""])

    # the deny reason
    def test_each_finding_gets_its_own_line_and_the_location_is_vault_relative(self):
        reason = self.assertDeny(self.write("notes/Backup Routine.md", NOTE + f"{TOKEN}\n{TOKEN_2}\n"))
        self.assertEqual(reason.count("a GitHub token"), 2)
        self.assertIn("- notes/Backup Routine.md line", reason)
        self.assertNotIn(self.base.as_posix(), reason)
        self.assertNotIn(str(self.base), reason)

    # note names and zones
    def test_a_deeper_path_in_a_note_zone_is_not_a_note(self):
        p = self.profile()
        self.assertFalse(guard.is_note(("notes", "Subfolder", "Deep Note.md"), p))
        self.assertFalse(guard.is_note(("guidance", "Doc", "Doc.md", "Extra.md"), p))
        self.assertSilent(self.write("notes/Subfolder/Deep Note.md"))

    def test_names_that_only_the_name_pattern_refuses_are_not_notes(self):
        p = self.profile()
        for name in ("\u00c9clair.md", "Note.MD", "Note.txt"):
            with self.subTest(name=name):
                self.assertFalse(guard.is_note(("notes", name), p))

    def test_guidance_folders_starting_with_a_dot_or_underscore_are_not_documents(self):
        p = self.profile()
        self.assertFalse(guard.is_note(("guidance", "_x", "_x.md"), p))
        self.assertFalse(guard.is_note(("guidance", ".x", ".x.md"), p))

    def test_the_guidance_folder_is_compared_without_case(self):
        self.assertTrue(guard.is_note(("GUIDANCE", "Doc", "Doc.md"), self.profile()))

    # post_edit
    def test_a_notebook_edit_keeps_the_text_before_it(self):
        after = guard.post_edit("NotebookEdit", {"new_source": "cell"}, "before-text")
        self.assertTrue(after.endswith("cell"))
        self.assertIn("before-text", after)

    def test_an_edit_with_an_empty_old_string_appends_rather_than_inserts(self):
        self.assertEqual(guard.post_edit("Edit", {"old_string": "", "new_string": "N"}, "abc"), "abc\nN")

    # paths and names
    def test_the_vault_pair_at_the_very_end_of_a_path_counts(self):
        self.assertTrue(guard.names_vault("/x/Acme/Sample Vault", Path("/data/Acme/Sample Vault")))
        self.assertTrue(guard.names_vault("Acme/Sample Vault", Path("/data/Acme/Sample Vault")))

    def test_a_relative_path_lands_under_the_given_folder_not_the_process_folder(self):
        folder = self.base / "session"
        folder.mkdir()
        self.assertEqual(guard.landing("a.md", str(folder)), (folder / "a.md").resolve())

    def test_the_extended_prefix_is_dropped_but_a_unc_one_is_kept(self):
        self.assertEqual(guard.native_path("\\\\?\\/data/x"), Path("/data/x"))
        unc = "\\\\?\\UNC\\srv\\share\\x"
        self.assertEqual(guard.native_path(unc), Path(unc))

    def test_git_bash_drive_paths_become_drive_paths_on_windows(self):
        if os.name != "nt":
            self.skipTest("Git Bash paths only matter on Windows")
        self.assertEqual(guard.native_path("/c/Users/x"), Path("C:/Users/x"))
        self.assertEqual(guard.native_path("/c"), Path("C:/"))

    def test_parts_in_has_no_answer_for_no_path(self):
        self.assertIsNone(guard.parts_in(None, self.vault))

    def test_the_environment_variable_naming_the_session_folder_is_the_vault(self):
        plain = self.base / "plain"
        plain.mkdir()
        self.assertEqual(guard.find_vault(str(plain), env={"VAULT_KIT_VAULT": str(plain)}), plain)

    # links, judged by identity (unresolved spellings, so the text compare has to miss)
    def test_an_alias_of_the_vault_is_the_vault_by_identity(self):
        if not symlinks_work(self.base):
            self.skipTest("this OS refuses to create links here")
        link = self.outside / "vaultlink"
        make_link(link, self.vault)
        self.assertEqual(guard._parts_by_identity(link, self.vault), ())
        self.assertEqual(guard.parts_in(link, self.vault), ())
        self.assertEqual(guard.parts_in(link / "notes" / "Missing.md", self.vault), ("notes", "Missing.md"))
        self.assertIsNone(guard.parts_in(link / ".git" / "config", self.vault))
        self.assertTrue(guard.inside(link / "notes" / "Missing.md", self.vault))
        self.assertTrue(guard.inside(link / ".git" / "config", self.vault))
        self.assertFalse(guard.inside(self.outside / "x.md", self.vault))


if __name__ == "__main__":
    unittest.main()
