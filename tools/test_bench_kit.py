"""Tests for bench_kit: the generator, the budgets, the CSV log and its comparison, the output and the exit codes.

Most tests are pure or mock the slow parts (the real timing, the git repository, the scripted checks). One class
runs the whole benchmark once at the smallest size (`--notes 12 --runs 1`) to prove the pieces fit and that
nothing is written outside the temporary folder and the CSV file.

Run: python -m unittest test_bench_kit   (from tools/, or `discover -s tools -p "test_*.py"` from the root)
"""
import contextlib
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bench_kit as bk
import vault_sensitive

TOOLS = Path(__file__).resolve().parent
KIT = TOOLS.parent


def tree(path):
    """Returns {relative path: bytes} for every file under path."""
    return {str(p.relative_to(path)): p.read_bytes() for p in sorted(Path(path).rglob("*")) if p.is_file()}


def run_main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = bk.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def rows(**over):
    """Returns two fake Rows, the second slow when over=True."""
    slow = bk.BUDGET[bk.GUARD_CLEAN] + 0.5 if over.get("over") else 0.1
    return [bk.Row(bk.FLOOR, 0.05, 10.0, bk.BUDGET[bk.FLOOR], over.get("codes_ok", True)),
            bk.Row(bk.GUARD_CLEAN, slow, None, bk.BUDGET[bk.GUARD_CLEAN], True)]


class TmpCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()


class TestNames(unittest.TestCase):
    def test_names_are_distinct_title_case_and_short(self):
        import random
        names = bk.pick_names(300, random.Random(1))
        self.assertEqual(len(set(names)), 300)
        for name in names:
            self.assertLessEqual(len(name), 45)
            self.assertTrue(all(w[0].isupper() and w[1:].islower() for w in name.split()), name)

    def test_four_words_only_when_three_cannot_make_enough(self):
        import random
        self.assertEqual({len(n.split()) for n in bk.pick_names(50, random.Random(1))}, {3})
        big = bk.pick_names(16000, random.Random(1))
        self.assertEqual(len(set(big)), 16000)
        self.assertEqual({len(n.split()) for n in big}, {4})

    def test_too_many_names_is_refused(self):
        import random
        with self.assertRaises(ValueError):
            bk.pick_names(10 ** 7, random.Random(1))

    def test_the_same_seed_gives_the_same_names(self):
        import random
        self.assertEqual(bk.pick_names(40, random.Random(7)), bk.pick_names(40, random.Random(7)))


