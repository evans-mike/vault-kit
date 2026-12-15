"""Tests for vault_lint.py: the profile-driven frontmatter lint.

Every test builds its own vault in a temporary folder, so none needs a private file or a real vault.
Fake secrets are assembled from parts at run time, so this file never holds one whole.

Run: python -m unittest discover -s tools -p "test_*.py"
"""
import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import vault_lint
import vault_profile
import vault_sensitive
from vault_lint import ERROR, WARN

TODAY = date(2026, 12, 14)
LINT = Path(vault_lint.__file__).resolve()
NO_ALLOW = (set(), set())
HAS_GIT = shutil.which("git") is not None

STRICT = vault_profile.parse_profile(
    "profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n"
    "  topics: topics\n  systems: systems\n  sop: sop\n")
LIGHT = vault_profile.parse_profile(
    "profile: light\nzones:\n  inbox: Inbox\n  notes: Reference\n  someday: Someday\n  archive: Archive\n")
STRICT_DATED = vault_profile.parse_profile(
    "profile: strict\nnames: date-title\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n")


# Run in a child process by TestPerformance.assert_fast: times `eval(argv[2])` for each case bound to DATA.
CHILD = (
    "import json, sys, time\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import vault_lint, vault_sensitive\n"
    "cases = json.load(sys.stdin)\n"
    "out = {}\n"
    "for label, DATA in cases.items():\n"
    "    start = time.perf_counter()\n"
    "    eval(sys.argv[2])\n"
    "    out[label] = time.perf_counter() - start\n"
    "print(json.dumps(out))\n"
)


def note_text(type="note", summary="A short summary.", created="2026-12-01", extra="", body="- a fact\n"):
    return f"---\ntype: {type}\nsummary: {summary}\ncreated: {created}\n{extra}---\n\n{body}"


def b64(text):
    return base64.b64encode(text.encode()).decode()


# One sample per rule in vault_sensitive, assembled from parts so this file never holds a whole one.
# A list of pairs, not a dict literal: a quoted key ending in `-key` or `-secret` followed by a colon
# and a quoted value would itself look like a keyword assignment to the scanner.
SAMPLES = dict([
    ("jwt", "eyJhbGciOiJIUzI1" + "." + "eyJzdWIiOiIxMjM0NTY" + "." + "SflKxwRJSMeKKF2QT4f"),
    ("bearer", "Bearer " + "abcdefghij1234567890klmnop"),
    ("basic-auth", "Authorization: Basic " + b64("someuser:somepass-12345")),
    ("private-key", "-----BEGIN RSA " + "PRIVATE KEY-----"),
    ("conn-secret", "Account" + "Key=" + "abcdEFGH0123" * 4),
    ("sas-sig", "https://store.example.org/c?sv=1&sig=" + "abcdefghij0123456789ABCD%2Fxyz"),
    ("databricks-pat", "dapi" + "0123456789abcdef" * 2),
    ("ado-pat", "pa" + "t: " + "abcdefghij234567" * 3 + "abcd"),
    ("github-token", "ghp_" + "a1B2c3D4e5" * 4),
    ("slack-token", "xox" + "b-1234567890-abcdefghij"),
    ("stripe-key", "sk_" + "live_" + "A1b2C3d4E5f6G7h8I9"),
    ("google-api-key", "AIza" + ("Ab1_" * 9)[:35]),
    ("aws-key", "AKIA" + "ABCDEFGHIJKLMNOP"),
    ("aad-secret", "abc8Q~" + "A" * 33),
    ("ssn", "123-45-" + "6789"),
    ("card", "card " + " ".join(["4111", "1111", "1111", "1111"])),
    ("email", "jane.doe" + "@" + "corp-mail.test"),
])


