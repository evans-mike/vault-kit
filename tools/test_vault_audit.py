"""Tests for vault_audit.py: the candidates for the periodic audit.

Every test builds its own vault in a temporary folder, so none needs a private file or a real vault.

Run: python -m unittest discover -s tools -p "test_*.py"
"""
import contextlib
import io
import re
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

import vault_audit as va
import vault_lint
import vault_profile

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample-vault"
TODAY = date(2026, 12, 10)
TODAY_TEXT = "2026-12-10"
FULL_PROFILE = ("profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n"
                "  topics: topics\n  systems: systems\n  sop: sop\n  guidance: guidance\n")
LIGHT_PROFILE = ("profile: light\nzones:\n  inbox: Inbox\n  notes: Reference\n  someday: Someday\n"
                 "  archive: Archive\n")
GUIDANCE_DOC = ("---\ntitle: x\ntype: proposal\nstatus: draft\nversion: '0.1'\ncreated: 2026-12-01\n"
                "updated: 2026-12-01\nauthor: M\n{extra}---\n\n{body}\n")


def note(type="note", extra="", body="- a fact\n", created="2026-12-01"):
    return f"---\ntype: {type}\nsummary: A short summary.\ncreated: {created}\n{extra}---\n\n{body}"


def guidance(extra="", body="# x"):
    return GUIDANCE_DOC.format(extra=extra, body=body)


def steps(count, verb="Run", style="{n}. "):
    return "".join(f"{style.format(n=n)}{verb} the thing number {n}.\n" for n in range(1, count + 1))


def part(text, heading):
    """The text of one report section: from its heading to the next heading or the summary."""
    start = text.find(f"## {heading}")
    if start < 0:
        return ""
    rest = text[start + 3:]
    ends = [m.start() for m in re.finditer(r"\n## |\nSummary: ", rest)]
    return rest[:ends[0]] if ends else rest


