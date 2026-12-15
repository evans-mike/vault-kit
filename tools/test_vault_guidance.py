"""Tests for vault_guidance.py: the guidance zone lint and the generated guidance index.

Every test builds its own vault in a temporary folder, so none needs a private file or a real vault.

Run: python -m unittest discover -s tools -p "test_*.py"
"""
import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from unittest import mock
from pathlib import Path

import vault_guidance as g
import vault_index
import vault_lint
import vault_profile
from vault_lint import ERROR, WARN

HAS_GIT = shutil.which("git") is not None
TODAY = date(2026, 12, 15)
PROFILE_TEXT = "profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n  guidance: guidance\n"
STRICT = vault_profile.parse_profile(PROFILE_TEXT)
OFF = vault_profile.parse_profile("profile: strict\nzones:\n  notes: notes\n")
NO_FACT = vault_profile.parse_profile(PROFILE_TEXT + "checks:\n  fact_check: false\n")
DATED = vault_profile.parse_profile("profile: strict\nnames: date-title\nzones:\n  notes: notes\n  guidance: guidance\n")
LIGHT = vault_profile.parse_profile("profile: light\nzones:\n  notes: Reference\n  guidance: Guidance\n")
TYPE_LABELS = g.TYPES


class Raw(str):
    """A frontmatter value written exactly as given, not quoted or listed by the builder."""


def render_value(key, value):
    if isinstance(value, Raw):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(value) + "]"
    if key == "version":
        return f'"{value}"'
    return str(value)


def table_value(key, value):
    if isinstance(value, Raw):
        return str(value)
    if isinstance(value, list):
        if not value:
            return "—"
        if key == "related":
            return ", ".join(f"[[{v}]]" for v in value)
        return ", ".join(value)
    return str(value) if str(value) else "—"


def make(kind="proposal", name="Sample Plan", fm=None, rows=None, drop_fm=(), drop_rows=(), history=None,
         after_history="", before="", h1=None, sections=None):
    """Builds a document that passes the lint, then applies the overrides a test wants to break."""
    f = {"title": name, "summary": "A sample plan that shows the layout.", "type": kind, "status": "draft",
         "version": "0.1", "created": "2026-11-01", "updated": "2026-11-01", "author": "Pat Doe", "partners": [],
         "approver": "", "approved": "", "related": []}
    if kind == "adr":
        f.update(number="ADR" "-001", supersedes=[], superseded_by=[])
    if kind == "reference":
        f["review_by"] = ""
    f.update(fm or {})
    for key in drop_fm:
        f.pop(key, None)
    labels = {"type": "Type", "status": "Status", "version": "Version", "author": "Author", "partners": "Partners",
              "created": "Created", "updated": "Last revised", "approver": "Approver", "approved": "Approved",
              "related": "Related", "number": "Number", "review_by": "Review by", "supersedes": "Supersedes",
              "superseded_by": "Superseded by"}
    table = {"type": TYPE_LABELS[kind]}
    table.update({k: f[k] for k in labels if k in f and k != "type"})
    table.update(rows or {})
    order = ["type", "number", "status", "version", "author", "partners", "created", "updated", "approver",
             "approved", "related", "review_by", "supersedes", "superseded_by"]
    lines = ["| Field | Value |", "|---|---|"]
    for key in order:
        if key in table and labels[key] not in drop_rows:
            lines.append(f"| {labels[key]} | {table_value(key, table[key])} |")
    parts = ["---"] + [f"{k}: {render_value(k, v)}" for k, v in f.items()] + ["---", "", f"# {h1 or name}", "",
                                                                                  *lines, ""]
    body = sections if sections is not None else (
        "## Why this document\n\n- **Ask:** a decision.\n\n"
        + ("" if kind == "reference" else "## Executive writeup\n\n### The problem\n\n- Something is wrong.\n\n")
        + "## Problem\n\n- Something is wrong.\n\n")
    rows_h = history if history is not None else [(f.get("version", "0.1"), f.get("updated", "2026-11-01"),
                                                   f.get("author", "Pat Doe"), "Initial draft")]
    hist = ["## Revision history", "", "| Version | Date | Author | Changes |", "|---|---|---|---|"]
    hist += [f"| {' | '.join(r)} |" for r in rows_h]
    return "\n".join(parts) + "\n" + before + body + "\n".join(hist) + "\n" + after_history


def note_text(summary="A note.", created="2026-10-01"):
    return f"---\ntype: note\nsummary: {summary}\ncreated: {created}\n---\nBody.\n"


class Base(unittest.TestCase):
    profile = STRICT

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, rel, text, raw=False):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def doc(self, name="Sample Plan", kind="proposal", **kw):
        return self.put(f"guidance/{name}/{name}.md", make(kind, name, **kw))

    def lint(self, profile=None, today=TODAY):
        return g.lint_guidance(self.root, profile or self.profile, today)

    def levels(self, result=None):
        result = result or self.lint()
        return [(f.level, f.rel, f.message) for f in result.findings]

    def find(self, level, text, result=None, rel=None):
        result = result or self.lint()
        return [f for f in result.findings if f.level == level and text in f.message and (rel is None or rel in f.rel)]

    def assertFinding(self, level, text, result=None, rel=None):
        found = self.find(level, text, result, rel)
        self.assertTrue(found, f"no {level} containing {text!r} in {[(f.level, f.rel, f.message) for f in (result or self.lint()).findings]}")

    def assertClean(self, result=None):
        result = result or self.lint()
        self.assertEqual([f.line() for f in result.findings], [])


class TestCleanDocuments(Base):
    def test_a_good_document_has_no_findings(self):
        self.doc()
        self.assertClean()

    def test_each_type_builds_a_clean_document(self):
        for kind in g.TYPES:
            with self.subTest(kind=kind):
                self.put(f"guidance/Sample {kind.title()}/Sample {kind.title()}.md", make(kind, f"Sample {kind.title()}"))
        self.assertClean()

    def test_the_shipped_templates_lint_clean_once_filled_in(self):
        templates = Path(__file__).resolve().parent.parent / "templates" / "guidance"
        for kind in g.TYPES:
            text = (templates / f"{kind}.md").read_text(encoding="utf-8")
            text = text.replace("{{title}}", f"Sample {kind.title()}").replace("{{date}}", "2026-12-01")
            text = text.replace("{{author}}", "Pat Doe").replace("number:\n", "number: ADR" "-001\n")
            text = text.replace("ADR-_TBD_", "ADR" "-001")
            self.put(f"guidance/Sample {kind.title()}/Sample {kind.title()}.md", text)
        result = self.lint()
        self.assertEqual([f.line() for f in result.errors], [])
        self.assertEqual({f.message for f in result.warnings}, {"no `summary` yet"})

    def test_there_are_six_templates_and_none_names_an_organization(self):
        templates = Path(__file__).resolve().parent.parent / "templates" / "guidance"
        self.assertEqual(sorted(p.stem for p in templates.glob("*.md")), sorted(g.TYPES))

    def test_documents_are_returned_in_name_order(self):
        self.doc("Zeta Plan")
        self.doc("Alpha Plan")
        self.assertEqual([d.folder for d in self.lint().documents], ["Alpha Plan", "Zeta Plan"])

    def test_an_empty_zone_has_no_documents_and_no_findings(self):
        (self.root / "guidance").mkdir()
        result = self.lint()
        self.assertEqual((result.documents, result.findings), ([], []))

    def test_a_missing_zone_folder_has_no_documents_and_no_findings(self):
        result = self.lint()
        self.assertEqual((result.documents, result.findings, result.active), ([], [], True))

    def test_a_profile_without_the_zone_is_inactive(self):
        self.doc(fm={"status": "bogus"})
        result = self.lint(OFF)
        self.assertEqual((result.active, result.findings, result.documents), (False, [], []))

    def test_a_light_profile_with_the_zone_on_lints_with_its_own_folder_name(self):
        self.put("Guidance/Sample Plan/Sample Plan.md", make())
        self.assertClean(self.lint(LIGHT))