class TestMakeVault(TmpCase):
    def test_the_same_arguments_give_the_same_bytes(self):
        bk.make_vault(self.tmp / "a", 30, True, 5)
        bk.make_vault(self.tmp / "b", 30, True, 5)
        self.assertEqual(tree(self.tmp / "a"), tree(self.tmp / "b"))

    def test_a_different_seed_gives_different_data(self):
        bk.make_vault(self.tmp / "a", 30, False, 1)
        bk.make_vault(self.tmp / "b", 30, False, 2)
        self.assertNotEqual(tree(self.tmp / "a"), tree(self.tmp / "b"))

    def test_zones_are_populated_in_proportion(self):
        info = bk.make_vault(self.tmp / "v", 100)
        self.assertEqual(len(info.notes), 100)
        self.assertEqual(len(list((self.tmp / "v" / "notes").glob("*.md"))), 100)
        self.assertEqual(len(info.inbox), 5)
        self.assertEqual(len(list((self.tmp / "v" / "inbox").glob("*.md"))), 5)
        self.assertEqual(len(info.archive), 4)
        self.assertEqual(len(list((self.tmp / "v" / "archive").glob("*.md"))), 4)

    def test_small_vaults_still_get_an_inbox_and_an_archive_note(self):
        info = bk.make_vault(self.tmp / "v", 3)
        self.assertEqual((len(info.inbox), len(info.archive)), (1, 1))

    def test_no_guidance_zone_unless_asked(self):
        info = bk.make_vault(self.tmp / "v", 20)
        self.assertEqual(info.docs, [])
        self.assertFalse((self.tmp / "v" / "guidance").exists())
        self.assertRegex((self.tmp / "v" / ".vault-kit.yml").read_text(encoding="utf-8"), r"(?m)^\s*guidance:\s*null")

    def test_guidance_documents_are_a_tenth_of_the_notes(self):
        info = bk.make_vault(self.tmp / "v", 50, True)
        self.assertEqual(len(info.docs), 5)
        for name in info.docs:
            self.assertTrue((self.tmp / "v" / "guidance" / name / f"{name}.md").is_file())
        self.assertRegex((self.tmp / "v" / ".vault-kit.yml").read_text(encoding="utf-8"), r"(?m)^\s*guidance:\s*guidance")

    def test_the_profile_is_the_strict_one(self):
        bk.make_vault(self.tmp / "v", 10)
        text = (self.tmp / "v" / ".vault-kit.yml").read_text(encoding="utf-8")
        self.assertIn("profile: strict", text)
        self.assertIn("pre_commit_lint: true", text)

    def test_every_note_has_a_short_summary_and_a_key(self):
        bk.make_vault(self.tmp / "v", 40)
        for path in (self.tmp / "v" / "notes").glob("*.md"):
            text = path.read_text(encoding="utf-8")
            summary = re.search(r"(?m)^summary: (.+)$", text).group(1)
            self.assertLess(len(summary), 200)
            self.assertRegex(text, r"(?m)^keys: \[svc-\d{4}\]$")

    def test_links_point_at_notes_that_exist(self):
        info = bk.make_vault(self.tmp / "v", 40)
        found = 0
        for path in (self.tmp / "v" / "notes").glob("*.md"):
            for target in re.findall(r"\[\[([^\]]+)\]\]", path.read_text(encoding="utf-8")):
                found += 1
                self.assertIn(target, info.notes)
        self.assertGreater(found, 40)

    def test_questions_file_names_real_notes(self):
        info = bk.make_vault(self.tmp / "v", 60)
        data = json.loads((self.tmp / "v" / "_meta" / "retrieval-questions.json").read_text(encoding="utf-8"))
        self.assertTrue(data)
        self.assertLessEqual(len(data), 20)
        for item in data:
            self.assertTrue(item["q"])
            self.assertTrue(set(item["expect"]) <= set(info.notes))

    def test_adr_numbers_run_from_one_without_gaps(self):
        bk.make_vault(self.tmp / "v", 120, True)
        numbers = []
        for path in (self.tmp / "v" / "guidance").glob("*/*.md"):
            found = re.search(r"(?m)^number: ADR-(\d+)$", path.read_text(encoding="utf-8"))
            if found:
                numbers.append(int(found.group(1)))
        self.assertEqual(sorted(numbers), list(range(1, len(numbers) + 1)))
        self.assertGreater(len(numbers), 1)

    def test_nothing_is_written_beside_the_target_folder(self):
        before = set(self.tmp.iterdir())
        bk.make_vault(self.tmp / "v", 10)
        self.assertEqual(set(self.tmp.iterdir()) - before, {self.tmp / "v"})

    def test_the_generated_vault_passes_the_real_lint(self):
        bk.make_vault(self.tmp / "v", 40, True)
        for script in ("vault_lint.py", "vault_guidance.py"):
            done = subprocess.run([sys.executable, str(TOOLS / script), "--vault", str(self.tmp / "v")],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn("ERROR", done.stdout)


class TestEnvironment(TmpCase):
    def test_the_environment_points_everything_at_the_scratch_folder(self):
        with mock.patch.dict(os.environ, {"VAULT_HOOKS": "off", "VAULT_KIT_VAULT": "elsewhere"}):
            env = bk.bench_env(self.tmp / "v", self.tmp / "h", self.tmp / "c")
        self.assertEqual(env["VAULT_KIT_VAULT"], str(self.tmp / "v"))
        self.assertNotIn("VAULT_HOOKS", env)
        self.assertEqual(env["HOME"], str(self.tmp / "h"))
        self.assertEqual(env["USERPROFILE"], str(self.tmp / "h"))
        self.assertEqual(env["PYTHONPYCACHEPREFIX"], str(self.tmp / "c"))
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(env["VAULT_KIT_NO_DENYLIST"], "1")

    def test_the_fake_credential_is_caught_by_the_scanner_and_absent_from_the_source(self):
        self.assertTrue(vault_sensitive.scan(f"token {bk.fake_token()}"))
        self.assertNotIn(bk.fake_token(), (TOOLS / "bench_kit.py").read_text(encoding="utf-8"))
        self.assertNotIn(bk.fake_token(), Path(__file__).read_text(encoding="utf-8"))

    def test_run_once_returns_time_code_and_output(self):
        env = bk.bench_env(self.tmp, self.tmp, self.tmp / "c")
        result = bk.run_once([sys.executable, "-c", "import sys; print(sys.stdin.read()); sys.exit(3)"], env,
                             self.tmp, "hello")
        self.assertEqual((result.code, result.out.strip()), (3, "hello"))
        self.assertGreater(result.seconds, 0)

    def test_peak_memory_is_a_positive_number_on_windows_and_none_elsewhere(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        peak = bk.peak_memory(proc)
        if os.name == "nt":
            self.assertGreater(peak, 1024 * 1024)
        else:
            self.assertIsNone(peak)

    def test_peak_memory_never_raises(self):
        self.assertIsNone(bk.peak_memory(object())) if os.name == "nt" else self.assertIsNone(bk.peak_memory(None))

    def test_staging_the_probe_leaves_the_repository_as_it_was(self):
        bk.make_vault(self.tmp / "v", 5)
        env = bk.bench_env(self.tmp / "v", self.tmp, self.tmp / "c")
        bk.init_repo(self.tmp / "v", env)
        probe = bk.stage_probe(self.tmp / "v", env)
        self.assertIn("Bench Probe", bk.git(self.tmp / "v", env, "diff", "--cached", "--name-only").stdout.decode())
        bk.unstage_probe(self.tmp / "v", env, probe)
        self.assertEqual(bk.git(self.tmp / "v", env, "status", "--porcelain").stdout.strip(), b"")


class TestBudgets(unittest.TestCase):
    def test_a_step_is_over_only_above_its_budget(self):
        limit = bk.BUDGET[bk.LINT]
        self.assertFalse(bk.over_budget(bk.LINT, limit))
        self.assertTrue(bk.over_budget(bk.LINT, limit + 0.001))

    def test_a_step_without_a_budget_is_never_over(self):
        self.assertFalse(bk.over_budget("something unlisted", 99))

    def test_a_custom_budget_table_is_honored(self):
        self.assertTrue(bk.over_budget("x", 2, {"x": 1}))

    def test_every_step_has_a_budget_and_every_budget_a_step(self):
        self.assertEqual(set(bk.BUDGET), set(bk.ALL_STEPS))

    def test_per_call_hooks_have_the_strictest_budgets(self):
        slowest_hook = max(bk.BUDGET[n] for n in bk.PER_CALL)
        others = [bk.BUDGET[n] for n in bk.ALL_STEPS if n not in bk.PER_CALL]
        self.assertLessEqual(bk.BUDGET[bk.GUARD_CLEAN], 0.5)
        self.assertLessEqual(bk.BUDGET[bk.GUARD_DENIED], 0.5)
        self.assertLessEqual(slowest_hook, min(b for b in others if b > 0.5))

    def test_the_plan_times_a_step_for_every_name_in_the_budget_table(self):
        info = bk.make_vault(Path(tempfile.mkdtemp()), 5, True)
        try:
            names = [s.name for s in bk.plan(info, info.path.parent, True)]
        finally:
            import shutil
            shutil.rmtree(info.path.parent, ignore_errors=True)
        self.assertEqual(sorted(names), sorted(bk.ALL_STEPS))

    def test_the_guidance_step_is_planned_only_when_the_zone_is_on(self):
        root = Path(tempfile.mkdtemp())
        try:
            info = bk.make_vault(root / "v", 5)
            self.assertNotIn(bk.GUIDANCE, [s.name for s in bk.plan(info, root, False)])
            self.assertIn(bk.GUIDANCE, [s.name for s in bk.plan(info, root, True)])
        finally:
            import shutil
            shutil.rmtree(root, ignore_errors=True)

    def test_median_row_takes_the_median_and_checks_exit_codes(self):
        results = [bk.Result(s, 0, "", "", 2 * 1024 * 1024) for s in (0.3, 0.1, 0.2)]
        row = bk.median_row(bk.LINT, results, (0,))
        self.assertAlmostEqual(row.median, 0.2)
        self.assertAlmostEqual(row.peak_mb, 2.0)
        self.assertTrue(row.codes_ok)
        self.assertFalse(bk.median_row(bk.LINT, results + [bk.Result(0.1, 2, "", "", None)], (0,)).codes_ok)

    def test_median_row_reports_no_peak_when_none_was_read(self):
        self.assertIsNone(bk.median_row(bk.LINT, [bk.Result(0.1, 0, "", "", None)], (0,)).peak_mb)


class TestRender(unittest.TestCase):
    def text(self, **kw):
        return "\n".join(bk.render(kw.pop("rows", []), kw.pop("checks", []), **kw))

    def test_an_over_budget_step_is_flagged_and_counted(self):
        text = self.text(rows=rows(over=True))
        self.assertRegex(text, rf"{re.escape(bk.GUARD_CLEAN)}\s+\d+\s+n/a\s+0\.40s\s+OVER")
        self.assertIn("1 over budget: " + bk.GUARD_CLEAN, text)
        self.assertIn("candidate to strip", text)
        self.assertIn("per-call path", text)

    def test_a_clean_run_says_zero_over_and_no_strip_line(self):
        text = self.text(rows=rows())
        self.assertIn("0 over budget", text)
        self.assertNotIn("strip", text)
        self.assertRegex(text, rf"{re.escape(bk.FLOOR)}\s+50\s+10\.0\s+0\.15s\s+OK")

    def test_unexpected_exit_codes_are_called_out(self):
        text = self.text(rows=rows(codes_ok=False))
        self.assertRegex(text, rf"{re.escape(bk.FLOOR)}.*FAIL")
        self.assertIn("Unexpected exit code from: " + bk.FLOOR, text)

    def test_checks_are_listed_and_counted(self):
        text = self.text(checks=[bk.Check("a", True, "ok", 0.1), bk.Check("b", False, "bad", 0.2)])
        self.assertIn("PASS a", text)
        self.assertIn("FAIL b", text)
        self.assertIn("1 of 2 scripted checks passed", text)

    def test_static_weight_and_import_times_are_shown(self):
        weight = bk.Weight(3, 300, 1, 100, 2, 200, 17, [("a.py", 150), ("b.py", 100)])
        text = self.text(weight=weight, imports=[("vault_lint", 0.2, 18.0), ("vault_sensitive", 0.1, None)])
        self.assertIn("test methods (counted by `def test_`): 17", text)
        self.assertIn("largest: a.py (150), b.py (100)", text)
        self.assertIn("vault_lint", text)
        self.assertIn("100 over the fastest", text)

    def test_the_header_comes_first(self):
        self.assertTrue(self.text(rows=rows(), header="HEAD").startswith("HEAD"))


class TestStaticWeight(TmpCase):
    def test_counts_files_lines_tests_and_the_largest(self):
        (self.tmp / "tool_a.py").write_text("a = 1\n" * 10, encoding="utf-8")
        (self.tmp / "tool_b.py").write_text("b = 1\n" * 30, encoding="utf-8")
        (self.tmp / "test_a.py").write_text("class T:\n    def test_one(self): pass\n    def test_two(self): pass\n"
                                            "def test_not_a_method(): pass\n", encoding="utf-8")
        (self.tmp / "notes.txt").write_text("ignored", encoding="utf-8")
        weight = bk.static_weight(self.tmp)
        self.assertEqual((weight.files, weight.tool_files, weight.test_files), (3, 2, 1))
        self.assertEqual((weight.lines, weight.tool_lines, weight.test_lines), (44, 40, 4))
        self.assertEqual(weight.tests, 2)
        self.assertEqual(weight.largest[0], ("tool_b.py", 30))

    def test_only_five_are_listed_largest_first(self):
        for i in range(8):
            (self.tmp / f"m{i}.py").write_text("x = 1\n" * (i + 1), encoding="utf-8")
        weight = bk.static_weight(self.tmp)
        self.assertEqual([n for n, _ in weight.largest], ["m7.py", "m6.py", "m5.py", "m4.py", "m3.py"])

    def test_the_real_tools_folder_has_tests_and_code(self):
        weight = bk.static_weight()
        self.assertGreater(weight.tool_files, 5)
        self.assertGreater(weight.tests, 100)

    def test_import_times_skip_tests_and_the_benchmark_itself(self):
        (self.tmp / "tiny_one.py").write_text("X = 1\n", encoding="utf-8")
        (self.tmp / "test_tiny.py").write_text("X = 1\n", encoding="utf-8")
        (self.tmp / "bench_kit.py").write_text("X = 1\n", encoding="utf-8")
        env = bk.bench_env(self.tmp, self.tmp, self.tmp / "c")
        found = bk.import_times(1, env, self.tmp, self.tmp)
        self.assertEqual([name for name, _, _ in found], ["tiny_one"])
        self.assertGreater(found[0][1], 0)


class TestCsv(TmpCase):
    def test_a_row_holds_milliseconds_and_the_lead_columns(self):
        row = bk.csv_row([bk.Row(bk.LINT, 0.4567, None, 1.5, True)], "2026-12-15", "abc1234", 500, 0)
        self.assertEqual(row, {"date": "2026-12-15", "commit": "abc1234", "notes": "500", "guidance_docs": "0",
                               bk.LINT: "457"})

    def test_the_first_save_writes_a_header_and_one_row(self):
        path = self.tmp / "sub" / "bench.csv"
        bk.save_row(path, bk.csv_row(rows(), "2026-12-15", "abc", 12, 0))
        with open(path, encoding="utf-8") as handle:
            data = list(csv.reader(handle))
        self.assertEqual(data[0][:4], bk.CSV_LEAD)
        self.assertEqual(data[0][4:], bk.ALL_STEPS)
        self.assertEqual(len(data), 2)

    def test_later_saves_append_under_the_same_header(self):
        path = self.tmp / "bench.csv"
        for day in ("2026-12-14", "2026-12-15"):
            bk.save_row(path, bk.csv_row(rows(), day, "abc", 12, 0))
        with open(path, encoding="utf-8") as handle:
            data = list(csv.reader(handle))
        self.assertEqual(len(data), 3)
        self.assertEqual({len(r) for r in data}, {len(bk.CSV_LEAD) + len(bk.ALL_STEPS)})

    def test_a_step_missing_from_a_run_leaves_its_cell_blank(self):
        path = self.tmp / "bench.csv"
        bk.save_row(path, bk.csv_row(rows(), "2026-12-15", "abc", 12, 0))
        _, data = bk.read_csv(path)
        self.assertEqual(data[0][bk.GUIDANCE], "")
        self.assertEqual(data[0][bk.FLOOR], "50")

    def test_a_new_step_widens_the_header_and_keeps_old_rows(self):
        path = self.tmp / "bench.csv"
        bk.save_row(path, bk.csv_row(rows(), "2026-12-14", "abc", 12, 0))
        extra = bk.csv_row(rows(), "2026-12-15", "def", 12, 0)
        extra["brand new step"] = "99"
        bk.save_row(path, extra)
        header, data = bk.read_csv(path)
        self.assertIn("brand new step", header)
        self.assertEqual([r["date"] for r in data], ["2026-12-14", "2026-12-15"])
        self.assertEqual((data[0]["brand new step"], data[1]["brand new step"]), ("", "99"))

    def test_reading_a_missing_file_gives_nothing(self):
        self.assertEqual(bk.read_csv(self.tmp / "none.csv"), ([], []))


class TestCompare(TmpCase):
    def write_rows(self, *pairs, notes="12"):
        path = self.tmp / "bench.csv"
        for index, values in enumerate(pairs):
            row = {"date": f"2026-12-{10 + index}", "commit": f"c{index}", "notes": notes, "guidance_docs": "0"}
            row.update(values)
            bk.save_row(path, row)
        return path

    def test_percent_change_math(self):
        self.assertAlmostEqual(bk.percent_change(100, 150), 50.0)
        self.assertAlmostEqual(bk.percent_change(200, 100), -50.0)
        self.assertAlmostEqual(bk.percent_change(80, 80), 0.0)

    def test_a_zero_baseline_has_no_percentage(self):
        self.assertIsNone(bk.percent_change(0, 10))

    def test_more_than_twenty_percent_slower_is_a_regression(self):
        path = self.write_rows({bk.LINT: "100", bk.INDEX: "100"}, {bk.LINT: "121", bk.INDEX: "119"})
        lines, count = bk.compare_lines(path)
        self.assertEqual(count, 1)
        text = "\n".join(lines)
        self.assertRegex(text, rf"{re.escape(bk.LINT)}\s+100\s+121\s+\+21\.0%\s+REGRESSION")
        self.assertNotRegex(text, rf"{re.escape(bk.INDEX)}.*REGRESSION")

    def test_exactly_twenty_percent_is_not_a_regression(self):
        path = self.write_rows({bk.LINT: "100"}, {bk.LINT: "120"})
        self.assertEqual(bk.compare_lines(path)[1], 0)

    def test_getting_faster_shows_a_negative_change(self):
        path = self.write_rows({bk.LINT: "200"}, {bk.LINT: "100"})
        lines, count = bk.compare_lines(path)
        self.assertEqual(count, 0)
        self.assertIn("-50.0%", "\n".join(lines))

    def test_only_the_last_two_rows_are_compared(self):
        path = self.write_rows({bk.LINT: "10"}, {bk.LINT: "100"}, {bk.LINT: "101"})
        lines, count = bk.compare_lines(path)
        self.assertEqual(count, 0)
        self.assertIn("c1", "\n".join(lines))
        self.assertIn("c2", "\n".join(lines))
        self.assertNotIn("c0", "\n".join(lines))

    def test_fewer_than_two_rows_says_so(self):
        lines, count = bk.compare_lines(self.write_rows({bk.LINT: "10"}))
        self.assertEqual(count, 0)
        self.assertIn("two are needed", lines[0])
        self.assertIn("0 rows", bk.compare_lines(self.tmp / "missing.csv")[0][0])

    def test_blank_cells_are_skipped(self):
        path = self.write_rows({bk.LINT: "100"}, {bk.LINT: "100", bk.INDEX: "50"})
        text = "\n".join(bk.compare_lines(path)[0])
        self.assertNotIn(bk.INDEX, text)

    def test_runs_of_different_sizes_get_a_warning(self):
        path = self.write_rows({bk.LINT: "100"}, notes="12")
        bk.save_row(path, {"date": "2026-12-20", "commit": "z", "notes": "500", "guidance_docs": "0", bk.LINT: "900"})
        self.assertIn("not comparable", "\n".join(bk.compare_lines(path)[0]))

    def test_the_threshold_can_be_changed(self):
        path = self.write_rows({bk.LINT: "100"}, {bk.LINT: "110"})
        self.assertEqual(bk.compare_lines(path, 5)[1], 1)


class TestMain(TmpCase):
    """The exit codes and options, with the slow parts replaced."""

    def setUp(self):
        super().setUp()
        self.slow = rows(over=True)
        self.fast = rows()
        self.passing = [bk.Check("c", True, "ok", 0.1)]
        self.failing = [bk.Check("c", False, "bad", 0.1)]
        for target, value in (("init_repo", None), ("warm_cache", None), ("static_weight", None),
                              ("import_times", [])):
            patcher = mock.patch.object(bk, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def go(self, timing, checks, *argv):
        with mock.patch.object(bk, "time_steps", return_value=timing), \
                mock.patch.object(bk, "run_checks", return_value=checks), \
                mock.patch.object(bk, "DEFAULT_CSV", self.tmp / "default.csv"):
            return run_main("--notes", "12", "--runs", "1", *argv)

    def test_a_slow_step_alone_exits_zero(self):
        code, out, _ = self.go(self.slow, self.passing)
        self.assertEqual(code, 0)
        self.assertIn("OVER", out)

    def test_strict_turns_a_slow_step_into_exit_one(self):
        self.assertEqual(self.go(self.slow, self.passing, "--strict")[0], 1)

    def test_strict_with_nothing_slow_exits_zero(self):
        self.assertEqual(self.go(self.fast, self.passing, "--strict")[0], 0)

    def test_a_failed_scripted_check_exits_one(self):
        code, out, _ = self.go(self.fast, self.failing)
        self.assertEqual(code, 1)
        self.assertIn("FAIL c", out)

    def test_an_unexpected_exit_code_from_a_step_exits_one(self):
        self.assertEqual(self.go(rows(codes_ok=False), self.passing)[0], 1)

    def test_too_few_notes_is_a_usage_error(self):
        self.assertEqual(run_main("--notes", "2")[0], 2)

    def test_zero_runs_is_a_usage_error(self):
        self.assertEqual(run_main("--runs", "0")[0], 2)

    def test_nothing_is_saved_unless_asked(self):
        self.go(self.fast, self.passing)
        self.assertFalse((self.tmp / "default.csv").exists())

    def test_save_with_a_file_writes_that_file_and_not_the_default(self):
        target = self.tmp / "mine.csv"
        code, out, _ = self.go(self.fast, self.passing, "--save", str(target))
        self.assertEqual(code, 0)
        self.assertEqual(len(bk.read_csv(target)[1]), 1)
        self.assertFalse((self.tmp / "default.csv").exists())
        self.assertIn("saved one row", out)

    def test_bare_save_uses_the_default_location(self):
        with mock.patch.object(bk, "time_steps", return_value=self.fast), \
                mock.patch.object(bk, "run_checks", return_value=self.passing), \
                mock.patch.object(bk, "build_parser", wraps=bk.build_parser):
            parser = bk.build_parser()
        self.assertEqual(parser.parse_args(["--save"]).save, str(bk.DEFAULT_CSV))
        self.assertEqual(parser.parse_args(["--compare"]).compare, str(bk.DEFAULT_CSV))
        self.assertIsNone(parser.parse_args([]).save)

    def test_the_default_csv_lives_outside_the_repository(self):
        self.assertFalse(str(bk.DEFAULT_CSV).startswith(str(KIT)))
        self.assertEqual(bk.DEFAULT_CSV.name, "bench.csv")
        self.assertEqual(bk.DEFAULT_CSV.parent.name, "vault-kit")

    def test_compare_alone_runs_nothing_and_prints_the_comparison(self):
        path = self.tmp / "c.csv"
        bk.save_row(path, bk.csv_row(self.fast, "2026-12-14", "a", 12, 0))
        bk.save_row(path, bk.csv_row(self.slow, "2026-12-15", "b", 12, 0))
        with mock.patch.object(bk, "make_vault", side_effect=AssertionError("must not build a vault")):
            code, out, _ = run_main("--compare", str(path))
        self.assertEqual(code, 0)
        self.assertIn("REGRESSION", out)

    def test_save_and_compare_together_run_then_compare(self):
        path = self.tmp / "c.csv"
        bk.save_row(path, bk.csv_row(self.fast, "2026-12-14", "a", 12, 0))
        code, out, _ = self.go(self.slow, self.passing, "--save", str(path), "--compare", str(path))
        self.assertEqual(code, 0)
        self.assertIn("COMPARE", out)
        self.assertIn("REGRESSION", out)

    def test_the_header_names_the_size_and_the_runs(self):
        out = self.go(self.fast, self.passing, "--guidance")[1]
        self.assertIn("vault-kit bench: 12 notes, 1 guidance documents, 1 runs", out)


class TestWholeRun(unittest.TestCase):
    """One real run at the smallest size: every step, every check, and no stray writes."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.csv = Path(cls.tmp.name) / "bench.csv"
        cls.before_files = cls.kit_files()
        cls.before_temp = cls.bench_folders()
        cls.code, cls.out, cls.err = run_main("--notes", "12", "--runs", "1", "--no-static", "--guidance",
                                              "--save", str(cls.csv))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def kit_files():
        skip = {"__pycache__", ".git"}
        return {str(p) for p in KIT.rglob("*") if p.is_file() and not skip & set(p.relative_to(KIT).parts)}

    @staticmethod
    def bench_folders():
        return {p.name for p in Path(tempfile.gettempdir()).glob("vault-kit-bench-*")}

    def test_it_exits_zero_with_every_step_ok_or_over(self):
        self.assertEqual(self.code, 0, self.out + self.err)
        self.assertNotIn("FAIL", self.out)

    def test_every_step_is_in_the_table(self):
        for name in bk.ALL_STEPS:
            self.assertIn(name, self.out)

    def test_every_scripted_check_passes(self):
        self.assertRegex(self.out, r"(\d+) of \1 scripted checks passed")
        for phrase in ("lint on the synthetic vault is clean", "clean write passes the guard",
                       "credential-shaped write is denied", "session briefing prints the vault line",
                       "broken staged note blocks the gate commit"):
            self.assertRegex(self.out, rf"PASS .*{phrase}")

    def test_the_csv_row_has_the_size_and_a_time_for_every_step(self):
        header, data = bk.read_csv(self.csv)
        self.assertEqual(len(data), 1)
        self.assertEqual((data[0]["notes"], data[0]["guidance_docs"]), ("12", "1"))
        for name in bk.ALL_STEPS:
            self.assertGreater(float(data[0][name]), 0, name)

    def test_the_temporary_folder_is_gone_and_the_kit_gained_no_files(self):
        self.assertEqual(self.bench_folders() - self.before_temp, set())
        self.assertEqual(self.kit_files() - self.before_files, set())

    def test_the_peak_memory_column_is_filled_on_windows(self):
        if os.name == "nt":
            self.assertNotRegex(self.out.split("SCRIPTED")[0].split("python start")[1].splitlines()[0], r"n/a")


if __name__ == "__main__":
    unittest.main()
