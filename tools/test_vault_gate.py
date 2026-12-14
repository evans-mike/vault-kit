"""Tests for vault_gate: when the gate refuses, how the hook is installed, and real commits through it.

Run: python -m unittest test_vault_gate   (from tools/, or `discover -s tools -p "test_*.py"` from the root)
"""
import contextlib
import io
import os
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import vault_gate
import vault_lint
import vault_profile
from test_vault_lint import CliCase, note_text

HAS_GIT = shutil.which("git") is not None
SH = shutil.which("sh")
HAS_PYTHON = any(shutil.which(name) for name in ("python", "python3", "py"))
GATE = Path(vault_gate.__file__).resolve()
STRICT_FILE = "profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n"
GATE_OFF = STRICT_FILE + "checks:\n  pre_commit_lint: false\n"
BAD = note_text(summary="x" * 300)


def capture(call, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        result = call(*args, **kwargs)
    return result, out.getvalue(), err.getvalue()


@unittest.skipUnless(HAS_GIT, "git is not installed")
class GateCase(CliCase):
    """A temporary git repository with helpers to stage files and commit."""

    def setUp(self):
        super().setUp()
        self.vault = self.root
        self.git("init", "-q")
        self.profile_file(STRICT_FILE)

    def git(self, *args, cwd=None, check=True):
        done = subprocess.run(["git", "-c", "user.email=t@example.org", "-c", "user.name=t", "-c",
                               "commit.gpgsign=false", "-C", str(cwd or self.root), *args], capture_output=True)
        if check:
            self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))
        return done

    def stage(self, rel, text):
        self.put(rel, text)
        self.git("add", "--", rel)

    def commit_directly(self, message="seed"):
        """Commits whatever is staged, with no gate installed."""
        self.git("commit", "-q", "-m", message)

    def head(self):
        done = self.git("rev-parse", "--verify", "-q", "HEAD", check=False)
        return done.stdout.decode().strip() if done.returncode == 0 else ""

    def gate(self, vault=None, profile=None):
        return capture(vault_gate.run_gate, vault or self.vault, profile)