class TestLayout(Base):
    def test_a_loose_markdown_file_in_the_zone_is_an_error(self):
        self.put("guidance/Loose Plan.md", make(name="Loose Plan"))
        self.assertFinding(ERROR, "lives in its own folder")

    def test_a_folder_with_no_document_file_is_an_error(self):
        (self.root / "guidance" / "Empty Plan").mkdir(parents=True)
        self.assertFinding(ERROR, "no `Empty Plan.md` inside the folder")

    def test_a_document_whose_file_name_disagrees_with_its_folder_is_an_error(self):
        self.put("guidance/Sample Plan/Other Name.md", make())
        self.assertFinding(ERROR, "holds `Other Name.md` but no `Sample Plan.md`")

    def test_a_file_that_differs_only_by_letter_case_is_an_error(self):
        self.put("guidance/Sample Plan/sample plan.md", make())
        self.assertFinding(ERROR, "must be named exactly for its folder")

    def test_a_disagreeing_document_is_not_read_further(self):
        self.put("guidance/Sample Plan/Other Name.md", make(fm={"status": "bogus"}))
        self.assertEqual(self.lint().documents, [])
        self.assertEqual(len(self.lint().errors), 1)

    def test_a_readme_in_a_document_folder_is_an_error(self):
        self.doc()
        self.put("guidance/Sample Plan/README.md", "hello\n")
        self.assertFinding(ERROR, "never name a document `README.md` or `index.md`", rel="README.md")

    def test_an_index_file_in_a_document_folder_is_an_error_in_any_case(self):
        self.doc()
        self.put("guidance/Sample Plan/Index.md", "hello\n")
        self.assertFinding(ERROR, "never name a document `README.md` or `index.md`")

    def test_a_document_named_readme_is_an_error(self):
        self.put("guidance/README/README.md", make(name="README"))
        self.assertFinding(ERROR, "never name a document `README` or `index`")

    def test_a_document_named_index_is_an_error(self):
        self.put("guidance/Index/Index.md", make(name="Index"))
        self.assertFinding(ERROR, "never name a document `README` or `index`")

    def test_a_folder_starting_with_an_underscore_is_never_a_document(self):
        self.doc()
        self.put("guidance/_drafts/Whatever/Whatever.md", "no frontmatter\n")
        self.put("guidance/_drafts/loose.md", "no frontmatter\n")
        self.assertClean()
        self.assertEqual([d.folder for d in self.lint().documents], ["Sample Plan"])

    def test_a_folder_starting_with_a_dot_is_never_a_document(self):
        self.put("guidance/.obsidian/Whatever.md", "x\n")
        self.assertClean()

    def test_a_second_markdown_file_in_a_document_folder_is_a_warning(self):
        self.doc()
        self.put("guidance/Sample Plan/Appendix.md", "extra\n")
        self.assertFinding(WARN, "holds one document")
        self.assertEqual(self.lint().errors, [])

    def test_a_script_readme_one_folder_down_is_not_flagged(self):
        self.doc()
        self.put("guidance/Sample Plan/scripts/run-report.md", "[run.ps1](run.ps1) runs it.\n")
        self.put("guidance/Sample Plan/assets/diagram.png", b"\x89PNG")
        self.assertClean()

    def test_a_note_inside_a_document_folder_is_an_error(self):
        self.doc()
        self.put("guidance/Sample Plan/notes/Evidence.md", "evidence\n")
        self.assertFinding(ERROR, "belongs in the vault's notes zone")

    def test_a_loose_non_markdown_file_in_the_zone_is_ignored(self):
        self.doc()
        self.put("guidance/todo.txt", "x\n")
        self.assertClean()

    def test_the_notes_zone_folder_name_comes_from_the_profile(self):
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  notes: Reference\n  guidance: guidance\n")
        self.doc()
        self.put("guidance/Sample Plan/Reference/Evidence.md", "evidence\n")
        self.assertFinding(ERROR, "belongs in the vault's notes zone", self.lint(profile))


class TestNames(Base):
    def test_a_lowercase_kebab_name_is_an_error(self):
        self.put("guidance/sample-plan/sample-plan.md", make(name="sample-plan"))
        self.assertFinding(ERROR, "not a plain Title Case title")

    def test_a_forbidden_character_in_a_name_is_an_error(self):
        self.put("guidance/Plan, Draft/Plan, Draft.md", make(name="Plan, Draft"))
        self.assertFinding(ERROR, "breaks a filename, link or list")

    def test_a_dot_in_a_name_is_an_error(self):
        self.put("guidance/Plan v1.0/Plan v1.0.md", make(name="Plan v1.0"))
        self.assertFinding(ERROR, "breaks a filename, link or list")

    def test_a_doubled_space_is_an_error(self):
        self.put("guidance/Plan  Two/Plan  Two.md", make(name="Plan  Two"))
        self.assertFinding(ERROR, "doubled, leading or trailing space")

    def test_a_dated_name_is_an_error_when_the_profile_forbids_dates(self):
        self.put("guidance/2026-11-01 Sample Plan/2026-11-01 Sample Plan.md", make(name="2026-11-01 Sample Plan"))
        self.assertFinding(ERROR, "starts with a date")

    def test_a_dated_name_is_only_a_warning_when_the_profile_allows_dates(self):
        self.put("guidance/2026-11-01 Sample Plan/2026-11-01 Sample Plan.md", make(name="2026-11-01 Sample Plan"))
        result = self.lint(DATED)
        self.assertEqual(result.errors, [])
        self.assertFinding(WARN, "carries no date", result)

    def test_a_long_name_is_a_warning(self):
        name = "Plan " + "Word " * 9 + "End"
        self.put(f"guidance/{name}/{name}.md", make(name=name))
        self.assertFinding(WARN, "longer than about 45 characters")

    def test_a_name_with_many_words_is_a_warning(self):
        name = "A B C D E F G H I"
        self.put(f"guidance/{name}/{name}.md", make(name=name))
        self.assertFinding(WARN, "more than 8 words")

    def test_a_name_used_by_a_note_in_any_case_is_an_error(self):
        self.put("notes/sample plan.md", note_text())
        self.doc()
        self.assertFinding(ERROR, "also used by notes/sample plan.md")

    def test_a_name_starting_with_a_digit_is_allowed(self):
        self.put("guidance/2027 Budget Plan/2027 Budget Plan.md", make(name="2027 Budget Plan"))
        self.assertClean()


def _missing_field_test(key):
    def test(self):
        self.doc(drop_fm=[key])
        self.assertFinding(ERROR, f"missing `{key}`")
    return test


class TestHeader(Base):
    pass


for _key in g.REQUIRED:
    setattr(TestHeader, f"test_missing_{_key}_is_an_error", _missing_field_test(_key))


class TestHeaderRules(Base):
    def test_an_empty_required_field_is_missing(self):
        self.doc(fm={"author": Raw("")})
        self.assertFinding(ERROR, "missing `author`")

    def test_an_unknown_type_is_an_error(self):
        self.doc(fm={"type": "memo"}, rows={"type": "Memo"})
        self.assertFinding(ERROR, "type `memo` is not a guidance type")

    def test_an_unknown_status_is_an_error(self):
        self.doc(fm={"status": "final"}, rows={"status": "final"})
        self.assertFinding(ERROR, "status `final` is not a known status")

    def test_every_known_status_is_accepted(self):
        for status in g.STATUSES:
            with self.subTest(status=status):
                fm = {"status": status}
                if status == "approved":
                    fm.update(approver="Sam Roe", approved="2026-11-01")
                if status == "superseded":
                    fm.update()
                self.doc(f"Doc {status.title()}", fm=fm)
        found = [f for f in self.lint().errors if "known status" in f.message]
        self.assertEqual(found, [])

    def test_an_unquoted_version_is_an_error(self):
        self.doc(fm={"version": Raw("0.1")})
        self.assertFinding(ERROR, "`version` must be quoted")

    def test_a_single_quoted_version_is_accepted(self):
        self.doc(fm={"version": Raw("'0.1'")}, rows={"version": "0.1"}, history=[("0.1", "2026-11-01", "Pat Doe", "x")])
        self.assertClean()

    def test_a_version_that_is_not_major_minor_is_an_error(self):
        self.doc(fm={"version": "1"}, rows={"version": "1"}, history=[("1", "2026-11-01", "Pat Doe", "x")])
        self.assertFinding(ERROR, "not `major.minor`")

    def test_a_two_digit_minor_version_is_accepted(self):
        self.doc(fm={"version": "0.10"}, history=[("0.10", "2026-11-01", "Pat Doe", "x")])
        self.assertClean()

    def test_an_impossible_date_is_an_error(self):
        self.doc(fm={"created": "2026-13-45"})
        self.assertFinding(ERROR, "`created` is not a YYYY-MM-DD date")

    def test_a_date_in_the_wrong_shape_is_an_error(self):
        self.doc(fm={"updated": "11/01/2026"})
        self.assertFinding(ERROR, "`updated` is not a YYYY-MM-DD date")

    def test_updated_before_created_is_an_error(self):
        self.doc(fm={"created": "2026-11-05"}, history=[("0.1", "2026-11-01", "Pat Doe", "x")])
        self.assertFinding(ERROR, "`updated` is earlier than `created`")

    def test_approved_without_an_approver_is_an_error(self):
        self.doc(fm={"status": "approved", "approved": "2026-11-02"})
        self.assertFinding(ERROR, "approved without an `approver`")

    def test_approved_without_a_date_is_an_error(self):
        self.doc(fm={"status": "approved", "approver": "Sam Roe"})
        self.assertFinding(ERROR, "approved without an `approved` date")

    def test_an_approved_document_with_both_is_clean(self):
        self.doc(fm={"status": "approved", "approver": "Sam Roe", "approved": "2026-11-02", "version": "1.0"},
                 history=[("0.1", "2026-11-01", "Pat Doe", "Initial draft"),
                          ("1.0", "2026-11-01", "Pat Doe", "Approved by Sam Roe")])
        self.assertClean()

    def test_a_list_field_written_as_a_scalar_is_an_error(self):
        self.doc(fm={"related": Raw("Real Note")}, rows={"related": "—"})
        self.assertFinding(ERROR, "`related` must be a list")

    def test_a_scalar_field_written_as_a_list_is_an_error(self):
        self.doc(fm={"status": ["draft"]})
        self.assertFinding(ERROR, "`status` must be a single value")

    def test_a_repeated_frontmatter_key_is_an_error(self):
        path = self.doc()
        path.write_text(path.read_text(encoding="utf-8").replace("author: Pat Doe", "author: Pat Doe\nauthor: Sam Roe", 1),
                        encoding="utf-8")
        self.assertFinding(ERROR, "duplicate key `author`")

    def test_an_unquoted_colon_in_a_value_is_an_error(self):
        self.doc(fm={"summary": Raw("Plan: the sample")})
        self.assertFinding(ERROR, "unquoted colon")

    def test_a_file_with_no_frontmatter_is_an_error_and_not_read_further(self):
        self.put("guidance/Sample Plan/Sample Plan.md", "# Sample Plan\n\nJust text.\n")
        self.assertEqual([f.message for f in self.lint().findings], ["no frontmatter"])

    def test_an_unclosed_frontmatter_is_an_error(self):
        self.put("guidance/Sample Plan/Sample Plan.md", "---\ntitle: Sample Plan\n# Sample Plan\n")
        self.assertFinding(ERROR, "frontmatter is not closed")

    def test_a_file_that_is_not_utf8_is_an_error(self):
        self.put("guidance/Sample Plan/Sample Plan.md", b"---\ntitle: caf\xe9\n---\n")
        self.assertFinding(ERROR, "not valid UTF-8")

    def test_a_byte_order_mark_is_accepted(self):
        self.put("guidance/Sample Plan/Sample Plan.md", b"\xef\xbb\xbf" + make().encode("utf-8"))
        self.assertClean()

    def test_windows_line_endings_are_accepted(self):
        self.put("guidance/Sample Plan/Sample Plan.md", make().replace("\n", "\r\n").encode("utf-8"))
        self.assertClean()

    def test_a_bom_and_crlf_together_are_accepted(self):
        self.put("guidance/Sample Plan/Sample Plan.md", b"\xef\xbb\xbf" + make().replace("\n", "\r\n").encode("utf-8"))
        self.assertClean()

    def test_an_unreplaced_template_placeholder_is_an_error(self):
        self.doc(before="Dear {{reader}}, welcome.\n\n")
        self.assertFinding(ERROR, "template placeholder `{{reader}}`")

    def test_a_credential_in_a_document_is_an_error_without_repeating_it(self):
        key = "-----BEGIN RSA " "PRIVATE KEY-----"
        self.doc(before=f"{key}\nabc\n\n")
        found = self.find(ERROR, "private key")
        self.assertTrue(found)
        self.assertNotIn(key, found[0].message)


