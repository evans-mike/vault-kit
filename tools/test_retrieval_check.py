"""Tests for retrieval_check.py: does a question find the note it should.

Every test builds its own vault in a temporary folder, so none needs a private file or a real vault.

Run: python -m unittest discover -s tools -p "test_*.py"
"""
import contextlib
import io
import json
import math
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import retrieval_check as rc
import vault_lint
import vault_profile

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample-vault"
LIGHT_PROFILE = ("profile: light\nzones:\n  inbox: Inbox\n  notes: Reference\n  someday: Someday\n"
                 "  archive: Archive\n")
FULL_PROFILE = ("profile: strict\nzones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n"
                "  topics: topics\n  systems: systems\n  sop: sop\n")


def note(summary, type="note", extra="", body="- a fact\n"):
    return f"---\ntype: {type}\nsummary: {summary}\ncreated: 2026-12-01\n{extra}---\n\n{body}"


def rows_of(**named):
    return {name: frozenset(words.split()) for name, words in named.items()}


class TestStem(unittest.TestCase):
    def test_table(self):
        table = {
            "filters": "filter", "filtering": "filter", "filtered": "filter", "filter": "filter",
            "queries": "query", "query": "query", "studies": "study", "replies": "reply",
            "ties": "tie", "tie": "tie", "lies": "lie", "dies": "die",
            "sandboxes": "sandbox", "boxes": "box", "taxes": "tax", "watches": "watch", "wishes": "wish",
            "buzzes": "buzz", "classes": "class", "glasses": "glass",
            "access": "access", "class": "class", "status": "status", "analysis": "analysis",
            "decide": "decid", "decided": "decid", "created": "creat", "creates": "creat", "uses": "use",
            "cake": "cak", "like": "lik", "bored": "bor", "seeded": "seed", "breeding": "breed", "breeded": "breed",
            "string": "str", "thing": "thing", "sing": "sing", "feed": "feed", "used": "used", "using": "using",
            "ids": "ids", "bus": "bus", "box": "box", "2026": "2026", "42": "42", "x": "x", "": "",
            "trees": "tre",
        }
        for word, expected in table.items():
            with self.subTest(word=word):
                self.assertEqual(rc.stem(word), expected)

    def test_ies_needs_a_longer_word_than_ties(self):
        self.assertEqual(rc.stem("ties"), "tie")
        self.assertEqual(rc.stem("cities"), "city")

    def test_ing_is_kept_when_less_than_three_letters_would_remain(self):
        self.assertEqual(rc.stem("sing"), "sing")
        self.assertEqual(rc.stem("ring"), "ring")
        self.assertEqual(rc.stem("string"), "str")

    def test_ed_is_kept_when_less_than_three_letters_would_remain(self):
        self.assertEqual(rc.stem("feed"), "feed")
        self.assertEqual(rc.stem("bored"), "bor")

    def test_a_trailing_e_goes_only_from_a_word_of_four_or_more_letters(self):
        self.assertEqual(rc.stem("cake"), "cak")
        self.assertEqual(rc.stem("use"), "use")
        self.assertEqual(rc.stem("the"), "the")

    def test_only_one_of_ing_and_ed_is_removed(self):
        self.assertEqual(rc.stem("edited"), "edit")
        self.assertEqual(rc.stem("testinged"), "testing")

    def test_a_digit_string_is_never_changed(self):
        self.assertEqual(rc.stem("3918"), "3918")
        self.assertEqual(rc.stem("100000"), "100000")


class TestWords(unittest.TestCase):
    def test_lowercase_in_order_with_stop_words_dropped(self):
        self.assertEqual(rc.words("What did we Decide about the Row Filters?"), ["decide", "row", "filters"])

    def test_identifiers_split_into_their_parts(self):
        self.assertEqual(rc.words("AB-39 comments"), ["ab", "39", "comments"])

    def test_single_letters_are_dropped_and_digits_are_kept(self):
        self.assertEqual(rc.words("a 5 x lists b7"), ["5", "lists", "b7"])

    def test_punctuation_separates_and_repeats_are_kept(self):
        self.assertEqual(rc.words("beta, beta; gamma/delta"), ["beta", "beta", "gamma", "delta"])

    def test_non_text_is_read_as_its_string(self):
        self.assertEqual(rc.words(1234), ["1234"])

    def test_tokens_are_the_stems_of_the_words(self):
        self.assertEqual(rc.tokens("What did we decide about the row filters?"), ["decid", "row", "filter"])
        self.assertEqual(rc.tokens("access"), ["access"])

    def test_plural_and_verb_forms_share_a_stem(self):
        forms = ["filter", "filters", "filtering", "filtered"]
        self.assertEqual(len({rc.tokens(w)[0] for w in forms}), 1)

    def test_every_stop_word_is_dropped(self):
        for word in sorted(rc.STOPWORDS):
            with self.subTest(word=word):
                self.assertEqual(rc.words(word), [])

    def test_the_stop_word_list_keeps_content_words(self):
        for word in ("decide", "limits", "billing", "note"):
            self.assertNotIn(word, rc.STOPWORDS)


class TestIdf(unittest.TestCase):
    def test_weight_is_log_of_one_plus_rows_over_rows_with_the_word(self):
        rows = rows_of(a="x y", b="x z", c="x", d="x w")
        idf = rc.idf_table(rows)
        self.assertAlmostEqual(idf["x"], math.log(2))
        self.assertAlmostEqual(idf["y"], math.log(5))
        self.assertAlmostEqual(idf["w"], math.log(5))

    def test_a_word_in_two_of_four_rows_weighs_log_three(self):
        idf = rc.idf_table(rows_of(a="x", b="x", c="y", d="z"))
        self.assertAlmostEqual(idf["x"], math.log(3))

    def test_a_rarer_word_weighs_more(self):
        idf = rc.idf_table(rows_of(a="x r", b="x", c="x", d="x"))
        self.assertGreater(idf["r"], idf["x"])

    def test_a_word_is_counted_once_per_row(self):
        idf = rc.idf_table({"a": frozenset(["x"]), "b": frozenset(["y"])})
        self.assertAlmostEqual(idf["x"], math.log(3))

    def test_an_unknown_word_has_no_entry(self):
        self.assertEqual(rc.idf_table(rows_of(a="x")).get("nope"), None)


