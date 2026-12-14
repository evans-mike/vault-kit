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
| `guidance` (optional add-on) | Formal documents: proposals, designs, decisions, assessments, standards, reviews | For architects. Off by default |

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

- **One hard gate:** a git pre-commit lint. It works under any agent tool, because it is a git hook. It protects commits only, not uncommitted edits.
- **Advisory checks:** a retrieval check (do the summaries carry the words a question would use), a periodic audit (merge overlap), and a fresh-agent fact-check that stamps a `fact_checked` date.
- **A write guard** scans an agent's write before it lands. It exists only where the tool has hooks.