class TestSummary(Base):
    def test_a_missing_summary_on_a_draft_is_a_warning(self):
        self.doc(fm={"summary": Raw("")})
        self.assertFinding(WARN, "no `summary` yet")
        self.assertEqual(self.lint().errors, [])

    def test_a_missing_summary_on_a_document_in_review_is_an_error(self):
        self.doc(fm={"summary": Raw(""), "status": "review"})
        self.assertFinding(ERROR, "no `summary` yet")

    def test_a_missing_summary_on_an_approved_document_is_an_error(self):
        self.doc(fm={"summary": Raw(""), "status": "approved", "approver": "Sam Roe", "approved": "2026-11-02"})
        self.assertFinding(ERROR, "no `summary` yet")

    def test_a_summary_of_exactly_200_characters_is_accepted(self):
        self.doc(fm={"summary": "x" * 200})
        self.assertClean()

    def test_a_summary_of_201_characters_is_an_error(self):
        self.doc(fm={"summary": "x" * 201})
        self.assertFinding(ERROR, "longer than 200 characters (201)")

    def test_a_double_quote_in_an_unquoted_summary_is_an_error(self):
        self.doc(fm={"summary": Raw('Says "hello" to all')})
        self.assertFinding(ERROR, "double quote outside quotes")

    def test_a_double_quote_inside_a_quoted_summary_is_accepted(self):
        self.doc(fm={"summary": Raw("'Says \"hello\" to all'")})
        self.assertClean()

    def test_a_summary_given_as_a_list_is_an_error(self):
        self.doc(fm={"summary": ["a", "b"]})
        self.assertFinding(ERROR, "`summary` must be a single value")


class TestRelated(Base):
    def test_a_related_note_that_exists_is_accepted(self):
        self.put("notes/Real Note.md", note_text())
        self.doc(fm={"related": ["Real Note"]})
        self.assertClean()

    def test_a_related_entry_that_matches_nothing_is_an_error(self):
        self.doc(fm={"related": ["Ghost Note"]})
        self.assertFinding(ERROR, "related `Ghost Note` matches no note or document")

    def test_a_related_document_is_accepted(self):
        self.doc("Other Plan")
        self.doc(fm={"related": ["Other Plan"]})
        self.assertClean()

    def test_related_names_are_case_sensitive(self):
        self.put("notes/Real Note.md", note_text())
        self.doc(fm={"related": ["real note"]})
        self.assertFinding(ERROR, "matches no note or document")

    def test_a_body_link_to_a_missing_note_is_an_error(self):
        self.doc(before="See [[Ghost Note]].\n\n")
        self.assertFinding(ERROR, "link [[Ghost Note]] matches no note or document")

    def test_a_body_link_to_a_note_with_the_wrong_case_gets_a_hint(self):
        self.put("notes/Real Note.md", note_text())
        self.doc(before="See [[real note]].\n\n")
        self.assertFinding(ERROR, "names are case-sensitive")

    def test_a_body_link_to_a_document_resolves(self):
        self.doc("Other Plan")
        self.doc(before="See [[Other Plan]] and [[Other Plan|the other]].\n\n")
        self.assertClean()

    def test_a_link_in_a_code_span_or_fence_is_an_example_not_a_link(self):
        self.doc(before="Write `[[Ghost Note]]` like this.\n\n```\n[[Another Ghost]]\n```\n\n")
        self.assertClean()

    def test_a_missing_embed_is_reported_as_an_embed(self):
        self.doc(before="![[Ghost Note]]\n\n")
        self.assertFinding(ERROR, "embed ![[Ghost Note]]")

    def test_a_link_to_an_image_file_is_not_a_note_link(self):
        self.doc(before="![[diagram.png]]\n\n")
        self.assertClean()


class TestTableAgreement(Base):
    def test_a_title_that_differs_from_the_h1_is_an_error(self):
        self.doc(h1="A Different Title")
        self.assertFinding(ERROR, "`title` and the H1 differ")

    def test_a_document_with_no_h1_is_an_error(self):
        path = self.doc()
        path.write_text(path.read_text(encoding="utf-8").replace("# Sample Plan\n", ""), encoding="utf-8")
        self.assertFinding(ERROR, "no H1 title")

    def test_a_document_with_no_field_table_is_an_error(self):
        path = self.doc()
        text = "\n".join(l for l in path.read_text(encoding="utf-8").split("\n") if not l.startswith("|") or "Version | Date" in l
                         or l.startswith("|---|---|---|---|") or l[:3] == "| 0")
        path.write_text(text, encoding="utf-8")
        self.assertFinding(ERROR, "no field table under the H1")

    def test_a_status_that_differs_from_the_table_is_an_error(self):
        self.doc(rows={"status": "review"})
        self.assertFinding(ERROR, "frontmatter status and the field table's Status differ")

    def test_a_version_that_differs_from_the_table_is_an_error(self):
        self.doc(rows={"version": "0.2"})
        self.assertFinding(ERROR, "frontmatter version and the field table's Version differ")

    def test_created_that_differs_from_the_table_is_an_error(self):
        self.doc(rows={"created": "2026-10-01"})
        self.assertFinding(ERROR, "field table's Created differ")

    def test_updated_that_differs_from_the_table_is_an_error(self):
        self.doc(rows={"updated": "2026-10-01"})
        self.assertFinding(ERROR, "field table's Last revised differ")

    def test_an_author_that_differs_from_the_table_is_an_error(self):
        self.doc(rows={"author": "Sam Roe"})
        self.assertFinding(ERROR, "field table's Author differ")

    def test_an_approver_that_differs_from_the_table_is_an_error(self):
        self.doc(fm={"approver": "Sam Roe"}, rows={"approver": "Lee Kim"})
        self.assertFinding(ERROR, "field table's Approver differ")

    def test_an_empty_value_is_a_dash_in_the_table_and_blank_in_the_frontmatter(self):
        self.doc()
        self.assertClean()

    def test_a_blank_table_cell_equals_an_empty_value(self):
        self.doc(rows={"approver": Raw("")})
        self.assertClean()

    def test_a_type_label_that_does_not_match_the_type_is_an_error(self):
        self.doc(rows={"type": "Decision record"})
        self.assertFinding(ERROR, "field table's Type is `Decision record`")

    def test_a_missing_core_row_is_an_error(self):
        self.doc(drop_rows=["Status"])
        self.assertFinding(ERROR, "no `Status` row")

    def test_a_missing_optional_row_is_not_an_error(self):
        self.doc(drop_rows=["Approver", "Approved", "Related", "Partners"])
        self.assertClean()

    def test_partners_must_agree(self):
        self.doc(fm={"partners": ["Lee Kim (Data)"]}, rows={"partners": "Sam Roe (Data)"})
        self.assertFinding(ERROR, "field table's Partners differ")

    def test_partners_with_commas_inside_brackets_agree(self):
        self.doc(fm={"partners": Raw('["Lee Kim (Data, Platform)", "Sam Roe (Ops)"]')},
                 rows={"partners": Raw("Lee Kim (Data, Platform), Sam Roe (Ops)")})
        self.assertClean()

    def test_related_must_agree_with_the_links_in_the_table(self):
        self.put("notes/Real Note.md", note_text())
        self.put("notes/Other Note.md", note_text())
        self.doc(fm={"related": ["Real Note"]}, rows={"related": "[[Other Note]]"})
        self.assertFinding(ERROR, "field table's Related differ")

    def test_related_in_a_different_order_agrees(self):
        self.put("notes/Real Note.md", note_text())
        self.put("notes/Other Note.md", note_text())
        self.doc(fm={"related": ["Real Note", "Other Note"]}, rows={"related": "[[Other Note]], [[Real Note]]"})
        self.assertClean()

    def test_a_table_row_order_does_not_matter(self):
        path = self.doc()
        lines = path.read_text(encoding="utf-8").split("\n")
        a, b = lines.index("| Status | draft |"), lines.index("| Author | Pat Doe |")
        lines[a], lines[b] = lines[b], lines[a]
        path.write_text("\n".join(lines), encoding="utf-8")
        self.assertClean()

    def test_the_field_table_is_the_one_under_the_h1_not_a_later_table(self):
        self.doc(before="| Status | review |\n\n")
        self.assertClean()