class AuditCase(unittest.TestCase):
    profile_text = FULL_PROFILE

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.put(".vault-kit.yml", self.profile_text)

    def put(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def load(self):
        profile = vault_profile.load_profile(self.root / ".vault-kit.yml")
        return profile, vault_lint.load_notes(self.root, profile), va.load_guidance(self.root, profile)

    def report(self, today=TODAY):
        profile, notes, docs = self.load()
        return "\n".join(va.report(notes, docs, profile, today, self.root))

    def run_main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = va.main(["--vault", str(self.root), "--today", TODAY_TEXT, *extra])
        return code, out.getvalue(), err.getvalue()

    def orphans(self):
        return part(self.report(), "Notes nothing links to")


class TestFamilies(AuditCase):
    def test_notes_sharing_title_words_and_a_topic_form_a_family(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        self.put("notes/Something Else Entirely.md", note())
        text = self.report()
        self.assertIn("## Families that overlap (1)\n\n"
                      "- [[Page Inventory Import]] (1 line), [[Page Inventory Master]] (1 line)\n"
                      "  - overlap: title word `inventory`; title word `page`; topic `ui`\n", text)
        self.assertNotIn("Something Else Entirely]] (1 line),", text)

    def test_a_score_of_two_is_not_a_family_and_three_is(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("notes/Page Report Master.md", note(extra="topics: [ui]\n"))
        self.assertNotIn("## Families", self.report())
        self.put("notes/Page Report Master.md", note(extra="topics: [ui, extra]\n"))
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui, extra]\n"))
        self.assertIn("## Families that overlap (1)", self.report())

    def test_a_shared_key_counts(self):
        self.put("notes/Alpha Note.md", note(extra="keys: [ZX-1]\ntopics: [t]\n"))
        self.put("notes/Beta Note.md", note(extra="keys: [ZX-1]\ntopics: [t]\n"))
        text = self.report()
        self.assertIn("  - overlap: key `ZX-1`; title word `note`; topic `t`\n", text)

    def test_a_direct_link_adds_two_to_the_score(self):
        self.put("notes/Alpha Plan.md", note(extra="topics: [x]\n", body="See [[Beta Plan]].\n"))
        self.put("notes/Beta Plan.md", note(extra="topics: [x]\n"))
        self.assertIn("  - overlap: linked; title word `plan`; topic `x`\n", self.report())
        self.put("notes/Alpha Plan.md", note(extra="topics: [x]\n"))
        self.assertNotIn("## Families", self.report())

    def test_a_link_in_either_direction_counts(self):
        self.put("notes/Alpha Plan.md", note(extra="topics: [x]\n"))
        self.put("notes/Beta Plan.md", note(extra="topics: [x]\n", body="See [[Alpha Plan]].\n"))
        self.assertIn("linked", self.report())

    def test_a_link_alone_never_makes_a_family(self):
        self.put("notes/Alpha One.md", note(body="See [[Beta Two]].\n"))
        self.put("notes/Beta Two.md", note())
        self.assertNotIn("## Families", self.report())

    def test_a_link_and_a_shared_related_entry_without_content_is_not_a_family(self):
        self.put("notes/Alpha One.md", note(extra="related: [Hub]\n", body="See [[Beta Two]].\n"))
        self.put("notes/Beta Two.md", note(extra="related: [Hub]\n"))
        self.put("notes/Hub.md", note())
        self.assertNotIn("## Families", self.report())

    def test_a_shared_related_entry_adds_to_the_score_but_not_the_content(self):
        self.put("notes/Alpha Plan.md", note(extra="related: [Hub]\ntopics: [x]\n"))
        self.put("notes/Beta Plan.md", note(extra="related: [Hub]\ntopics: [x]\n"))
        self.put("notes/Hub.md", note())
        self.assertIn("  - overlap: related target `Hub`; title word `plan`; topic `x`\n", self.report())

    def test_a_word_in_many_titles_does_not_make_a_family(self):
        for n in "abcdefghijkl":
            self.put(f"notes/Shared Word Topic{n}.md", note())
        self.assertNotIn("## Families", self.report())

    def test_a_title_word_is_common_above_three_notes(self):
        for name in ("One", "Two", "Three"):
            self.put(f"notes/Red Fox {name}.md", note(extra="topics: [t]\n"))
        text = self.report()
        self.assertIn("## Families that overlap (1)", text)
        self.assertIn("[[Red Fox One]] (1 line), [[Red Fox Three]] (1 line), [[Red Fox Two]] (1 line)", text)
        self.put("notes/Red Hen Four.md", note())
        self.assertNotIn("## Families", self.report())

    def test_a_title_word_is_common_above_eight_percent_of_a_large_vault(self):
        for n in range(8):
            self.put(f"notes/Orchid Moss Item{n}.md", note(extra="topics: [t]\n"))
        for n in range(92):
            self.put(f"notes/Filler Entry{n}.md", note())
        self.assertIn("## Families that overlap (1)", self.report())
        (self.root / "notes" / "Filler Entry0.md").unlink()
        self.put("notes/Orchid Moss Extra.md", note(extra="topics: [t]\n"))
        profile, notes, docs = self.load()
        self.assertEqual(len(notes), 100)
        self.assertNotIn("## Families", self.report())

    def test_a_date_prefix_and_stop_words_are_not_title_words(self):
        self.put("notes/2026-01-01 Alpha Of The Plan.md", note(extra="topics: [t]\n"))
        self.put("notes/2026-01-01 Beta Of The Report.md", note(extra="topics: [t]\n"))
        self.assertNotIn("## Families", self.report())
        _, notes, _ = self.load()
        self.assertEqual(va.title_words(notes[0]), {"alpha", "plan"})

    def test_one_letter_words_are_not_title_words(self):
        self.put("notes/Plan X Z.md", note())
        _, notes, _ = self.load()
        self.assertEqual(va.title_words(notes[0]), {"plan"})

    def test_a_family_chains_through_a_middle_note_and_lists_members_by_name(self):
        self.put("notes/Gamma Delta Alpha.md", note(extra="topics: [t]\n"))
        self.put("notes/Gamma Delta Beta.md", note(extra="topics: [t, u]\nkeys: [K1]\n"))
        self.put("notes/Epsilon Zeta Beta.md", note(extra="keys: [K1]\ntopics: [u]\n"))
        self.put("notes/Epsilon Zeta Omega.md", note(extra="topics: [u]\n"))
        text = self.report()
        self.assertIn("## Families that overlap (1)", text)
        self.assertIn("- [[Epsilon Zeta Beta]] (1 line), [[Epsilon Zeta Omega]] (1 line), "
                      "[[Gamma Delta Alpha]] (1 line), [[Gamma Delta Beta]] (1 line)\n", text)

    def test_larger_families_come_first_then_by_name(self):
        self.put("notes/Aaa Bbb One.md", note(extra="topics: [p]\n"))
        self.put("notes/Aaa Bbb Two.md", note(extra="topics: [p]\n"))
        self.put("notes/Ccc Ddd One.md", note(extra="topics: [q]\n"))
        self.put("notes/Ccc Ddd Two.md", note(extra="topics: [q]\n"))
        self.put("notes/Ccc Ddd Three.md", note(extra="topics: [q]\n"))
        family = part(self.report(), "Families that overlap")
        lines = [line for line in family.splitlines() if line.startswith("- ")]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("- [[Ccc Ddd One]]"))
        self.assertTrue(lines[1].startswith("- [[Aaa Bbb One]]"))

    def test_only_six_reasons_are_shown(self):
        topics = ", ".join(f"t{n}" for n in range(1, 8))
        self.put("notes/Alpha One.md", note(extra=f"topics: [{topics}]\n"))
        self.put("notes/Beta Two.md", note(extra=f"topics: [{topics}]\n"))
        text = self.report()
        self.assertIn("  - overlap: topic `t1`; topic `t2`; topic `t3`; topic `t4`; topic `t5`; topic `t6`\n", text)
        self.assertNotIn("t7", text)

    def test_the_inbox_and_the_archive_are_never_in_a_family(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("inbox/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        self.put("archive/Page Inventory Old.md", note(extra="topics: [ui]\n"))
        self.assertNotIn("## Families", self.report())

    def test_guidance_is_never_a_candidate(self):
        self.put("guidance/Page Inventory Guide/Page Inventory Guide.md", guidance())
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        text = self.report()
        self.assertNotIn("Page Inventory Guide]] (", text)
        self.assertNotIn("## Families", text)
        self.assertIn("1 live note,", text)


class Forgetful(dict):
    """A cache that keeps nothing, so every lookup recomputes: the unmemoized reference."""

    def __setitem__(self, key, value):
        pass


class TestMemoizedLinks(AuditCase):
    def fixture(self):
        self.put("notes/Page Inventory Import.md",
                 note(extra="topics: [ui]\nrelated: [Page Inventory Master]\n",
                      body="See [[Page Inventory Master]] and `[[Code]]`.\n"))
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\nsource: \"[[Lonely]]\"\n"))
        self.put("notes/Lonely.md", note(extra="keys: [abc]\n", body="See [[Page Inventory Import|the import]].\n"))
        self.put("notes/Other Lonely.md", note(extra="keys: [abc]\ntopics: [ui]\n"))
        self.put("sop/Run It.md", note(type="sop", body="See [[Other Lonely]].\n"))
        self.put("guidance/Doc One/Doc One.md", guidance(extra="related: [Lonely]\n",
                                                         body="See [[Page Inventory Master]]."))
        profile, notes, docs = self.load()
        return [n for n in notes if n.zone not in va.EXCLUDED_ZONES], docs

    def test_memoized_targets_equal_the_unmemoized_ones(self):
        live, docs = self.fixture()
        cache = {}
        for item in live + docs:
            self.assertEqual(va.targets(item, cache), va.targets(item), item.stem)
            self.assertEqual(va.targets(item, cache), va.targets(item, cache), item.stem)
        importer = next(n for n in live if n.stem == "Page Inventory Import")
        self.assertEqual(va.targets(importer), frozenset({"Page Inventory Master"}))

    def test_memoized_sections_equal_the_unmemoized_ones(self):
        live, docs = self.fixture()
        extra = va.guidance_links(docs)
        self.assertEqual(va.families(live, {}), va.families(live, Forgetful()))
        self.assertEqual(va.inbound(live, extra, {}), va.inbound(live, extra, Forgetful()))
        self.assertEqual(va.sop_candidates(live, {}), va.sop_candidates(live, Forgetful()))
        names = [[m.stem for m in members] for members, _ in va.families(live, {})]
        self.assertEqual(names, [["Page Inventory Import", "Page Inventory Master"]])

    def test_a_cacheless_call_keeps_nothing(self):
        live, docs = self.fixture()
        cache = {}
        va.families(live, cache)
        self.assertEqual(len(cache), 2 * len(live))
        self.assertEqual(va.families(live), va.families(live, cache))
        self.assertEqual(va.inbound(live), va.inbound(live, cache=cache))

    def test_each_file_is_read_once_per_report(self):
        self.fixture()
        real, calls = va._compute_targets, []
        va._compute_targets = lambda item: calls.append(item.rel) or real(item)
        self.addCleanup(setattr, va, "_compute_targets", real)
        self.report()
        self.assertEqual(len(calls), len(set(calls)))
        self.assertEqual(set(calls), {"notes/Page Inventory Import.md", "notes/Page Inventory Master.md",
                                      "notes/Lonely.md", "notes/Other Lonely.md", "sop/Run It.md",
                                      "guidance/Doc One/Doc One.md"})

    def test_two_reports_in_one_process_do_not_share_a_cache(self):
        self.fixture()
        first = part(self.report(), "Notes nothing links to")
        self.assertNotIn("[[Lonely]]", first)
        self.put("guidance/Doc One/Doc One.md", guidance())
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        second = part(self.report(), "Notes nothing links to")
        self.assertIn("- [[Lonely]] (note, 2026-12-01)\n", second + "\n")
        self.assertNotEqual(first, second)
        self.assertEqual(second, part(self.report(), "Notes nothing links to"))


class TestRelatedStems(AuditCase):
    def stems(self, extra):
        self.put("notes/Subject.md", note(extra=extra))
        _, notes, _ = self.load()
        return va.related_stems(notes[0])

    def test_an_inline_list_of_stems(self):
        self.assertEqual(self.stems("related: [Alpha, Beta Note]\n"), {"Alpha", "Beta Note"})

    def test_a_single_string(self):
        self.assertEqual(self.stems("related: Alpha\n"), {"Alpha"})

    def test_a_wikilink_alias_heading_folder_and_extension_are_dropped(self):
        self.assertEqual(self.stems('related: ["[[Alpha|the first]]", "[[Beta#Part]]", notes/Gamma.md]\n'),
                         {"Alpha", "Beta", "Gamma"})

    def test_no_related_field(self):
        self.assertEqual(self.stems(""), set())

    def test_a_list_field_that_is_a_single_value_is_not_a_set(self):
        self.put("notes/Subject.md", note(extra="topics: solo\n"))
        _, notes, _ = self.load()
        self.assertEqual(va.list_field(notes[0], "topics"), set())


class TestOrphans(AuditCase):
    def test_a_note_nothing_links_to_is_an_orphan_and_a_linked_one_is_not(self):
        self.put("notes/Linked.md", note())
        self.put("notes/Lonely.md", note(body="See [[Linked]].\n", created="2026-11-05"))
        part_ = self.orphans()
        self.assertEqual(part_, "Notes nothing links to (1)\n\n- [[Lonely]] (note, 2026-11-05)\n")

    def test_orphans_are_listed_by_name_with_their_type(self):
        self.put("notes/Zed.md", note(type="source"))
        self.put("notes/Ann.md", note(type="meeting", created="2026-05-05"))
        self.assertEqual(self.orphans(), "Notes nothing links to (2)\n\n"
                                         "- [[Ann]] (meeting, 2026-05-05)\n- [[Zed]] (source, 2026-12-01)\n")

    def test_a_note_linking_to_itself_is_still_an_orphan(self):
        self.put("notes/Selfish.md", note(body="See [[Selfish]].\n"))
        self.assertIn("[[Selfish]]", self.orphans())

    def test_a_related_entry_counts_as_a_link(self):
        self.put("notes/Evidence.md", note())
        self.put("notes/Other.md", note(extra="related: [Evidence]\n"))
        self.assertNotIn("[[Evidence]]", self.orphans())

    def test_a_block_list_related_entry_counts_as_a_link(self):
        self.put("notes/Evidence.md", note())
        self.put("notes/Other.md", note(extra="related:\n  - Evidence\n  - \"[[Elsewhere]]\"\n"))
        self.assertNotIn("[[Evidence]]", self.orphans())

    def test_a_wikilink_inside_frontmatter_counts_as_a_link(self):
        self.put("notes/Evidence.md", note())
        self.put("notes/Other.md", note(extra="source: \"[[Evidence]]\"\n"))
        self.assertNotIn("[[Evidence]]", self.orphans())

    def test_a_related_entry_with_folder_or_extension_counts_as_a_link(self):
        self.put("notes/Evidence.md", note())
        self.put("notes/Other.md", note(extra="related: [notes/Evidence.md]\n"))
        self.assertNotIn("[[Evidence]]", self.orphans())

    def test_an_alias_and_a_heading_link_count(self):
        self.put("notes/Evidence.md", note())
        self.put("notes/Proof.md", note())
        self.put("notes/Other.md", note(body="See [[Evidence|the proof]] and [[Proof#Part]].\n"))
        self.assertNotIn("[[Evidence]]", self.orphans())
        self.assertNotIn("[[Proof]]", self.orphans())

    def test_a_link_in_code_does_not_count(self):
        self.put("notes/Fenced.md", note())
        self.put("notes/Inline.md", note())
        self.put("notes/Other.md", note(body="Use `[[Inline]]` here.\n\n```\n[[Fenced]]\n```\n"))
        orphans = self.orphans()
        self.assertIn("[[Fenced]]", orphans)
        self.assertIn("[[Inline]]", orphans)

    def test_a_link_after_a_closed_fence_counts(self):
        self.put("notes/Evidence.md", note())
        self.put("notes/Other.md", note(body="```\ncode\n```\n\nSee [[Evidence]].\n"))
        self.assertNotIn("[[Evidence]]", self.orphans())

    def test_a_guidance_document_is_a_link_source_at_any_depth(self):
        self.put("notes/Top.md", note())
        self.put("notes/Deep.md", note())
        self.put("notes/Related.md", note())
        self.put("guidance/Doc One/Doc One.md", guidance(extra="related: [Related]\n", body="See [[Top]]."))
        self.put("guidance/Doc One/references/more/Extra.md", "See [[Deep]].\n")
        orphans = self.orphans()
        for name in ("Top", "Deep", "Related"):
            self.assertNotIn(f"[[{name}]]", orphans)
        self.assertNotIn("## Notes nothing links to", self.report())

    def test_a_guidance_file_in_a_hidden_or_underscore_folder_is_skipped(self):
        self.put("notes/Hidden.md", note())
        self.put("notes/Private.md", note())
        self.put("guidance/Doc One/.drafts/A.md", "See [[Hidden]].\n")
        self.put("guidance/Doc One/_old/B.md", "See [[Private]].\n")
        orphans = self.orphans()
        self.assertIn("[[Hidden]]", orphans)
        self.assertIn("[[Private]]", orphans)

    def test_guidance_files_are_never_listed(self):
        self.put("guidance/Doc One/Doc One.md", guidance())
        self.assertNotIn("Doc One", self.report())

    def test_a_guidance_folder_the_profile_does_not_name_is_not_read(self):
        self.put(".vault-kit.yml", "profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n")
        self.put("notes/Evidence.md", note())
        self.put("guidance/Doc One/Doc One.md", guidance(body="See [[Evidence]]."))
        self.assertIn("[[Evidence]]", self.orphans())

    def test_a_profile_that_names_a_guidance_folder_that_is_missing_reads_nothing(self):
        self.put("notes/Evidence.md", note())
        self.assertIn("[[Evidence]]", self.orphans())

    def test_the_inbox_and_the_archive_are_not_link_sources(self):
        self.put("notes/Evidence.md", note())
        self.put("notes/Proof.md", note())
        self.put("inbox/Capture.md", note(body="See [[Evidence]].\n"))
        self.put("archive/Retired.md", note(body="Merged into [[Proof]].\n"))
        orphans = self.orphans()
        self.assertIn("[[Evidence]]", orphans)
        self.assertIn("[[Proof]]", orphans)

    def test_the_inbox_and_the_archive_are_never_orphans(self):
        self.put("inbox/Capture.md", note())
        self.put("archive/Retired.md", note())
        self.assertNotIn("## Notes nothing links to", self.report())

    def test_a_note_in_a_topics_or_systems_zone_is_live(self):
        self.put("topics/Hub.md", note(type="topic"))
        self.put("systems/Engine.md", note(type="system", extra="verified: 2026-12-01\n"))
        orphans = self.orphans()
        self.assertIn("- [[Engine]] (system, 2026-12-01)", orphans)
        self.assertIn("- [[Hub]] (topic, 2026-12-01)", orphans)

    def test_a_note_with_no_frontmatter_is_listed_without_a_type_or_date(self):
        self.put("notes/Bare.md", "just text\n")
        self.assertIn("- [[Bare]] (no type, no date)", self.orphans())


class TestLongNotes(AuditCase):
    def long_part(self):
        return part(self.report(), "Long notes")

    def test_exactly_250_lines_is_not_long_and_251_is(self):
        self.put("notes/Exact.md", note(body="- line\n" * 250))
        self.assertNotIn("## Long notes", self.report())
        self.put("notes/Over.md", note(body="- line\n" * 251))
        self.assertEqual(self.long_part(), "Long notes, over 250 lines (1)\n\n- [[Over]] (251 lines)\n")

    def test_blank_lines_do_not_count(self):
        self.put("notes/Spaced.md", note(body="- line\n\n" * 250))
        self.assertNotIn("## Long notes", self.report())
        self.put("notes/Spaced.md", note(body="- line\n\n" * 251))
        self.assertIn("(251 lines)", self.long_part())

    def test_frontmatter_lines_do_not_count(self):
        extra = "".join(f"topics-{n}: x\n" for n in range(300))
        self.put("notes/Heavy.md", note(extra=extra, body="- line\n" * 250))
        self.assertNotIn("## Long notes", self.report())

    def test_long_notes_are_listed_longest_first_then_by_name(self):
        self.put("notes/Big.md", note(body="- line\n" * 300))
        self.put("notes/Bigger.md", note(body="- line\n" * 400))
        self.put("notes/Also Big.md", note(body="- line\n" * 300))
        self.put("notes/Small.md", note())
        self.assertEqual(self.long_part(),
                         "Long notes, over 250 lines (3)\n\n- [[Bigger]] (400 lines)\n"
                         "- [[Also Big]] (300 lines)\n- [[Big]] (300 lines)\n")

    def test_the_inbox_and_the_archive_are_not_checked(self):
        self.put("inbox/Big.md", note(body="- line\n" * 300))
        self.put("archive/Big Old.md", note(body="- line\n" * 300))
        self.assertNotIn("## Long notes", self.report())


class TestSnapshots(AuditCase):
    def snap(self):
        return part(self.report(), "Dated snapshots")

    def test_sixty_days_old_is_fresh_and_sixty_one_is_old(self):
        self.put("notes/2026-10-11 Sixty Days.md", note())
        self.assertNotIn("## Dated snapshots", self.report())
        self.put("notes/2026-10-10 Sixty One Days.md", note())
        self.assertEqual(self.snap(), "Dated snapshots older than 60 days (1)\n\n- [[2026-10-10 Sixty One Days]] (61 days)\n")

    def test_the_age_is_measured_from_the_given_day(self):
        self.put("notes/2026-10-10 Early.md", note())
        self.assertNotIn("## Dated snapshots", self.report(date(2026, 12, 9)))
        self.assertIn("(62 days)", self.report(date(2026, 12, 11)))

    def test_an_old_snapshot_is_listed_but_a_meeting_is_not(self):
        self.put("notes/2026-09-01 Pilot Usage Snapshot.md", note())
        self.put("notes/2026-09-01 Kickoff Meeting.md", note(type="meeting"))
        self.put("notes/2026-12-01 Fresh Snapshot.md", note())
        text = self.snap()
        self.assertIn("- [[2026-09-01 Pilot Usage Snapshot]] (100 days)", text)
        self.assertNotIn("Kickoff Meeting", text)
        self.assertNotIn("Fresh Snapshot", text)

    def test_snapshots_are_listed_oldest_first(self):
        self.put("notes/2026-08-01 Later.md", note())
        self.put("notes/2026-07-01 Earlier.md", note())
        self.put("notes/2026-08-01 Also Later.md", note())
        lines = self.snap().splitlines()[2:]
        self.assertEqual(lines, ["- [[2026-07-01 Earlier]] (162 days)", "- [[2026-08-01 Also Later]] (131 days)",
                                 "- [[2026-08-01 Later]] (131 days)"])

    def test_an_impossible_date_in_a_name_is_treated_as_undated(self):
        self.put("notes/2026-13-45 Odd Title.md", note())
        self.put("notes/2026-01-01 Real Snapshot.md", note())
        _, notes, _ = self.load()
        odd = [n for n in notes if n.stem.startswith("2026-13")][0]
        self.assertIsNone(va.name_date(odd))
        text = self.snap()
        self.assertNotIn("Odd Title", text)
        self.assertIn("[[2026-01-01 Real Snapshot]] (343 days)", text)

    def test_a_name_without_a_date_is_not_a_snapshot(self):
        self.put("notes/Plain Note.md", note(created="2020-01-01"))
        self.assertNotIn("## Dated snapshots", self.report())

    def test_the_archive_and_the_inbox_are_not_checked(self):
        self.put("archive/2026-01-01 Gone.md", note())
        self.put("inbox/2026-01-01 Draft.md", note())
        self.assertNotIn("## Dated snapshots", self.report())


class TestPastWindow(AuditCase):
    def window(self, **kwargs):
        return part(self.report(**kwargs), "Source, system and SOP notes past their window")

    def test_a_source_is_stale_after_90_days(self):
        self.put("notes/Edge Source.md", note(type="source", extra="verified: 2026-09-11\n"))
        self.assertNotIn("## Source", self.report())
        self.put("notes/Old Source.md", note(type="source", extra="verified: 2026-09-10\n"))
        self.assertEqual(self.window(), "Source, system and SOP notes past their window (1)\n\n"
                                        "- [[Old Source]] (source, last verified 2026-09-10, 91 days)\n")

    def test_a_system_is_stale_after_180_days(self):
        self.put("systems/Edge System.md", note(type="system", extra="verified: 2026-06-13\n"))
        self.assertNotIn("## Source", self.report())
        self.put("systems/Old System.md", note(type="system", extra="verified: 2026-06-12\n"))
        self.assertIn("- [[Old System]] (system, last verified 2026-06-12, 181 days)", self.window())

    def test_an_sop_is_stale_after_180_days(self):
        self.put("sop/Edge Steps.md", note(type="sop", extra="verified: 2026-06-13\n"))
        self.assertNotIn("## Source", self.report())
        self.put("sop/Old Steps.md", note(type="sop", extra="verified: 2026-06-12\n"))
        self.assertIn("- [[Old Steps]] (sop, last verified 2026-06-12, 181 days)", self.window())

    def test_created_is_used_when_there_is_no_verified_date(self):
        self.put("notes/Never Verified.md", note(type="source", created="2026-01-01"))
        self.assertIn("- [[Never Verified]] (source, last created 2026-01-01, 343 days)", self.window())

    def test_an_invalid_verified_date_falls_back_to_created(self):
        self.put("notes/Odd Date.md", note(type="source", extra="verified: 2026-13-01\n", created="2026-01-01"))
        self.assertIn("- [[Odd Date]] (source, last created 2026-01-01, 343 days)", self.window())

    def test_a_fresh_verified_date_beats_an_old_created_date(self):
        self.put("notes/Rechecked.md", note(type="source", extra="verified: 2026-12-01\n", created="2020-01-01"))
        self.assertNotIn("## Source", self.report())

    def test_a_note_or_meeting_has_no_window(self):
        self.put("notes/Old Note.md", note(created="2020-01-01"))
        self.put("notes/2020-01-01 Old Meeting.md", note(type="meeting", created="2020-01-01"))
        self.assertNotIn("## Source", self.report())

    def test_stale_notes_are_listed_by_name(self):
        self.put("notes/Zed Source.md", note(type="source", created="2026-01-01"))
        self.put("notes/Ann Source.md", note(type="source", created="2026-01-02"))
        names = re.findall(r"\[\[(.*?)\]\]", self.window())
        self.assertEqual(names, ["Ann Source", "Zed Source"])

    def test_the_archive_and_the_inbox_are_not_checked(self):
        self.put("archive/Gone Source.md", note(type="source", created="2020-01-01"))
        self.put("inbox/Draft Source.md", note(type="source", created="2020-01-01"))
        self.assertNotIn("## Source", self.report())


class TestSopCandidates(AuditCase):
    def sop(self):
        return part(self.report(), "Notes that read like a procedure: candidate SOPs")

    def test_four_numbered_steps_that_start_with_a_verb_make_a_candidate(self):
        self.put("notes/Rebuild Cache.md", note(body=steps(4)))
        self.assertEqual(self.sop(), "Notes that read like a procedure: candidate SOPs (1)\n\n"
                                     "- [[Rebuild Cache]] (note; 4 numbered steps that start with a verb)\n")

    def test_three_steps_are_not_enough(self):
        self.put("notes/Rebuild Cache.md", note(body=steps(3)))
        self.assertNotIn("candidate SOPs", self.report())

    def test_the_step_count_is_reported(self):
        self.put("notes/Rebuild Cache.md", note(body=steps(7)))
        self.assertIn("7 numbered steps that start with a verb", self.sop())

    def test_parenthesis_numbers_and_bold_verbs_count(self):
        self.put("notes/Paren.md", note(body=steps(4, style="{n}) ")))
        self.put("notes/Bold.md", note(body="".join(f"{n}. **Run** it\n" for n in range(1, 5))))
        text = self.sop()
        self.assertIn("[[Paren]]", text)
        self.assertIn("[[Bold]]", text)

    def test_indented_steps_count(self):
        self.put("notes/Nested.md", note(body="".join(f"   {n}. Run it\n" for n in range(1, 5))))
        self.assertIn("[[Nested]]", self.sop())

    def test_numbered_lines_that_do_not_start_with_a_verb_do_not_count(self):
        self.put("notes/Facts.md", note(body="".join(f"{n}. The count is {n}.\n" for n in range(1, 9))))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_bullet_list_of_verbs_is_not_numbered(self):
        self.put("notes/Bullets.md", note(body="".join("- Run it\n" for _ in range(6))))
        self.assertNotIn("candidate SOPs", self.report())

    def test_steps_inside_a_code_block_do_not_count(self):
        self.put("notes/Fenced.md", note(body="```\n" + steps(6) + "```\n"))
        self.assertNotIn("candidate SOPs", self.report())

    def test_three_steps_outside_code_and_three_inside_do_not_add_up(self):
        self.put("notes/Mixed.md", note(body=steps(3) + "\n```\n" + steps(3) + "```\n"))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_tilde_fence_hides_steps_and_text_after_it_counts_again(self):
        self.put("notes/Tilde.md", note(body="~~~\n" + steps(6) + "~~~\n\n" + steps(4)))
        self.assertIn("(note; 4 numbered steps that start with a verb)", self.sop())

    def test_steps_in_inline_code_do_not_count(self):
        self.put("notes/Inline.md", note(body="".join(f"`{n}. Run it`\n" for n in range(1, 6))))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_steps_heading_makes_a_candidate(self):
        self.put("notes/Pump Care.md", note(body="## Steps\n\n- open the lid\n"))
        self.assertIn("- [[Pump Care]] (note; heading `Steps`)\n", self.sop() + "\n")

    def test_each_heading_word_counts_in_any_case(self):
        words = ("Steps", "Runbook", "Checklist", "How to", "To run", "To restore", "To set up", "To deploy",
                 "Redeploy")
        for index, word in enumerate(words):
            self.put(f"notes/Note{chr(97 + index)}.md", note(body=f"### {word.upper()}\n"))
        found = re.findall(r"\[\[(Note\w)\]\] \(note; heading `(.*?)`\)", self.sop())
        self.assertEqual(found, [(f"Note{chr(97 + i)}", w.upper()) for i, w in enumerate(words)])

    def test_a_heading_that_contains_the_word_inside_a_longer_one_does_not_count(self):
        self.put("notes/Side Step.md", note(body="## Stepsister\n## Missteps\n"))
        self.assertNotIn("candidate SOPs", self.report())

    def test_only_headings_of_level_one_to_four_count(self):
        self.put("notes/Deep.md", note(body="##### Steps\n"))
        self.assertNotIn("candidate SOPs", self.report())
        self.put("notes/Top.md", note(body="# Steps\n"))
        self.assertIn("[[Top]]", self.sop())

    def test_a_line_that_is_not_a_heading_does_not_count(self):
        self.put("notes/Prose.md", note(body="The steps are in the doc.\n#Steps\n"))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_heading_inside_a_code_block_does_not_count(self):
        self.put("notes/Fenced.md", note(body="```\n## Steps\n```\n"))
        self.assertNotIn("candidate SOPs", self.report())

    def test_steps_and_heading_give_both_reasons(self):
        self.put("notes/Both.md", note(body="## Checklist\n\n" + steps(5)))
        self.assertIn("- [[Both]] (note; 5 numbered steps that start with a verb, heading `Checklist`)", self.sop())

    def test_a_meeting_never_qualifies(self):
        self.put("notes/2026-12-01 Standup.md", note(type="meeting", body="## Steps\n" + steps(6)))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_note_already_in_the_sop_zone_never_qualifies(self):
        self.put("sop/Rebuild Cache.md", note(type="sop", body=steps(6)))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_note_an_sop_links_to_is_its_source_and_does_not_qualify(self):
        self.put("notes/Rebuild Cache.md", note(body=steps(5)))
        self.put("sop/Rebuild The Cache.md", note(type="sop", body="Built from [[Rebuild Cache]].\n"))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_note_an_sop_lists_as_related_does_not_qualify(self):
        self.put("notes/Rebuild Cache.md", note(body=steps(5)))
        self.put("sop/Rebuild The Cache.md", note(type="sop", extra="related: [Rebuild Cache]\n"))
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_link_from_a_note_that_is_not_an_sop_does_not_count_as_a_citation(self):
        self.put("notes/Rebuild Cache.md", note(body=steps(5)))
        self.put("notes/Other.md", note(body="See [[Rebuild Cache]].\n"))
        self.assertIn("[[Rebuild Cache]]", self.sop())

    def test_a_guidance_link_is_not_an_sop_citation(self):
        self.put("notes/Rebuild Cache.md", note(body=steps(5)))
        self.put("guidance/Doc One/Doc One.md", guidance(body="See [[Rebuild Cache]]."))
        self.assertIn("[[Rebuild Cache]]", self.sop())

    def test_a_topic_or_system_note_can_be_a_candidate(self):
        self.put("systems/Engine.md", note(type="system", extra="verified: 2026-12-01\n", body=steps(4)))
        self.assertIn("- [[Engine]] (system; 4 numbered steps that start with a verb)", self.sop())

    def test_the_inbox_and_the_archive_are_not_checked(self):
        self.put("inbox/Capture.md", note(body=steps(6)))
        self.put("archive/Retired.md", note(body=steps(6)))
        self.assertNotIn("candidate SOPs", self.report())

    def test_candidates_are_listed_by_name(self):
        self.put("notes/Zed Process.md", note(body=steps(4)))
        self.put("notes/Ann Process.md", note(body=steps(4)))
        self.assertEqual(re.findall(r"\[\[(.*?)\]\]", self.sop()), ["Ann Process", "Zed Process"])

    def test_a_profile_with_no_sop_zone_reports_none(self):
        self.put(".vault-kit.yml", "profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n")
        self.put("notes/Rebuild Cache.md", note(body="## Steps\n" + steps(6)))
        self.assertNotIn("candidate SOPs", self.report())


class TestAuditLog(AuditCase):
    profile_text = FULL_PROFILE + "checks:\n  audit_days: 30\n"

    def log(self, *dates):
        rows = "".join(f"| {d} | all | 1 | 0 | 1 | done |\n" for d in dates)
        self.put("_meta/audit-log.md", "# Audit log\n\n| date | scope |\n|---|---|\n" + rows)

    def first_lines(self):
        return self.report().splitlines()[:2]

    def test_no_log_says_no_audit_recorded_and_due(self):
        self.put("notes/Only.md", note())
        self.assertEqual(self.first_lines(),
                         ["Last audit: no audit recorded.",
                          "Audit due: none recorded, and the profile asks for one every 30 days."])

    def test_the_newest_row_is_the_last_audit(self):
        self.put("notes/Only.md", note())
        self.log("2026-10-01", "2026-12-01", "2026-11-01")
        self.assertEqual(self.report().splitlines()[0], "Last audit: 2026-12-01 (9 days ago).")

    def test_thirty_days_ago_is_not_due_and_thirty_one_is(self):
        self.put("notes/Only.md", note())
        self.log("2026-11-10")
        first = self.report().splitlines()
        self.assertEqual(first[0], "Last audit: 2026-11-10 (30 days ago).")
        self.assertEqual(first[1], "")
        self.log("2026-11-09")
        first = self.report().splitlines()
        self.assertEqual(first[0], "Last audit: 2026-11-09 (31 days ago).")
        self.assertEqual(first[1], "Audit due: last audit was more than 30 days ago.")

    def test_one_day_is_singular(self):
        self.put("notes/Only.md", note())
        self.log("2026-12-09")
        self.assertEqual(self.report().splitlines()[0], "Last audit: 2026-12-09 (1 day ago).")

    def test_a_row_with_an_impossible_date_is_ignored(self):
        self.put("notes/Only.md", note())
        self.log("2026-11-01", "2026-13-40")
        self.assertEqual(self.report().splitlines()[0], "Last audit: 2026-11-01 (39 days ago).")

    def test_a_null_audit_days_prints_no_due_line(self):
        self.put(".vault-kit.yml", FULL_PROFILE + "checks:\n  audit_days: null\n")
        self.put("notes/Only.md", note())
        self.assertEqual(self.first_lines(), ["Last audit: no audit recorded.", ""])
        self.log("2025-01-01")
        self.assertNotIn("Audit due", self.report())

    def test_an_empty_vault_is_never_due(self):
        self.assertNotIn("Audit due", self.report())
        self.assertEqual(self.report().splitlines()[0], "Last audit: no audit recorded.")

    def test_the_audit_days_come_from_the_profile(self):
        self.put(".vault-kit.yml", FULL_PROFILE + "checks:\n  audit_days: 7\n")
        self.put("notes/Only.md", note())
        self.log("2026-12-02")
        self.assertEqual(self.report().splitlines()[1], "Audit due: last audit was more than 7 days ago.")
        self.log("2026-12-03")
        self.assertEqual(self.report().splitlines()[1], "")


class TestReportShape(AuditCase):
    def test_an_empty_vault_prints_no_sections(self):
        text = self.report()
        self.assertNotIn("## ", text)
        self.assertTrue(text.endswith("Summary: 0 live notes, no candidates."))
        self.assertIn("# Vault audit candidates, 2026-12-10", text)
        self.assertIn("0 live notes, 0 non-blank body lines. Candidates only", text)

    def test_the_summary_counts_each_kind(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\n", body="- line\n" * 251))
        self.put("notes/2026-01-01 Old Snapshot.md", note(type="source", created="2026-12-01"))
        self.put("notes/Rebuild Cache.md", note(body=steps(4)))
        self.put("notes/Stale Source.md", note(type="source", created="2026-01-01"))
        text = self.report()
        last = text.splitlines()[-1]
        self.assertEqual(last, "Summary: 5 live notes, 10 candidates (1 families, 5 orphans, 1 long, "
                               "1 snapshots, 1 past window, 1 candidate SOPs).")

    def test_a_single_candidate_and_note_are_singular(self):
        self.put("notes/Only.md", note())
        self.assertEqual(self.report().splitlines()[-1], "Summary: 1 live note, 1 candidate (1 orphans).")

    def test_only_sections_with_candidates_are_printed(self):
        self.put("notes/Only.md", note())
        text = self.report()
        self.assertEqual(re.findall(r"^## .*$", text, re.M), ["## Notes nothing links to (1)"])

    def test_sections_come_in_a_fixed_order(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n", body="- line\n" * 251))
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        self.put("notes/2026-01-01 Old Snapshot.md", note(type="source", created="2026-01-01"))
        self.put("notes/Rebuild Cache.md", note(body=steps(4)))
        headings = re.findall(r"^## (.*?) \(", self.report(), re.M)
        self.assertEqual(headings, ["Families that overlap", "Notes nothing links to", "Long notes, over 250 lines",
                                    "Dated snapshots older than 60 days",
                                    "Source, system and SOP notes past their window",
                                    "Notes that read like a procedure: candidate SOPs"])

    def test_the_line_total_counts_live_notes_only(self):
        self.put("notes/A One.md", note(body="- a\n- b\n\n- c\n"))
        self.put("inbox/B Two.md", note(body="- a\n"))
        self.put("archive/C Three.md", note(body="- a\n"))
        self.assertIn("1 live note, 3 non-blank body lines.", self.report())


class TestProfiles(AuditCase):
    profile_text = LIGHT_PROFILE

    def test_zones_come_from_the_profile(self):
        self.put("Reference/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("Someday/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        self.put("Inbox/Page Inventory Draft.md", note(extra="topics: [ui]\n"))
        self.put("Archive/Page Inventory Old.md", note(extra="topics: [ui]\n"))
        self.put("notes/Page Inventory Stray.md", note(extra="topics: [ui]\n"))
        text = self.report()
        self.assertIn("2 live notes,", text)
        self.assertIn("- [[Page Inventory Import]] (1 line), [[Page Inventory Master]] (1 line)\n", text)
        self.assertNotIn("Draft", text)
        self.assertNotIn("Stray", text)

    def test_a_light_profile_has_no_window_section_and_no_sop_section(self):
        self.put("Reference/Old Source.md", note(type="source", created="2020-01-01"))
        self.put("Reference/Rebuild Cache.md", note(body="## Steps\n" + steps(6)))
        text = self.report()
        self.assertNotIn("past their window", text)
        self.assertNotIn("candidate SOPs", text)
        self.assertEqual(text.splitlines()[-1], "Summary: 2 live notes, 2 candidates (2 orphans).")

    def test_a_light_profile_with_null_audit_days_has_no_due_line(self):
        self.put("Reference/Only.md", note())
        self.assertNotIn("Audit due", self.report())

    def test_an_explicit_profile_file_overrides_the_vaults_own(self):
        self.put("Reference/Rebuild Cache.md", note(body=steps(5)))
        other = self.root / "other-profile.yml"
        other.write_text("profile: strict\nzones:\n  notes: Reference\n  sop: Procedures\n", encoding="utf-8")
        code, out, _ = self.run_main("--profile", str(other))
        self.assertEqual(code, 0)
        self.assertIn("candidate SOPs (1)", out)


class TestMain(AuditCase):
    def test_main_prints_the_report_and_exits_zero_with_candidates(self):
        self.put("notes/Only.md", note())
        code, out, err = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("# Vault audit candidates, 2026-12-10", out)
        self.assertIn("- [[Only]] (note, 2026-12-01)", out)
        self.assertTrue(out.endswith("\n"))
        self.assertFalse(out.endswith("\n\n"))

    def test_main_counts_guidance_links(self):
        self.put("notes/Evidence.md", note())
        self.put("guidance/Doc One/Doc One.md", guidance())
        self.put("guidance/Doc One/references/Extra.md", "See [[Evidence]].\n")
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertNotIn("[[Evidence]]", out)
        self.assertIn("1 live note,", out)

    def test_the_same_vault_prints_the_same_report_twice(self):
        for n in range(6):
            self.put(f"notes/Group{n % 2} Topic Item{n}.md", note(extra="topics: [t]\nkeys: [k]\n"))
        self.put("notes/2026-01-01 Old.md", note())
        self.put("notes/Rebuild Cache.md", note(body=steps(4)))
        first = self.run_main()
        second = self.run_main()
        self.assertEqual(first, second)
        self.assertIn("## Families that overlap", first[1])

    def test_a_missing_vault_exits_two(self):
        out, err = io.StringIO(), io.StringIO()
        missing = self.root / "nowhere"
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = va.main(["--vault", str(missing)])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), f"audit: the vault folder {missing} does not exist\n")

    def test_a_bad_profile_exits_two_with_the_reason(self):
        self.put(".vault-kit.yml", "profile: strict\nbogus: 1\n")
        code, out, err = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("audit: "))
        self.assertIn("bogus", err)

    def test_a_missing_explicit_profile_exits_two(self):
        code, out, err = self.run_main("--profile", str(self.root / "no-such.yml"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("audit: "))

    def test_a_bad_today_is_refused_by_the_parser(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            va.main(["--vault", str(self.root), "--today", "2026-13-01"])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("not a real date", err.getvalue())

    def test_today_defaults_to_the_current_day(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            va.main(["--vault", str(self.root)])
        self.assertIn(f"# Vault audit candidates, {date.today().isoformat()}", out.getvalue())

    def test_the_audit_writes_nothing(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.run_main()
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_the_sample_vault_runs(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(va.main(["--vault", str(SAMPLE), "--today", TODAY_TEXT]), 0)
        text = out.getvalue()
        self.assertIn("10 live notes,", text)
        self.assertNotIn("Idea For A Herb Shelf", text)
        self.assertNotIn("Old Router Notes", text)


class TestSpeed(AuditCase):
    def test_five_hundred_notes_report_in_a_few_seconds(self):
        for a in range(25):
            for b in range(20):
                self.put(f"notes/Group{a} Item{b}.md", note(extra=f"topics: [t{a}]\nkeys: [k{a}]\n",
                                                            body=f"See [[Group{a} Item{(b + 1) % 20}]].\n"))
        started = time.perf_counter()
        code, out, _ = self.run_main()
        elapsed = time.perf_counter() - started
        self.assertEqual(code, 0)
        self.assertIn("## Families that overlap (25)", out)
        self.assertIn("500 live notes,", out)
        self.assertLess(elapsed, 5.0)


class TestLinkScoreAndOrder(AuditCase):
    """A link is worth two, and every list in the report is ordered by name, not by where the file sits."""

    def test_a_link_plus_one_shared_title_word_is_a_family_and_the_word_alone_is_not(self):
        self.put("notes/Alpha Plan.md", note())
        self.put("notes/Beta Plan.md", note())
        self.assertNotIn("## Families", self.report())
        self.put("notes/Alpha Plan.md", note(body="See [[Beta Plan]].\n"))
        self.assertIn("  - overlap: linked; title word `plan`\n", self.report())

    def test_related_entries_written_as_plain_text_lose_alias_and_heading(self):
        self.put("notes/Subject.md", note(extra="related: [Alpha|first, Beta#Part, Gamma]\n"))
        _, notes, _ = self.load()
        self.assertEqual(va.related_stems(notes[0]), {"Alpha", "Beta", "Gamma"})

    def test_families_of_one_size_are_ordered_by_name_whatever_the_folders(self):
        self.put("notes/Zeta Plan.md", note(extra="topics: [a, b]\n"))
        self.put("notes/Zulu Plan.md", note(extra="topics: [a, b]\n"))
        self.put("topics/Alpha Guide.md", note(type="topic", extra="topics: [c, d]\n"))
        self.put("topics/Apple Guide.md", note(type="topic", extra="topics: [c, d]\n"))
        text = part(self.report(), "Families that overlap (2)")
        self.assertLess(text.index("[[Alpha Guide]]"), text.index("[[Zeta Plan]]"))

    def test_the_members_of_a_family_are_listed_by_name_whatever_the_folders(self):
        self.put("notes/Zeta Plan.md", note(extra="topics: [a, b]\n"))
        self.put("topics/Alpha Plan.md", note(type="topic", extra="topics: [a, b]\n"))
        self.assertIn("- [[Alpha Plan]] (1 line), [[Zeta Plan]] (1 line)\n", self.report())

    def test_notes_past_their_window_are_ordered_by_name_whatever_the_folders(self):
        self.put("notes/Zeta Source.md", note(type="source", created="2026-01-01"))
        self.put("systems/Alpha System.md", note(type="system", created="2026-01-01"))
        text = part(self.report(), "Source, system and SOP notes past their window (2)")
        self.assertLess(text.index("[[Alpha System]]"), text.index("[[Zeta Source]]"))

    def test_candidate_sops_are_ordered_by_name_whatever_the_folders(self):
        self.put("notes/Zeta Steps.md", note(body=steps(4)))
        self.put("topics/Alpha Steps.md", note(type="topic", body=steps(4)))
        text = part(self.report(), "Notes that read like a procedure: candidate SOPs (2)")
        self.assertLess(text.index("[[Alpha Steps]]"), text.index("[[Zeta Steps]]"))


def doc_file(type="proposal", status="draft", extra="", body="# x", created="2026-12-01"):
    return (f"---\ntitle: x\ntype: {type}\nstatus: {status}\nversion: '0.1'\ncreated: {created}\n"
            f"updated: {created}\nauthor: M\n{extra}---\n\n{body}\n")


class DocCase(AuditCase):
    def doc(self, name, **kw):
        self.put(f"guidance/{name}/{name}.md", doc_file(**kw))

    def pair(self, a="Acme Billing Proposal", b="Acme Billing Design", **kw):
        self.doc(a, extra="topics: [ledger]\n", **kw)
        self.doc(b, extra="topics: [ledger]\n", type=kw.get("type", "design"))

    def docs_section(self):
        return part(self.report(), "Guidance documents on the same subject")

    def report(self, today=TODAY):
        profile, notes, guidance = self.load()
        documents = va.load_documents(self.root, profile)
        return "\n".join(va.report(notes, guidance, profile, today, self.root, documents))


class TestDocumentFamilies(DocCase):
    """Documents are audited for overlap, against each other only, and are never merged."""

    def test_two_documents_on_one_subject_are_a_family(self):
        self.pair()
        text = self.report()
        self.assertIn("## Guidance documents on the same subject (1)", text)

    def test_the_pair_line_names_each_document_with_type_and_status(self):
        self.doc("Acme Billing Proposal", extra="topics: [ledger]\n")
        self.doc("Acme Billing Design", type="design", status="approved", extra="topics: [ledger]\n")
        self.assertIn("- [[Acme Billing Design]] (design, approved) and [[Acme Billing Proposal]] (proposal, draft)",
                      self.docs_section())

    def test_the_overlap_line_gives_the_reasons(self):
        self.pair()
        self.assertIn("  - overlap: title word `acme`; title word `billing`; topic `ledger`", self.docs_section())

    def test_the_section_tells_the_reader_to_ask_the_owner(self):
        self.pair()
        self.assertIn("ask the owner whether one supersedes the other; the audit never merges documents",
                      self.docs_section())

    def test_a_document_pair_is_never_listed_in_the_note_families_section(self):
        self.pair()
        text = self.report()
        self.assertNotIn("## Families that overlap", text)
        self.assertNotIn("Families that overlap", part(text, "Guidance documents on the same subject"))

    def test_three_documents_form_one_group_with_commas(self):
        self.pair()
        self.doc("Acme Billing Review", extra="topics: [ledger]\n")
        self.assertIn("## Guidance documents on the same subject (1)", self.report())
        line = [x for x in self.docs_section().splitlines() if x.startswith("- ")][0]
        self.assertEqual(line.count("[["), 3)
        self.assertNotIn(" and ", line)

    def test_a_superseded_document_is_left_out(self):
        self.doc("Acme Billing Proposal", status="superseded", extra="topics: [ledger]\n")
        self.doc("Acme Billing Design", type="design", extra="topics: [ledger]\n")
        self.assertNotIn("Guidance documents", self.report())

    def test_a_withdrawn_document_is_left_out(self):
        self.doc("Acme Billing Proposal", status="withdrawn", extra="topics: [ledger]\n")
        self.doc("Acme Billing Design", type="design", extra="topics: [ledger]\n")
        self.assertNotIn("Guidance documents", self.report())

    def test_review_and_approved_documents_still_count(self):
        self.doc("Acme Billing Proposal", status="review", extra="topics: [ledger]\n")
        self.doc("Acme Billing Design", type="design", status="approved", extra="topics: [ledger]\n")
        self.assertIn("## Guidance documents on the same subject (1)", self.report())

    def test_a_link_alone_does_not_make_documents_a_family(self):
        self.doc("Acme Billing Proposal", body="See [[Zephyr Rollout Design]].")
        self.doc("Zephyr Rollout Design", type="design")
        self.assertNotIn("Guidance documents", self.report())

    def test_a_link_plus_a_shared_title_word_does_make_a_family(self):
        self.doc("Acme Billing Proposal", body="See [[Acme Rollout Design]].")
        self.doc("Acme Rollout Design", type="design")
        self.assertIn("## Guidance documents on the same subject (1)", self.report())
        self.assertIn("linked", self.docs_section())

    def test_one_shared_title_word_is_not_enough(self):
        self.doc("Acme Billing Proposal")
        self.doc("Acme Rollout Design", type="design")
        self.assertNotIn("Guidance documents", self.report())

    def test_a_document_is_never_grouped_with_a_note(self):
        self.put("notes/Acme Billing Ledger.md", note(extra="topics: [ledger]\n"))
        self.doc("Acme Billing Proposal", extra="topics: [ledger]\n")
        text = self.report()
        self.assertNotIn("## Families that overlap", text)
        self.assertNotIn("Guidance documents", text)

    def test_note_families_are_unchanged_when_documents_exist(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        before = part(self.report(), "Families that overlap")
        self.pair()
        self.assertEqual(part(self.report(), "Families that overlap"), before)
        self.assertIn("## Guidance documents on the same subject (1)", self.report())

    def test_the_section_comes_after_the_note_families(self):
        self.put("notes/Page Inventory Import.md", note(extra="topics: [ui]\n"))
        self.put("notes/Page Inventory Master.md", note(extra="topics: [ui]\n"))
        self.pair()
        headings = re.findall(r"^## (.*?) \(", self.report(), re.M)
        self.assertEqual(headings[:2], ["Families that overlap", "Guidance documents on the same subject"])

    def test_the_summary_counts_document_overlaps(self):
        self.pair()
        self.assertEqual(self.report().splitlines()[-1],
                         "Summary: 0 live notes, 1 candidate (1 document overlaps).")

    def test_a_file_beside_a_document_is_not_a_member(self):
        self.pair()
        self.put("guidance/Acme Billing Proposal/references/Acme Billing Notes.md",
                 "---\ntopics: [ledger]\n---\n\nSee more.\n")
        line = [x for x in self.docs_section().splitlines() if x.startswith("- ")][0]
        self.assertNotIn("Acme Billing Notes", line)

    def test_a_document_without_frontmatter_does_not_break_the_report(self):
        self.put("guidance/Bare Doc/Bare Doc.md", "just text\n")
        self.pair()
        self.assertIn("## Guidance documents on the same subject (1)", self.report())

    def test_a_document_with_no_type_or_status_is_worded_plainly(self):
        self.put("guidance/Acme Billing Proposal/Acme Billing Proposal.md", "---\ntopics: [ledger]\n---\n\nx\n")
        self.put("guidance/Acme Billing Design/Acme Billing Design.md", "---\ntopics: [ledger]\n---\n\nx\n")
        self.assertIn("(no type, no status)", self.docs_section())

    def test_a_bom_and_crlf_document_pair_is_read(self):
        for name in ("Acme Billing Proposal", "Acme Billing Design"):
            path = self.root / "guidance" / name / f"{name}.md"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"\xef\xbb\xbf" + doc_file(extra="topics: [ledger]\n").replace("\n", "\r\n").encode())
        self.assertIn("## Guidance documents on the same subject (1)", self.report())

    def test_a_crlf_superseded_document_is_left_out(self):
        for name, status in (("Acme Billing Proposal", "superseded"), ("Acme Billing Design", "draft")):
            path = self.root / "guidance" / name / f"{name}.md"
            path.parent.mkdir(parents=True)
            path.write_bytes(doc_file(status=status, extra="topics: [ledger]\n").replace("\n", "\r\n").encode())
        self.assertNotIn("Guidance documents", self.report())

    def test_a_document_named_like_a_note_does_not_break_the_report(self):
        self.put("notes/Acme Billing Proposal.md", note(extra="topics: [ledger]\n"))
        self.pair()
        self.assertIn("## Guidance documents on the same subject (1)", self.report())
        self.assertNotIn("## Families that overlap", self.report())

    def test_a_hidden_document_folder_is_not_read(self):
        self.doc("_Acme Billing Proposal", extra="topics: [ledger]\n")
        self.doc("Acme Billing Design", type="design", extra="topics: [ledger]\n")
        self.assertNotIn("Guidance documents", self.report())

    def test_a_folder_without_its_named_file_is_not_a_document(self):
        self.put("guidance/Acme Billing Proposal/Other.md", doc_file(extra="topics: [ledger]\n"))
        self.doc("Acme Billing Design", type="design", extra="topics: [ledger]\n")
        self.assertNotIn("Guidance documents", self.report())

    def test_a_status_is_read_without_regard_to_case_or_padding(self):
        self.doc("Acme Billing Proposal", status="Superseded", extra="topics: [ledger]\n")
        self.doc("Acme Billing Design", type="design", status="' withdrawn '", extra="topics: [ledger]\n")
        self.doc("Acme Billing Review", type="review", extra="topics: [ledger]\n")
        self.assertNotIn("Guidance documents", self.report())

    def test_only_six_reasons_are_shown_for_a_document_group(self):
        topics = "topics: [a1, a2, a3, a4, a5, a6, a7, a8]\n"
        self.doc("Acme Billing Proposal", extra=topics)
        self.doc("Acme Billing Design", type="design", extra=topics)
        line = [x for x in self.docs_section().splitlines() if x.startswith("  - overlap:")][0]
        self.assertEqual(line.count("; ") + 1, 6)

    def test_a_same_named_note_is_listed_once_among_the_orphans(self):
        self.put("notes/Acme Billing Proposal.md", note())
        self.doc("Acme Billing Proposal")
        self.assertEqual(part(self.report(), "Notes nothing links to").count("[[Acme Billing Proposal]]"), 1)

    def test_the_old_report_call_without_documents_still_works(self):
        self.pair()
        profile, notes, guidance = self.load()
        text = "\n".join(va.report(notes, guidance, profile, TODAY, self.root))
        self.assertNotIn("Guidance documents", text)


class TestDocumentsAreNotOtherCandidates(DocCase):
    def test_an_unlinked_document_is_not_an_orphan(self):
        self.doc("Lonely Plan")
        self.assertNotIn("Lonely Plan", self.report())

    def test_a_long_document_is_not_a_long_note(self):
        self.doc("Huge Plan", body="- line\n" * 400)
        self.assertNotIn("Long notes", self.report())

    def test_a_dated_document_is_not_an_old_snapshot(self):
        self.doc("2025-01-01 Old Plan")
        self.assertNotIn("Dated snapshots", self.report())

    def test_a_document_with_numbered_steps_is_not_a_candidate_sop(self):
        self.doc("Steps Plan", body=steps(5) + "\n## Steps\n")
        self.assertNotIn("candidate SOPs", self.report())

    def test_a_stale_system_type_document_is_not_past_its_window(self):
        self.doc("Old Plan", type="system", created="2024-01-01")
        self.assertNotIn("past their window", self.report())

    def test_documents_are_not_counted_as_live_notes(self):
        self.pair()
        self.assertIn("0 live notes, 0 non-blank body lines.", self.report())

    def test_a_document_is_still_a_link_source(self):
        self.put("notes/Evidence.md", note())
        self.doc("Acme Plan", body="See [[Evidence]].")
        self.assertNotIn("[[Evidence]]", self.report())

    def test_a_document_related_entry_is_still_a_link(self):
        self.put("notes/Evidence.md", note())
        self.doc("Acme Plan", extra="related: [Evidence]\n")
        self.assertNotIn("[[Evidence]]", self.report())

    def test_a_note_does_not_become_an_orphan_by_citing_a_document(self):
        self.put("notes/Cites.md", note(body="See [[Acme Plan]]."))
        self.doc("Acme Plan")
        self.assertIn("[[Cites]]", self.report())

    def test_with_the_zone_off_documents_are_not_read(self):
        self.put(".vault-kit.yml", LIGHT_PROFILE)
        self.pair()
        profile = vault_profile.load_profile(self.root / ".vault-kit.yml")
        self.assertEqual(va.load_documents(self.root, profile), [])
        self.assertNotIn("Guidance documents", self.report())

    def test_with_the_zone_on_and_no_folder_there_are_none(self):
        profile = vault_profile.load_profile(self.root / ".vault-kit.yml")
        self.assertEqual(va.load_documents(self.root, profile), [])

    def test_the_load_returns_one_note_per_document_in_force(self):
        self.doc("Doc A")
        self.doc("Doc B", status="superseded")
        self.doc("Doc C", status="approved")
        profile = vault_profile.load_profile(self.root / ".vault-kit.yml")
        self.assertEqual([d.stem for d in va.load_documents(self.root, profile)], ["Doc A", "Doc C"])


class TestDocumentMain(DocCase):
    def test_main_prints_the_document_section_and_exits_zero(self):
        self.pair()
        code, out, err = self.run_main()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("## Guidance documents on the same subject (1)", out)
        self.assertIn("[[Acme Billing Design]] (design, draft) and [[Acme Billing Proposal]] (proposal, draft)", out)

    def test_main_is_repeatable_with_documents(self):
        self.pair()
        self.put("notes/Only.md", note())
        self.assertEqual(self.run_main(), self.run_main())

    def test_main_prints_no_document_section_when_the_zone_is_off(self):
        self.put(".vault-kit.yml", FULL_PROFILE.replace("  guidance: guidance\n", ""))
        self.pair()
        self.assertNotIn("Guidance documents", self.run_main()[1])

    def test_main_does_not_group_a_loose_file_beside_a_document(self):
        self.doc("Acme Billing Proposal", extra="topics: [ledger]\n")
        self.put("guidance/Acme Billing Proposal/Acme Billing Extra.md", doc_file(extra="topics: [ledger]\n"))
        self.assertNotIn("Guidance documents", self.run_main()[1])

    def test_main_leaves_the_documents_untouched(self):
        self.pair()
        path = self.root / "guidance/Acme Billing Proposal/Acme Billing Proposal.md"
        before = path.read_bytes()
        self.run_main()
        self.assertEqual(path.read_bytes(), before)

    def test_the_skill_names_the_ask_the_owner_rule(self):
        text = (Path(__file__).resolve().parent.parent / "skills" / "audit" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Ask the owner", text)
        self.assertIn("Guidance documents on the same subject", text)


if __name__ == "__main__":
    unittest.main()