class TestRankOf(unittest.TestCase):
    def rank(self, expect, question, rows, **kw):
        return rc.rank_of(expect, question, rows, rc.idf_table(rows), **kw)

    def test_the_best_match_ranks_first(self):
        rows = rows_of(a="hose pressur", b="bread starter", c="digest")
        rank, top, _ = self.rank(["a"], "pressure of the hose", rows)
        self.assertEqual((rank, top), (1, ["a"]))

    def test_a_rare_word_outweighs_two_common_ones(self):
        rows = rows_of(rare="sandbox", common="shared network", f1="shared network", f2="shared network",
                       f3="shared network", f4="shared network")
        self.assertEqual(self.rank(["rare"], "shared network sandbox", rows)[0], 1)

    def test_ties_count_against_the_expected_note(self):
        rows = rows_of(alpha="billing export", beta="billing export")
        self.assertEqual(self.rank(["alpha"], "billing exports", rows)[0], 2)
        self.assertEqual(self.rank(["beta"], "billing exports", rows)[0], 2)

    def test_when_no_row_shares_a_word_the_note_ranks_last(self):
        rows = rows_of(a="xx", b="yy", c="zz", d="ww")
        rank, top, _ = self.rank(["a"], "unrelated words", rows)
        self.assertEqual((rank, top), (4, []))

    def test_rank_counts_every_row_that_scores_at_least_as_much(self):
        rows = rows_of(a="xx", b="xx yy", c="xx yy", d="xx yy zz")
        self.assertEqual(self.rank(["a"], "xx yy zz", rows)[0], 4)
        self.assertEqual(self.rank(["d"], "xx yy zz", rows)[0], 1)
        self.assertEqual(self.rank(["b"], "xx yy zz", rows)[0], 3)

    def test_the_expected_note_is_not_counted_against_itself(self):
        rows = rows_of(a="xx", b="yy")
        self.assertEqual(self.rank(["a"], "xx", rows)[0], 1)

    def test_the_best_of_several_expected_notes_counts(self):
        rows = rows_of(a="xx", b="yy", c="zz")
        self.assertEqual(self.rank(["c", "a"], "xx", rows)[0], 1)
        self.assertEqual(self.rank(["a", "c"], "xx", rows)[0], 1)

    def test_with_equal_ranks_the_first_expected_note_supplies_the_missing_words(self):
        rows = rows_of(a="pp", b="qq", c="rr", d="ss")
        self.assertEqual(self.rank(["a", "b"], "pp qq", rows)[2], ["qq"])
        self.assertEqual(self.rank(["b", "a"], "pp qq", rows)[2], ["pp"])

    def test_a_repeated_question_word_counts_once(self):
        rows = rows_of(a="xx", b="yy zz")
        self.assertEqual(self.rank(["a"], "xx xx yy", rows)[0], 2)

    def test_missing_words_are_as_written_once_per_stem_in_order(self):
        rows = rows_of(a="filter", b="other")
        _, _, missing = self.rank(["a"], "filters and Sandboxes and sandbox plus filter", rows)
        self.assertEqual(missing, ["sandboxes", "plus"])

    def test_missing_words_drop_stop_words_and_matched_words(self):
        rows = rows_of(a="row filter", b="xx")
        _, _, missing = self.rank(["a"], "what are the row filters and ownership", rows)
        self.assertEqual(missing, ["ownership"])

    def test_top_lists_the_best_rows_by_score_then_name(self):
        rows = rows_of(zeta="xx yy", beta="xx", alpha="xx", gamma="xx", delta="qq")
        _, top, _ = self.rank(["zeta"], "xx yy", rows)
        self.assertEqual(top, ["zeta", "alpha", "beta"])

    def test_top_is_limited_by_shown_and_leaves_out_zero_scores(self):
        rows = rows_of(a="xx", b="xx", c="xx", d="xx", e="yy")
        self.assertEqual(len(self.rank(["a"], "xx", rows)[1]), 3)
        self.assertEqual(self.rank(["a"], "xx", rows, shown=2)[1], ["a", "b"])
        self.assertEqual(self.rank(["a"], "xx", rows, shown=10)[1], ["a", "b", "c", "d"])

    def test_the_default_number_shown_is_three(self):
        self.assertEqual(rc.SHOWN, 3)


class VaultCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def questions(self, rows, name="questions.json"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows), encoding="utf-8")
        return path

    def run_main(self, *args, vault=True):
        out, err = io.StringIO(), io.StringIO()
        argv = (["--vault", str(self.root)] if vault else []) + list(args)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rc.main(argv)
        return code, out.getvalue(), err.getvalue()

    def seed(self):
        self.put("notes/Alpha Note.md", note("Limits on pressure for garden hose fittings and sprinkler heads."))
        self.put("notes/Beta Note.md", note("How the weekly bread baking plan uses a sourdough starter."))
        self.put("notes/Gamma Note.md", note("Idea for a monthly digest of the most asked questions."))
        self.put("notes/Delta Note.md", note("Request to the facilities team for a shared parking permit.",
                                             extra="keys: [REF-44]\n"))

    def rows(self, profile=None):
        profile = profile or vault_profile.parse_profile(FULL_PROFILE)
        return rc.build_rows(rc.live(vault_lint.load_notes(self.root, profile)))


