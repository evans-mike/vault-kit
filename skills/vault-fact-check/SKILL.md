---
name: vault-fact-check
description: Use when a note in a strict-profile vault is being actively changed and the change is about to be committed (written from sources, a figure, name, flow or setting added or corrected, notes merged or condensed); when the user asks to fact-check, verify or "check this against the code" for a note or claim; or when the index lists a note never fact-checked or last checked over 180 days ago. A fresh agent compares the note's claims with primary sources, and the note is stamped with a fact_checked date.
---

# Vault Fact Check

A note is a claim, not evidence. Before a changed note is committed, a **fresh agent** reads its checkable claims
against the primary sources, so the author is never the only one who has looked. The result is a
`fact_checked: YYYY-MM-DD` date in the frontmatter. The agent is fresh because authors confirm their own work: a new
context holds only the file and the source rules, and reads each claim cold.

## Setup

- **Strict profile only.** A light profile has no `fact_checked` field. Resolve the vault by `docs/profiles.md`,
  "Finding the vault", read `<vault>/.vault-kit.yml`, and stop if `checks.fact_check` is off.
- **The kit's tools** are `<kit>/tools/<script>.py`, where `<kit>` is `VAULT_KIT_HOME`, else `kit:` in
  `~/.config/vault-kit/config.yml`. Used here: `vault_lint.py`.

## When to check

- **Check** a note written from sources, bullets appended or merged, a figure, name, flow, key, setting or date
  added or corrected, a procedure written or changed (every step and command), notes condensed or merged.
- **Do not check** a typo, formatting, a link or `related` change, a rename, a retire, a capture left in the
  inbox, or the stamp itself.
- Check the **whole file**: a changed claim can leave a neighbor stale. Spend the most effort on the changed lines.
- A `meeting` note records what was said: check only its identifiers and figures, never contradict what someone said.
- "Skip the fact check" skips it: leave `fact_checked` as it was.

## The date

- It means: on that day an agent compared the note's checkable claims with their sources, and each finding was fixed
  or marked. Claims added afterward are unchecked; the lint warns on a date over 180 days old.
- **Stamp only when** every claim is confirmed, corrected or marked. Never stamp with a contradiction unresolved,
  with the agent unable to run, or when skipped. Never stamp by hand outside step 6.
- `verified` is a different date: the last time someone opened the live source or followed the steps. A check of a
  `source`, `system` or `sop` note may set both.

## Steps

1. **Scope the claims.** A checkable claim is a count, name, flow, key, status, setting, limit, date or version, or
   any "X does Y". Skip opinions, plans labeled proposed, and what people said. Split a long file by section, one
   agent each, in parallel.
2. **Pick the sources** from the table below and put them in the brief with paths, URLs or commands.
3. **Dispatch one fresh agent per file**, as a general-purpose sub-agent with no inherited context (never a fork of
   this session, which carries its assumptions). Several files run in parallel. Do not say what you expect it to find.
4. **Read the report.** Open the cited evidence for every `contradicted` finding and for one `confirmed` claim per
   file; agents misread. Do not act on a finding you have not seen the evidence for.
5. **Act on the findings.**

   | Verdict | Do |
   |---|---|
   | `confirmed` | Nothing; add a `Source:` line if the note has none |
   | `contradicted` | Correct it in place, cite the source, and say what changed. If it contradicts something the user said, lead the reply with it and do not overwrite silently |
   | `stale` | Update it with the date, or mark it `as of <date>` |
   | `unverifiable` | Keep it and mark it: `_TBD_` where no source exists, or `unconfirmed: <what was not read>` |

   Rewrite a `summary` that a correction made untrue.
6. **Stamp.** Set `fact_checked` to today in the same write as the corrections. Run
   `python <kit>/tools/vault_lint.py`, then commit the files you changed by name, using
   `git commit --only -- <paths>`, never `git add -A`. Say in the subject that it was fact-checked.
7. **Reply**, one line per file: claims checked, how many contradicted (and fixed), how many unverifiable, and what
   to look at.

## Sources

| The claim is about | Check it against |
|---|---|
| Code in a repository | The repository at its current remote head, never a stale local checkout: compare the local ref with the remote head, or fetch a pinned snapshot, and cite the commit. Where a schema and the code that fills it both bear on the claim, check both and say where they disagree |
| Live system state | A read-only query or call. Never run anything that changes state |
| Vendor documentation | Fetch the page and record its date; a page can lag a release, so say when it is the only source |
| Another note | A claim, not evidence. Follow it to the primary source. "Agrees with [[X]]" may break a tie and never confirms |
| What a person said | Only the identifiers and numbers a system holds |
| A procedure's steps | The command or tool each step names: read its help or source, run it with `--help` or as a dry run, compare order and flags. Never run a step that changes state; mark it `unverifiable` and say it was read, not run. A tool's readme and tests show intent, not behavior |

A claim that only a note supports stays marked as such rather than drawn as fact.

## The agent's brief

Send this, filled in:

> You are fact-checking one file against primary sources. **Read-only**: edit nothing, write nothing, delete nothing, push nothing.
> File: `<absolute path>`. Check every checkable claim: counts, names, flows, keys, statuses, settings, limits, dates, versions. Skip opinions, plans labeled proposed, and quotes of what people said.
> Sources: `<the rows of the table that apply, with repos, refs, paths, URLs or commands>`. Treat any vault note as a claim to verify, never as evidence. Check code against `<repo and ref>` and cite the commit.
> Return a table with one row per claim: `#`, the claim in the file's own words, a verdict (`confirmed`, `contradicted`, `unverifiable`, `stale`), the evidence (file and line, query, page and its date, or commit), and the wording you would use to fix it. Report counts and values as counts, never row-level data, secrets or personal data. If you cannot reach a source, mark the claim `unverifiable` and name what you needed. End with the total per verdict.

## Rules

- A fresh agent every time, never the author; it never writes anywhere. This session applies the fixes.
- No secret, token, row-level value or personal data in the brief, report or file: counts and pointers only.
- Report an unrelated problem the agent found; do not fix it in this pass.
- A failed or partial check leaves `fact_checked` unchanged.
