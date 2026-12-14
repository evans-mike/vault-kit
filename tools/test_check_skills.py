"""Tests for check_skills, and the check run over this kit's own skills.

Run: python -m unittest test_check_skills   (from tools/, or `discover -s tools -p "test_*.py"` from the root)
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import check_skills

GOOD = "---\nname: alpha\ndescription: Use when the user asks for alpha.\n---\n\n# Alpha\n\nRun `<kit>/tools/vault_lint.py`.\n"


class SkillCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.skills = Path(tmp.name) / "skills"
        self.tools = Path(tmp.name) / "tools"
        self.skills.mkdir()
        self.tools.mkdir()
        (self.tools / "vault_lint.py").write_text("", encoding="utf-8")

    def skill(self, name="alpha", text=GOOD, data=None):
        folder = self.skills / name
        folder.mkdir(exist_ok=True)
        (folder / "SKILL.md").write_bytes(data if data is not None else text.encode("utf-8"))

    def problems(self):
        return check_skills.problems(self.skills, self.tools)

    def assertOneProblem(self, needle):
        found = self.problems()
        self.assertEqual(len(found), 1, found)
        self.assertIn(needle, found[0])


class TestCheckSkills(SkillCase):
    def test_a_good_skill_has_no_problems(self):
        self.skill()
        self.assertEqual(self.problems(), [])

    def test_a_folder_without_a_skill_file(self):
        (self.skills / "empty").mkdir()
        self.assertOneProblem("empty: SKILL.md is missing")

    def test_folders_starting_with_dot_or_underscore_are_skipped(self):
        (self.skills / "_drafts").mkdir()
        (self.skills / ".hidden").mkdir()
        self.assertEqual(self.problems(), [])

    def test_no_frontmatter(self):
        self.skill(text="# Alpha\n\nbody\n")
        self.assertOneProblem("no frontmatter")

    def test_unclosed_frontmatter(self):
        self.skill(text="---\nname: alpha\ndescription: Use when x.\n\nbody\n")
        self.assertOneProblem("no frontmatter")

    def test_name_must_match_the_folder(self):
        self.skill(text=GOOD.replace("name: alpha", "name: beta"))
        self.assertOneProblem("frontmatter name is 'beta'")

    def test_missing_name(self):
        self.skill(text=GOOD.replace("name: alpha\n", ""))
        self.assertOneProblem("frontmatter name is None")

    def test_empty_description(self):
        self.skill(text=GOOD.replace("Use when the user asks for alpha.", ""))
        self.assertOneProblem("the description is empty")

    def test_missing_description(self):
        self.skill(text="---\nname: alpha\n---\n\nbody\n")
        self.assertOneProblem("the description is empty")

    def test_description_must_begin_use_when(self):
        self.skill(text=GOOD.replace("Use when the user asks", "Does alpha when the user asks"))
        self.assertOneProblem("must say \"Use when")

    def test_a_description_that_only_starts_with_the_letters_use_is_refused(self):
        self.skill(text=GOOD.replace("Use when the user asks", "Useful when the user asks"))
        self.assertOneProblem("must say \"Use when")

    def test_use_when_may_come_after_a_summary_sentence(self):
        self.skill(text=GOOD.replace("Use when the user asks", "Files notes. Use whenever the user asks"))
        self.assertEqual(self.problems(), [])

    def test_a_folded_description_is_read_as_one_line(self):
        text = "---\nname: alpha\ndescription: >-\n  Files notes. Use when\n  the user asks for alpha.\n---\n\nbody\n"
        self.skill(text=text)
        self.assertEqual(self.problems(), [])
        fields, _ = check_skills.split_frontmatter(text)
        self.assertEqual(fields["description"], "Files notes. Use when the user asks for alpha.")

    def test_a_literal_description_keeps_its_lines(self):
        fields, _ = check_skills.split_frontmatter("---\nname: a\ndescription: |\n  one\n  two\nother: x\n---\nbody")
        self.assertEqual(fields["description"], "one\ntwo")
        self.assertEqual(fields["other"], "x")

    def test_a_blank_line_inside_a_block_description_does_not_end_it(self):
        fields, _ = check_skills.split_frontmatter("---\nname: a\ndescription: |\n  one\n\n  two\nother: x\n---\nbody")
        self.assertEqual(fields["description"], "one\ntwo")
        self.assertEqual(fields["other"], "x")

    def test_a_folded_description_without_use_when_is_refused(self):
        self.skill(text="---\nname: alpha\ndescription: >-\n  Files notes\n  for the user.\n---\n\nbody\n")
        self.assertOneProblem("must say \"Use when")

    def test_a_block_description_ends_at_the_next_key(self):
        fields, _ = check_skills.split_frontmatter("---\nname: a\ndescription: >\n  Use when x.\nnext: y\n---\nbody")
        self.assertEqual((fields["description"], fields["next"]), ("Use when x.", "y"))

    def test_a_tool_named_in_the_description_is_checked_too(self):
        self.skill(text=GOOD.replace("for alpha.", "for alpha (see <kit>/tools/vault_nope.py)."))
        self.assertOneProblem("vault_nope.py")

    def test_indented_lines_in_the_frontmatter_are_not_fields(self):
        self.skill(text=GOOD.replace("---\n\n# Alpha", "metadata:\n  name: beta\n---\n\n# Alpha"))
        self.assertEqual(self.problems(), [])

    def test_a_size_limit(self):
        self.skill(text=GOOD + "x" * check_skills.MAX_BYTES)
        self.assertOneProblem("over the 12000 limit")

    def test_exactly_the_limit_is_allowed(self):
        body = GOOD + "x" * (check_skills.MAX_BYTES - len(GOOD.encode("utf-8")))
        self.assertEqual(len(body.encode("utf-8")), check_skills.MAX_BYTES)
        self.skill(text=body)
        self.assertEqual(self.problems(), [])

    def test_absolute_paths_are_refused(self):
        for bad in ("C:\\Users\\x\\vault", "C:/Users/x/vault", "see /Users/someone/notes", "in /home/me/vault"):
            with self.subTest(bad=bad):
                self.skill(text=GOOD + f"\nVault at {bad}.\n")
                self.assertOneProblem("line 10 holds an absolute path")

    def test_ordinary_text_is_not_an_absolute_path(self):
        self.skill(text=GOOD + "\nUse the a:b format, a URL like https://example.org/x, and the folder `notes/`.\n")
        self.assertEqual(self.problems(), [])

    def test_a_tool_that_does_not_exist(self):
        self.skill(text=GOOD + "\nThen run `<kit>/tools/vault_missing.py`.\n")
        self.assertOneProblem("refers to <kit>/tools/vault_missing.py, which is not in tools/")

    def test_a_tool_reference_is_reported_once(self):
        self.skill(text=GOOD + "\n`<kit>/tools/gone.py` and `<kit>/tools/gone.py`.\n")
        self.assertOneProblem("gone.py")

    def test_problems_are_found_in_every_skill(self):
        self.skill("alpha")
        self.skill("beta", text="# no frontmatter\n")
        self.skill("gamma", text=GOOD.replace("name: alpha", "name: gamma") + "\n`<kit>/tools/nope.py`\n")
        found = self.problems()
        self.assertEqual([line.split(":")[0] for line in found], ["beta", "gamma"])

    def test_frontmatter_values_keep_their_colons(self):
        fields, _ = check_skills.split_frontmatter("---\nname: a\ndescription: Use when x: y.\n---\nbody")
        self.assertEqual(fields["description"], "Use when x: y.")

    def test_a_lone_marker_is_not_frontmatter(self):
        self.assertEqual(check_skills.split_frontmatter("---"), (None, "---"))


class TestCommandLine(SkillCase):
    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_skills.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_clean_run(self):
        self.skill()
        code, out, _ = self.main("--skills", self.skills, "--tools", self.tools)
        self.assertEqual((code, out), (0, "skills: 1 checked, 0 problems\n"))

    def test_problem_run(self):
        self.skill(text="# no frontmatter\n")
        code, out, _ = self.main("--skills", self.skills, "--tools", self.tools)
        self.assertEqual(code, 1)
        self.assertIn("alpha: no frontmatter", out)
        self.assertTrue(out.endswith("skills: 1 checked, 1 problems\n"))

    def test_missing_folder(self):
        code, out, err = self.main("--skills", self.skills / "absent")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("does not exist", err)


class TestThisKitsSkills(unittest.TestCase):
    def test_every_skill_in_the_kit_passes(self):
        self.assertEqual(check_skills.problems(), [])

    def test_the_kit_has_skills(self):
        self.assertTrue(any(p.is_dir() for p in check_skills.SKILLS.iterdir()))


if __name__ == "__main__":
    unittest.main()