class TestRows(VaultCase):
    def test_a_row_holds_the_name_summary_keys_and_topics(self):
        self.put("notes/Orchard Planning.md",
                 note("Plans the apple harvest.", extra="keys: [FRUIT-77]\ntopics: [orchards, harvest]\n"))
        row = self.rows()["Orchard Planning"]
        self.assertEqual(row, frozenset(["orchard", "plann", "plan", "appl", "harvest", "fruit", "77"]))

    def test_the_body_is_not_searchable(self):
        self.put("notes/Orchard Planning.md", note("Plans the apple harvest.", body="- the zebra paddock\n"))
        self.assertNotIn("zebra", self.rows()["Orchard Planning"])

    def test_other_fields_are_not_searchable(self):
        self.put("notes/Orchard Planning.md",
                 note("Plans the apple harvest.", type="meeting", extra="related: [Zebra Paddock]\nverified: 2026-12-01\n"))
        row = self.rows()["Orchard Planning"]
        self.assertFalse({"meeting", "zebra", "paddock", "2026", "12"} & row)

    def test_a_single_key_and_a_single_topic_are_searchable(self):
        self.put("notes/One.md", note("Plain.", extra="keys: SOLO-9\ntopics: lonely\n"))
        row = self.rows()["One"]
        self.assertTrue({"solo", "9", "lonely"} <= row)

    def test_every_key_and_topic_of_a_list_is_searchable(self):
        self.put("notes/Two.md", note("Plain.", extra="keys: [AA-1, BB-2, CC-3]\ntopics: [red, green, blue]\n"))
        row = self.rows()["Two"]
        self.assertTrue(set(rc.tokens("aa bb cc red green blue")) <= row)

    def test_a_note_with_no_summary_still_has_its_name(self):
        self.put("notes/Bare Name.md", "---\ntype: note\ncreated: 2026-12-01\n---\n\nbody\n")
        self.assertEqual(self.rows()["Bare Name"], frozenset(["bar", "nam"]))

    def test_inbox_and_archive_are_not_rows(self):
        self.put("notes/Live.md", note("Billing exports."))
        self.put("inbox/Capture.md", note("Billing exports and more billing exports."))
        self.put("archive/Old.md", note("Billing exports, retired."))
        self.assertEqual(sorted(self.rows()), ["Live"])

    def test_every_filed_zone_is_a_row(self):
        for folder, kind in (("notes", "note"), ("topics", "topic"), ("systems", "system"), ("sop", "sop")):
            self.put(f"{folder}/In {folder}.md", note("A filed note.", type=kind))
        self.assertEqual(sorted(self.rows()), ["In notes", "In sop", "In systems", "In topics"])

    def test_notes_one_folder_down_are_rows(self):
        self.put("notes/Sub/Deep Note.md", note("Nested."))
        self.assertIn("Deep Note", self.rows())

    def test_zones_follow_the_profile_not_fixed_folder_names(self):
        profile = vault_profile.parse_profile(LIGHT_PROFILE)
        self.put("Reference/Filed Ref.md", note("In the reference drawer."))
        self.put("Someday/Maybe Later.md", note("Might happen someday."))
        self.put("Inbox/Raw Capture.md", note("Not yet filed."))
        self.put("Archive/Retired Item.md", note("Gone."))
        self.put("notes/Wrong Folder.md", note("Not a zone in this profile."))
        self.assertEqual(sorted(self.rows(profile)), ["Filed Ref", "Maybe Later"])

    def test_the_guidance_zone_is_ignored(self):
        profile = vault_profile.parse_profile(FULL_PROFILE + "  guidance: guidance\n")
        self.put("notes/Kept.md", note("Kept."))
        self.put("guidance/Some Proposal/Some Proposal.md", note("Proposes a thing."))
        self.assertEqual(sorted(self.rows(profile)), ["Kept"])

    def test_live_drops_inbox_and_archive_notes_only(self):
        for folder in ("notes", "inbox", "archive"):
            self.put(f"{folder}/N {folder}.md", note("Text."))
        notes = vault_lint.load_notes(self.root, vault_profile.parse_profile(FULL_PROFILE))
        self.assertEqual(sorted(n.zone for n in rc.live(notes)), ["notes"])


class TestRanking(VaultCase):
    def test_the_note_whose_summary_names_the_subject_ranks_first(self):
        self.seed()
        rows = self.rows()
        rank, top, _ = rc.rank_of(["Alpha Note"], "what are the limits on hose pressure", rows, rc.idf_table(rows))
        self.assertEqual((rank, top[0]), (1, "Alpha Note"))

    def test_a_key_identifier_finds_its_note(self):
        self.seed()
        rows = self.rows()
        rank, top, _ = rc.rank_of(["Delta Note"], "what is REF-44", rows, rc.idf_table(rows))
        self.assertEqual((rank, top[0]), (1, "Delta Note"))

    def test_a_word_only_in_the_note_name_still_finds_it(self):
        self.put("notes/Orchard Planning.md", note("Plans the apple harvest."))
        self.put("notes/Other.md", note("Something else."))
        rows = self.rows()
        rank, _, _ = rc.rank_of(["Orchard Planning"], "orchard", rows, rc.idf_table(rows))
        self.assertEqual(rank, 1)

    def test_a_word_only_in_the_body_does_not_find_it(self):
        self.put("notes/Orchard Planning.md", note("Plans the apple harvest.", body="- the zebra paddock\n"))
        self.put("notes/Other.md", note("Something else."))
        rows = self.rows()
        rank, top, _ = rc.rank_of(["Orchard Planning"], "zebra paddock", rows, rc.idf_table(rows))
        self.assertEqual((rank, top), (2, []))


