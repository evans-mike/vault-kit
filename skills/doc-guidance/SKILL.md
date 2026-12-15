---
name: doc-guidance
description: Use when the user asks to write, draft, revise, review, approve, sign off, find or list a guidance document (a proposal, solution design, ADR or decision record, assessment, standard or reference, architecture review, RFC or options paper), to record a decision that needs its own trail, to supersede an ADR, to turn notes into a document, or asks which documents are still draft or what the next ADR number is. Needs the profile's guidance zone. Parking a plain note is file-cabinet.
---

# Doc Guidance

Formal documents kept in the vault's guidance zone, one folder per document, in the same linked graph as the notes.
The contract is `docs/guidance.md` in the kit; this skill is how an agent follows it. A note-sized capture, or a
decision that only came up in a meeting, is a `file-cabinet` note. Checking a document's claims against live sources
is `vault-fact-check`; a periodic condense pass is `audit`.

## Setup

- **Vault and profile:** resolve the vault by `docs/profiles.md` ("Finding the vault"), then read
  `<vault>/.vault-kit.yml`. The zone folder is `zones.guidance`. **If it is null or missing, stop and say so**: the
  add-on is off, and turning it on is the user's decision (`zones: guidance: guidance`).
- **Kit tools:** `<kit>/tools/<script>.py`, where `<kit>` is `VAULT_KIT_HOME`, else `kit:` in
  `~/.config/vault-kit/config.yml`. Used here: `vault_guidance.py` (lint), `vault_rename_docs.py` (rename),
  `vault_index.py` (indexes). Templates: `<kit>/templates/guidance/<type>.md`.
- **Write only the guidance zone.** Notes belong to `file-cabinet`; a note is never written into a document folder.
- Quote every path: they may have spaces. Never put credentials or personal data in a document or a command.
- If the profile names a `style_note`, read that note before writing.

## Which type

| type | Use when the document answers | Field table `Type` |
|---|---|---|
| `proposal` | Should we do this, and which option? | Proposal |
| `design` | How will we build it? | Solution design |
| `adr` | What did we decide, and what follows? | Decision record |
| `assessment` | What is the state of this, and what should change? | Assessment |
| `reference` | What is the standard or pattern to reuse? | Reference / standard |
| `review` | Does someone else's solution meet our standards, and on what conditions? | Architecture review |

Ask only if two types fit equally.

## Shape of a document

- **One page first.** Start from the template and grow a section only when the plan needs it. Lead with
  **Why this document** (2 or 3 labelled bullets: why keep and read this, its headline, when it can be retired).
- **Executive writeup** (every type except `reference`): `### The problem` (2 or 3 bullets) and `### The proposal`
  (a status line, then **We propose**, **Why**, **What it needs**). It stands alone, names the system, figure,
  owner and date, and is rewritten in place on every revision. Write it last.
- **Key sections are shareable summaries.** Why this document, the Executive writeup, the Problem and the
  Proposal must make sense to someone who has not seen the document: plain words, no history, no run of
  cross-references. What changed goes in Revision history.
- **Cite what we know.** Every fact names its source; what no source gives is `_TBD_`, never invented.
  Findings say what facts mean; assumptions are labelled `**Assumption:**`.
- **Bullets, tables and Mermaid over paragraphs.** Open questions are a table: Question, Who, Blocks, Due.
- **Detail a document only cites** (breakdowns, query text, meeting notes) goes to a note in the notes zone,
  written under `file-cabinet`, linked by `[[stem]]`, with the document in its `related`.
- **Revision history is the last section.** A document with companion scripts or assets adds a Companion files
  section just before it.

## Naming and layout