class VaultCase(unittest.TestCase):
    """A temporary vault with helpers to fill it and lint it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, rel, text="", data=None):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if data is not None else text.encode("utf-8"))
        return path

    def lint(self, profile=STRICT, today=TODAY, allow=NO_ALLOW):
        return vault_lint.lint_vault(self.root, profile, today, allow)

    def found(self, result, level, rel, needle):
        return any(f.level == level and f.rel == rel and needle in f.message for f in result.findings)

    def assertFinding(self, result, level, rel, needle):
        self.assertTrue(self.found(result, level, rel, needle),
                        f"no {level} on {rel} with {needle!r}; got {[tuple(f) for f in result.findings]}")

    def assertNoFinding(self, result, rel, needle=""):
        hits = [f for f in result.findings if f.rel == rel and needle in f.message]
        self.assertEqual(hits, [], f"unexpected findings on {rel}")

    def assertClean(self, result):
        self.assertEqual(result.findings, [], [tuple(f) for f in result.findings])


def fm(block):
    """Parses frontmatter text (the lines between the `---` fences) and returns (meta, issues, quoted)."""
    return vault_lint.parse_frontmatter(block.split("\n"))


class TestFrontmatterParsing(unittest.TestCase):
    def test_inline_list_with_quoted_items(self):
        meta, issues, _ = fm('topics: [a, "b c", \'d\']')
        self.assertEqual(meta["topics"], ["a", "b c", "d"])
        self.assertEqual(issues, [])

    def test_block_list_as_obsidian_writes_it(self):
        meta, issues, _ = fm("topics:\n  - a\n  - b c\ntype: note")
        self.assertEqual((meta["topics"], meta["type"], issues), (["a", "b c"], "note", []))

    def test_block_list_without_indent(self):
        meta, issues, _ = fm("topics:\n- a\n- b")
        self.assertEqual((meta["topics"], issues), (["a", "b"], []))

    def test_comment_after_a_plain_value_is_dropped(self):
        self.assertEqual(fm("type: note   # note | meeting")[0]["type"], "note")

    def test_quoted_value_keeps_its_hash(self):
        meta, issues, quoted = fm('summary: "Issue #5 is open"')
        self.assertEqual((meta["summary"], issues, quoted), ("Issue #5 is open", [], {"summary"}))

    def test_inline_list_followed_by_a_comment_with_brackets(self):
        meta, issues, _ = fm("keys: [a, b] # see [x]")
        self.assertEqual((meta["keys"], issues), (["a", "b"], []))

    def test_empty_value_followed_by_another_key_is_empty_text(self):
        meta, issues, _ = fm("summary:\ntype: note")
        self.assertEqual((meta["summary"], meta["type"], issues), ("", "note", []))

    def test_apostrophe_inside_single_quotes_is_an_error(self):
        _, issues, _ = fm("summary: 'It's a note'")
        self.assertEqual(len(issues), 1)
        self.assertIn("text after its closing quote", issues[0])

    def test_double_quotes_inside_double_quotes_are_an_error(self):
        _, issues, _ = fm('summary: "He said "hi" ok"')
        self.assertIn("text after its closing quote", issues[0])

    def test_two_quoted_values_in_a_row_are_an_error(self):
        _, issues, _ = fm('summary: "a" "b"')
        self.assertIn("text after its closing quote", issues[0])

    def test_an_unclosed_quote_is_an_error(self):
        for block in ('summary: "never closed', "summary: 'never closed", 'summary: "ends with a slash\\"'):
            with self.subTest(block=block):
                _, issues, _ = fm(block)
                self.assertIn("no closing quote", issues[0])

    def test_properly_escaped_and_doubled_quotes_pass(self):
        meta, issues, _ = fm('summary: "He said \\"hi\\" ok"\nkeys: [\'it\'\'s\']')
        self.assertEqual(issues, [])
        self.assertEqual(meta["summary"], 'He said "hi" ok')
        self.assertEqual(meta["keys"], ["it's"])

    def test_single_quotes_may_hold_double_quotes(self):
        meta, issues, _ = fm("summary: 'He said \"hi\" ok'")
        self.assertEqual((meta["summary"], issues), ('He said "hi" ok', []))

    def test_an_apostrophe_in_a_plain_value_is_fine(self):
        self.assertEqual(fm("summary: It's a note")[1], [])

    def test_a_comment_may_follow_a_closed_quote_but_text_may_not(self):
        self.assertEqual(fm('summary: "ok"  # fine')[1], [])
        self.assertNotEqual(fm('summary: "ok" no')[1], [])
        self.assertNotEqual(fm('summary: "ok"#glued')[1], [])

    def test_a_backslash_in_double_quotes_is_an_error_but_not_in_single(self):
        self.assertIn("backslash", fm('summary: "C:\\data"')[1][0])
        self.assertEqual(fm("summary: 'C:\\data'")[1], [])
        self.assertEqual(fm('summary: "C:\\\\data"')[1], [])

    def test_escapes_in_double_quotes_are_decoded(self):
        meta, issues, _ = fm('summary: "a\\tb\\x41\\u00e9"')
        self.assertEqual((meta["summary"], issues), ("a\tbAé", []))
        self.assertIn("backslash", fm('summary: "bad \\xZZ"')[1][0])
        self.assertIn("backslash", fm('summary: "bad \\q"')[1][0])

    def test_a_repeated_key_is_an_error_and_keeps_the_first_value(self):
        meta, issues, _ = fm("type: note\nsummary: one\ntype: meeting")
        self.assertEqual(meta["type"], "note")
        self.assertEqual(len(issues), 1)
        self.assertIn("duplicate key `type` (first on line 2)", issues[0])

    def test_unquoted_colon_and_space_is_an_error_but_a_url_is_not(self):
        self.assertIn("colon and space", fm("summary: Rule: check twice")[1][0])
        self.assertIn("colon and space", fm("summary: Steps:")[1][0])
        self.assertEqual(fm('summary: "Rule: check twice"')[1], [])
        self.assertEqual(fm("summary: See https://example.org/a for it")[1], [])

    def test_a_value_that_starts_with_syntax_is_an_error(self):
        for first in "{@`%*&!|>":
            with self.subTest(first=first):
                self.assertIn("quote the value", fm(f"summary: {first}x")[1][0])
        self.assertIn("quote the value", fm("summary: - x")[1][0])

    def test_unclosed_and_trailing_flow_lists_are_errors(self):
        for block in ("topics: [a, b", "topics: [a] b", "topics: [a,,b]", "topics: [a, b # c]"):
            with self.subTest(block=block):
                self.assertNotEqual(fm(block)[1], [])

    def test_block_list_items_must_share_one_indent_and_blank_items_are_dropped(self):
        self.assertIn("indented differently", fm("topics:\n  - a\n- b")[1][0])
        meta, issues, _ = fm("topics:\n  - a\n  -\n  - b")
        self.assertEqual((meta["topics"], issues), (["a", "b"], []))

    def test_values_that_cannot_start_a_plain_scalar_are_errors(self):
        for value in (",", "]", "}", "-", "?"):
            with self.subTest(value=value):
                self.assertNotEqual(fm(f"summary: {value}")[1], [])
        for item in ("[a, }b]", "[a, :b]", "[a, - b]", "[a, @b]"):
            with self.subTest(item=item):
                self.assertNotEqual(fm(f"topics: {item}")[1], [])

    def test_a_trailing_comma_in_a_list_is_allowed(self):
        self.assertEqual(fm("topics: [a, b,]")[0]["topics"], ["a", "b"])

    def test_a_nested_list_is_an_error_inline_and_in_a_block(self):
        self.assertIn("nested list", fm("related: [[Some Note]]")[1][0])
        self.assertIn("nested list", fm("related:\n  - [[Some Note]]")[1][0])
        self.assertIn("itself a list", fm("related:\n  - [a, b]")[1][0])

    def test_an_indented_continuation_line_is_an_error(self):
        _, issues, _ = fm("summary: starts here\n  and carries on")
        self.assertIn("`summary` continues on this indented line", issues[0])

    def test_a_line_that_is_not_key_value_is_an_error(self):
        self.assertIn("not a `key: value` line", fm("just some words")[1][0])
        self.assertIn("not a `key: value` line", fm("a:b")[1][0])
        for line in ("[x]: y", "a/b: c", '"quoted": y', "-x: y"):
            with self.subTest(line=line):
                self.assertIn("not a `key: value` line", fm(line)[1][0])

    def test_fences_may_carry_trailing_spaces_and_the_frontmatter_is_still_found(self):
        has, lines, body, number, problem = vault_lint._split("---  \ntype: note\n--- \nbody\n")
        self.assertEqual((has, lines, body, number, problem), (True, ["type: note"], "body\n", 4, None))

    def test_a_list_item_with_no_key_and_a_tab_indent_are_errors(self):
        self.assertIn("no key above it", fm("- orphan")[1][0])
        self.assertIn("tab", fm("topics:\n\t- a")[1][0])

    def test_issue_messages_carry_the_file_line_number(self):
        _, issues, _ = vault_lint.parse_frontmatter(["type: note", "summary: Rule: x"], first_line=2)
        self.assertTrue(issues[0].startswith("line 3:"))


try:
    import yaml
except ImportError:  # optional: the lint never imports it; this check is skipped without it
    yaml = None


@unittest.skipIf(yaml is None, "PyYAML is not installed (only this cross-check uses it)")
class TestAgreesWithPyYaml(unittest.TestCase):
    """The reader flags a value exactly when PyYAML would refuse it, for realistic frontmatter values."""

    REJECTED = [
        "'Sam's note'", '"He said "hi" ok"', '"a" "b"', '"never closed', "'never closed", "Rule: always check twice",
        "Steps:", "@mention", "%percent", "*star", "`code` first", "- dash", "[a, b", "[a] b", "[[Link]] first",
        '"C:\\data"', "'it's' fine", '"Fix: a" and "b"',
    ]
    ACCEPTED = [
        "It's a note", "'It''s a note'", '"Rule: always check twice"', "See https://example.org/a for it", "100% done",
        "Fix [bug] now", "Value # trailing comment", '"quoted" # comment', "'single' # c", 'He said "hi" ok',
        "[a, b]  # c", "[a, 'b c']", "[]", "plain", '"He said \\"hi\\" ok"', "'He said \"hi\"'", "C:\\data",
        "Mixed 'single' and \"double\" inside", "a - b", "Q1 close (draft)",
    ]

    def yaml_rejects(self, block):
        try:
            return not isinstance(yaml.safe_load(block), dict)
        except yaml.YAMLError:
            return True

    def test_every_sample_gets_the_same_verdict_as_pyyaml(self):
        for expected, samples in ((True, self.REJECTED), (False, self.ACCEPTED)):
            for sample in samples:
                block = "summary: " + sample
                with self.subTest(sample=sample):
                    self.assertEqual(self.yaml_rejects(block), expected, "the sample list is wrong")
                    self.assertEqual(bool(fm(block)[1]), expected)

    def test_block_lists_and_comments_also_agree(self):
        for block, expected in (("topics:\n  - a\n  - b c\ntype: note", False), ("topics:\n- a\n- b", False),
                                ("keys: [a, b] # see [x]\ntype: note", False), ("keys: [a, b # c]", True),
                                ("topics:\n  - 'a: b'", False), ("related:\n  - [[Some Note]]", False)):
            with self.subTest(block=block):
                self.assertEqual(self.yaml_rejects(block), expected)
                if "[[" not in block:  # YAML reads [[x]] as a nested list; the lint rejects it on purpose
                    self.assertEqual(bool(fm(block)[1]), expected)


class TestLoadNotes(VaultCase):
    def test_a_note_carries_path_zone_stem_meta_and_body(self):
        path = self.put("notes/A Fact.md", note_text(extra="keys: [x]\n", body="Hello [[B]].\n"))
        (note,) = vault_lint.load_notes(self.root, STRICT)
        self.assertEqual(note.path, path)
        self.assertEqual((note.rel, note.zone, note.stem), ("notes/A Fact.md", "notes", "A Fact"))
        self.assertEqual(note.meta, {"type": "note", "summary": "A short summary.", "created": "2026-12-01",
                                     "keys": ["x"]})
        self.assertEqual(note.body, "\nHello [[B]].\n")
        self.assertEqual(note.kind, "note")
        self.assertTrue(note.has_frontmatter)

    def test_zone_is_the_role_not_the_folder_name(self):
        self.put("Reference/A.md", note_text())
        self.put("Someday/B.md", note_text())
        zones = {n.stem: n.zone for n in vault_lint.load_notes(self.root, LIGHT)}
        self.assertEqual(zones, {"A": "notes", "B": "someday"})

    def test_notes_come_back_sorted_by_path(self):
        for name in ("notes/B.md", "inbox/Z.md", "archive/A.md", "notes/A.md"):
            self.put(name, note_text())
        rels = [n.rel for n in vault_lint.load_notes(self.root, STRICT)]
        self.assertEqual(rels, sorted(rels))

    def test_one_level_of_subfolder_is_read_and_deeper_is_warned_not_read(self):
        self.put("notes/topic/A.md", note_text())
        self.put("notes/topic/deeper/B.md", note_text())
        self.assertEqual([n.rel for n in vault_lint.load_notes(self.root, STRICT)], ["notes/topic/A.md"])
        self.assertFinding(self.lint(), WARN, "notes/topic/deeper", "more than one level")

    def test_dot_and_underscore_folders_other_zones_and_other_files_are_ignored(self):
        self.put("notes/_drafts/A.md", "no frontmatter")
        self.put("notes/.hidden/B.md", "no frontmatter")
        self.put("notes/C.txt", "x")
        self.put("notes/.D.md", "x")
        self.put("_templates/note.md", "{{title}}")
        self.put("shorts/E.md", "no frontmatter")
        self.put("topics/F.md", "no frontmatter")
        self.assertEqual(vault_lint.load_notes(self.root, vault_profile.parse_profile(
            "profile: strict\nzones:\n  notes: notes\n")), [])

    def test_a_zone_that_is_off_or_missing_is_skipped(self):
        self.put("sop/A.md", note_text(type="sop"))
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\n  sop: null\n")
        self.assertEqual(vault_lint.load_notes(self.root, profile), [])
        self.assertEqual(vault_lint.load_notes(self.root, STRICT)[0].zone, "sop")

    def test_the_guidance_zone_is_never_loaded(self):
        self.put("guidance/Doc/Doc.md", "---\ntype: proposal\n---\n")
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\n  guidance: guidance\n")
        self.assertEqual(vault_lint.load_notes(self.root, profile), [])

    def test_bom_and_crlf_are_tolerated(self):
        self.put("notes/A.md", data=b"\xef\xbb\xbf" + note_text(body="x [[A]]\n").replace("\n", "\r\n").encode())
        (note,) = vault_lint.load_notes(self.root, STRICT)
        self.assertEqual(note.meta["type"], "note")
        self.assertNotIn("\r", note.text)
        self.assertFalse(note.text.startswith("\ufeff"))
        self.assertClean(self.lint())

    def test_a_non_utf8_file_is_flagged_and_still_read(self):
        self.put("notes/A.md", data=note_text(body="caf\xe9\n").encode("latin-1"))
        (note,) = vault_lint.load_notes(self.root, STRICT)
        self.assertIn("not valid UTF-8", note.decode_error)
        self.assertEqual(note.meta["type"], "note")

    def test_a_body_line_number_points_at_the_first_body_line(self):
        self.put("notes/A.md", note_text())
        (note,) = vault_lint.load_notes(self.root, STRICT)
        self.assertEqual(note.text.split("\n")[note.body_line - 1], "")
        self.assertEqual(note.text.split("\n")[note.body_line], "- a fact")


class TestRequiredFieldsAndProfiles(VaultCase):
    def test_a_valid_note_has_no_findings(self):
        self.put("notes/A Fact.md", note_text())
        self.assertClean(self.lint())

    def test_strict_requires_type_summary_and_created(self):
        self.put("notes/A.md", "---\ntype: note\n---\nx\n")
        self.put("notes/B.md", "---\nsummary: s\ncreated: 2026-12-01\n---\nx\n")
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "missing `summary`")
        self.assertFinding(result, ERROR, "notes/A.md", "missing `created`")
        self.assertFinding(result, ERROR, "notes/B.md", "missing `type`")

    def test_light_does_not_require_a_summary(self):
        self.put("Reference/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nx\n")
        self.assertClean(self.lint(LIGHT))
        self.put("notes/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nx\n")
        self.assertFinding(self.lint(STRICT), ERROR, "notes/A.md", "missing `summary`")

    def test_light_still_requires_type_and_created(self):
        self.put("Reference/A.md", "---\nsummary: s\n---\nx\n")
        result = self.lint(LIGHT)
        self.assertFinding(result, ERROR, "Reference/A.md", "missing `type`")
        self.assertFinding(result, ERROR, "Reference/A.md", "missing `created`")

    def test_light_still_checks_summary_length_when_present(self):
        self.put("Reference/A.md", note_text(summary="x" * 201))
        self.assertFinding(self.lint(LIGHT), ERROR, "Reference/A.md", "longer than 200")

    def test_an_empty_value_counts_as_missing(self):
        self.put("notes/A.md", note_text(summary=""))
        self.put("notes/B.md", note_text(extra="topics: []\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "missing `summary`")
        self.assertNoFinding(result, "notes/B.md")

    def test_extra_required_fields_from_the_profile_are_enforced(self):
        profile = vault_profile.parse_profile(
            "profile: strict\nzones:\n  notes: notes\nfields:\n  required: [type, summary, created, keys]\n")
        self.put("notes/A.md", note_text())
        self.put("notes/B.md", note_text(extra="keys: [x]\n"))
        result = self.lint(profile)
        self.assertFinding(result, ERROR, "notes/A.md", "missing `keys`")
        self.assertNoFinding(result, "notes/B.md")

    def test_no_frontmatter_is_an_error_in_notes_and_a_warning_in_the_inbox(self):
        self.put("notes/A.md", "just text\n")
        self.put("inbox/scribble.md", "just a thought\n")
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "no frontmatter")
        self.assertFinding(result, WARN, "inbox/scribble.md", "no frontmatter")

    def test_unclosed_frontmatter_is_reported_once(self):
        self.put("notes/A.md", "---\ntype: note\nno end\n")
        result = self.lint()
        self.assertEqual([f.message for f in result.findings], ["frontmatter is not closed (no second `---` line)"])

    def test_an_empty_frontmatter_block_reports_the_missing_fields(self):
        self.put("notes/A.md", "---\n---\nbody\n")
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "missing `type`")

    def test_a_horizontal_rule_is_not_frontmatter(self):
        self.put("inbox/A.md", "----\ntext\n")
        self.assertFinding(self.lint(), WARN, "inbox/A.md", "no frontmatter")

    def test_a_list_valued_single_field_is_one_finding_not_a_crash(self):
        self.put("notes/A.md", note_text(type="[note, meeting]"))
        self.put("notes/B.md", "---\ntype:\n- note\n- meeting\nsummary: s\ncreated: 2026-12-01\n---\nx\n")
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "`type` must be a single value")
        self.assertFinding(result, ERROR, "notes/B.md", "`type` must be a single value")

    def test_an_extra_required_field_must_also_be_a_single_value(self):
        profile = vault_profile.parse_profile(
            "profile: strict\nzones:\n  notes: notes\nfields:\n  required: [type, summary, created, owner]\n")
        self.put("notes/A.md", note_text(extra="owner: [a, b]\n"))
        self.put("notes/B.md", note_text(extra="owner: someone\n"))
        result = self.lint(profile)
        self.assertFinding(result, ERROR, "notes/A.md", "`owner` must be a single value")
        self.assertNoFinding(result, "notes/B.md")

    def test_list_fields_written_as_text_are_flagged_once_each(self):
        self.put("notes/A.md", note_text(extra="topics: qlik\nrelated: some-note\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "`topics` must be a list")
        self.assertFinding(result, ERROR, "notes/A.md", "`related` must be a list")
        self.assertEqual(len(result.findings), 2)

    def test_list_fields_given_as_lists_are_accepted(self):
        self.put("notes/A.md", note_text(extra="topics: [qlik, oracle]\nkeys: [ABC-1]\nrepos: [one]\n"))
        self.assertClean(self.lint())

    def test_frontmatter_parse_issues_are_reported_with_their_line(self):
        self.put("notes/A.md", note_text(summary="Rule: always check twice"))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "frontmatter line 3: `summary` has an unquoted colon")

    def test_a_repeated_key_is_an_error(self):
        self.put("notes/A.md", note_text(extra="type: meeting\n"))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "duplicate key `type`")


class TestSummaryAndDates(VaultCase):
    def test_summary_of_exactly_200_characters_passes_and_201_fails(self):
        self.put("notes/A.md", note_text(summary="x" * 200))
        self.put("notes/B.md", note_text(summary="x" * 201))
        result = self.lint()
        self.assertNoFinding(result, "notes/A.md")
        self.assertFinding(result, ERROR, "notes/B.md", "longer than 200 characters (201)")

    def test_a_quoted_summary_is_measured_without_its_quotes(self):
        self.put("notes/A.md", note_text(summary='"' + "x" * 200 + '"'))
        self.assertClean(self.lint())

    def test_realistic_quote_mistakes_in_a_summary_are_errors(self):
        samples = ["'Mike's note'".replace("Mike", "Sam"), '"He said "hi" ok"', '"a" "b"', "'unclosed"]
        for index, sample in enumerate(samples):
            with self.subTest(sample=sample):
                self.put(f"notes/Case {index}.md", note_text(summary=sample))
                self.assertTrue([f for f in self.lint().findings if f.rel == f"notes/Case {index}.md"
                                 and f.level == ERROR])

    def test_a_double_quote_in_an_unquoted_summary_is_an_error(self):
        self.put("notes/A.md", note_text(summary='He said "hi" ok'))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "double quote outside quotes")

    def test_properly_quoted_summaries_with_inner_quotes_pass(self):
        self.put("notes/A.md", note_text(summary='"He said \\"hi\\" ok"'))
        self.put("notes/B.md", note_text(summary="'He said \"hi\" ok'"))
        self.put("notes/C.md", note_text(summary='"Rule: check twice"'))
        self.assertClean(self.lint())

    def test_an_apostrophe_in_a_plain_summary_is_fine(self):
        self.put("notes/A.md", note_text(summary="It's a plain note"))
        self.assertClean(self.lint())

    def test_a_summary_must_be_one_line(self):
        self.put("notes/A.md", "---\ntype: note\nsummary: first line\n  second line\ncreated: 2026-12-01\n---\nx\n")
        self.put("notes/B.md", note_text(summary='"first\\nsecond"'))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "continues on this indented line")
        self.assertFinding(result, ERROR, "notes/B.md", "`summary` must be one line")

    def test_created_must_be_a_real_iso_date(self):
        for index, bad in enumerate(("yesterday", "2026-13-45", "2026-1-5", "12/01/2026", "2026-02-30")):
            with self.subTest(created=bad):
                self.put(f"notes/Case {index}.md", note_text(created=bad))
                self.assertFinding(self.lint(), ERROR, f"notes/Case {index}.md", "`created` is not a YYYY-MM-DD date")

    def test_other_date_fields_are_checked_too(self):
        for index, field in enumerate(("verified", "fact_checked", "review_on")):
            with self.subTest(field=field):
                self.put(f"notes/Case {index}.md", note_text(extra=f"{field}: soon\n"))
                self.assertFinding(self.lint(), ERROR, f"notes/Case {index}.md", f"`{field}` is not a YYYY-MM-DD date")

    def test_valid_dates_in_every_date_field_pass(self):
        self.put("notes/A.md", note_text(extra="review_on: 2027-02-01\nfact_checked: 2026-12-01\n"))
        self.assertClean(self.lint())

    def test_a_blank_optional_date_is_not_an_error(self):
        self.put("notes/A.md", note_text(extra="verified:\nreview_on:\n"))
        self.assertClean(self.lint())

    def test_valid_date_helper(self):
        self.assertTrue(vault_lint.valid_date("2024-02-29"))
        for bad in ("2023-02-29", "2026-1-01", "", "2026-12-01 ", "20261201", "٢٠٢٦-١٢-٠١"):
            with self.subTest(bad=bad):
                self.assertFalse(vault_lint.valid_date(bad))


class TestTypeAndZone(VaultCase):
    def test_each_zone_takes_its_own_types(self):
        cases = {"notes/A.md": "meeting", "notes/B.md": "source", "topics/C.md": "topic",
                 "systems/D.md": "system", "sop/E.md": "sop", "inbox/F.md": "sop", "archive/G.md": "system"}
        for rel, kind in cases.items():
            self.put(rel, note_text(type=kind))
        self.assertClean(self.lint())

    def test_a_type_in_the_wrong_zone_is_an_error_naming_the_folder(self):
        for index, (zone, kind) in enumerate((("notes", "system"), ("topics", "note"), ("systems", "sop"),
                                              ("sop", "note"))):
            with self.subTest(zone=zone, kind=kind):
                rel = f"{zone}/Case {index}.md"
                self.put(rel, note_text(type=kind))
                self.assertFinding(self.lint(), ERROR, rel, f"type `{kind}` does not belong in `{zone}/`")

    def test_the_message_names_the_profiles_folder_not_the_role(self):
        self.put("Reference/A.md", note_text(type="note"))
        self.put("Someday/B.md", note_text(type="meeting"))
        self.assertClean(self.lint(LIGHT))

    def test_a_type_no_enabled_zone_takes_is_unknown_even_in_the_inbox(self):
        self.put("Inbox/A.md", note_text(type="system"))
        self.put("Reference/B.md", note_text(type="system"))
        result = self.lint(LIGHT)
        self.assertFinding(result, WARN, "Inbox/A.md", "is not a note type this profile uses")
        self.assertFinding(result, ERROR, "Reference/B.md", "is not a note type this profile uses")

    def test_a_guidance_type_is_unknown(self):
        self.put("notes/A.md", note_text(type="proposal"))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "type `proposal` is not a note type")

    def test_a_mismatch_in_the_inbox_is_only_a_warning(self):
        self.put("inbox/A.md", note_text(type="bogus"))
        result = self.lint()
        self.assertFinding(result, WARN, "inbox/A.md", "type `bogus`")
        self.assertEqual(result.errors, [])

    def test_known_types_follow_the_enabled_zones(self):
        self.assertEqual(vault_lint.known_types(LIGHT), ("note", "meeting", "source"))
        self.assertEqual(vault_lint.known_types(STRICT),
                         ("note", "meeting", "source", "topic", "system", "sop"))


class TestNames(VaultCase):
    def note(self, stem, zone="notes", profile=STRICT):
        note = vault_lint.Note(path=Path(f"{stem}.md"), rel=f"{zone}/{stem}.md", zone=zone, stem=stem, meta={},
                               body="", text="")
        ctx = vault_lint.Context(profile, TODAY, {}, NO_ALLOW, vault_lint.known_types(profile))
        return [(f.level, f.message) for f in vault_lint._check_name(note, ctx)]

    def test_plain_title_case_names_pass(self):
        for stem in ("Policy Breakdown", "5 Whys Primer", "ABAC Policy Breakdown", "Release Notes 2026"):
            with self.subTest(stem=stem):
                self.assertEqual(self.note(stem), [])

    def test_a_lowercase_name_is_an_error(self):
        self.assertEqual([m for lvl, m in self.note("policy-breakdown") if lvl == ERROR],
                         ["name is not a plain Title Case title, such as `Policy Breakdown`"])

    def test_every_character_that_breaks_a_filename_link_or_list_is_an_error(self):
        for char in ':/\\?*"<>|#[],.^':
            with self.subTest(char=char):
                result = self.note(f"Bad{char}Name")
                self.assertTrue(any(lvl == ERROR and f"`{char}`" in message for lvl, message in result), result)

    def test_doubled_leading_and_trailing_spaces_are_errors(self):
        for stem in ("Two  Spaces", "Trailing ", " Leading"):
            with self.subTest(stem=repr(stem)):
                self.assertTrue(any("doubled, leading or trailing space" in m for _, m in self.note(stem)))

    def test_the_inbox_keeps_its_capture_names(self):
        self.assertEqual(self.note("2026-12-09-a-capture, with: stuff", zone="inbox"), [])

    def test_a_dated_name_needs_names_date_title(self):
        self.assertTrue(any("starts with a date" in m for _, m in self.note("2026-10-01 Stakeholder Meeting")))
        self.assertEqual(self.note("2026-10-01 Stakeholder Meeting", profile=STRICT_DATED), [])

    def test_a_dated_name_needs_a_space_after_the_date_and_a_real_date(self):
        result = self.note("2026-10-01-Stakeholder Meeting", profile=STRICT_DATED)
        self.assertTrue(any("put a space after the date" in m for _, m in result))
        result = self.note("2026-13-45 Stakeholder Meeting", profile=STRICT_DATED)
        self.assertTrue(any("not a real date" in m for _, m in result))

    def test_a_dated_name_still_needs_a_title_after_the_date(self):
        result = self.note("2026-10-01 stakeholder meeting", profile=STRICT_DATED)
        self.assertTrue(any("plain Title Case" in m for _, m in result))

    def test_length_warnings_at_45_characters_and_8_words(self):
        self.assertEqual(self.note("A" * 45), [])
        self.assertEqual(self.note("A" * 46), [(WARN, "name is longer than about 45 characters")])
        self.assertEqual(self.note("One Two Three Four Five Six Seven Eight"), [])
        self.assertEqual(self.note("One Two Three Four Five Six Seven Eight Nine"),
                         [(WARN, "name has more than 8 words")])

    def test_a_dated_name_is_measured_without_its_date(self):
        self.assertEqual(self.note("2026-10-01 " + "A" * 45, profile=STRICT_DATED), [])

    def test_names_are_checked_in_every_filed_zone_including_the_archive(self):
        self.put("archive/lowercase.md", note_text())
        self.put("sop/lowercase too.md", note_text(type="sop"))
        result = self.lint()
        self.assertFinding(result, ERROR, "archive/lowercase.md", "plain Title Case")
        self.assertFinding(result, ERROR, "sop/lowercase too.md", "plain Title Case")

    def test_the_findings_come_through_the_lint(self):
        self.put("notes/Sections v0.1.md", note_text())
        self.assertFinding(self.lint(), ERROR, "notes/Sections v0.1.md", "`.`")


class TestUniqueNames(VaultCase):
    def test_a_stem_used_in_two_zones_is_an_error_on_the_later_path(self):
        self.put("notes/Same.md", note_text())
        self.put("topics/Same.md", note_text(type="topic"))
        result = self.lint()
        self.assertFinding(result, ERROR, "topics/Same.md", "also used by notes/Same.md")
        self.assertNoFinding(result, "notes/Same.md")

    def test_the_comparison_ignores_case(self):
        self.put("notes/Same Name.md", note_text())
        self.put("archive/Same name.md", note_text())
        self.assertFinding(self.lint(), ERROR, "notes/Same Name.md", "also used by archive/Same name.md")

    def test_the_inbox_is_unique_checked_too(self):
        self.put("inbox/Same.md", note_text())
        self.put("notes/Same.md", note_text())
        self.assertFinding(self.lint(), ERROR, "notes/Same.md", "also used by inbox/Same.md")

    def test_a_stem_in_a_subfolder_counts(self):
        self.put("notes/a/Same.md", note_text())
        self.put("notes/b/Same.md", note_text())
        self.assertFinding(self.lint(), ERROR, "notes/b/Same.md", "also used by notes/a/Same.md")

    def test_a_note_may_not_share_a_name_with_a_guidance_document(self):
        self.put("guidance/Shared Name/Shared Name.md", "x")
        self.put("notes/Shared Name.md", note_text())
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\n  guidance: guidance\n")
        self.assertFinding(self.lint(profile), ERROR, "notes/Shared Name.md", "also used by guidance/Shared Name")

    def test_distinct_names_pass(self):
        self.put("notes/One.md", note_text())
        self.put("notes/Two.md", note_text())
        self.assertClean(self.lint())


class TestLinks(VaultCase):
    def targets(self, body):
        return [t for t, _ in vault_lint.link_targets(body)]

    def test_every_link_form_reduces_to_a_stem(self):
        body = ("[[A]] [[B|alias]] [[C#Heading]] [[D^block]] [[E.md]] [[F.MD|x]] [[folder/G]] "
                "[[H\\|escaped]] [[ I ]] [[J#H|x]]")
        self.assertEqual(self.targets(body), list("ABCDEFGHIJ"))

    def test_same_note_heading_links_and_empty_links_name_no_note(self):
        self.assertEqual(self.targets("[[#Heading]] [[]] [[^abc]] [[|x]]"), [])

    def test_file_embeds_are_not_notes(self):
        self.assertEqual(self.targets("![[pic.png]] [[paper.PDF]] [[data.csv]] [[Node.js Notes]] [[v1.2.10]]"),
                         ["Node.js Notes", "v1.2.10"])

    def test_embeds_are_flagged_as_embeds(self):
        self.assertEqual(vault_lint.link_targets("![[A]] and [[B]]"), [("A", True), ("B", False)])

    def test_links_inside_code_are_ignored(self):
        body = ("Write `[[inline]]` like this and ``[[double ` tick]]`` too:\n\n```\n[[fenced]]\n```\n"
                "~~~\n[[tilde]]\n~~~\n````\n[[long]]\n```\nstill code [[more]]\n````\nreal [[kept]]\n")
        self.assertEqual(self.targets(body), ["kept"])

    def test_an_indented_fence_inside_a_list_hides_its_links(self):
        self.assertEqual(self.targets("- item\n    ```\n    [[hidden]]\n    ```\n- [[shown]]\n"), ["shown"])

    def test_an_unclosed_fence_hides_the_rest_of_the_note(self):
        self.assertEqual(self.targets("[[a]]\n```\n[[b]]\n"), ["a"])

    def test_a_triple_backtick_span_on_one_line_is_not_a_fence(self):
        self.assertEqual(self.targets("```[[a]]``` then [[b]]\n[[c]]\n"), ["b", "c"])

    def test_an_unmatched_backtick_run_is_literal(self):
        self.assertEqual(self.targets("a ` stray [[x]] and ``double`` [[y]]"), ["x", "y"])

    def test_unclosed_brackets_do_not_hide_a_later_link(self):
        self.assertEqual(self.targets("[[broken [[good]] [[a]b]] [[last]]"), ["good", "last"])

    def test_links_resolve_in_every_form(self):
        self.put("notes/Other Note.md", note_text())
        body = "[[Other Note|alias]] [[Other Note#Heading]] [[Other Note^abc]] [[Other Note.md]] ![[Other Note]]\n"
        self.put("notes/A.md", note_text(body=body))
        self.assertClean(self.lint())

    def test_a_dangling_link_is_an_error_in_notes_and_a_warning_in_the_inbox(self):
        self.put("notes/A.md", note_text(body="See [[nowhere]].\n"))
        self.put("inbox/b.md", note_text(body="See [[nowhere]].\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "link [[nowhere]] matches no note")
        self.assertFinding(result, WARN, "inbox/b.md", "link [[nowhere]] matches no note")

    def test_a_dangling_embed_is_reported_as_an_embed(self):
        self.put("notes/A.md", note_text(body="![[nowhere]]\n"))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "embed ![[nowhere]] matches no note")

    def test_an_image_embed_is_not_checked(self):
        self.put("notes/A.md", note_text(body="![[diagram.png]] and [[paper.pdf]]\n"))
        self.assertClean(self.lint())

    def test_the_same_dangling_link_twice_is_one_finding(self):
        self.put("notes/A.md", note_text(body="[[nowhere]] and again [[nowhere]]\n"))
        self.assertEqual(len(self.lint().findings), 1)

    def test_a_case_difference_is_an_error_with_a_hint(self):
        self.put("notes/Other Note.md", note_text())
        self.put("notes/A.md", note_text(body="[[other note]]\n"))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "a note named `Other Note` exists")

    def test_a_link_that_is_only_inside_code_is_not_an_error_but_a_real_one_beside_it_is(self):
        self.put("notes/A.md", note_text(body="`[[ghost]]` and [[real ghost]]\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "[[real ghost]]")
        self.assertEqual(len(result.findings), 1)

    def test_links_in_the_frontmatter_are_not_note_links(self):
        self.put("notes/A.md", note_text(summary="'See [[ghost]]'"))
        self.assertClean(self.lint())

    def test_related_entries_must_resolve(self):
        self.put("notes/Other.md", note_text())
        self.put("notes/A.md", note_text(extra="related: [Other, Gone]\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "related `Gone` matches no note")
        self.assertEqual(len(result.findings), 1)

    def test_related_in_the_inbox_is_a_warning(self):
        self.put("inbox/A.md", note_text(extra="related: [Gone]\n"))
        self.assertFinding(self.lint(), WARN, "inbox/A.md", "related `Gone`")

    def test_related_written_as_a_wiki_link_is_a_finding(self):
        self.put("notes/Other.md", note_text())
        self.put("notes/A.md", note_text(extra="related: [[Other]]\n"))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "nested list")

    def test_a_link_to_a_guidance_document_resolves_and_the_zone_is_skipped_with_one_warning(self):
        self.put("guidance/Some Proposal/Some Proposal.md", "no frontmatter at all\n")
        self.put("guidance/Loose Document.md", "no frontmatter\n")
        self.put("notes/A.md", note_text(body="[[Some Proposal]] and [[Loose Document]]\n", extra="related: [Some Proposal]\n"))
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\n  guidance: guidance\n")
        result = self.lint(profile)
        self.assertEqual([(f.level, f.rel) for f in result.findings], [(WARN, "guidance")])
        self.assertIn("linted by `vault_guidance.py`", result.findings[0].message)
        self.assertEqual(len(result.notes), 1)

    def test_a_note_stem_found_only_inside_a_guidance_documents_notes_folder_is_dangling(self):
        self.put("guidance/Doc/Doc.md", "x")
        self.put("guidance/Doc/notes/raw.md", "x")
        self.put("notes/A.md", note_text(body="[[raw]]\n"))
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\n  guidance: guidance\n")
        self.assertFinding(self.lint(profile), ERROR, "notes/A.md", "[[raw]]")


class TestFreshness(VaultCase):
    def put_aged(self, rel, kind, days, field="verified", zone_kind=None):
        stamp = date.fromordinal(TODAY.toordinal() - days).isoformat()
        self.put(rel, note_text(type=kind, extra=f"{field}: {stamp}\n"))

    def test_source_is_stale_after_90_days_and_system_and_sop_after_180(self):
        self.put_aged("notes/Source Old.md", "source", 91)
        self.put_aged("notes/Source Edge.md", "source", 90)
        self.put_aged("systems/System Old.md", "system", 181)
        self.put_aged("systems/System Edge.md", "system", 180)
        self.put_aged("sop/Sop Old.md", "sop", 181)
        self.put_aged("sop/Sop Edge.md", "sop", 180)
        result = self.lint()
        for rel in ("notes/Source Old.md", "systems/System Old.md", "sop/Sop Old.md"):
            self.assertFinding(result, WARN, rel, "`verified` is")
        for rel in ("notes/Source Edge.md", "systems/System Edge.md", "sop/Sop Edge.md"):
            self.assertNoFinding(result, rel)
        self.assertEqual(result.errors, [])

    def test_the_message_states_the_age_and_the_window(self):
        self.put_aged("notes/Source Old.md", "source", 120)
        (finding,) = self.lint().findings
        self.assertEqual(finding.message, "`verified` is 120 days old: a source is checked every 90 days")

    def test_a_note_that_was_never_verified_is_not_flagged(self):
        self.put("notes/A.md", note_text(type="source"))
        self.assertClean(self.lint())

    def test_verified_on_a_type_that_does_not_take_it_is_a_warning(self):
        self.put("notes/A.md", note_text(type="note", extra="verified: 2026-12-01\n"))
        self.put("notes/B.md", note_text(type="meeting", extra="verified: 2026-12-01\n"))
        result = self.lint()
        self.assertFinding(result, WARN, "notes/A.md", "only for source, system and sop")
        self.assertFinding(result, WARN, "notes/B.md", "only for source, system and sop")
        self.assertEqual(result.errors, [])

    def test_fact_checked_is_stale_after_180_days(self):
        self.put_aged("notes/Old.md", "note", 181, field="fact_checked")
        self.put_aged("notes/Edge.md", "note", 180, field="fact_checked")
        result = self.lint()
        self.assertFinding(result, WARN, "notes/Old.md", "`fact_checked` is 181 days old")
        self.assertNoFinding(result, "notes/Edge.md")

    def test_fact_checked_in_a_profile_without_the_fact_check_is_a_warning(self):
        self.put("Reference/A.md", note_text(extra="fact_checked: 2026-12-01\n"))
        self.assertFinding(self.lint(LIGHT), WARN, "Reference/A.md", "does not use the fact check")
        self.put("notes/B.md", note_text(extra="fact_checked: 2026-12-01\n"))
        self.assertNoFinding(self.lint(STRICT), "notes/B.md")

    def test_the_archive_is_not_checked_for_freshness(self):
        self.put_aged("archive/Old.md", "source", 400)
        self.assertClean(self.lint())

    def test_freshness_never_fails_the_run_and_an_invalid_date_does_not_crash_it(self):
        self.put("notes/A.md", note_text(type="source", extra="verified: sometime\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "`verified` is not a YYYY-MM-DD date")
        self.assertFalse([f for f in result.findings if "days old" in f.message])

    def test_today_is_a_parameter_so_results_are_deterministic(self):
        self.put("notes/A.md", note_text(type="source", extra="verified: 2026-09-01\n"))
        self.assertClean(self.lint(today=date(2026, 11, 30)))
        self.assertEqual(len(self.lint(today=date(2026, 12, 1)).findings), 1)
        self.assertEqual(self.lint(today=date(2027, 6, 1)).findings, self.lint(today=date(2027, 6, 1)).findings)

    def test_today_defaults_to_the_real_date(self):
        self.put("notes/A.md", note_text(type="source", extra="verified: 2001-01-01\n"))
        self.assertEqual(len(vault_lint.lint_vault(self.root, STRICT, allow=NO_ALLOW).findings), 1)


class TestSecrets(VaultCase):
    def test_every_rule_in_the_shared_scanner_has_a_sample(self):
        self.assertEqual(set(SAMPLES), set(vault_sensitive.RULE_NAMES))

    def test_each_rule_is_an_error_naming_the_rule_and_line_and_never_the_value(self):
        for rule, sample in SAMPLES.items():
            with self.subTest(rule=rule):
                self.put("notes/A.md", note_text(body=f"First line.\n\nsee {sample}\n"))
                result = self.lint()
                self.assertFinding(result, ERROR, "notes/A.md", f"(rule `{rule}`)")
                self.assertFinding(result, ERROR, "notes/A.md", "line 9:")
                everything = "\n".join(f.line() for f in result.findings)
                self.assertNotIn(sample, everything)
                self.assertNotIn(sample.split()[-1], everything)

    def test_the_frontmatter_is_scanned_too(self):
        token = SAMPLES["databricks-pat"]
        self.put("notes/A.md", note_text(extra=f"keys: [{token}]\n"))
        self.put("notes/B.md", note_text(summary=f"'token {token}'"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "line 5: a Databricks personal access token")
        self.assertFinding(result, ERROR, "notes/B.md", "line 3: a Databricks personal access token")

    def test_a_secret_is_an_error_even_in_the_inbox(self):
        self.put("inbox/leak.md", note_text(body=f"token is {SAMPLES['github-token']}\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "inbox/leak.md", "a GitHub token")

    def test_ordinary_text_is_not_flagged(self):
        body = "ghp is a word. A slug abcdefghij234567abcdefghij234567abcdefghij234567abcd with no keyword.\n"
        self.put("notes/A.md", note_text(body=body))
        self.assertClean(self.lint())

    def test_a_secret_in_a_dangling_link_is_not_echoed(self):
        token = SAMPLES["databricks-pat"]
        self.put("notes/A.md", note_text(body=f"[[{token}]]\n"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "link [[<hidden>]] matches no note")
        self.assertNotIn(token, "\n".join(f.line() for f in result.findings))

    def test_one_finding_per_rule_and_line(self):
        token = SAMPLES["databricks-pat"]
        self.put("notes/A.md", note_text(body=f"{token} {token}\n"))
        self.assertEqual(len([f for f in self.lint().findings if "Databricks" in f.message]), 1)

    def test_a_secret_in_a_file_that_is_not_utf8_is_still_found(self):
        self.put("notes/A.md", data=("caf\xe9 " + SAMPLES["aws-key"] + "\n").encode("latin-1"))
        result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "an AWS access key")
        self.assertFinding(result, ERROR, "notes/A.md", "not valid UTF-8")

    def test_a_garbled_file_gets_only_its_decode_error_not_spurious_link_findings(self):
        self.put("notes/Café.md", note_text())
        self.put("notes/B.md", data=note_text(body="[[Caf\xe9]]\n").encode("latin-1"))
        result = self.lint()
        self.assertEqual([(f.rel, f.message[:24]) for f in result.findings],
                         [("notes/B.md", "file is not valid UTF-8 ")])

    def test_the_allow_file_named_by_the_environment_is_honored(self):
        address = SAMPLES["email"]
        domain = address.split("@")[1]
        self.put("notes/A.md", note_text(body=f"write to {address}\n"))
        self.assertFinding(self.lint(), ERROR, "notes/A.md", "a personal email address")
        allow_file = self.put("allow-env.txt", f"@{domain}\n")
        with mock.patch.dict(os.environ, {"VAULT_KIT_ALLOW": str(allow_file)}):
            allow = vault_lint.load_allow(self.root, STRICT)
        self.assertEqual(self.lint(allow=allow).findings, [])

    def test_the_profiles_own_allowlist_file_is_added(self):
        address = SAMPLES["email"]
        self.put("notes/A.md", note_text(body=f"write to {address}\n"))
        self.put("my-allow.txt", f"{address}\n")
        profile = vault_profile.parse_profile(
            "profile: strict\nallowlist: my-allow.txt\nzones:\n  notes: notes\n")
        empty = self.put("empty-allow.txt", "")
        with mock.patch.dict(os.environ, {"VAULT_KIT_ALLOW": str(empty)}):
            self.assertEqual(vault_lint.lint_vault(self.root, profile, TODAY).findings, [])
            self.assertEqual(len(vault_lint.lint_vault(self.root, STRICT, TODAY).findings), 1)

    def test_a_missing_allow_file_over_blocks_rather_than_passes(self):
        self.put("notes/A.md", note_text(body=f"write to {SAMPLES['email']}\n"))
        with mock.patch.dict(os.environ, {"VAULT_KIT_ALLOW": str(self.root / "missing.txt")}):
            self.assertEqual(len(vault_lint.lint_vault(self.root, STRICT, TODAY).errors), 1)


class TestStructure(VaultCase):
    def test_stray_root_markdown_gets_a_warning_but_known_files_do_not(self):
        for name in ("Stray.md", "index.md", "index-note.md", "README.md", "AGENTS.md", "CLAUDE.md", ".hidden.md"):
            self.put(name, "x\n")
        result = self.lint()
        self.assertEqual([(f.level, f.rel) for f in result.findings], [(WARN, "Stray.md")])

    def test_the_guidance_zone_gets_exactly_one_warning_even_with_no_folder(self):
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\n  guidance: guidance\n")
        self.put("notes/A.md", note_text())
        result = self.lint(profile)
        self.assertEqual(len(result.findings), 1)
        self.assertEqual((result.findings[0].level, result.findings[0].rel), (WARN, "guidance"))

    def test_a_guidance_folder_is_not_linted_when_the_zone_is_off(self):
        self.put("guidance/Doc/Doc.md", "no frontmatter\n")
        self.put("notes/A.md", note_text())
        self.assertClean(self.lint())

    def test_layout_hubs_is_a_warning_not_a_failure(self):
        profile = vault_profile.parse_profile("profile: strict\nlayout: hubs\nzones:\n  notes: notes\n")
        self.put("notes/A.md", note_text())
        result = self.lint(profile)
        self.assertEqual([f.level for f in result.findings], [WARN])
        self.assertIn("hubs", result.findings[0].message)

    def test_a_non_utf8_note_is_an_error_even_in_the_inbox(self):
        self.put("inbox/A.md", data=b"---\ntype: note\n---\ncaf\xe9\n")
        self.assertFinding(self.lint(), ERROR, "inbox/A.md", "file is not valid UTF-8")

    def test_an_unreadable_note_is_an_error_not_a_crash(self):
        self.put("notes/A.md", note_text())
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")):
            result = self.lint()
        self.assertFinding(result, ERROR, "notes/A.md", "file cannot be read")

    def test_lint_vault_can_reuse_notes_that_were_already_read(self):
        self.put("notes/A.md", note_text())
        notes = vault_lint.load_notes(self.root, STRICT)
        self.put("notes/B.md", note_text())
        self.assertEqual(len(vault_lint.lint_vault(self.root, STRICT, TODAY, NO_ALLOW, notes).notes), 1)


class TestFindings(VaultCase):
    def test_findings_sort_errors_first_then_by_path_then_message(self):
        self.put("notes/B.md", note_text(summary=""))
        self.put("notes/A.md", note_text(summary="", created="never"))
        self.put("inbox/C.md", "text only\n")
        self.put("inbox/Aa.md", "text only\n")
        lines = [f.line() for f in self.lint().findings]
        self.assertEqual(lines, [
            "ERROR notes/A.md: `created` is not a YYYY-MM-DD date",
            "ERROR notes/A.md: missing `summary`",
            "ERROR notes/B.md: missing `summary`",
            "WARN inbox/Aa.md: no frontmatter",
            "WARN inbox/C.md: no frontmatter",
        ])

    def test_result_helpers_split_errors_and_warnings(self):
        self.put("notes/A.md", note_text(summary=""))
        self.put("inbox/B.md", "text\n")
        result = self.lint()
        self.assertEqual((len(result.errors), len(result.warnings), len(result.notes)), (1, 1, 2))

    def test_a_checked_in_vault_with_every_zone_is_clean(self):
        self.put("inbox/2026-12-09-a-capture.md", note_text(type="topic"))
        self.put("notes/Plain Note.md", note_text(extra="related: [Topic Hub]\n", body="See [[Topic Hub]].\n"))
        self.put("topics/Topic Hub.md", note_text(type="topic", body="[[Plain Note]]\n"))
        self.put("systems/How It Works.md", note_text(type="system", extra="verified: 2026-12-01\n"))
        self.put("sop/Do The Thing.md", note_text(type="sop", extra="verified: 2026-12-01\n"))
        self.put("archive/Old Idea.md", note_text())
        self.assertClean(self.lint())


# ---- the command line --------------------------------------------------------------------------

def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = vault_lint.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class CliCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.allow = self.root.parent / f"{self.root.name}-allow.txt"
        self.allow.write_text("", encoding="utf-8")
        self.addCleanup(lambda: self.allow.unlink() if self.allow.exists() else None)
        patcher = mock.patch.dict(os.environ, {"VAULT_KIT_ALLOW": str(self.allow)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def profile_file(self, text="profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n"):
        return self.put(".vault-kit.yml", text)

    def subprocess(self, *args, cwd=None):
        done = subprocess.run([sys.executable, str(LINT), *[str(a) for a in args]], capture_output=True,
                              cwd=str(cwd) if cwd else None, env=dict(os.environ))
        return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")


class TestCommandLine(CliCase):
    def test_output_lines_and_summary_line_format(self):
        self.profile_file()
        self.put("notes/A.md", note_text(summary=""))
        self.put("inbox/B.md", "text\n")
        self.put("notes/C.md", note_text())
        code, out, _ = run_main("--vault", self.root, "--today", "2026-12-14")
        self.assertEqual(out.splitlines(), [
            "ERROR notes/A.md: missing `summary`",
            "WARN inbox/B.md: no frontmatter",
            "lint: 3 notes, 1 errors, 1 warnings",
        ])
        self.assertEqual(code, 1)

    def test_a_clean_vault_prints_only_the_summary_and_exits_0(self):
        self.profile_file()
        self.put("notes/A.md", note_text())
        self.assertEqual(run_main("--vault", self.root), (0, "lint: 1 notes, 0 errors, 0 warnings\n", ""))

    def test_an_empty_vault_exits_0(self):
        self.profile_file()
        self.assertEqual(run_main("--vault", self.root)[:2], (0, "lint: 0 notes, 0 errors, 0 warnings\n"))

    def test_warnings_alone_exit_0_and_any_error_exits_1(self):
        self.profile_file()
        self.put("inbox/B.md", "text\n")
        self.assertEqual(run_main("--vault", self.root)[0], 0)
        self.put("notes/A.md", "text\n")
        self.assertEqual(run_main("--vault", self.root)[0], 1)

    def test_a_secret_in_the_output_is_never_printed(self):
        self.profile_file()
        token = SAMPLES["github-token"]
        self.put("notes/A.md", note_text(body=f"{token}\n"))
        code, out, err = self.subprocess("--vault", self.root)
        self.assertEqual(code, 1)
        self.assertNotIn(token, out + err)
        self.assertIn("a GitHub token", out)

    def test_the_vault_defaults_to_the_current_directory_and_the_profile_to_its_dotfile(self):
        self.profile_file("profile: light\nzones:\n  notes: Reference\n")
        self.put("Reference/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nx\n")
        code, out, _ = self.subprocess(cwd=self.root)
        self.assertEqual((code, out), (0, "lint: 1 notes, 0 errors, 0 warnings\n"))

    def test_without_a_profile_file_the_strict_example_is_used(self):
        self.put("notes/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nx\n")
        code, out, _ = self.subprocess("--vault", self.root)
        self.assertEqual(code, 1)
        self.assertIn("ERROR notes/A.md: missing `summary`", out)

    def test_an_explicit_profile_wins_over_the_vault_dotfile(self):
        self.profile_file()
        light = self.put("elsewhere/light.yml", "profile: light\nzones:\n  notes: notes\n")
        self.put("notes/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nx\n")
        self.assertEqual(run_main("--vault", self.root)[0], 1)
        self.assertEqual(run_main("--vault", self.root, "--profile", light)[0], 0)

    def test_a_bad_profile_exits_2_with_the_reason_on_stderr(self):
        self.profile_file("profile: nope\nzones:\n  notes: notes\n")
        code, out, err = self.subprocess("--vault", self.root)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("`profile` must be one of light, strict", err)

    def test_a_missing_profile_or_vault_exits_2(self):
        self.assertEqual(run_main("--vault", self.root, "--profile", self.root / "nope.yml")[0], 2)
        self.assertEqual(run_main("--vault", self.root / "missing")[0], 2)

    def test_a_bad_today_is_a_usage_error(self):
        for bad in ("tomorrow", "2026-02-30", "26-1-1"):
            with self.subTest(today=bad), self.assertRaises(SystemExit) as caught, \
                    contextlib.redirect_stderr(io.StringIO()):
                vault_lint.main(["--vault", str(self.root), "--today", bad])
            self.assertEqual(caught.exception.code, 2)

    def test_today_moves_the_freshness_warning(self):
        self.profile_file()
        self.put("notes/A.md", note_text(type="source", extra="verified: 2026-09-01\n"))
        self.assertEqual(run_main("--vault", self.root, "--today", "2026-11-30")[1].count("WARN"), 0)
        self.assertEqual(run_main("--vault", self.root, "--today", "2026-12-01")[1].count("WARN"), 1)

    def test_the_same_vault_gives_identical_output_every_time(self):
        self.profile_file()
        for n in range(8):
            self.put(f"notes/Note {chr(65 + n)}.md", note_text(summary="", body="[[Missing]]\n"))
        first = self.subprocess("--vault", self.root, "--today", "2026-12-14")
        second = self.subprocess("--vault", self.root, "--today", "2026-12-14")
        self.assertEqual(first, second)

    def test_the_lint_changes_nothing_in_the_vault(self):
        self.profile_file()
        self.put("notes/A.md", note_text(summary=""))
        self.put("inbox/B.md", "text\n")
        self.put("guidance/Doc/Doc.md", "x")

        def snapshot():
            return {str(p.relative_to(self.root)): (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in sorted(self.root.rglob("*")) if p.is_file()}

        before = snapshot()
        run_main("--vault", self.root)
        self.subprocess("--vault", self.root)
        self.assertEqual(snapshot(), before)

    def test_output_is_utf8_even_for_non_ascii_names(self):
        self.profile_file()
        self.put("notes/Café Résumé.md", note_text(summary=""))
        code, out, _ = self.subprocess("--vault", self.root)
        self.assertIn("ERROR notes/Café Résumé.md: missing `summary`", out)


@unittest.skipUnless(HAS_GIT, "git is not installed")
class TestStaged(CliCase):
    def git(self, *args, cwd=None):
        subprocess.run(["git", "-C", str(cwd or self.root), *args], check=True, capture_output=True)

    def repo(self):
        self.git("init", "-q")
        self.profile_file()

    def test_a_broken_staged_note_still_blocks_after_the_working_copy_is_fixed(self):
        self.repo()
        self.put("notes/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nno summary\n")
        self.git("add", "notes/A.md")
        self.put("notes/A.md", note_text())
        self.assertEqual(run_main("--vault", self.root)[0], 0)
        code, out, _ = run_main("--vault", self.root, "--staged")
        self.assertEqual(code, 1)
        self.assertIn("ERROR notes/A.md: missing `summary`", out)

    def test_a_clean_staged_note_passes_even_when_the_working_copy_is_broken(self):
        self.repo()
        self.put("notes/A.md", note_text())
        self.git("add", "notes/A.md")
        self.put("notes/A.md", "no frontmatter\n")
        self.assertEqual(run_main("--vault", self.root, "--staged")[0], 0)
        self.assertEqual(run_main("--vault", self.root)[0], 1)

    def test_untracked_and_unstaged_new_files_are_not_linted(self):
        self.repo()
        self.put("notes/A.md", note_text())
        self.git("add", "notes/A.md")
        self.put("notes/Untracked.md", "no frontmatter\n")
        code, out, _ = run_main("--vault", self.root, "--staged")
        self.assertEqual((code, out), (0, "lint: 1 notes, 0 errors, 0 warnings\n"))

    def test_a_staged_secret_blocks_and_is_not_printed(self):
        self.repo()
        token = SAMPLES["aws-key"]
        self.put("notes/A.md", note_text(body=f"{token}\n"))
        self.git("add", "notes/A.md")
        self.put("notes/A.md", note_text())
        code, out, err = self.subprocess("--vault", self.root, "--staged")
        self.assertEqual(code, 1)
        self.assertNotIn(token, out + err)

    def test_a_vault_that_is_a_subfolder_of_the_repository_is_linted_by_its_own_files(self):
        self.git("init", "-q")
        self.put("other/Stray.md", "no frontmatter\n")
        self.put("vault/.vault-kit.yml", "profile: strict\nzones:\n  notes: notes\n")
        self.put("vault/notes/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nx\n")
        self.git("add", "-A")
        code, out, _ = run_main("--vault", self.root / "vault", "--staged")
        self.assertEqual(code, 1)
        self.assertIn("ERROR notes/A.md: missing `summary`", out)
        self.assertNotIn("Stray", out)

    def test_the_temporary_export_is_removed(self):
        self.repo()
        self.put("notes/A.md", note_text())
        self.git("add", "notes/A.md")
        scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch, True)
        with mock.patch.object(tempfile, "tempdir", str(scratch)):
            self.assertEqual(run_main("--vault", self.root, "--staged")[0], 0)
        self.assertEqual(list(scratch.iterdir()), [])

    def test_a_folder_that_is_not_a_repository_exits_2(self):
        self.profile_file()
        code, out, err = run_main("--vault", self.root, "--staged")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("could not read the staged files", err)

    def test_the_profile_default_still_applies_when_staged(self):
        self.git("init", "-q")
        self.put("notes/A.md", "---\ntype: note\ncreated: 2026-12-01\n---\nx\n")
        self.git("add", "notes/A.md")
        self.assertEqual(run_main("--vault", self.root, "--staged")[0], 1)

    def test_export_index_returns_the_vault_folder_inside_the_export(self):
        self.git("init", "-q")
        self.put("sub/notes/A.md", note_text())
        self.git("add", "-A")
        scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch, True)
        root = vault_lint.export_index(self.root / "sub", scratch)
        self.assertTrue((root / "notes" / "A.md").is_file())


class TestPerformance(CliCase):
    def build(self, count):
        for n in range(count):
            links = " ".join(f"[[Topic {(n + k) % count:03d} Overview]]" for k in (1, 7, 13))
            body = (f"# Heading {n}\n\n" + f"- A fact about item {n}, written as a plain sentence. " * 6 + "\n"
                    f"- See {links}.\n\n```\n[[not a link]]\n```\n\n" + "Some more prose to give the note weight. " * 20 + "\n")
            self.put(f"notes/Topic {n:03d} Overview.md",
                     note_text(extra=f"keys: [K-{n}]\ntopics: [one, two]\nrelated: [Topic {(n + 1) % count:03d} Overview]\n",
                               body=body))

    def test_a_500_note_vault_lints_in_under_two_seconds(self):
        self.build(500)
        times = []
        for _ in range(3):  # the best of three, so a busy machine does not fail a linear lint
            start = time.perf_counter()
            result = vault_lint.lint_vault(self.root, STRICT, TODAY)
            times.append(time.perf_counter() - start)
            self.assertEqual((len(result.notes), result.findings), (500, []))
            if times[-1] < 2.0:
                break
        self.assertLess(min(times), 2.0, f"took {min(times):.2f}s")

    def assert_fast(self, expression, cases, budget=1.0, timeout=60):
        """Times `expression` on each case in a child process; quadratic code fails fast instead of hanging.

        Each value in `cases` is bound to DATA in turn. A case that needs more than `budget` seconds fails,
        and so does a child that is still running after `timeout` seconds (linear code needs a fraction
        of a second for these sizes).
        """
        try:
            done = subprocess.run([sys.executable, "-c", CHILD, str(LINT.parent), expression], capture_output=True,
                                  input=json.dumps(cases).encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            self.fail(f"still running after {timeout} s: some pattern is not linear")
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", errors="replace"))
        for label, seconds in json.loads(done.stdout).items():
            with self.subTest(label=label):
                self.assertLess(seconds, budget, f"{label} took {seconds:.2f}s")

    def test_long_lines_of_repeated_link_tokens_stay_linear(self):
        self.assert_fast('vault_lint.link_targets(DATA + "\\n")', {
            "opens": "[[" * 60000, "half open": "[[a]" * 100000, "closes": "]" * 400000, "pairs": "[[a]] " * 60000,
            "far close": "[[a" * 150000 + "]", "embeds": "![[a" * 60000})

    def test_long_lines_of_repeated_backticks_stay_linear(self):
        self.assert_fast('vault_lint.link_targets(DATA + "\\n")', {
            "ticks": "` " * 200000 + "[[x]]", "runs": "".join("`" * (n % 7 + 1) + " " for n in range(80000)),
            "fences": "```a\n" * 100000, "mixed": "``` `` `" * 60000})

    def test_long_frontmatter_lines_stay_linear(self):
        self.assert_fast('vault_lint.parse_frontmatter(["type: note", DATA, "created: 2026-12-01"])', {
            "spaces": "a" + " " * 400000, "list": "keys: [" + "a, " * 150000 + "a]",
            "quotes": "summary2: " + "'a' " * 100000, "colons": "a:" * 100000, "dashes": "- " * 100000,
            "tabs": "keys:" + "\t" * 100000})

    def test_long_lines_of_repeated_token_starts_do_not_stall_the_secret_scan(self):
        self.assert_fast("vault_sensitive.scan(DATA, (set(), set()))", {
            "jwt starts": "eyJaaaaaaaaaaaa-" * 8000, "jwt dots": "eyJabcdefghij." * 8000,
            "bearers": "Bearer abcdefghijklmnopqrstuvwxyz " * 4000, "link opens": "[[" * 40000,
            "emails": "a@" * 30000, "digits": "1 " * 60000}, budget=3.0)

    def test_an_adversarial_note_goes_through_the_whole_lint_quickly(self):
        self.put("notes/Adversarial.md", note_text(body=("[[a" * 20000 + "]\n") + "eyJaaaaaaaaaaaa-" * 4000 + "\n"))
        start = time.perf_counter()
        result = vault_lint.lint_vault(self.root, STRICT, TODAY)
        self.assertLess(time.perf_counter() - start, 5.0)
        self.assertEqual(len(result.notes), 1)


class TestWarnRootFiles(VaultCase):
    def test_light_profile_skips_root_markdown_warnings_by_default(self):
        self.put("Legacy Note.md", "# Old note\n")
        self.assertClean(self.lint(LIGHT))

    def test_strict_profile_warns_on_root_markdown_files_unless_disabled(self):
        self.put("Stray Note.md", "# Stray\n")
        self.assertFinding(self.lint(STRICT), WARN, "Stray Note.md", "vault root")
        quiet = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\nchecks:\n  warn_root_files: false\n")
        self.assertClean(self.lint(quiet))


if __name__ == "__main__":
    unittest.main()
