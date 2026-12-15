# The guidance add-on

Formal documents kept beside the notes: proposals, solution designs, decision records (ADRs), assessments,
references (standards) and architecture reviews. It is an optional add-on for people who write such documents. A
vault that never does leaves the zone off and sees none of this.

## Turn it on

In `<vault>/.vault-kit.yml`:

```yaml
zones:
  notes: notes
  guidance: guidance   # any plain folder name; null or left out turns it off
```

With the zone off, `tools/vault_guidance.py` prints one line saying so and exits 0, and nothing else changes.
`profiles/example-vault.yml` has the zone on; the light and strict examples have it off.

## Layout

```
<guidance>/<Name>/<Name>.md      the document
<guidance>/<Name>/scripts/       its scripts and queries, each with a short readme beside it
<guidance>/<Name>/assets/        its diagrams and images
```

- One folder per document, and the file is named exactly for the folder. A folder starting with `_` or `.` is never a
  document, so `<guidance>/*/*.md` lists every document and nothing else.
- A document is never named `README.md` or `index.md`: ten of them look the same in a switcher or a search.
- The name follows the vault's name rule (plain Title Case, no `: / \ ? * " < > | # [ ] , . ^`, no doubled space),
  is unique across the vault including its notes, and carries no date, type word or version. The creation date lives
  in `created`.
- Notes a document cites live in the notes zone, linked by `[[Name]]`. A note is never written inside a document folder.
- Templates: `templates/guidance/{proposal,design,adr,assessment,reference,review}.md`. Replace `{{title}}`,
  `{{date}}` and `{{author}}`.

## Types

| `type` | Answers | Field table `Type` |
|---|---|---|
| `proposal` | Should we do this, and which option? | Proposal |
| `design` | How will we build it? | Solution design |
| `adr` | What did we decide, and what follows? | Decision record |
| `assessment` | What is the state of this, and what should change? | Assessment |
| `reference` | What is the standard or pattern to reuse? | Reference / standard |
| `review` | Does someone else's solution meet our standards? | Architecture review |

Each starts as a one-pager: Why this document, an Executive writeup (not for `reference`), then the sections its
template shows, then Revision history, which is always last.

## Header

Metadata lives twice: YAML frontmatter, and a field table under the H1. They must agree. `summary` and
`fact_checked` are frontmatter only. An empty value is `[]` or blank in frontmatter and `—` in the table.

| Frontmatter | Table row | Rule |
|---|---|---|
| `title` | the H1 | Identical in both |
| `summary` | none | One line under 200 characters, subject first, no double quote outside quotes |
| `type` | Type | One of the six types |
| `status` | Status | `draft`, `review`, `approved`, `superseded`, `withdrawn` |
| `version` | Version | Quoted, `major.minor` (`"0.10"`) |
| `created`, `updated` | Created, Last revised | `YYYY-MM-DD`; `updated` is the newest Revision history row's date |
| `author`, `partners` | Author, Partners | Partners are `Name (team)` |
| `approver`, `approved` | Approver, Approved | Required once `approved`; blank until then |
| `related` | Related | Bare names of notes and documents; `[[Name]]` links in the table |
| `number` (adr) | Number | `ADR-NNN`, next free number, never reused |
| `supersedes`, `superseded_by` (adr) | Supersedes, Superseded by | ADR numbers |
| `review_by` (reference) | Review by | Date the standard is next re-checked |
| `fact_checked` | none | Set only by the fact-check skill |
| `tags` | none | Optional lowercase words |

## Status

The agent changes status only on the owner's word: `review` when circulated, `approved` when the decision-maker signs
off, `superseded` when a newer document replaces it, `withdrawn` when abandoned. An approved ADR is never edited: a new
ADR supersedes it (the new one fills `supersedes`; the old one gains `superseded_by` and status `superseded`).

## Revisions

New document `0.1`, `draft`, one `Initial draft` row. A substantive change bumps the minor version and adds one row.
Approved is `1.0`. A typo, a metadata fix or a `fact_checked` stamp needs no bump and no row.