class TestHistory(Base):
    def test_a_missing_revision_history_is_an_error(self):
        path = self.doc()
        path.write_text(path.read_text(encoding="utf-8").split("## Revision history")[0], encoding="utf-8")
        self.assertFinding(ERROR, "no `## Revision history` section")

    def test_a_revision_history_that_is_not_last_is_an_error(self):
        self.doc(after_history="\n## Appendix\n\n- later\n")
        self.assertFinding(ERROR, "must be the last section")

    def test_an_empty_revision_history_is_an_error(self):
        self.doc(history=[])
        self.assertFinding(ERROR, "no rows")

    def test_a_row_with_a_bad_version_is_an_error(self):
        self.doc(history=[("one", "2026-11-01", "Pat Doe", "x")])
        self.assertFinding(ERROR, "needs a `major.minor` version")

    def test_a_row_with_a_bad_date_is_an_error(self):
        self.doc(history=[("0.1", "yesterday", "Pat Doe", "x")])
        self.assertFinding(ERROR, "needs a `major.minor` version and a YYYY-MM-DD date")

    def test_updated_that_is_not_the_newest_row_is_an_error(self):
        self.doc(fm={"updated": "2026-11-01", "version": "0.2"}, rows={},
                 history=[("0.1", "2026-11-01", "Pat Doe", "x"), ("0.2", "2026-11-09", "Pat Doe", "y")])
        self.assertFinding(ERROR, "`updated` is 2026-11-01, but the newest revision-history row is 2026-11-09")

    def test_updated_equal_to_the_newest_row_is_accepted(self):
        self.doc(fm={"updated": "2026-11-09", "version": "0.2"},
                 history=[("0.1", "2026-11-01", "Pat Doe", "x"), ("0.2", "2026-11-09", "Pat Doe", "y")])
        self.assertClean()

    def test_the_newest_row_is_found_by_date_not_by_position(self):
        self.doc(fm={"updated": "2026-11-09", "version": "0.2"},
                 history=[("0.2", "2026-11-09", "Pat Doe", "y"), ("0.1", "2026-11-01", "Pat Doe", "x")])
        self.assertClean()

    def test_a_version_that_is_not_the_newest_rows_version_is_an_error(self):
        self.doc(fm={"version": "0.3"}, history=[("0.1", "2026-11-01", "Pat Doe", "x")])
        self.assertFinding(ERROR, "`version` is 0.3, but the newest revision-history row is 0.1")

    def test_two_rows_on_the_same_day_use_the_later_row(self):
        self.doc(fm={"version": "0.2"}, history=[("0.1", "2026-11-01", "Pat Doe", "x"), ("0.2", "2026-11-01", "Pat Doe", "y")])
        self.assertClean()

    def test_a_revision_table_in_a_code_fence_is_not_the_section(self):
        self.doc(sections="## Why this document\n\n- **Ask:** x.\n\n## Executive writeup\n\n```\n## Revision history\n```\n\n")
        self.assertClean()

    def test_the_history_header_row_is_not_a_data_row(self):
        self.doc()
        rows, last = g.revision_rows(make())
        self.assertEqual((rows, last), ([["0.1", "2026-11-01", "Pat Doe", "Initial draft"]], True))


class TestSections(Base):
    def test_a_missing_why_section_is_a_warning(self):
        self.doc(sections="## Executive writeup\n\n- x\n\n")
        self.assertFinding(WARN, "no `## Why this document` section")

    def test_a_missing_executive_writeup_is_a_warning(self):
        self.doc(sections="## Why this document\n\n- x\n\n")
        self.assertFinding(WARN, "no `## Executive writeup` section")

    def test_a_reference_needs_no_executive_writeup(self):
        self.doc("Sample Standard", "reference")
        self.assertClean()

    def test_a_reference_may_carry_an_executive_writeup(self):
        self.doc("Sample Standard", "reference", sections="## Why this document\n\n- x\n\n## Executive writeup\n\n- y\n\n")
        self.assertClean()


class TestAdrNumbers(Base):
    def adr(self, name, number, **fm):
        return self.doc(name, "adr", fm={"number": number, **fm})

    def test_an_adr_without_a_number_is_an_error(self):
        self.adr("First Choice", Raw(""))
        self.assertFinding(ERROR, "ADR has no `number`")

    def test_a_number_without_the_prefix_is_an_error(self):
        self.adr("First Choice", "001")
        self.assertFinding(ERROR, "not `ADR-NNN`")

    def test_a_number_with_too_few_digits_is_an_error(self):
        self.adr("First Choice", "ADR" "-1")
        self.assertFinding(ERROR, "not `ADR-NNN`")

    def test_a_four_digit_number_is_accepted(self):
        self.adr("First Choice", "ADR" "-1000")
        self.assertEqual(self.find(ERROR, "not `ADR-NNN`"), [])

    def test_a_lowercase_prefix_is_an_error(self):
        self.adr("First Choice", "adr" "-001")
        self.assertFinding(ERROR, "not `ADR-NNN`")

    def test_two_documents_with_one_number_are_an_error(self):
        self.adr("First Choice", "ADR" "-001")
        self.adr("Second Choice", "ADR" "-001")
        self.assertFinding(ERROR, "number ADR" "-001 is also used by")

    def test_the_same_number_with_different_padding_is_a_duplicate(self):
        self.adr("First Choice", "ADR" "-001")
        self.adr("Second Choice", "ADR" "-0001")
        self.assertFinding(ERROR, "is also used by")

    def test_consecutive_numbers_have_no_findings(self):
        self.adr("First Choice", "ADR" "-001")
        self.adr("Second Choice", "ADR" "-002")
        self.assertClean()

    def test_a_gap_in_the_numbers_is_a_warning_not_an_error(self):
        self.adr("First Choice", "ADR" "-001")
        self.adr("Fourth Choice", "ADR" "-004")
        result = self.lint()
        self.assertFinding(WARN, "ADR numbers skip ADR" "-002, ADR" "-003", result)
        self.assertEqual(result.errors, [])

    def test_a_long_gap_is_shortened(self):
        self.adr("Tenth Choice", "ADR" "-010")
        self.assertFinding(WARN, "ADR" "-001, ADR" "-002, ADR" "-003, ADR" "-004, ADR" "-005, ...")

    def test_the_next_number_follows_the_highest(self):
        self.adr("First Choice", "ADR" "-001")
        self.adr("Fourth Choice", "ADR" "-004")
        self.assertEqual(self.lint().next_adr, 5)

    def test_the_next_number_with_no_adrs_is_one(self):
        self.doc()
        self.assertEqual(self.lint().next_adr, 1)

    def test_the_adr_table_number_must_agree(self):
        self.adr("First Choice", "ADR" "-001", **{})
        path = self.root / "guidance/First Choice/First Choice.md"
        path.write_text(path.read_text(encoding="utf-8").replace("| Number | ADR" "-001 |", "| Number | ADR" "-002 |"), encoding="utf-8")
        self.assertFinding(ERROR, "field table's Number differ")

    def test_a_number_on_a_non_adr_is_a_warning(self):
        self.doc(fm={"number": "ADR" "-001"})
        self.assertFinding(WARN, "`number` is only for decision records")