class TestRunGate(GateCase):
    def test_a_clean_staged_vault_passes(self):
        self.stage("notes/Alpha.md", note_text())
        code, out, err = self.gate()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("lint: 1 notes, 0 errors", out)

    def test_an_error_refuses_and_names_the_file(self):
        self.stage("notes/Bad Note.md", BAD)
        code, out, err = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("ERROR notes/Bad Note.md:", out)
        self.assertIn("commit refused", err)
        self.assertIn("git add <file>", err)

    def test_warnings_alone_never_refuse(self):
        self.stage("inbox/capture.md", BAD)
        code, out, err = self.gate()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("WARN inbox/capture.md", out)

    def test_it_checks_what_is_staged_not_the_working_copy(self):
        self.stage("notes/Bad Note.md", BAD)
        self.put("notes/Bad Note.md", note_text())
        self.assertEqual(self.gate()[0], 1)
        self.stage("notes/Good Note.md", note_text())
        self.put("notes/Good Note.md", BAD)
        self.git("rm", "-q", "-f", "--cached", "notes/Bad Note.md")
        self.assertEqual(self.gate()[0], 0)

    def test_the_profile_can_turn_the_gate_off(self):
        self.profile_file(GATE_OFF)
        self.stage("notes/Bad Note.md", BAD)
        with mock.patch.object(vault_gate.vault_lint, "main", side_effect=AssertionError("linted")):
            self.assertEqual(self.gate()[0], 0)

    def test_the_profile_is_read_each_time(self):
        self.stage("notes/Bad Note.md", BAD)
        self.profile_file(GATE_OFF)
        self.assertEqual(self.gate()[0], 0)
        self.profile_file(STRICT_FILE)
        self.assertEqual(self.gate()[0], 1)

    def test_nothing_staged_passes_without_a_lint(self):
        self.stage("notes/Bad Note.md", BAD)
        self.commit_directly()
        with mock.patch.object(vault_gate.vault_lint, "main", side_effect=AssertionError("linted")):
            self.assertEqual(self.gate()[0], 0)

    def test_a_staged_deletion_is_linted(self):
        self.stage("notes/Alpha.md", note_text(body="see [[Beta]]\n"))
        self.stage("notes/Beta.md", note_text())
        self.commit_directly()
        self.git("rm", "-q", "notes/Beta.md")
        code, out, _ = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("matches no note", out)

    def test_a_staged_rename_is_linted(self):
        self.stage("notes/Alpha.md", note_text(body="see [[Beta]]\n"))
        self.stage("notes/Beta.md", note_text())
        self.commit_directly()
        self.git("mv", "notes/Beta.md", "notes/Gamma.md")
        self.assertEqual(self.gate()[0], 1)

    def test_a_bad_profile_refuses(self):
        self.profile_file("profile: strict\nzones: nonsense\n")
        self.stage("notes/Alpha.md", note_text())
        code, _, err = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("The lint could not run. Commit refused.", err)

    def test_a_missing_vault_refuses(self):
        code, _, err = self.gate(self.root / "absent")
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err)

    def test_git_failing_refuses(self):
        shutil.rmtree(self.root / ".git")
        code, _, err = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("could not read the staged files", err)

    def test_a_lint_that_cannot_run_refuses(self):
        self.stage("notes/Alpha.md", note_text())
        with mock.patch.object(vault_gate.vault_lint, "main", return_value=2):
            code, _, err = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("the lint could not run. Commit refused.", err)

    def test_the_lint_is_asked_for_the_staged_files(self):
        self.stage("notes/Alpha.md", note_text())
        with mock.patch.object(vault_gate.vault_lint, "main", return_value=0) as lint:
            self.gate()
        lint.assert_called_once_with(["--vault", str(self.vault), "--staged"])

    def test_a_named_profile_is_used_and_passed_on(self):
        other = self.root.parent / f"{self.root.name}-profile.yml"
        other.write_text(GATE_OFF, encoding="utf-8")
        self.addCleanup(other.unlink)
        self.stage("notes/Bad Note.md", BAD)
        self.assertEqual(self.gate(profile=other)[0], 0)
        other.write_text(STRICT_FILE, encoding="utf-8")
        with mock.patch.object(vault_gate.vault_lint, "main", return_value=0) as lint:
            self.gate(profile=other)
        lint.assert_called_once_with(["--vault", str(self.vault), "--staged", "--profile", str(other)])


class TestVaultInsideALargerRepository(GateCase):
    def setUp(self):
        super().setUp()
        self.vault = self.root / "docs" / "vault"
        self.vault.mkdir(parents=True)
        (self.vault / ".vault-kit.yml").write_text(STRICT_FILE, encoding="utf-8")

    def test_files_outside_the_vault_are_not_linted(self):
        self.stage("docs/vault/notes/Bad Note.md", BAD)
        self.commit_directly()
        self.stage("src/app.py", "print('hi')\n")
        with mock.patch.object(vault_gate.vault_lint, "main", side_effect=AssertionError("linted")):
            self.assertEqual(self.gate()[0], 0)

    def test_a_file_inside_the_vault_is_linted(self):
        self.stage("docs/vault/notes/Bad Note.md", BAD)
        code, out, _ = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("ERROR notes/Bad Note.md:", out)

    def test_a_clean_vault_file_passes(self):
        self.stage("docs/vault/notes/Alpha.md", note_text())
        self.assertEqual(self.gate()[0], 0)


class TestHookText(unittest.TestCase):
    def test_shell_quoting_survives_spaces_and_apostrophes(self):
        self.assertEqual(vault_gate.sh_quote("plain"), "'plain'")
        self.assertEqual(vault_gate.sh_quote("it's here"), "'it'\\''s here'")

    @unittest.skipUnless(SH, "sh is not installed")
    def test_a_quoted_word_reads_back_exactly(self):
        for word in ("a b", "it's", "$HOME `x` \"y\"", "C:/Users/x y/it's"):
            done = subprocess.run([SH, "-c", f"printf %s {vault_gate.sh_quote(word)}"], capture_output=True)
            self.assertEqual(done.stdout.decode(), word)

    def test_the_hook_names_the_gate_the_vault_and_the_mark(self):
        text = vault_gate.hook_text(Path("."))
        self.assertTrue(text.startswith("#!/bin/sh\n# vault-kit gate"))
        self.assertIn(GATE.as_posix(), text)
        self.assertIn(Path(".").resolve().as_posix(), text)
        self.assertTrue(text.rstrip().endswith(" run --vault " + vault_gate.sh_quote(Path(".").resolve().as_posix())))
        self.assertNotIn("\r", text)

    def test_a_kit_path_with_a_space_and_an_apostrophe_is_quoted(self):
        fake = "/tmp/my kit/it's/vault_gate.py"
        with mock.patch.object(vault_gate, "__file__", fake):
            text = vault_gate.hook_text(Path("."))
        self.assertIn("GATE=" + vault_gate.sh_quote(Path(fake).resolve().as_posix()) + "\n", text)

    def test_a_named_profile_is_in_the_hook(self):
        text = vault_gate.hook_text(Path("."), Path("elsewhere.yml"))
        self.assertIn("--profile " + vault_gate.sh_quote(Path("elsewhere.yml").resolve().as_posix()), text)


