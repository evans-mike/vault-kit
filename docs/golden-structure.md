# The golden structure

A vault is a filing cabinet: easy to put things away in under a minute, easy to find months later, and checked
so it stays that way. The structure is five layers, and each vault chooses how much of it to use.

## Layers

| # | Layer | Purpose |
|---|---|---|
| 1 | Layout | Where a note goes |
| 2 | Note contract | What a note must say about itself |
| 3 | Checks | What refuses or warns when the contract is broken |
| 4 | Agent surface | Skills, a helper agent and hooks that file, find, sweep, retire and check notes |
| 5 | Profile | Which of the above a vault turns on |

## Layout: zones

A zone is a role, not a folder name. A profile maps each role to a folder, or turns it off.

| Zone | Holds | Notes |
|---|---|---|
| `inbox` | Anything unsorted | Needs only `type`, `summary` and `created`. Emptied by a sweep |
| `notes` | Filed notes: facts, meetings, sources | The main drawer. Kept flat or in single-level topic folders |
| `archive` | Retired notes | Never deleted, left out of active search |
| `someday` (optional) | Ideas to revisit without commitment | Light profile |
| `topics` (optional) | One hub note per subject | Only when a subject needs a front door |
| `systems` (optional) | How a thing works, and its gotchas | Carries a `verified` date |
| `sop` (optional) | A repeatable process, written from what was actually done | Carries a `verified` date |
| `guidance` (optional add-on) | Formal documents: proposals, designs, decisions, assessments, standards, reviews | For architects. Off by default. See [guidance.md](guidance.md) |

Folders that start with an underscore (`_tools`, `_templates`, `_meta`) are never notes. A `hubs` layout also
uses `_hubs/` for hub notes. Generated indexes are git-ignored.

## Profiles: light and strict

| | Light | Strict |
|---|---|---|
| Model | A GTD-style reference cabinet | A knowledge base with a lint |
| Zones | inbox, reference, someday, archive | inbox, notes, archive, plus optional topics, systems, sop, guidance |
| Required fields | `type`, `created` | `type`, `summary`, `created` |
| Names | Title or date-and-title | Plain Title Case, unique across the vault |
| Pre-commit lint | Off | On: refuses a commit with errors |
| Retrieval check, audit, fact-check | Off | Advisory |
| Agent hooks | None | Optional, where the tool supports them |

## Checks

- **One hard gate:** a git pre-commit lint. It works under any agent tool, because it is a git hook. It protects commits only, not uncommitted edits. `python tools/vault_gate.py install --vault PATH` writes it into the vault's repository; the profile's `checks.pre_commit_lint` turns it on or off with no reinstall. It lints the staged files, so what is committed is what was checked, and it refuses (rather than pass) when it cannot run.
- **Advisory checks:** a retrieval check (do the summaries carry the words a question would use), a periodic audit (merge overlap), and a fresh-agent fact-check that stamps a `fact_checked` date.
- **A write guard** scans an agent's write before it lands. It exists only where the tool has hooks.

## Generated indexes

`python tools/vault_index.py` writes a router, `index.md`, and one `index-<kind>.md` per kind of note. They are
what an agent reads first, so a question is answered from summaries before any note is opened.

- **Router:** counts, then what needs attention (the inbox, files changed since the last commit, lint problems,
  notes past their freshness window or due for review, old or missing fact checks, an overdue audit), then a table
  of the kind indexes, then the lint's problems. Each line appears only when it applies.
- **Kind index:** one table per kind (`note`, `meeting`, `source`, `topic`, `system`, `sop`, and `archive` with a
  type column), newest first: the note, its summary and its date (`verified`, else `created`).
- **Never edited by hand and git-ignored** (`index.md` and `index-*.md` in the vault's `.gitignore`). Each file
  opens with a stamp, and the tool never overwrites or deletes a file without it: a hand-written `index.md`
  stops the run with an error until you move it or pass `--force`.
- It reads notes the way the lint does. With the guidance zone on, it also writes `index-guidance.md` (documents, status counts, the ADR log); see [guidance.md](guidance.md).