## Check it: `tools/vault_guidance.py`

```
python tools/vault_guidance.py [--vault PATH] [--profile FILE] [--staged] [--today YYYY-MM-DD]
```

Read-only. Exit 1 on any error, 0 otherwise (warnings never fail), 2 when it cannot run. **It is not in the
pre-commit gate**: the gate stays the note lint, so a document draft never blocks a note commit. Run it after every
document write, by hand or from the `doc-guidance` skill. The last line shows the next free ADR number.

| Rule | Level |
|---|---|
| A loose `.md` in the zone; a folder with no file named for it; a file whose name disagrees with its folder; `README.md` or `index.md`; a note inside a document folder | Error |
| Name breaks the vault's name rule, is `README`/`index`, or matches a note or document in any case | Error |
| Missing `title`, `type`, `status`, `version`, `created`, `updated` or `author`; unknown `type` or `status`; a list where a single value belongs, or the reverse | Error |
| `version` not quoted or not `major.minor`; a date that is not a real `YYYY-MM-DD`; `updated` earlier than `created` | Error |
| `approved` without `approver` and `approved` | Error |
| `summary` over 200 characters or with a double quote outside quotes; empty `summary` on a `review` or `approved` document | Error |
| Empty `summary` on a draft | Warning |
| `related` entry or `[[link]]` that matches no note or document; an unreplaced `{{placeholder}}` | Error |
| Frontmatter and field table differ on a shared field; no H1, no table, or a missing core row | Error |
| Revision history missing, empty, not last, a row with a bad version or date, `updated` or `version` not matching the newest row | Error |
| ADR: no `number`, not `ADR-NNN`, a duplicate number | Error |
| ADR: numbers skip a value | Warning |
| `supersedes` or `superseded_by` unknown, not reciprocal, self-referencing, in a loop, or disagreeing with `status` | Error |
| An approved reference with no `review_by`; `review_by` not a date | Error |
| An approved reference past `review_by` | Warning |
| `number`, `supersedes`, `superseded_by` or `review_by` on the wrong type; an extra `.md` in a document folder | Warning |
| `fact_checked` older than 180 days, or older than `updated` (strict profiles) | Warning |
| No Why this document or no Executive writeup (not for references) section; a date in a name under `names: date-title` | Warning |
| A credential or personal data (shared scanner, `vault_sensitive.py`) | Error |

`vault_lint.py` still skips the zone with one warning that points here; its names still resolve in note links.

## Rename: `tools/vault_rename_docs.py`

```
python tools/vault_rename_docs.py "Old Name" "New Name" [--vault PATH] [--apply] [--allow-dirty] [--list FILE]
python tools/vault_rename_docs.py MAPPING.json ...
```

Dry run by default. It renames the folder and the file inside it, then rewrites every `[[link]]`, `![[embed]]` and
`related:` entry in every zone, at any depth, with the rewriting code of `vault_rename.py` (code spans and fences are
left alone, a longer name is not touched). It refuses a Markdown link `](Old Name.md)` it would break, refuses to
touch a file with uncommitted changes in git unless `--allow-dirty`, keeps a journal (`.vault-rename-docs-journal.json`)
so a crash is finished by running the same command again, and stages nothing. Notes are renamed with `vault_rename.py`.
The `title` and H1 are not changed.

## Indexes

With the zone on and at least one readable document, `tools/vault_index.py` also writes `index-guidance.md` (every
document with type, status, version, date, open `_TBD_` blanks and summary; status counts; the decision log in ADR
order with the next free number; approved standards past `review_by`) and links it from the router.

## What is not included

- Publishing a document to a wiki or any other site, and converting links for one. The document is plain Markdown
  and pastes anywhere; the kit never holds a site's address or ids.
- Ticket-tracker keys or links as header fields. Mention one in prose or a note if you need it.
- Anything that approves, circulates or supersedes a document on its own: status changes are the owner's call.
- A lint of the document body beyond its structure (the sections a type should have are a template, not a rule),
  and a pre-commit gate for documents.