class InstallCase(GateCase):
    def hooks(self):
        return (self.root / ".git" / "hooks").resolve()

    def installed(self):
        return self.hooks() / "pre-commit"

    def install(self, **kw):
        return vault_gate.install(self.vault, **kw)


class TestInstall(InstallCase):
    def test_writes_an_executable_hook_with_the_mark(self):
        message = self.install()
        self.assertTrue(vault_gate.is_ours(self.installed()))
        self.assertIn(f"installed {self.installed()}", message)
        self.assertNotIn(b"\r", self.installed().read_bytes())
        if os.name == "posix":
            self.assertTrue(self.installed().stat().st_mode & stat.S_IXUSR)

    def test_a_foreign_hook_blocks_the_install(self):
        self.installed().write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        with self.assertRaises(vault_gate.GateError) as caught:
            self.install()
        self.assertIn("was not written by this tool", str(caught.exception))
        self.assertEqual(self.installed().read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")

    def test_force_keeps_the_foreign_hook_as_a_backup(self):
        self.installed().write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        message = self.install(force=True)
        self.assertTrue(vault_gate.is_ours(self.installed()))
        self.assertEqual((self.hooks() / "pre-commit.before-vault-kit").read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")
        self.assertIn("kept as pre-commit.before-vault-kit", message)

    def test_later_foreign_hooks_do_not_overwrite_earlier_backups(self):
        for text in ("first\n", "second\n", "third\n"):
            self.installed().write_text(text, encoding="utf-8")
            self.install(force=True)
        self.assertEqual((self.hooks() / "pre-commit.before-vault-kit").read_text(encoding="utf-8"), "first\n")
        self.assertEqual((self.hooks() / "pre-commit.before-vault-kit.1").read_text(encoding="utf-8"), "second\n")
        self.assertEqual((self.hooks() / "pre-commit.before-vault-kit.2").read_text(encoding="utf-8"), "third\n")

    def test_the_hook_is_made_executable(self):
        with mock.patch.object(vault_gate.os, "chmod") as chmod:
            self.install()
        chmod.assert_called_once_with(self.installed(), 0o755)

    def test_reinstalling_over_its_own_hook_needs_no_force_and_keeps_no_backup(self):
        self.install()
        self.install()
        self.assertFalse((self.hooks() / "pre-commit.before-vault-kit").exists())

    def test_a_missing_vault_is_refused(self):
        with self.assertRaises(vault_gate.GateError) as caught:
            vault_gate.install(self.root / "absent")
        self.assertIn("does not exist", str(caught.exception))

    def test_a_bad_profile_installs_nothing(self):
        self.profile_file("profile: strict\nzones: nonsense\n")
        with self.assertRaises(vault_profile.ProfileError):
            self.install()
        self.assertFalse(self.installed().exists())

    def test_a_profile_with_the_gate_off_says_so(self):
        self.profile_file(GATE_OFF)
        self.assertIn("pre_commit_lint` off", self.install())
        self.profile_file(STRICT_FILE)
        self.assertNotIn("pre_commit_lint` off", self.install())

    def test_a_hooks_path_inside_the_working_tree_is_refused(self):
        self.git("config", "core.hooksPath", "_tools/hooks")
        with self.assertRaises(vault_gate.GateError) as caught:
            self.install()
        self.assertIn("inside the working tree", str(caught.exception))
        self.assertFalse((self.root / "_tools" / "hooks" / "pre-commit").exists())

    def test_a_hooks_path_outside_the_working_tree_is_used(self):
        outside = self.root.parent / f"{self.root.name}-hooks"
        self.addCleanup(shutil.rmtree, outside, True)
        self.git("config", "core.hooksPath", outside.as_posix())
        self.install()
        self.assertTrue(vault_gate.is_ours(outside / "pre-commit"))
        self.assertFalse(self.installed().exists())

    def test_a_git_folder_kept_elsewhere_gets_the_hook(self):
        other = self.root.parent / f"{self.root.name}-sep"
        shutil.rmtree(self.root / ".git")
        self.addCleanup(shutil.rmtree, other, True)
        self.git("init", "-q", f"--separate-git-dir={other}")
        self.install()
        self.assertTrue(vault_gate.is_ours(other / "hooks" / "pre-commit"))
        self.assertFalse(self.installed().exists())

    def test_a_vault_that_is_not_in_a_repository_is_refused(self):
        shutil.rmtree(self.root / ".git")
        with self.assertRaises(vault_gate.GateError):
            self.install()

    def test_a_vault_inside_a_larger_repository_gets_the_hook_in_the_repository(self):
        inner = self.root / "docs" / "vault"
        inner.mkdir(parents=True)
        vault_gate.install(inner)
        self.assertTrue(vault_gate.is_ours(self.installed()))
        self.assertIn(inner.resolve().as_posix(), self.installed().read_text(encoding="utf-8"))


class TestUninstall(InstallCase):
    def test_removes_its_own_hook(self):
        self.install()
        self.assertIn("removed", vault_gate.uninstall(self.vault))
        self.assertFalse(self.installed().exists())

    def test_leaves_a_foreign_hook_alone(self):
        self.installed().write_text("mine\n", encoding="utf-8")
        with self.assertRaises(vault_gate.GateError):
            vault_gate.uninstall(self.vault)
        self.assertEqual(self.installed().read_text(encoding="utf-8"), "mine\n")

    def test_nothing_installed_is_not_an_error(self):
        self.assertIn("no gate is installed", vault_gate.uninstall(self.vault))

    def test_a_missing_vault_is_refused(self):
        with self.assertRaises(vault_gate.GateError):
            vault_gate.uninstall(self.root / "absent")

    def test_is_ours_looks_only_at_the_first_lines(self):
        far = self.root / "far-hook"
        far.write_text("\n" * 6 + vault_gate.HOOK_MARK + "\n", encoding="utf-8")
        self.assertFalse(vault_gate.is_ours(far))
        self.assertFalse(vault_gate.is_ours(self.root / "absent-hook"))


class TestCommandLine(InstallCase):
    def main(self, *args):
        def call(argv):
            try:
                return vault_gate.main(argv)
            except SystemExit as stop:
                return stop.code
        return capture(call, [str(a) for a in args])

    def test_install_then_uninstall(self):
        code, out, err = self.main("install", "--vault", self.vault)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("gate: installed", out)
        self.assertTrue(vault_gate.is_ours(self.installed()))
        code, out, _ = self.main("uninstall", "--vault", self.vault)
        self.assertEqual(code, 0)
        self.assertFalse(self.installed().exists())

    def test_a_refused_install_is_exit_two_with_the_reason(self):
        self.installed().write_text("mine\n", encoding="utf-8")
        code, out, err = self.main("install", "--vault", self.vault)
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("gate: "))

    def test_a_bad_profile_is_exit_two(self):
        self.profile_file("profile: strict\nzones: nonsense\n")
        code, _, err = self.main("install", "--vault", self.vault)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("gate: "))

    def test_force_is_passed_on(self):
        self.installed().write_text("mine\n", encoding="utf-8")
        self.assertEqual(self.main("install", "--vault", self.vault, "--force")[0], 0)

    def test_run_passes_its_exit_code_on(self):
        self.stage("notes/Bad Note.md", BAD)
        self.assertEqual(self.main("run", "--vault", self.vault)[0], 1)
        self.git("rm", "-q", "--cached", "notes/Bad Note.md")
        self.assertEqual(self.main("run", "--vault", self.vault)[0], 0)

    def test_a_command_is_required(self):
        code, _, err = self.main()
        self.assertEqual(code, 2)