class TestLoadQuestions(VaultCase):
    def load(self, data, raw=None):
        path = self.root / "q.json"
        path.write_bytes(raw if raw is not None else json.dumps(data).encode("utf-8"))
        return rc.load_questions(path)

    def refused(self, data, *needles, raw=None):
        with self.assertRaises(ValueError) as caught:
            self.load(data, raw)
        for needle in needles:
            self.assertIn(needle, str(caught.exception))

    def test_a_valid_file_is_read_in_order(self):
        loaded = self.load([{"q": "  first?  ", "expect": ["A", "B"], "top": 2}, {"q": "second", "expect": "C"}])
        self.assertEqual(loaded, [rc.Question("first?", ["A", "B"], 2), rc.Question("second", ["C"], None)])

    def test_a_byte_order_mark_is_accepted(self):
        loaded = self.load(None, raw=b"\xef\xbb\xbf" + json.dumps([{"q": "x y", "expect": ["A"]}]).encode("utf-8"))
        self.assertEqual(loaded[0].q, "x y")

    def test_a_missing_file_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            rc.load_questions(self.root / "nope.json")
        self.assertIn("cannot read the questions file", str(caught.exception))

    def test_bad_json_is_refused(self):
        self.refused(None, "cannot read the questions file", raw=b"{not json")

    def test_a_file_that_is_not_utf8_is_refused(self):
        self.refused(None, "cannot read the questions file", raw=b"[\xff\xfe]")

    def test_the_top_level_must_be_a_list(self):
        self.refused({"q": "x", "expect": ["A"]}, "non-empty JSON list")

    def test_an_empty_list_is_refused(self):
        self.refused([], "non-empty JSON list")

    def test_a_row_that_is_not_an_object_is_refused(self):
        self.refused([{"q": "ok", "expect": ["A"]}, "just text"], "question 2 needs a `q`")

    def test_a_missing_q_is_refused(self):
        self.refused([{"expect": ["A"]}], "question 1 needs a `q`")

    def test_a_q_that_is_not_text_or_is_blank_is_refused(self):
        self.refused([{"q": 5, "expect": ["A"]}], "needs a `q`")
        self.refused([{"q": "   ", "expect": ["A"]}], "needs a `q`")

    def test_expect_missing_is_refused(self):
        self.refused([{"q": "no expect"}], "question 1", "needs `expect`")

    def test_expect_that_is_not_a_list_or_name_is_refused(self):
        self.refused([{"q": "x y", "expect": 7}], "needs `expect`")
        self.refused([{"q": "x y", "expect": {"A": 1}}], "needs `expect`")

    def test_an_empty_expect_is_refused(self):
        self.refused([{"q": "x y", "expect": []}], "needs `expect`")
        self.refused([{"q": "x y", "expect": ""}], "needs `expect`")

    def test_an_expect_entry_that_is_not_a_name_is_refused(self):
        self.refused([{"q": "x y", "expect": ["A", 3]}], "needs `expect`")
        self.refused([{"q": "x y", "expect": ["A", ""]}], "needs `expect`")

    def test_a_bad_top_is_refused(self):
        for bad in (0, -1, 1.5, "2", True, [1]):
            with self.subTest(top=bad):
                self.refused([{"q": "x y", "expect": ["A"], "top": bad}], "bad `top`")

    def test_a_null_top_means_no_override(self):
        self.assertIsNone(self.load([{"q": "x y", "expect": ["A"], "top": None}])[0].top)

    def test_the_error_names_the_question_number(self):
        self.refused([{"q": "ok one", "expect": ["A"]}, {"q": "ok two", "expect": ["A"]},
                      {"q": "bad", "expect": []}], "question 3")


class TestRun(unittest.TestCase):
    def test_a_question_passes_at_or_below_the_top(self):
        rows = rows_of(a="xx", b="xx yy", c="xx yy", d="zz")
        qs = [rc.Question("xx yy", ["a"], None)]
        self.assertEqual([r.rank for r in rc.run(qs, rows, 3)], [3])
        self.assertTrue(rc.run(qs, rows, 3)[0].passed)
        self.assertFalse(rc.run(qs, rows, 2)[0].passed)

    def test_a_per_question_top_overrides_the_default(self):
        rows = rows_of(a="xx", b="xx yy", c="xx yy", d="zz")
        loose = rc.run([rc.Question("xx yy", ["a"], 3)], rows, 1)[0]
        strict = rc.run([rc.Question("xx yy", ["a"], 2)], rows, 5)[0]
        self.assertTrue(loose.passed)
        self.assertFalse(strict.passed)

    def test_results_keep_the_question_order_and_details(self):
        rows = rows_of(a="alpha", b="beta")
        qs = [rc.Question("beta", ["b"], None), rc.Question("alpha gamma", ["a"], None)]
        results = rc.run(qs, rows, 3)
        self.assertEqual([r.question for r in results], qs)
        self.assertEqual(results[1].missing, ["gamma"])
        self.assertEqual(results[0].shown, ["b"])


class TestReport(unittest.TestCase):
    def result(self, q, rank, passed, expect=("A",), shown=("B",), missing=()):
        return rc.Result(rc.Question(q, list(expect), None), rank, passed, list(shown), list(missing))

    def test_a_failure_lists_the_expected_note_the_top_and_the_missing_words(self):
        lines = rc.report([self.result("what is x", 5, False, expect=("A", "C"), shown=("B", "D"),
                                       missing=("x", "y"))], 3, False)
        self.assertEqual(lines[:4], [
            "FAIL rank 5: what is x",
            "     expected [[A]], [[C]]",
            "     top: [[B]], [[D]]",
            "     terms not in the expected row: x, y"])

    def test_a_failure_with_no_shared_word_says_so(self):
        lines = rc.report([self.result("q", 4, False, shown=())], 3, False)
        self.assertIn("     top: no row shares a word with the question", lines)

    def test_a_failure_with_nothing_missing_has_no_terms_line(self):
        lines = rc.report([self.result("q", 4, False)], 3, False)
        self.assertFalse([line for line in lines if "terms not in" in line])

    def test_passes_are_listed_only_with_verbose(self):
        results = [self.result("fine", 2, True, expect=("A", "B"))]
        quiet = rc.report(results, 3, False)
        loud = rc.report(results, 3, True)
        self.assertEqual(len(quiet), 1)
        self.assertEqual(loud[0], "ok   rank 2: fine | expected [[A]], [[B]]")

    def test_the_summary_gives_counts_percent_top_and_mrr(self):
        results = [self.result("a", 1, True), self.result("b", 3, True), self.result("c", 9, False)]
        self.assertEqual(rc.report(results, 3, False)[-1],
                         "retrieval: 2 of 3 within top 3 (67%), mean reciprocal rank 0.48")

    def test_the_mean_reciprocal_rank_averages_one_over_rank(self):
        results = [self.result("a", 1, True), self.result("b", 2, True)]
        self.assertIn("mean reciprocal rank 0.75", rc.report(results, 3, False)[-1])
        results = [self.result("a", 1, True), self.result("b", 3, True)]
        self.assertIn("mean reciprocal rank 0.67", rc.report(results, 3, False)[-1])

    def test_pass_count_counts_passes(self):
        self.assertEqual(rc.pass_count([self.result("a", 1, True), self.result("b", 9, False)]), 1)


