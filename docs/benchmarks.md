# Benchmarks

`python tools/bench_kit.py` answers one question: is the kit getting lighter or heavier? It measures the kit's own
scripts the way people and hooks run them, on data it makes up, so no real vault is read or touched.

## What it measures

- **A synthetic vault** in a temporary folder: the strict profile, `--notes N` live notes (default 500) with
  summaries, keys, topics and `[[links]]`, a few inbox captures (N/20) and archived notes (N/25), a git repository
  around it, and with `--guidance` the guidance zone on with N/10 documents built from the kit's own templates. The
  same `--seed` (default 1) always gives the same bytes, so two runs measure the same data.
- **Timing, as subprocesses**, the median of `--runs` (default 5), wall time in milliseconds, including the Python
  start:

| Step | What runs |
|---|---|
| `python start (floor)` | `python -c pass`: what every step pays before it does anything |
| `vault_lint`, `vault_lint --staged` | the lint on the whole vault, and on one staged note |
| `vault_index` | writes the router and per-kind indexes |
| `vault_audit` | the audit's candidate report |
| `retrieval_check` | the retrieval check against a generated question file (`--min 0`, so only a crash fails it) |
| `vault_guidance` | the guidance lint (only with `--guidance`) |
| `vault_gate run (staged note)` | what the pre-commit hook calls, with one note staged |
| `vault_rename dry run (3 notes)` | a dry-run rename of three notes |
| `write guard: clean Write`, `denied Write` | the PreToolUse hook on a clean payload and on one holding a credential-shaped string |
| `vault_session briefing` | the SessionStart hook |
| `leak_scan --staged` | the scan on one staged file, with no deny list |
| `check_skills` | the skills frontmatter, size and path check |

- **Peak memory**: on Windows, the subprocess's peak working set (read with `ctypes` from `psapi`, no dependency).
  Elsewhere the column says `n/a`.
- **Scripted checks** (outcomes, not just time), run on a second fresh vault: the lint is clean; a clean write
  passes the guard; a credential-shaped write (assembled at run time) is denied; the session briefing prints the
  vault line; a rename dry run exits 0 and changes nothing; a broken staged note blocks a commit through the real
  installed gate, even after the working copy is fixed and before the fix is staged; with `--guidance`, the
  guidance lint is clean.
- **Static weight**: Python files and lines in `tools/` (code and tests apart), the five largest files, the test
  count (`def test_` lines, so close but not exact), and the import time of each tool module (a Python start plus
  `import module`, with how far each is over the fastest).

## Running it

    python tools/bench_kit.py                      # 500 notes, 5 runs
    python tools/bench_kit.py --notes 2000 --guidance
    python tools/bench_kit.py --notes 20 --runs 1  # a quick smoke run
    python tools/bench_kit.py --strict             # exit 1 when a step is OVER

| Exit | Meaning |
|---|---|
| 0 | Every scripted check passed and every step exited as expected (a slow step alone exits 0) |
| 1 | A scripted check failed, a step exited with an unexpected code, or `--strict` and a step is OVER |
| 2 | Bad arguments (for example `--notes` under 3) |

Nothing is written outside the temporary folder and the CSV file you ask for: the Python cache, `HOME` and the git
config of every subprocess are pointed into the temporary folder, and the folder is removed at the end. It is
not part of any gate or hook.

## Reading OVER

- Each step has a budget in seconds, a light-flow target at the default 500 notes, kept in `BUDGET` in the tool.
  Over budget prints `OVER` and the count at the foot of the table.
- **OVER is a candidate to strip, not a failure.** If the step is a nice-to-have (an advisory check, an extra hook
  call), the cheapest fix is to stop running it; if it is essential, make it faster or move it off the per-call path.
- The per-call steps (the Python start, both guard steps and the session briefing) have the strictest budgets,
  because they are paid on every tool call or session. The report names an OVER step on that path separately.
- The budgets were tuned on 2026-12-15 against the first quiet-machine baseline. The staged lint and the gate get 2.5 s because most of their time is writing the whole index to a temporary folder (about 2.7 ms a file on Windows), not linting. Reading the index blobs in memory would cut that, but touches the commit gate; it is not done.
- `FAIL` in the status column means a step exited with a code it should not have, which is a defect, not slowness.

## Comparing runs

    python tools/bench_kit.py --save               # append a row to ~/.config/vault-kit/bench.csv
    python tools/bench_kit.py --save my.csv        # or to a file you name
    python tools/bench_kit.py --compare            # print the last two rows; runs nothing
    python tools/bench_kit.py --save --compare     # run, save, then compare

- A row is the date, the kit's git short hash (a trailing `+` means uncommitted changes), the notes and guidance
  document counts, then the median milliseconds per step. A step that did not run (the guidance step without
  `--guidance`) leaves its cell blank. When a later version adds a step, the file's header widens and the old rows
  stay.
- `--compare` prints old and new milliseconds and the percent change per step, and marks a step more than 20
  percent slower `REGRESSION`. It warns when the two rows used different sizes.
- The default file is outside the repository on purpose: a log of one machine's timings does not belong in a shared
  kit.

## Caveats

- **The numbers are machine-specific.** Compare rows from one machine, ideally taken in the same state (quiet, same
  power mode, same Python). A virus scanner, a sync client or another job can add tens of milliseconds to a step.
- A small step is noisy: 20 percent of a 60 ms step is 12 ms. Look at the larger steps and at a trend over several
  rows before acting on one regression.
- Run it when the machine is quiet. A shared or busy CPU inflates the medians and the peaks.
- Wall time includes starting Python, so a tool's own work is the step's time minus the floor.