- `<zone>/<Name>/<Name>.md`: the folder and the file share one plain Title Case name (the vault's name rule), unique
  across the vault, with no date, no type word and no version. Never `README.md` or `index.md`.
- Scripts and diagrams sit in the document's `scripts/` and `assets/` folders. A script writes its output outside
  the vault, mints any credential at runtime and says in its header what it touches and whether it is read-only.
- A name changes only through `python <kit>/tools/vault_rename_docs.py OLD NEW` (dry run first, then `--apply`),
  which renames the folder and the file and rewrites every link. Close the editor first.

## Header

Frontmatter and the field table under the H1 carry the same values; a write that changes one changes the other.
`summary` and `fact_checked` are frontmatter only. The full field list is in `docs/guidance.md`. Key rules:

- `status`: `draft`, `review`, `approved`, `superseded`, `withdrawn`. `version` is quoted (`"0.1"`).
  `updated` is the date of the newest Revision history row.
- ADRs add `number` (`ADR-NNN`, the next free number, never reused), `supersedes`, `superseded_by`. References add
  `review_by` (one year after approval by default). Other types leave those fields out.
- `related` holds bare names of notes and documents this one rests on or produced; link the same names in the text.

## Status changes only on the user's word

| Status | Set when the user says |
|---|---|
| `draft` | (new document) |
| `review` | They have circulated it for comment |
| `approved` | The decision-maker signed off (record `approver` and `approved`) |
| `superseded` | A newer document replaces it; name the successor in a history row (an ADR fills `superseded_by`) |
| `withdrawn` | It is abandoned |

An approval write changes only status, version, `approver`, `approved`, the status lines of the Proposal and the
Executive writeup, and the history row. **An approved ADR is never edited**: a changed decision is a new ADR that
supersedes it. An approved proposal or review leaves an ADR stub for each decision it settles, linked both ways.
An ADR states its reversibility (one-way or two-way door) under the Decision.

## Revisions

- New document: version `0.1`, status `draft`, one history row `Initial draft`.
- A session that changes substance bumps the minor version (`0.9` to `0.10`), sets `updated`, and adds one history
  row naming what changed and who drove it. Several edits in one session are one row.
- Typo, formatting, metadata-only edits and a `fact_checked` stamp: no bump, no row.
- Approved is `1.0`; later changes `1.1`; re-approval after substantive change `2.0`.

## Workflows

**New document**
1. Choose the type. Ground the content in the vault and the real sources, read-only; name the source beside each figure.
2. Read `<kit>/templates/guidance/<type>.md`. Replace `{{title}}`, `{{date}}` (today, `YYYY-MM-DD`) and `{{author}}`,
   and add 2 to 5 lowercase `tags`. Fill what the sources support; leave the rest as `_TBD_`.
3. For an ADR, take the next number from `python <kit>/tools/vault_guidance.py` (its last line) and use it in both places.
4. Confirm the name is free, create the folder, write the file. Fact-check it (below), lint, commit.
5. Reply with the path, then ask the one to three blanks that matter most (blocks a decision, then approver and
   owners, then figures and dates). Never fill a blank by guessing.

**Revise**: re-read the file first (the user edits between sessions); make the change; keep Why this document, Open
questions and the Executive writeup consistent; apply the revision rules to frontmatter and table in the same
write; fact-check, lint, commit. A sync-conflict copy of a file: stop and tell the user, never merge or delete it.

**Promote notes into a document**: search the notes on the topic, choose the type, run New document, cite each
note as `[[stem]]`. The notes stay as evidence; the audit retires them only on the user's word.

**Answer from the documents**: search the documents and the notes around them. Ground the answer in `approved`
documents and cite any `draft` or `review` document as unapproved. Flag a proposed approach that contradicts an
approved one. If the answer settles something no approved document covers, offer an ADR or reference; do not write it unasked.

**Find or list**: read `<vault>/index-guidance.md` if it exists (run `vault_index.py` to build it), else filter
frontmatter (for example `grep -l "^status: draft"` over the zone).

## Lint, fact-check and commit

- **Lint after every write:** `python <kit>/tools/vault_guidance.py --vault <vault>`. Errors fail it, warnings do not.
  Fix a problem in the document that raised it, in the same session. The pre-commit gate runs the note lint only,
  not this one, so run it yourself. `python <kit>/tools/vault_index.py` rebuilds the indexes.
- **Fact-check** with the `vault-fact-check` skill (strict profiles) when you write a document, make a substantive
  revision, fill a blank with a figure, name or date, or promote notes. Not for a typo, a partner, a status change or
  a rename. A finding never changes an approved document's text: tell the user and offer a `1.1`.
- **Commit the files you wrote, by name:** `git commit --only -- <paths>`. Never `git add -A`, `.` or `commit -a`
  (the user's own edits sit uncommitted beside yours), and never `--no-verify`. If the hook refuses over a file
  you did not touch, stop and tell the user. Subject: a plain sentence naming the document and the change.

## Writing rules

- Plain Markdown that pastes anywhere: `[[Name]]` for another vault document or note (a bare name, no alias, no
  path), `[text](https://...)` for a URL, a companion file as inline code, `**Note:**` instead of callouts, tags in
  frontmatter only, pipe tables, fenced code and Mermaid. Use the `drawing-mermaid-diagrams` skill for diagrams.
- Owners are only people the user named; an approver not yet known is `_TBD_`. Likelihood, impact and effort
  ratings may be your judgement; say so in the reply.
- Not included: publishing to a wiki, and ticket-tracker links. If the user wants either, keep the link in prose
  or a note; the header has no field for them.