@unittest.skipUnless(HAS_GIT and HAS_PYTHON, "git and python must be on the path")
class TestCommitsThroughTheHook(InstallCase):
    """Real `git commit` runs, with the installed hook doing the refusing."""

    def commit(self, *args, message="work"):
        return self.git("commit", "-q", "-m", message, *args, check=False)

    def setUp(self):
        super().setUp()
        self.install()

    def test_a_clean_commit_goes_through(self):
        self.stage("notes/Alpha.md", note_text())
        done = self.commit()
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))
        self.assertNotEqual(self.head(), "")

    def test_a_broken_note_is_refused_and_named(self):
        self.stage("notes/Bad Note.md", BAD)
        done = self.commit()
        self.assertNotEqual(done.returncode, 0)
        output = (done.stdout + done.stderr).decode(errors="replace")
        self.assertIn("notes/Bad Note.md", output)
        self.assertIn("commit refused", output)
        self.assertEqual(self.head(), "")

    def test_fixing_the_working_copy_without_staging_does_not_pass(self):
        self.stage("notes/Bad Note.md", BAD)
        self.put("notes/Bad Note.md", note_text())
        self.assertNotEqual(self.commit().returncode, 0)
        self.git("add", "--", "notes/Bad Note.md")
        self.assertEqual(self.commit().returncode, 0)

    def test_commit_only_lints_just_the_named_paths(self):
        self.stage("notes/Good Note.md", note_text())
        self.stage("notes/Bad Note.md", BAD)
        done = self.commit("--only", "--", "notes/Good Note.md")
        self.assertEqual(done.returncode, 0, (done.stdout + done.stderr).decode(errors="replace"))
        tracked = self.git("ls-tree", "-r", "--name-only", "HEAD").stdout.decode().split("\n")
        self.assertIn("notes/Good Note.md", tracked)
        self.assertNotIn("notes/Bad Note.md", tracked)

    def test_commit_only_naming_the_broken_path_is_refused(self):
        self.stage("notes/Good Note.md", note_text())
        self.stage("notes/Bad Note.md", BAD)
        self.assertNotEqual(self.commit("--only", "--", "notes/Bad Note.md").returncode, 0)

    def test_the_profile_turns_the_hook_off_without_a_reinstall(self):
        self.profile_file(GATE_OFF)
        self.stage("notes/Bad Note.md", BAD)
        self.assertEqual(self.commit().returncode, 0)

    def test_a_vault_path_with_a_space_and_an_apostrophe(self):
        tricky = self.root / "my 'vault'"
        tricky.mkdir()
        (tricky / ".vault-kit.yml").write_text(STRICT_FILE, encoding="utf-8")
        vault_gate.install(tricky)
        self.stage("my 'vault'/notes/Bad Note.md", BAD)
        self.assertNotEqual(self.commit().returncode, 0)
        self.git("rm", "-q", "--cached", "my 'vault'/notes/Bad Note.md")
        self.stage("my 'vault'/notes/Alpha.md", note_text())
        done = self.commit()
        self.assertEqual(done.returncode, 0, (done.stdout + done.stderr).decode(errors="replace"))

    def test_a_kit_that_moved_refuses_the_commit(self):
        text = self.installed().read_text(encoding="utf-8").replace(GATE.as_posix(), GATE.as_posix() + ".gone")
        self.installed().write_bytes(text.encode("utf-8"))
        self.stage("notes/Alpha.md", note_text())
        done = self.commit()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("was the kit moved", (done.stdout + done.stderr).decode(errors="replace"))

    @unittest.skipUnless(SH, "sh is not installed")
    def test_no_python_refuses(self):
        env = {k: v for k, v in os.environ.items() if k.upper() != "PATH"}
        env["PATH"] = ""
        done = subprocess.run([SH, str(self.installed())], capture_output=True, env=env, cwd=str(self.root))
        self.assertEqual(done.returncode, 1)
        self.assertIn("no Python 3.9 or later", done.stderr.decode(errors="replace"))

    def test_the_hook_text_runs_the_gate_in_the_vault(self):
        self.assertIn(f"exec \"$PY\" \"$GATE\" run --vault", self.installed().read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