class TestMain(VaultCase):
    def test_all_questions_within_the_top_pass(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]},
                            {"q": "monthly digest of asked questions", "expect": ["Gamma Note"]}])
        code, out, err = self.run_main("--questions", str(q))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "retrieval: 2 of 2 within top 3 (100%), mean reciprocal rank 1.00\n")

    def test_a_miss_exits_1_and_names_the_question_and_what_ranked_instead(self):
        self.seed()
        q = self.questions([{"q": "who owns the parking garage teardown", "expect": ["Gamma Note"]}])
        code, out, _ = self.run_main("--questions", str(q))
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines()[:4], [
            "FAIL rank 4: who owns the parking garage teardown",
            "     expected [[Gamma Note]]",
            "     top: [[Delta Note]]",
            "     terms not in the expected row: owns, parking, garage, teardown"])
        self.assertIn("retrieval: 0 of 1 within top 3 (0%), mean reciprocal rank 0.25", out)

    def test_min_lets_a_partial_pass_succeed(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]},
                            {"q": "who owns the parking garage teardown", "expect": ["Gamma Note"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 1)
        self.assertEqual(self.run_main("--questions", str(q), "--min", "0.5")[0], 0)
        self.assertEqual(self.run_main("--questions", str(q), "--min", "0.51")[0], 1)
        self.assertEqual(self.run_main("--questions", str(q), "--min", "0")[0], 0)

    def test_a_pass_rate_just_under_the_minimum_fails(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]},
                            {"q": "monthly digest", "expect": ["Gamma Note"]},
                            {"q": "who owns the parking garage teardown", "expect": ["Gamma Note"]}])
        self.assertEqual(self.run_main("--questions", str(q), "--min", "0.66")[0], 0)
        self.assertEqual(self.run_main("--questions", str(q), "--min", "0.67")[0], 1)
        self.assertIn("2 of 3 within top 3 (67%)", self.run_main("--questions", str(q))[1])

    def test_top_is_adjustable(self):
        self.seed()
        q = self.questions([{"q": "pressure bread starter question", "expect": ["Gamma Note"]}])
        self.assertEqual(self.run_main("--questions", str(q), "--top", "2")[0], 1)
        self.assertEqual(self.run_main("--questions", str(q), "--top", "3")[0], 0)
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)
        self.assertIn("within top 2", self.run_main("--questions", str(q), "--top", "2")[1])

    def test_a_per_question_top_beats_the_command_line_top(self):
        self.seed()
        tight = self.questions([{"q": "pressure bread starter question", "expect": ["Gamma Note"], "top": 2}])
        loose = self.questions([{"q": "pressure bread starter question", "expect": ["Gamma Note"], "top": 3}],
                               name="loose.json")
        self.assertEqual(self.run_main("--questions", str(tight), "--top", "4")[0], 1)
        self.assertEqual(self.run_main("--questions", str(loose), "--top", "1")[0], 0)

    def test_an_expected_note_that_does_not_exist_is_a_data_error_not_a_miss(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Notes"]}])
        code, out, err = self.run_main("--questions", str(q))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("[[Alpha Notes]] is not a live note", err)

    def test_every_unknown_name_is_reported_once_in_order(self):
        self.seed()
        q = self.questions([{"q": "one two", "expect": ["Zed", "Alpha Note"]},
                            {"q": "three four", "expect": ["Yak", "Zed"]}])
        code, _, err = self.run_main("--questions", str(q))
        self.assertEqual(code, 2)
        self.assertEqual([line.split("]]")[0] for line in err.splitlines()], ["retrieval: [[Yak", "retrieval: [[Zed"])
        self.assertEqual(len(err.splitlines()), 2)

    def test_one_known_name_among_several_is_enough_to_name_the_rest_unknown(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note", "Missing Note"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 2)

    def test_a_note_in_the_archive_is_a_data_error(self):
        self.seed()
        self.put("archive/Gone.md", note("Old billing exports."))
        q = self.questions([{"q": "old billing exports", "expect": ["Gone"]}])
        code, _, err = self.run_main("--questions", str(q))
        self.assertEqual(code, 2)
        self.assertIn("[[Gone]]", err)

    def test_a_note_in_the_inbox_is_a_data_error(self):
        self.seed()
        self.put("inbox/Fresh Capture.md", note("Brand new idea about hedges."))
        q = self.questions([{"q": "idea about hedges", "expect": ["Fresh Capture"]}])
        code, out, err = self.run_main("--questions", str(q))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("[[Fresh Capture]] is not a live note", err)

    def test_a_bad_questions_file_is_refused(self):
        self.seed()
        bad = self.root / "q.json"
        bad.write_text("{not json", encoding="utf-8")
        for path in (bad, self.root / "missing.json", self.questions([{"q": "no expect"}], name="e.json")):
            code, out, err = self.run_main("--questions", str(path))
            self.assertEqual((code, out), (2, ""))
            self.assertTrue(err.startswith("retrieval: "))

    def test_expect_may_be_a_single_name(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": "Alpha Note"}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)

    def test_verbose_lists_passing_questions_with_their_rank(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        out = self.run_main("--questions", str(q), "--verbose")[1]
        self.assertEqual(out.splitlines()[0], "ok   rank 1: limits on hose pressure | expected [[Alpha Note]]")
        self.assertEqual(self.run_main("--questions", str(q), "-v")[1], out)
        self.assertEqual(len(self.run_main("--questions", str(q))[1].splitlines()), 1)

    def test_the_mean_reciprocal_rank_is_reported(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        self.assertIn("mean reciprocal rank 1.00", self.run_main("--questions", str(q))[1])

    def test_the_default_questions_file_is_in_the_vault_meta_folder(self):
        self.seed()
        self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}], name="_meta/retrieval-questions.json")
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("1 of 1", out)

    def test_no_questions_file_is_a_data_error(self):
        self.seed()
        code, out, err = self.run_main()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("retrieval-questions.json", err)

    def test_an_empty_vault_is_an_error_not_a_pass(self):
        q = self.questions([{"q": "anything", "expect": ["Nothing"]}])
        code, out, err = self.run_main("--questions", str(q))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no live notes", err)

    def test_a_vault_with_only_inbox_and_archive_notes_has_nothing_to_rank(self):
        self.put("inbox/Raw.md", note("Raw."))
        self.put("archive/Old.md", note("Old."))
        q = self.questions([{"q": "raw old", "expect": ["Raw"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 2)

    def test_a_missing_vault_folder_is_refused(self):
        q = self.questions([{"q": "anything", "expect": ["Nothing"]}])
        code, out, err = self.run_main("--vault", str(self.root / "nope"), "--questions", str(q), vault=False)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("does not exist", err)

    def test_the_vault_can_come_from_the_environment(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        with mock.patch.dict(os.environ, {"VAULT_KIT_VAULT": str(self.root)}):
            code, out, _ = self.run_main("--questions", str(q), vault=False)
        self.assertEqual(code, 0)
        self.assertIn("1 of 1", out)

    def test_a_bad_profile_is_refused(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        bad = self.root / "bad.yml"
        bad.write_text("profile: nonsense\n", encoding="utf-8")
        code, out, err = self.run_main("--questions", str(q), "--profile", str(bad))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("bad.yml", err)

    def test_a_missing_profile_file_is_refused(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        self.assertEqual(self.run_main("--questions", str(q), "--profile", str(self.root / "none.yml"))[0], 2)

    def test_the_vault_profile_decides_the_zones(self):
        self.put(".vault-kit.yml", LIGHT_PROFILE)
        self.put("Reference/Filed Ref.md", note("Pruning the hedges every spring."))
        self.put("Inbox/Raw Capture.md", note("Pruning ideas not yet filed."))
        q = self.questions([{"q": "pruning hedges", "expect": ["Filed Ref"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)
        q2 = self.questions([{"q": "pruning ideas", "expect": ["Raw Capture"]}], name="q2.json")
        self.assertEqual(self.run_main("--questions", str(q2))[0], 2)

    def test_an_explicit_profile_overrides_the_vault_profile(self):
        self.put(".vault-kit.yml", LIGHT_PROFILE)
        self.put("notes/Filed.md", note("Pruning the hedges every spring."))
        self.put("notes/Other.md", note("Something else entirely."))
        strict = self.root / "strict.yml"
        strict.write_text(FULL_PROFILE, encoding="utf-8")
        q = self.questions([{"q": "pruning hedges", "expect": ["Filed"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 2)
        self.assertEqual(self.run_main("--questions", str(q), "--profile", str(strict))[0], 0)

    def test_the_retrieval_flag_in_the_profile_is_not_read(self):
        self.seed()
        self.put(".vault-kit.yml", "profile: light\nzones:\n  inbox: inbox\n  notes: notes\n"
                                   "checks:\n  retrieval: false\n")
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)

    def test_a_bad_top_or_min_is_refused(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        for args in (("--top", "0"), ("--top", "-2"), ("--min", "1.5"), ("--min", "-0.1")):
            with self.subTest(args=args):
                code, out, err = self.run_main("--questions", str(q), *args)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("retrieval: --"))

    def test_the_boundary_values_of_top_and_min_are_accepted(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        self.assertEqual(self.run_main("--questions", str(q), "--top", "1", "--min", "1")[0], 0)
        self.assertEqual(self.run_main("--questions", str(q), "--min", "0")[0], 0)

    def test_output_is_deterministic(self):
        self.seed()
        q = self.questions([{"q": "who owns the parking garage teardown", "expect": ["Gamma Note"]},
                            {"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        first = self.run_main("--questions", str(q), "-v")
        for _ in range(3):
            self.assertEqual(self.run_main("--questions", str(q), "-v"), first)

    def test_a_tie_between_two_notes_ranks_the_expected_one_second(self):
        self.put("notes/Twin One.md", note("Quarterly ledger exports."))
        self.put("notes/Twin Two.md", note("Quarterly ledger exports."))
        self.put("notes/Third.md", note("Unrelated gardening."))
        q = self.questions([{"q": "quarterly ledger exports", "expect": ["Twin One"]}])
        self.assertIn("ok   rank 2:", self.run_main("--questions", str(q), "-v")[1])
        self.assertEqual(self.run_main("--questions", str(q), "--top", "1")[0], 1)

    def test_a_word_in_the_body_only_cannot_pass_a_question(self):
        self.seed()
        self.put("notes/Epsilon Note.md", note("Notes on tidying the shed.", body="- the zebra paddock\n"))
        q = self.questions([{"q": "zebra paddock", "expect": ["Epsilon Note"]}])
        code, out, _ = self.run_main("--questions", str(q))
        self.assertEqual(code, 1)
        self.assertIn("terms not in the expected row: zebra, paddock", out)

    def test_a_key_or_topic_can_carry_a_question(self):
        self.seed()
        self.put("notes/Epsilon Note.md", note("Tidying the shed.", extra="keys: [SHED-12]\ntopics: [woodwork]\n"))
        q = self.questions([{"q": "SHED-12 woodwork", "expect": ["Epsilon Note"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)

    def test_the_tool_changes_nothing_in_the_vault(self):
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        before = sorted((p.name, p.read_bytes()) for p in self.root.rglob("*") if p.is_file())
        self.run_main("--questions", str(q))
        self.assertEqual(sorted((p.name, p.read_bytes()) for p in self.root.rglob("*") if p.is_file()), before)


GUIDE_PROFILE = FULL_PROFILE + "  guidance: guidance\n"


def document(title="Acme Widget Plan", type="proposal", status="draft", summary="", extra="", body="# Plan"):
    """A guidance document file: frontmatter, then a body."""
    line = f"summary: {summary}\n" if summary else ""
    return (f"---\ntitle: {title}\ntype: {type}\nstatus: {status}\nversion: '0.1'\ncreated: 2026-12-01\n"
            f"updated: 2026-12-01\nauthor: Pat\n{line}{extra}---\n\n{body}\n")


class GuidanceCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.put(".vault-kit.yml", GUIDE_PROFILE)

    def doc(self, name, **kw):
        self.put(f"guidance/{name}/{name}.md", document(**kw))

    def profile(self):
        return vault_profile.load_profile(self.root / ".vault-kit.yml")

    def docs(self):
        return rc.searchable_documents(self.root, self.profile())

    def all_rows(self):
        profile = self.profile()
        return rc.build_rows(rc.live(vault_lint.load_notes(self.root, profile)) + self.docs())

    def put_bytes(self, rel, text, bom=True, crlf=True):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        text = text.replace("\n", "\r\n") if crlf else text
        path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))


class TestGuidanceRows(GuidanceCase):
    def test_a_document_is_a_row_named_for_its_folder(self):
        self.seed()
        self.doc("Acme Widget Plan", summary="How Acme builds widgets.")
        self.assertIn("Acme Widget Plan", self.all_rows())
        self.assertEqual([d.stem for d in self.docs()], ["Acme Widget Plan"])

    def test_the_row_holds_name_summary_type_and_title_words(self):
        self.doc("Acme Widget Plan", title="Gadget Rollout Approach", summary="Covers sprockets.", type="design")
        row = self.all_rows()["Acme Widget Plan"]
        for word in ("acm", "widget", "plan", "sprocket", "design", "gadget", "rollout", "approach"):
            with self.subTest(word=word):
                self.assertIn(word, row)

    def test_keys_and_topics_are_read_when_a_document_has_them(self):
        self.doc("Acme Widget Plan", extra="keys: [ACME-7]\ntopics: [logistics]\n")
        row = self.all_rows()["Acme Widget Plan"]
        self.assertIn("7", row)
        self.assertIn("logistic", row)

    def test_the_body_is_never_read(self):
        self.doc("Acme Widget Plan", body="Zeppelin zeppelin hangar.")
        self.assertNotIn("zeppelin", self.all_rows()["Acme Widget Plan"])

    def test_a_note_row_does_not_gain_its_type(self):
        self.put("notes/Plain Note.md", note("Something quiet.", type="system"))
        self.assertNotIn("system", self.all_rows()["Plain Note"])

    def test_a_document_without_a_summary_still_has_a_row(self):
        self.doc("Acme Widget Plan")
        self.assertIn("widget", self.all_rows()["Acme Widget Plan"])

    def test_a_document_with_no_frontmatter_is_a_row_by_name(self):
        self.put("guidance/Bare Doc/Bare Doc.md", "just text\n")
        self.assertEqual(sorted(self.all_rows()["Bare Doc"]), ["bar", "doc"])

    def test_status_decides_what_is_searchable(self):
        for status, name in (("draft", "Doc A"), ("review", "Doc B"), ("approved", "Doc C"),
                             ("superseded", "Doc D"), ("withdrawn", "Doc E")):
            self.doc(name, status=status)
        self.assertEqual([d.stem for d in self.docs()], ["Doc A", "Doc B", "Doc C"])

    def test_status_is_read_without_regard_to_case(self):
        self.doc("Doc A", status="Superseded")
        self.doc("Doc B", status="WITHDRAWN")
        self.assertEqual(self.docs(), [])

    def test_a_padded_status_is_still_read(self):
        self.doc("Doc A", status="' superseded '")
        self.doc("Doc B", status="' draft '")
        self.assertEqual([d.stem for d in self.docs()], ["Doc B"])

    def test_a_document_with_no_status_stays_searchable(self):
        self.put("guidance/Doc A/Doc A.md", "---\ntitle: x\ntype: proposal\n---\n\nBody\n")
        self.assertEqual([d.stem for d in self.docs()], ["Doc A"])

    def test_a_folder_without_the_matching_file_is_not_a_row(self):
        self.put("guidance/Wrong Name/Other.md", document())
        self.assertEqual(self.docs(), [])

    def test_hidden_and_underscore_folders_are_never_documents(self):
        self.put("guidance/_drafts/_drafts.md", document())
        self.put("guidance/.old/.old.md", document())
        self.assertEqual(self.docs(), [])

    def test_a_second_markdown_file_in_a_document_folder_is_not_a_row(self):
        self.doc("Doc A")
        self.put("guidance/Doc A/Extra.md", document())
        self.assertEqual(sorted(self.all_rows()), ["Doc A"])

    def test_with_the_zone_off_a_document_folder_is_ignored(self):
        self.put(".vault-kit.yml", FULL_PROFILE)
        self.seed()
        self.doc("Acme Widget Plan")
        self.assertEqual(self.docs(), [])
        self.assertNotIn("Acme Widget Plan", self.all_rows())

    def test_with_the_zone_on_but_no_folder_nothing_is_added(self):
        self.seed()
        self.assertEqual(self.docs(), [])
        self.assertEqual(len(self.all_rows()), 4)

    def test_documents_count_in_the_rarity_weights(self):
        self.put("notes/Alpha.md", note("Hedge trimming."))
        self.doc("Acme Widget Plan", summary="Hedge trimming rules.")
        idf = rc.idf_table(self.all_rows())
        self.assertAlmostEqual(idf["hedg"], math.log(1 + 2 / 2))

    def test_a_bom_and_crlf_document_is_read(self):
        self.put_bytes("guidance/Acme Widget Plan/Acme Widget Plan.md", document(summary="Covers sprockets."))
        self.assertIn("sprocket", self.all_rows()["Acme Widget Plan"])

    def test_a_crlf_superseded_document_is_still_excluded(self):
        self.put_bytes("guidance/Acme Widget Plan/Acme Widget Plan.md", document(status="superseded"))
        self.assertEqual(self.docs(), [])


class TestGuidanceMain(GuidanceCase):
    def test_a_question_can_expect_a_document_by_name(self):
        self.seed()
        self.doc("Acme Widget Plan", summary="How Acme builds sprockets for the widget line.")
        q = self.questions([{"q": "how are sprockets built", "expect": ["Acme Widget Plan"]}])
        code, out, err = self.run_main("--questions", str(q), "-v")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("ok   rank 1: how are sprockets built | expected [[Acme Widget Plan]]", out)

    def test_the_title_carries_a_document_that_has_no_keys(self):
        self.seed()
        self.doc("Acme Widget Plan", title="Gadget Rollout Approach")
        q = self.questions([{"q": "gadget rollout approach", "expect": ["Acme Widget Plan"], "top": 1}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)

    def test_the_type_word_finds_a_document(self):
        self.seed()
        self.doc("Acme Widget Plan", type="assessment")
        q = self.questions([{"q": "assessment", "expect": ["Acme Widget Plan"], "top": 1}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)

    def test_a_document_that_ranks_low_fails_with_exit_1(self):
        self.seed()
        self.doc("Acme Widget Plan", summary="Sprockets.")
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Acme Widget Plan"]}])
        code, out, _ = self.run_main("--questions", str(q))
        self.assertEqual(code, 1)
        self.assertIn("FAIL rank", out)
        self.assertIn("expected [[Acme Widget Plan]]", out)
        self.assertIn("top: [[Alpha Note]]", out)

    def test_a_document_can_crowd_a_note_out(self):
        self.seed()
        self.doc("Acme Hose Pressure", summary="Hose pressure limits and hose pressure gauges for hose fittings.")
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"], "top": 1}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 1)

    def test_a_missing_document_name_is_a_data_error(self):
        self.seed()
        self.doc("Acme Widget Plan")
        q = self.questions([{"q": "widgets", "expect": ["Acme Widget Plans"]}])
        code, out, err = self.run_main("--questions", str(q))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("[[Acme Widget Plans]] is not a live note or guidance document", err)

    def test_a_superseded_document_is_a_data_error(self):
        self.seed()
        self.doc("Acme Widget Plan", status="superseded")
        q = self.questions([{"q": "widgets", "expect": ["Acme Widget Plan"]}])
        code, out, err = self.run_main("--questions", str(q))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("[[Acme Widget Plan]]", err)

    def test_a_withdrawn_document_is_a_data_error(self):
        self.seed()
        self.doc("Acme Widget Plan", status="withdrawn")
        q = self.questions([{"q": "widgets", "expect": ["Acme Widget Plan"]}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 2)

    def test_a_superseded_document_does_not_crowd_the_top(self):
        self.seed()
        self.doc("Acme Hose Pressure", status="superseded", summary="Hose pressure limits.")
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"], "top": 1}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)

    def test_with_the_zone_off_a_document_name_is_a_data_error(self):
        self.put(".vault-kit.yml", FULL_PROFILE)
        self.seed()
        self.doc("Acme Widget Plan")
        q = self.questions([{"q": "widgets", "expect": ["Acme Widget Plan"]}])
        code, _, err = self.run_main("--questions", str(q))
        self.assertEqual(code, 2)
        self.assertIn("[[Acme Widget Plan]]", err)

    def test_with_the_zone_off_the_result_is_what_it_was(self):
        self.put(".vault-kit.yml", FULL_PROFILE)
        self.seed()
        q = self.questions([{"q": "limits on hose pressure", "expect": ["Alpha Note"]}])
        before = self.run_main("--questions", str(q))
        self.doc("Acme Hose Pressure", summary="Hose pressure limits.")
        self.assertEqual(self.run_main("--questions", str(q)), before)

    def test_a_vault_of_documents_alone_can_run(self):
        self.doc("Acme Widget Plan", summary="Sprockets.")
        q = self.questions([{"q": "sprockets", "expect": ["Acme Widget Plan"]}])
        code, out, err = self.run_main("--questions", str(q))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 of 1", out)

    def test_an_empty_vault_with_the_zone_on_still_has_no_live_notes(self):
        q = self.questions([{"q": "anything", "expect": ["Nothing"]}])
        code, _, err = self.run_main("--questions", str(q))
        self.assertEqual(code, 2)
        self.assertIn("no live notes", err)

    def test_a_note_and_a_document_with_one_name_stay_one_row(self):
        self.seed()
        self.put("notes/Acme Widget Plan.md", note("Quiet cabbage garden."))
        self.doc("Acme Widget Plan", summary="Sprockets.")
        q = self.questions([{"q": "cabbage garden", "expect": ["Acme Widget Plan"], "top": 1},
                            {"q": "sprockets", "expect": ["Acme Widget Plan"], "top": 1}])
        out = self.run_main("--questions", str(q), "-v")[1]
        self.assertIn("ok   rank 1: cabbage garden", out)
        self.assertIn("FAIL", out)

    def test_a_bom_crlf_document_is_found_through_main(self):
        self.put_bytes("guidance/Acme Widget Plan/Acme Widget Plan.md", document(summary="Sprockets."))
        q = self.questions([{"q": "sprockets", "expect": ["Acme Widget Plan"], "top": 1}])
        self.assertEqual(self.run_main("--questions", str(q))[0], 0)

    def test_the_sample_vault_has_no_guidance_zone(self):
        profile = vault_profile.load_profile(vault_profile.find_profile(SAMPLE, None))
        self.assertEqual(rc.searchable_documents(SAMPLE, profile), [])


class TestSample(unittest.TestCase):
    def test_the_sample_vault_passes_its_own_questions(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rc.main(["--vault", str(SAMPLE), "-v"])
        self.assertEqual((code, err.getvalue()), (0, ""))
        self.assertIn("10 of 10 within top 3 (100%)", out.getvalue())

    def test_the_sample_vault_is_clean_under_the_lint(self):
        profile = vault_profile.load_profile(vault_profile.find_profile(SAMPLE))
        result = vault_lint.lint_vault(SAMPLE, profile)
        self.assertEqual([f.line() for f in result.errors], [])
        self.assertEqual([f.line() for f in result.warnings], [])

    def test_the_sample_shows_each_feature(self):
        questions = rc.load_questions(SAMPLE / "_meta" / "retrieval-questions.json")
        self.assertGreaterEqual(len(questions), 10)
        self.assertTrue([q for q in questions if q.top is not None])
        self.assertTrue([q for q in questions if len(q.expect) > 1])
        profile = vault_profile.load_profile(vault_profile.find_profile(SAMPLE))
        zones = {n.zone for n in vault_lint.load_notes(SAMPLE, profile)}
        self.assertEqual(zones, {"inbox", "notes", "archive"})
        rows = rc.build_rows(rc.live(vault_lint.load_notes(SAMPLE, profile)))
        self.assertGreaterEqual(len(rows), 10)
        self.assertNotIn("Idea For A Herb Shelf", rows)
        self.assertNotIn("Old Router Notes", rows)


class TestPerformance(VaultCase):
    def test_a_500_note_vault_is_checked_in_a_few_seconds(self):
        for n in range(500):
            self.put(f"notes/Topic {n:03d} Overview.md",
                     note(f"Overview number {n} of the shared planning area {n % 17}.",
                          extra=f"keys: [K-{n}]\ntopics: [one, two{n % 9}]\n",
                          body="- a fact about the item, written as a plain sentence. " * 40))
        self.questions([{"q": f"topic {n:03d} overview", "expect": [f"Topic {n:03d} Overview"], "top": 10}
                        for n in range(0, 500, 10)], name="_meta/retrieval-questions.json")
        times = []
        for _ in range(3):  # the best of three, so a busy machine does not fail a linear check
            start = time.perf_counter()
            code, out, err = self.run_main()
            times.append(time.perf_counter() - start)
            self.assertEqual((code, err), (0, ""))
            if times[-1] < 5.0:
                break
        self.assertLess(min(times), 5.0, f"took {min(times):.2f}s")
        self.assertIn("50 of 50", out)


if __name__ == "__main__":
    unittest.main()
