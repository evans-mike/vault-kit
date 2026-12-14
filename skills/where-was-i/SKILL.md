---
name: where-was-i
description: Use when the user asks where they left off, what is going on, what they were working on, or to be caught up or briefed at the start of a session ("where did I leave off", "what's going on", "catch me up", "brief me", "what was I doing"). On request only: it has no hook and never runs on its own.
---

# Where Was I

A briefing on request, from sources the user already keeps. Nothing runs at session start, so it costs nothing until asked.

## Setup

- Find the vault by the order in the kit's `docs/profiles.md` ("Finding the vault"). Read zone folder names and the profile (light or strict) from `<vault>/.vault-kit.yml`; never assume a folder name.
- Kit tools are at `<kit>/tools/`, where `<kit>` is the `VAULT_KIT_HOME` environment variable, else `kit:` in `~/.config/vault-kit/config.yml`.
- A gatherer script is not in the kit yet, so the steps below are manual and read-only.

## Steps

1. Read the router, `<vault>/index.md`. If it is missing or stale, run `python <kit>/tools/vault_index.py --vault <vault> --dry-run` to confirm it can be built, then ask before writing it, because that tool writes the index files.
   - Take from it: counts, the inbox size, files changed since the last commit, lint problems, notes due for review or past their freshness window.
   - Strict only: old or missing `fact_checked` dates and an overdue audit. A light vault has neither.
2. Ask git, read-only, in the vault and then in the current project if it is a different repository: `git status --short` for uncommitted files and `git log --oneline -10` for the last commits.
3. Open at most the few notes the router and the commits point to, newest first: recent meeting notes, notes with a `review_on` date due, and the project's own notes (its README, its docs, any local notes file). Read summaries and the latest bullets, not whole archives.
4. Write the briefing from those sources and nothing else, in this order, each part a few bullets:
   - **Last worked on**: threads from the newest commits and notes, newest first, one line each, with the outcome if a source states one.
   - **Open**: what is not finished, from drafts, uncommitted files and anything a note says is waiting on someone.
   - **Needs a decision**: only what a source says is undecided. Leave out what is merely old.
   - **Housekeeping**: inbox size, uncommitted vault files and lint problems, only if not zero.
5. Say what the briefing could not see: no router, git unavailable, a project with no notes. Never fill a gap with a guess.
6. Offer one next step at most, and do not start it.

## Rules

- Read-only: write nothing to the vault, the project or any memory store. A briefing is not a checkpoint; do not journal it.
- Quote the notes' own wording. Do not invent status, owners or dates; dates are the sources' dates.
- Do not look up ticket or pull-request numbers a note leaves out unless asked.
- The briefing stays in the chat. It is not saved or published unless the user says so.
- Keep it short: a screen, not a report.