class TestSupersede(Base):
    def adr(self, name, number, **fm):
        return self.doc(name, "adr", fm={"number": number, **fm})

    def chain(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-002"])
        self.adr("New Choice", "ADR" "-002", supersedes=["ADR" "-001"])

    def test_a_reciprocal_supersede_pair_is_clean(self):
        self.chain()
        self.assertClean()

    def test_a_chain_of_three_is_clean(self):
        self.adr("First Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-002"])
        self.adr("Second Choice", "ADR" "-002", status="superseded", supersedes=["ADR" "-001"], superseded_by=["ADR" "-003"])
        self.adr("Third Choice", "ADR" "-003", supersedes=["ADR" "-002"])
        self.assertClean()

    def test_supersedes_an_unknown_number_is_an_error(self):
        self.adr("New Choice", "ADR" "-002", supersedes=["ADR" "-001"])
        self.assertFinding(ERROR, "`supersedes` names ADR" "-001, which no document carries")

    def test_superseded_by_an_unknown_number_is_an_error(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-009"])
        self.assertFinding(ERROR, "`superseded_by` names ADR" "-009, which no document carries")

    def test_a_supersede_without_the_back_link_is_an_error(self):
        self.adr("Old Choice", "ADR" "-001")
        self.adr("New Choice", "ADR" "-002", supersedes=["ADR" "-001"])
        self.assertFinding(ERROR, "does not list ADR" "-002 in `superseded_by`")

    def test_a_superseded_by_without_the_back_link_is_an_error(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-002"])
        self.adr("New Choice", "ADR" "-002")
        self.assertFinding(ERROR, "does not list ADR" "-001 in `supersedes`")

    def test_a_superseded_status_with_no_successor_is_an_error(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded")
        self.assertFinding(ERROR, "status is superseded but `superseded_by` is empty")

    def test_a_successor_with_a_status_that_is_not_superseded_is_an_error(self):
        self.adr("Old Choice", "ADR" "-001", superseded_by=["ADR" "-002"])
        self.adr("New Choice", "ADR" "-002", supersedes=["ADR" "-001"])
        self.assertFinding(ERROR, "so the status must be `superseded`")

    def test_a_record_that_supersedes_itself_is_an_error(self):
        self.adr("Odd Choice", "ADR" "-001", supersedes=["ADR" "-001"])
        self.assertFinding(ERROR, "names the record itself")

    def test_an_entry_that_is_not_an_adr_number_is_an_error(self):
        self.adr("Odd Choice", "ADR" "-001", supersedes=["Old Choice"])
        self.assertFinding(ERROR, "`supersedes` entry `Old Choice` is not `ADR-NNN`")

    def test_a_loop_of_two_is_an_error(self):
        self.adr("First Choice", "ADR" "-001", status="superseded", supersedes=["ADR" "-002"], superseded_by=["ADR" "-002"])
        self.adr("Second Choice", "ADR" "-002", status="superseded", supersedes=["ADR" "-001"], superseded_by=["ADR" "-001"])
        self.assertFinding(ERROR, "loops back on itself (ADR" "-001 -> ADR" "-002 -> ADR" "-001)")

    def test_a_loop_of_three_is_found_once(self):
        self.adr("First Choice", "ADR" "-001", status="superseded", supersedes=["ADR" "-003"], superseded_by=["ADR" "-002"])
        self.adr("Second Choice", "ADR" "-002", status="superseded", supersedes=["ADR" "-001"], superseded_by=["ADR" "-003"])
        self.adr("Third Choice", "ADR" "-003", status="superseded", supersedes=["ADR" "-002"], superseded_by=["ADR" "-001"])
        self.assertEqual(len(self.find(ERROR, "loops back on itself")), 1)

    def test_a_record_may_supersede_two_older_ones(self):
        self.adr("First Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-003"])
        self.adr("Second Choice", "ADR" "-002", status="superseded", superseded_by=["ADR" "-003"])
        self.adr("Third Choice", "ADR" "-003", supersedes=["ADR" "-001", "ADR" "-002"])
        self.assertClean()

    def test_the_table_must_list_the_same_numbers(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-002"], )
        self.adr("New Choice", "ADR" "-002", supersedes=["ADR" "-001"], )
        path = self.root / "guidance/New Choice/New Choice.md"
        path.write_text(path.read_text(encoding="utf-8").replace("| Supersedes | ADR" "-001 |", "| Supersedes | ADR" "-009 |"),
                        encoding="utf-8")
        self.assertFinding(ERROR, "field table's Supersedes differ")

    def test_a_table_link_around_the_number_still_agrees(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-002"])
        self.adr("New Choice", "ADR" "-002", supersedes=["ADR" "-001"], )
        path = self.root / "guidance/New Choice/New Choice.md"
        path.write_text(path.read_text(encoding="utf-8").replace("| Supersedes | ADR" "-001 |", "| Supersedes | [[Old Choice]] (ADR" "-001) |"),
                        encoding="utf-8")
        self.assertEqual(self.find(ERROR, "Supersedes differ"), [])

    def test_supersede_fields_on_a_non_adr_are_a_warning(self):
        self.doc(fm={"supersedes": ["ADR" "-001"]})
        self.assertFinding(WARN, "`supersedes` is only for decision records")


class TestReference(Base):
    def ref(self, **fm):
        return self.doc("Sample Standard", "reference", fm=fm)

    def approved(self, **fm):
        base = {"status": "approved", "approver": "Sam Roe", "approved": "2026-11-02"}
        base.update(fm)
        return self.ref(**base)

    def test_a_draft_standard_needs_no_review_date(self):
        self.ref()
        self.assertClean()

    def test_an_approved_standard_without_review_by_is_an_error(self):
        self.approved()
        self.assertFinding(ERROR, "approved standard has no `review_by`")

    def test_an_approved_standard_with_a_future_review_date_is_clean(self):
        self.approved(review_by="2027-11-02")
        self.assertClean()

    def test_an_approved_standard_past_its_review_date_is_a_warning(self):
        self.approved(review_by="2026-12-01")
        result = self.lint()
        self.assertFinding(WARN, "review_by` 2026-12-01 has passed", result)
        self.assertEqual(result.errors, [])

    def test_a_review_date_of_today_is_not_past(self):
        self.approved(review_by="2026-12-15")
        self.assertClean()

    def test_a_review_date_that_is_not_a_date_is_an_error(self):
        self.approved(review_by="next year")
        self.assertFinding(ERROR, "`review_by` is not a YYYY-MM-DD date")

    def test_review_by_on_another_type_is_a_warning(self):
        self.doc(fm={"review_by": "2027-01-01"})
        self.assertFinding(WARN, "`review_by` is only for references")

    def test_the_table_review_by_must_agree(self):
        self.approved(review_by="2027-11-02")
        path = self.root / "guidance/Sample Standard/Sample Standard.md"
        path.write_text(path.read_text(encoding="utf-8").replace("| Review by | 2027-11-02 |", "| Review by | 2028-01-01 |"),
                        encoding="utf-8")
        self.assertFinding(ERROR, "field table's Review by differ")


class TestFactCheck(Base):
    def test_a_recent_fact_check_is_clean(self):
        self.doc(fm={"fact_checked": "2026-11-15", "updated": "2026-11-01"})
        self.assertClean()

    def test_a_fact_check_older_than_180_days_is_a_warning(self):
        self.doc(fm={"fact_checked": "2026-05-01", "created": "2026-04-01", "updated": "2026-04-01"},
                 history=[("0.1", "2026-04-01", "Pat Doe", "x")])
        self.assertFinding(WARN, "`fact_checked` is 228 days old")

    def test_exactly_180_days_is_not_old(self):
        self.doc(fm={"fact_checked": "2026-06-18", "created": "2026-04-01", "updated": "2026-04-01"},
                 history=[("0.1", "2026-04-01", "Pat Doe", "x")])
        self.assertEqual(self.find(WARN, "days old"), [])

    def test_a_document_revised_after_its_fact_check_is_a_warning(self):
        self.doc(fm={"fact_checked": "2026-11-01", "updated": "2026-11-09"}, history=[("0.1", "2026-11-09", "Pat Doe", "x")])
        self.assertFinding(WARN, "revised on 2026-11-09, after its fact check on 2026-11-01")

    def test_a_fact_check_date_that_is_not_a_date_is_an_error(self):
        self.doc(fm={"fact_checked": "soon"})
        self.assertFinding(ERROR, "`fact_checked` is not a YYYY-MM-DD date")

    def test_no_fact_check_date_means_no_freshness_warning(self):
        self.doc()
        self.assertEqual(self.find(WARN, "fact"), [])

    def test_a_profile_that_does_not_use_the_fact_check_gives_no_warning(self):
        self.doc(fm={"fact_checked": "2025-01-01"})
        self.assertEqual(self.lint(NO_FACT).warnings, [])


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = g.main(argv)
        except SystemExit as exit_:
            code = exit_.code
    return code, out.getvalue(), err.getvalue()


class TestCommandLine(Base):
    def setUp(self):
        super().setUp()
        self.put(".vault-kit.yml", PROFILE_TEXT)

    def run_cli(self, *extra):
        return run_main(["--vault", str(self.root), "--today", "2026-12-15", *extra])

    def test_a_clean_vault_exits_zero_and_prints_the_summary(self):
        self.doc()
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("guidance: 1 documents, 0 errors, 0 warnings; next ADR number ADR" "-001", out)

    def test_an_error_exits_one_and_prints_the_line(self):
        self.doc(fm={"status": "final"}, rows={"status": "final"})
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("ERROR guidance/Sample Plan/Sample Plan.md: status `final` is not a known status", out)

    def test_a_warning_alone_exits_zero(self):
        self.doc(fm={"summary": Raw("")})
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("WARN guidance/Sample Plan/Sample Plan.md: no `summary` yet", out)

    def test_errors_print_before_warnings(self):
        self.doc("Alpha Plan", fm={"summary": Raw("")})
        self.doc("Beta Plan", fm={"status": "final"}, rows={"status": "final"})
        _, out, _ = self.run_cli()
        lines = [l for l in out.splitlines() if l.startswith(("ERROR", "WARN"))]
        self.assertEqual([l.split()[0] for l in lines], sorted(l.split()[0] for l in lines))

    def test_the_next_adr_number_is_in_the_summary(self):
        self.doc("First Choice", "adr", fm={"number": "ADR" "-007"})
        _, out, _ = self.run_cli()
        self.assertIn("next ADR number ADR" "-008", out)

    def test_a_profile_with_the_zone_off_prints_one_line_and_exits_zero(self):
        self.put(".vault-kit.yml", "profile: strict\nzones:\n  notes: notes\n")
        self.doc(fm={"status": "final"})
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIn("no guidance zone", out)

    def test_a_missing_vault_exits_two(self):
        code, _, err = run_main(["--vault", str(self.root / "nowhere")])
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

    def test_a_bad_profile_exits_two(self):
        self.put(".vault-kit.yml", "profile: loud\n")
        code, _, err = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("profile", err)

    def test_an_explicit_profile_file_wins(self):
        other = self.put("other.yml", "profile: strict\nzones:\n  notes: notes\n")
        self.doc()
        code, out, _ = self.run_cli("--profile", str(other))
        self.assertEqual(code, 0)
        self.assertIn("no guidance zone", out)

    def test_a_bad_today_value_is_refused(self):
        code, _, _ = run_main(["--vault", str(self.root), "--today", "tomorrow"])
        self.assertEqual(code, 2)

    @unittest.skipUnless(HAS_GIT, "git is not installed")
    def test_staged_lints_the_index_not_the_working_tree(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.doc(fm={"status": "final"}, rows={"status": "final"})
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)
        self.doc()  # the working tree is fixed, the index is not
        code, out, _ = self.run_cli("--staged")
        self.assertEqual(code, 1)
        self.assertIn("is not a known status", out)
        self.assertEqual(self.run_cli()[0], 0)

    @unittest.skipUnless(HAS_GIT, "git is not installed")
    def test_staged_outside_a_repository_exits_two(self):
        self.doc()
        code, _, err = self.run_cli("--staged")
        self.assertEqual(code, 2)
        self.assertIn("could not read the staged files", err)

    def test_the_lint_does_not_change_any_file(self):
        self.doc(fm={"status": "final"})
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.run_cli()
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before)


class TestNoteLintStaysSeparate(Base):
    def test_the_note_lint_still_skips_the_zone_with_one_warning_that_names_this_tool(self):
        self.put("notes/A Note.md", note_text())
        self.doc(fm={"status": "final"})
        result = vault_lint.lint_vault(self.root, STRICT, TODAY)
        guidance = [f for f in result.findings if f.rel == "guidance"]
        self.assertEqual(len(guidance), 1)
        self.assertIn("vault_guidance.py", guidance[0].message)
        self.assertEqual([f for f in result.errors], [])

    def test_the_guidance_lint_is_not_wired_into_the_commit_gate(self):
        gate = (Path(__file__).resolve().parent / "vault_gate.py").read_text(encoding="utf-8")
        self.assertNotIn("vault_guidance", gate)


class TestIndex(Base):
    STAMP = "Generated by vault-kit (`vault_index.py`) on 2026-12-15. Do not edit by hand."

    def index(self, profile=None):
        return g.build_index(self.root, profile or self.profile, self.STAMP, TODAY)

    def test_no_documents_means_no_index(self):
        self.assertIsNone(self.index())

    def test_a_profile_without_the_zone_means_no_index(self):
        self.doc()
        self.assertIsNone(self.index(OFF))

    def test_the_index_lists_each_document_with_its_status_and_summary(self):
        self.doc("Alpha Plan")
        count, text = self.index()
        self.assertEqual(count, 1)
        self.assertIn("| [[Alpha Plan]] | proposal | draft | 0.1 | 2026-11-01 | 0 | A sample plan that shows the layout. |", text)
        self.assertIn(self.STAMP, text)

    def test_the_index_counts_statuses(self):
        self.doc("Alpha Plan")
        self.doc("Beta Plan", fm={"status": "review"})
        self.doc("Gamma Plan", fm={"status": "review"})
        self.assertIn("3 documents: 1 draft, 2 review.", self.index()[1])

    def test_the_index_counts_open_blanks(self):
        self.doc("Alpha Plan", before="- _TBD: a figure_\n- _TBD_\n\n")
        self.assertIn("| 2 |", self.index()[1])

    def test_the_decision_log_is_in_number_order_with_the_next_free_number(self):
        self.doc("Second Choice", "adr", fm={"number": "ADR" "-002"})
        self.doc("First Choice", "adr", fm={"number": "ADR" "-001"})
        text = self.index()[1]
        self.assertLess(text.index("| ADR" "-001 |"), text.index("| ADR" "-002 |"))
        self.assertIn("Next free ADR number: ADR" "-003.", text)

    def test_the_decision_log_shows_supersede_links(self):
        self.doc("Old Choice", "adr", fm={"number": "ADR" "-001", "status": "superseded", "superseded_by": ["ADR" "-002"]})
        self.doc("New Choice", "adr", fm={"number": "ADR" "-002", "supersedes": ["ADR" "-001"]})
        text = self.index()[1]
        self.assertIn("| ADR" "-001 | [[Old Choice]] | superseded | — | ADR" "-002 |", text)
        self.assertIn("| ADR" "-002 | [[New Choice]] | draft | ADR" "-001 | — |", text)

    def test_with_no_adrs_the_next_number_is_one(self):
        self.doc()
        self.assertIn("Next free ADR number: ADR" "-001.", self.index()[1])

    def test_a_standard_past_its_review_date_is_named(self):
        self.doc("Sample Standard", "reference", fm={"status": "approved", "approver": "Sam Roe", "approved": "2025-01-01",
                                                      "review_by": "2026-01-01"})
        self.assertIn("- [[Sample Standard]] (review by 2026-01-01)", self.index()[1])

    def test_a_current_standard_is_not_named(self):
        self.doc("Sample Standard", "reference", fm={"status": "approved", "approver": "Sam Roe", "approved": "2026-01-01",
                                                      "review_by": "2027-01-01"})
        self.assertNotIn("past their review date", self.index()[1])

    def test_a_pipe_in_a_summary_does_not_break_the_table(self):
        self.doc(fm={"summary": "Either a | b"})
        self.assertIn("Either a \\| b", self.index()[1])

    def test_a_document_that_cannot_be_read_is_left_out_of_the_index(self):
        self.put("guidance/Broken Plan/Broken Plan.md", "no frontmatter\n")
        self.assertIsNone(self.index())

    def test_vault_index_writes_index_guidance_and_links_it_from_the_router(self):
        self.put("notes/A Note.md", note_text())
        self.doc()
        files = vault_index.build(self.root, STRICT, TODAY, use_git=False)
        self.assertIn("index-guidance.md", files)
        self.assertIn("| [[index-guidance]] | 1 |", files["index.md"])
        self.assertTrue(vault_index.STAMP_WORDS in files["index-guidance.md"].split("\n\n")[1])

    def test_vault_index_has_no_guidance_file_when_the_zone_is_off(self):
        self.put("notes/A Note.md", note_text())
        self.doc()
        files = vault_index.build(self.root, OFF, TODAY, use_git=False)
        self.assertNotIn("index-guidance.md", files)
        self.assertNotIn("index-guidance", files["index.md"])

    def test_the_generated_guidance_index_is_not_a_rename_or_lint_target(self):
        self.put("notes/A Note.md", note_text())
        self.doc()
        vault_index.write_indexes(self.root, vault_index.build(self.root, STRICT, TODAY, use_git=False))
        self.assertTrue(vault_index.is_generated(self.root / "index-guidance.md"))
        self.assertEqual(self.lint().errors, [])


class TestVocabularies(Base):
    """Literals, not loops over the constants: a test that iterates `g.REQUIRED` passes when the tuple shrinks."""

    def test_each_required_field_is_reported_missing(self):
        for key in ("title", "type", "status", "version", "created", "updated", "author"):
            with self.subTest(key=key):
                self.doc(drop_fm=[key])
                self.assertFinding(ERROR, f"missing `{key}`")

    def test_each_status_is_known(self):
        for status in ("draft", "review", "approved", "superseded", "withdrawn"):
            fm = {"status": status}
            if status == "approved":
                fm.update(approver="Sam Roe", approved="2026-11-01")
            self.doc(f"Doc {status.title()}", fm=fm)
        self.assertEqual([f for f in self.lint().errors if "known status" in f.message], [])

    def test_each_core_row_is_required_in_the_field_table(self):
        for label in ("Type", "Status", "Version", "Created", "Last revised", "Author"):
            with self.subTest(label=label):
                self.doc(drop_rows=[label])
                self.assertFinding(ERROR, f"no `{label}` row")

    def test_an_impossible_approved_date_is_an_error(self):
        self.doc(fm={"status": "approved", "approver": "Sam Roe", "approved": "2026-13-45"})
        self.assertFinding(ERROR, "`approved` is not a YYYY-MM-DD date")

    def test_a_number_written_as_a_list_is_an_error(self):
        self.doc("First Choice", "adr", fm={"number": ["ADR" "-001"]})
        self.assertFinding(ERROR, "`number` must be a single value")

    def test_a_number_with_two_digits_is_an_error(self):
        self.doc("First Choice", "adr", fm={"number": "ADR" "-01"})
        self.assertFinding(ERROR, "not `ADR-NNN`")

    def test_a_fact_check_of_181_days_is_old(self):
        self.doc(fm={"fact_checked": "2026-06-17", "created": "2026-04-01", "updated": "2026-04-01"},
                 history=[("0.1", "2026-04-01", "Pat Doe", "x")])
        self.assertFinding(WARN, "`fact_checked` is 181 days old")

    def test_a_placeholder_spanning_lines_is_not_a_placeholder(self):
        self.doc(before="Use {{ a\nb }} in a template.\n\n")
        self.assertClean()

    def test_a_placeholder_in_the_frontmatter_is_found(self):
        self.doc(fm={"summary": Raw("'{{summary}}'")})
        self.assertFinding(ERROR, "template placeholder `{{summary}}`")


class TestBodyReaders(unittest.TestCase):
    def test_headings_levels_titles_and_closing_hashes(self):
        got = g.headings("###### Six\n####### Seven\n## Closed ##\n#   Spaced   \n```\n# fenced\n```\n# After")
        self.assertEqual(got, [(6, "Six", 0), (2, "Closed", 2), (1, "Spaced", 3), (1, "After", 7)])

    def test_split_cells_honors_escaped_pipes(self):
        self.assertEqual(g.split_cells("| a\\|b | c |"), ["a|b", "c"])
        self.assertEqual(g.split_cells("| a | b\\|"), ["a", "b|"])

    def test_table_rows_keep_an_all_blank_row_and_drop_separators_with_colons(self):
        rows = g.table_rows(["| | |", "|:---|---:|", "| a | b |", "not a row", "|---|---|"])
        self.assertEqual(rows, [["", ""], ["a", "b"]])

    def test_field_table_skips_a_one_cell_row_and_reads_a_last_row_with_no_newline(self):
        text = "# T\n\n| Field | Value |\n|---|---|\n| Status | draft |\n| Lonely |\n| Author | Pat"
        self.assertEqual(g.field_table(text), ("T", {"Status": "draft", "Author": "Pat"}))
        self.assertEqual(g.field_table("# T\n\n| field | v |\n|---|---|\n"), ("T", {}))

    def test_revision_rows_stop_at_the_next_h2(self):
        body = ("# T\n\n## Revision history\n\n| Version | Date |\n|---|---|\n| 0.1 | 2026-11-01 |\n\n"
                "## Appendix\n\n| 9.9 | 2099-01-01 |\n")
        self.assertEqual(g.revision_rows(body), ([["0.1", "2026-11-01"]], False))

    def test_revision_rows_find_the_exact_title_among_h2s_and_ignore_h3s(self):
        rows = "| Version | Date |\n|---|---|\n| 0.1 | 2026-11-01 |\n"
        self.assertEqual(g.revision_rows("## Reviewers\n\n- Lee\n\n## Revision history\n\n" + rows),
                         ([["0.1", "2026-11-01"]], True))
        self.assertEqual(g.revision_rows("## Revision history\n\n" + rows + "\n### Notes\n"),
                         ([["0.1", "2026-11-01"]], True))
        self.assertEqual(g.revision_rows("# T\n\n## Other\n"), (None, True))

    def test_empty_values(self):
        for value in ("", " ", "—", " - ", "–"):
            with self.subTest(value=value):
                self.assertTrue(g._empty(value))
        self.assertFalse(g._empty("x"))

    def test_text_and_items(self):
        self.assertEqual(g._text({"a": 5}, "a"), "")
        self.assertEqual(g._items({"a": ""}, "a"), [])
        self.assertEqual(g._items({"a": "x"}, "a"), ["x"])
        self.assertEqual(g._items({"a": ["x", "y"]}, "a"), ["x", "y"])

    def test_plain_drops_emphasis_ticks_and_edge_space(self):
        self.assertEqual(g._plain(" **Pat** `Doe`  "), "Pat Doe")

    def test_cell_list_reads_links_with_aliases_and_headings(self):
        self.assertEqual(g._cell_list("[[Real Note|alias]], [[ Other ]], [[Head#Sec]]"), ["Real Note", "Other", "Head"])
        self.assertEqual(g._cell_list("—"), [])

    def test_cell_list_splits_names_outside_brackets_and_drops_blanks(self):
        self.assertEqual(g._cell_list("Lee Kim (Data, Platform), Sam [x, y], Roe"),
                         ["Lee Kim (Data, Platform)", "Sam [x, y]", "Roe"])
        self.assertEqual(g._cell_list("a, , b"), ["a", "b"])

    def test_num_reads_only_a_whole_adr_number(self):
        self.assertEqual(g._num(" ADR" "-001 "), 1)
        self.assertEqual(g._num("ADR" "-0007"), 7)
        self.assertIsNone(g._num("ADR" "-001x"))

    def test_loops_start_at_the_smallest_member_and_are_reported_once(self):
        self.assertEqual(g._loops({5: [7], 7: [6], 6: [7]}), [[6, 7]])
        self.assertEqual(g._loops({1: [2], 2: [1, 1]}), [[1, 2]])
        self.assertEqual(g._loops({1: [2], 2: [1], 3: [4], 4: [3]}), [[1, 2], [3, 4]])
        self.assertEqual(g._loops({1: [2, 3], 2: [4], 3: [4], 4: []}), [])


class TestLayoutEdges(Base):
    def test_a_loose_file_names_the_folder_and_file_to_use(self):
        self.put("guidance/Loose Plan.md", make(name="Loose Plan"))
        self.assertFinding(ERROR, "`guidance/Loose Plan/Loose Plan.md`")

    def test_a_loose_file_with_an_uppercase_extension_is_an_error(self):
        self.put("guidance/Loose Plan.MD", make(name="Loose Plan"))
        self.assertFinding(ERROR, "lives in its own folder")

    def test_an_uppercase_extension_inside_a_folder_counts_as_markdown(self):
        self.put("guidance/Sample Plan/Other Name.MD", make())
        self.assertFinding(ERROR, "holds `Other Name.MD` but no `Sample Plan.md`")

    def test_a_folder_that_is_named_like_the_file_is_not_the_file(self):
        (self.root / "guidance" / "Sample Plan" / "Sample Plan.md").mkdir(parents=True)
        self.assertFinding(ERROR, "no `Sample Plan.md` inside the folder")

    def test_a_folder_with_only_a_readme_is_reported_as_having_no_document(self):
        self.put("guidance/Sample Plan/README.md", "hello\n")
        self.assertFinding(ERROR, "no `Sample Plan.md` inside the folder")
        self.assertEqual(self.find(ERROR, "holds"), [])

    def test_a_readme_beside_the_document_is_an_error_but_not_also_a_second_document(self):
        self.doc()
        self.put("guidance/Sample Plan/index.md", "hello\n")
        self.assertEqual(self.find(WARN, "holds one document"), [])

    def test_a_note_nested_below_the_notes_folder_is_found(self):
        self.doc()
        self.put("guidance/Sample Plan/notes/deeper/Evidence.md", "evidence\n")
        self.assertFinding(ERROR, "belongs in the vault's notes zone", rel="deeper/Evidence.md")

    def test_the_notes_folder_defaults_to_notes_when_the_profile_has_no_notes_zone(self):
        profile = vault_profile.parse_profile("profile: strict\nzones:\n  guidance: guidance\n")
        self.doc()
        self.put("guidance/Sample Plan/notes/Evidence.md", "evidence\n")
        self.assertFinding(ERROR, "belongs in the vault's notes zone", self.lint(profile))

    def test_a_dated_name_gets_no_date_warning_when_the_profile_forbids_dates(self):
        self.put("guidance/2026-11-01 Sample Plan/2026-11-01 Sample Plan.md", make(name="2026-11-01 Sample Plan"))
        self.assertEqual(self.find(WARN, "carries no date"), [])

    def test_a_note_with_the_same_name_in_the_same_case_is_an_error(self):
        self.put("notes/Sample Plan.md", note_text())
        self.doc()
        self.assertFinding(ERROR, "also used by notes/Sample Plan.md")

    def test_two_documents_whose_names_differ_only_by_case_are_reported(self):
        self.doc("Alpha Plan")
        self.doc("Beta Plan")
        docs, findings = g.load_documents(self.root, STRICT)
        docs[1].folder = "alpha plan"
        with mock.patch.object(g, "load_documents", return_value=(docs, findings)):
            result = self.lint()
        self.assertFinding(ERROR, "name `alpha plan` is also used by guidance/Alpha Plan/Alpha Plan.md", result)


class TestHeaderEdges(Base):
    def test_a_file_that_is_not_utf8_has_one_finding(self):
        self.put("guidance/Sample Plan/Sample Plan.md", b"---\ntitle: caf\xe9\n---\n")
        self.assertEqual(len(self.lint().findings), 1)

    def test_an_unclosed_frontmatter_has_one_finding(self):
        self.put("guidance/Sample Plan/Sample Plan.md", "---\ntitle: Sample Plan\n# Sample Plan\n")
        self.assertEqual(len(self.lint().findings), 1)

    def test_an_empty_list_field_is_not_a_scalar(self):
        self.doc(fm={"partners": Raw("")})
        self.assertEqual(self.find(ERROR, "must be a list"), [])

    def test_a_required_field_written_as_an_empty_list_is_missing(self):
        self.doc(fm={"author": Raw("[]")})
        self.assertFinding(ERROR, "missing `author`")

    def test_a_three_part_version_is_not_major_minor(self):
        self.doc(fm={"version": "1.0.1"}, history=[("1.0.1", "2026-11-01", "Pat Doe", "x")])
        self.assertFinding(ERROR, "not `major.minor`")

    def test_a_missing_version_is_reported_once_not_as_a_bad_shape(self):
        self.doc(drop_fm=["version"])
        self.assertEqual(self.find(ERROR, "not `major.minor`"), [])

    def test_a_link_inside_the_frontmatter_is_not_checked_as_a_body_link(self):
        self.doc(fm={"summary": Raw("'See [[Ghost Note]] here'")})
        self.assertClean()

    def test_a_missing_title_does_not_also_differ_from_the_h1(self):
        self.doc(drop_fm=["title"])
        self.assertEqual(self.find(ERROR, "H1 differ"), [])

    def test_the_type_label_may_carry_emphasis(self):
        self.doc(rows={"type": Raw("**Proposal**")})
        self.assertClean()

    def test_a_scalar_cell_may_carry_code_ticks(self):
        self.doc(rows={"status": Raw("`draft`")})
        self.assertClean()

    def test_a_document_with_no_field_table_does_not_also_miss_every_row(self):
        path = self.doc()
        text = "\n".join(l for l in path.read_text(encoding="utf-8").split("\n") if not l.startswith("|") or "Version | Date" in l
                         or l.startswith("|---|---|---|---|") or l[:3] == "| 0")
        path.write_text(text, encoding="utf-8")
        self.assertEqual(self.find(ERROR, "field table has no"), [])

    def test_related_in_the_table_may_be_in_any_order(self):
        self.put("notes/Real Note.md", note_text())
        self.put("notes/Other Note.md", note_text())
        self.doc(fm={"related": ["Real Note", "Other Note"]}, rows={"related": Raw("[[Real Note]], [[Other Note]]")})
        self.assertClean()

    def test_a_history_row_with_one_cell_is_an_error_not_a_crash(self):
        self.doc(history=[("0.1",)])
        self.assertFinding(ERROR, "needs a `major.minor` version")

    def test_a_long_bad_history_row_is_cut_in_the_message(self):
        self.doc(history=[("one", "2026-11-01", "Pat Doe", "x" * 80)])
        cut = ("one | 2026-11-01 | Pat Doe | " + "x" * 80)[:40]
        self.assertFinding(ERROR, f"a YYYY-MM-DD date: `{cut}`")

    def test_a_bad_updated_date_is_not_also_compared_with_the_history(self):
        self.doc(fm={"updated": "11/01/2026"}, history=[("0.1", "2026-11-01", "Pat Doe", "x")])
        self.assertEqual(self.find(ERROR, "but the newest revision-history row"), [])

    def test_a_bad_version_is_not_also_compared_with_the_history(self):
        self.doc(fm={"version": "1"}, rows={"version": "1"}, history=[("0.1", "2026-11-01", "Pat Doe", "x")])
        self.assertEqual(self.find(ERROR, "but the newest revision-history row"), [])

    def test_a_why_heading_below_h2_does_not_count(self):
        self.doc(sections="### Why this document\n\n- x\n\n## Executive writeup\n\n- y\n\n")
        self.assertFinding(WARN, "no `## Why this document` section")

    def test_an_unknown_type_gets_no_executive_writeup_warning(self):
        self.doc(fm={"type": "memo"}, rows={"type": "Memo"}, sections="## Why this document\n\n- x\n\n")
        self.assertEqual(self.find(WARN, "Executive writeup"), [])

    def test_superseded_by_on_a_non_adr_is_a_warning(self):
        self.doc(fm={"superseded_by": ["ADR" "-001"]})
        self.assertFinding(WARN, "`superseded_by` is only for decision records")

    def test_a_draft_standard_with_a_past_review_date_is_not_warned(self):
        self.doc("Sample Standard", "reference", fm={"review_by": "2020-01-01"})
        self.assertClean()

    def test_an_approved_standard_with_a_bad_review_date_is_not_also_past_due(self):
        self.doc("Sample Standard", "reference", fm={"status": "approved", "approver": "Sam Roe",
                                                     "approved": "2026-11-02", "review_by": "1/1/2020"})
        self.assertFinding(ERROR, "`review_by` is not a YYYY-MM-DD date")
        self.assertEqual(self.find(WARN, "has passed"), [])


class TestAdrEdges(Base):
    def adr(self, name, number, **fm):
        return self.doc(name, "adr", fm={"number": number, **fm})

    def test_exactly_five_missing_numbers_are_listed_without_an_ellipsis(self):
        self.adr("Sixth Choice", "ADR" "-006")
        self.assertFinding(WARN, "ADR" "-005: a number is never reused")

    def test_the_gap_warning_sits_on_the_highest_record(self):
        self.adr("First Choice", "ADR" "-001")
        self.adr("Fourth Choice", "ADR" "-004")
        self.assertFinding(WARN, "ADR numbers skip", rel="Fourth Choice")

    def test_a_record_with_no_number_adds_no_supersede_noise(self):
        self.adr("First Choice", "ADR" "-001")
        self.adr("Odd Choice", Raw(""), supersedes=["ADR" "-001"])
        self.assertFinding(ERROR, "ADR has no `number`")
        self.assertEqual(self.find(ERROR, "does not list"), [])

    def test_the_superseded_side_names_the_successor(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-002"])
        self.adr("New Choice", "ADR" "-002")
        self.assertFinding(ERROR, "is superseded by ADR" "-002, but")

    def test_a_loop_is_reported_on_its_smallest_record(self):
        self.adr("First Choice", "ADR" "-001", status="superseded", supersedes=["ADR" "-002"], superseded_by=["ADR" "-002"])
        self.adr("Second Choice", "ADR" "-002", status="superseded", supersedes=["ADR" "-001"], superseded_by=["ADR" "-001"])
        self.assertFinding(ERROR, "loops back on itself", rel="First Choice")

    def test_the_superseded_by_table_cell_may_wrap_the_number_in_a_link(self):
        self.adr("Old Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-002"])
        self.adr("New Choice", "ADR" "-002", supersedes=["ADR" "-001"])
        path = self.root / "guidance/Old Choice/Old Choice.md"
        path.write_text(path.read_text(encoding="utf-8").replace("| Superseded by | ADR" "-002 |",
                                                                 "| Superseded by | [[New Choice]] (ADR" "-002) |"),
                        encoding="utf-8")
        self.assertEqual(self.find(ERROR, "Superseded by differ"), [])

    def test_the_supersedes_table_cell_may_list_the_numbers_in_any_order(self):
        self.adr("First Choice", "ADR" "-001", status="superseded", superseded_by=["ADR" "-003"])
        self.adr("Second Choice", "ADR" "-002", status="superseded", superseded_by=["ADR" "-003"])
        self.adr("Third Choice", "ADR" "-003", supersedes=["ADR" "-001", "ADR" "-002"])
        path = self.root / "guidance/Third Choice/Third Choice.md"
        path.write_text(path.read_text(encoding="utf-8").replace("| Supersedes | ADR" "-001, ADR" "-002 |",
                                                                 "| Supersedes | ADR" "-002, ADR" "-001 |"),
                        encoding="utf-8")
        self.assertEqual(self.find(ERROR, "Supersedes differ"), [])


class TestFreshnessEdges(Base):
    def test_a_fact_check_on_the_day_of_the_last_revision_is_current(self):
        self.doc(fm={"fact_checked": "2026-11-01"})
        self.assertClean()

    def test_a_bad_updated_date_is_not_compared_with_the_fact_check(self):
        self.doc(fm={"fact_checked": "2026-11-01", "updated": "2026-13-45"})
        self.assertEqual(self.find(WARN, "revised on"), [])

    def test_ages_are_measured_from_the_date_given(self):
        self.doc(fm={"fact_checked": "2026-11-15", "updated": "2026-11-01"})
        self.assertFinding(WARN, "days old", self.lint(today=date(2030, 1, 1)))


class TestSecretsAndAllow(Base):
    ADDRESS = "pat.personal" "@gmail.com"

    def test_a_personal_email_is_an_error_unless_allowed(self):
        self.doc(before=f"Write to {self.ADDRESS} today.\n\n")
        self.assertFinding(ERROR, "rule `email`")
        result = g.lint_guidance(self.root, STRICT, TODAY, allow=({self.ADDRESS}, set()))
        self.assertEqual(self.find(ERROR, "rule `email`", result), [])

    def test_the_profile_allowlist_file_is_read(self):
        profile = vault_profile.parse_profile(PROFILE_TEXT + "allowlist: allow.txt\n")
        self.put("allow.txt", self.ADDRESS + "\n")
        self.doc(before=f"Write to {self.ADDRESS} today.\n\n")
        self.assertEqual(self.find(ERROR, "rule `email`", self.lint(profile)), [])


class TestIndexEdges(Base):
    STAMP = "Generated by vault-kit (`vault_index.py`) on 2026-12-15. Do not edit by hand."

    def index(self):
        return g.build_index(self.root, STRICT, self.STAMP, TODAY)

    def test_status_counts_follow_the_status_order_with_unknown_last(self):
        self.doc("Alpha Plan", fm={"status": "approved", "approver": "Sam Roe", "approved": "2026-11-02"})
        self.doc("Beta Plan")
        self.doc("Gamma Plan", drop_fm=["status"])
        self.assertIn("3 documents: 1 draft, 1 approved, 1 unknown.", self.index()[1])

    def test_documents_are_ordered_by_type_then_name(self):
        self.doc("Zeta Design", "design")
        self.doc("Alpha Plan")
        self.doc("Beta Plan")
        text = self.index()[1]
        order = [text.index(f"| [[{n}]] |") for n in ("Zeta Design", "Alpha Plan", "Beta Plan")]
        self.assertEqual(order, sorted(order))

    def test_open_blanks_are_counted_in_the_body_only(self):
        self.doc("Alpha Plan", fm={"summary": "Figure _TBD here"})
        self.assertIn("| 0 | Figure _TBD here |", self.index()[1])

    def test_a_record_without_a_number_sorts_last_in_the_decision_log(self):
        self.doc("Odd Choice", "adr", fm={"number": Raw("")})
        self.doc("First Choice", "adr", fm={"number": "ADR" "-001"})
        text = self.index()[1]
        self.assertLess(text.index("| ADR" "-001 | [[First Choice]] |"), text.index("| — | [[Odd Choice]] |"))
        self.assertIn("Next free ADR number: ADR" "-002.", text)

    def test_no_adrs_means_no_decision_log_table(self):
        self.doc()
        self.assertNotIn("| number | decision", self.index()[1])

    def test_only_approved_standards_past_or_on_their_date_are_named_oldest_first(self):
        approved = {"status": "approved", "approver": "Sam Roe", "approved": "2020-01-01"}
        self.doc("Typed Plan", fm={**approved, "review_by": "2020-01-01"})
        self.doc("Draft Standard", "reference", fm={"review_by": "2020-01-01"})
        self.doc("Badly Dated Standard", "reference", fm={**approved, "review_by": "1/1/2020"})
        self.doc("Today Standard", "reference", fm={**approved, "review_by": "2026-12-15"})
        self.doc("Alpha Standard", "reference", fm={**approved, "review_by": "2026-12-01"})
        self.doc("Beta Standard", "reference", fm={**approved, "review_by": "2026-03-01"})
        named = [l for l in self.index()[1].split("## Standards past their review date")[1].splitlines() if l.startswith("- ")]
        self.assertEqual(named, ["- [[Beta Standard]] (review by 2026-03-01)", "- [[Alpha Standard]] (review by 2026-12-01)",
                                 "- [[Today Standard]] (review by 2026-12-15)"])

    def test_summary_whitespace_is_collapsed_and_the_text_ends_with_one_newline(self):
        self.doc(fm={"summary": "A  spaced   summary"})
        text = self.index()[1]
        self.assertIn("| A spaced summary |", text)
        self.assertTrue(text.endswith("\n") and not text.endswith("\n\n"))


class TestCommandLineEdges(Base):
    def test_the_today_option_sets_the_age_base(self):
        self.put(".vault-kit.yml", PROFILE_TEXT)
        self.doc(fm={"fact_checked": "2026-11-15", "updated": "2026-11-01"})
        _, out, _ = run_main(["--vault", str(self.root), "--today", "2030-01-01"])
        self.assertIn("days old", out)

    @unittest.skipUnless(HAS_GIT, "git is not installed")
    def test_the_today_option_applies_to_the_staged_lint_too(self):
        self.put(".vault-kit.yml", PROFILE_TEXT)
        self.doc(fm={"fact_checked": "2026-11-15", "updated": "2026-11-01"})
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)
        _, out, _ = run_main(["--vault", str(self.root), "--today", "2030-01-01", "--staged"])
        self.assertIn("days old", out)

    def test_a_vault_that_cannot_be_resolved_exits_two(self):
        with mock.patch.object(vault_profile, "resolve_vault", side_effect=vault_profile.ProfileError("no config")):
            code, _, err = run_main([])
        self.assertEqual(code, 2)
        self.assertIn("no config", err)


if __name__ == "__main__":
    unittest.main()
