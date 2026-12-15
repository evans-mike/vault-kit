---
name: audit
description: Use when the user asks to audit, tidy, clean up, condense, compress, dedupe, consolidate or prune the vault, asks what could be merged or archived, or when the index router says an audit is due or a subject has grown into several overlapping notes. Merges and condenses notes without losing a fact, retires what is superseded, and logs the audit.
---

# Vault Audit

Notes pile up faster than they are read. The audit finds notes that overlap, run long, sit unlinked or have gone
stale, and turns them into fewer, shorter notes **without losing a fact** that is not kept elsewhere. It is run when
the user asks, or when the router says "Audit due" (the profile's `checks.audit_days`, counted from the last row of
the audit log). "Just show me" is a **report-only** pass: write nothing and log nothing, so the audit stays due.

## Setup

- **Vault and profile:** resolve the vault by `docs/profiles.md`, "Finding the vault", then read
  `<vault>/.vault-kit.yml`. Folder names come from the profile's zones, never from this skill.
- **Kit tools:** `<kit>/tools/<script>.py`, where `<kit>` is `VAULT_KIT_HOME`, else `kit:` in
  `~/.config/vault-kit/config.yml`. Used here: `vault_audit.py`, `vault_lint.py`, `vault_index.py`,
  `vault_rename.py`.
- **Light vs strict:** a strict profile fact-checks every changed note and lists notes past their freshness window;
  a light profile does neither, and every other step is the same.
- **Guidance zone** (if the profile has one): read-only. Documents join the overlap check, because two proposals or
  designs on the same subject are a real finding, but only against each other (never against a note, and never
  once `superseded` or `withdrawn`). They are not orphan, long-note, snapshot or SOP candidates: the document lint
  owns their lifecycle. Never merge, condense, retire or delete a document, and never edit an approved one.

## Rules

1. **Never lose a fact.** A fact leaves a note only when the same fact, with its source, stands in the note that
   survives, or a live system reproduces it, or it is a plain duplicate. When unsure, keep it.
2. **Condense the structure, not the evidence.** Drop repeated tables, re-explained background and the story of how
   something was found; turn prose into bullets or tables. Keep every `Source:` line, identifier, date, count and
   caveat.
3. **One survivor per family**: the note at the center of the subject. The others are merged into it, then retired
   to the archive, never deleted. The survivor keeps its own `created`, takes the union of `keys`, `topics` and
   `related`, and gets a rewritten `summary` (when the profile requires one).
4. **Never merge** a dated snapshot (a state as of one date), a meeting (a record of an event), a `source` (a
   pointer to a page) or an `sop` (one process each). Link them with `related` both ways instead. A snapshot over
   60 days old that a later snapshot or the live system replaces may be retired.
5. **A merge or condense is an active change.** On a strict profile, fact-check each survivor with the
   `vault-fact-check` skill, one fresh agent per file, in parallel.
6. **One commit per family**, so any merge can be reverted alone.

## Steps

1. **Preconditions.** Run `git status` in the vault: the user's own uncommitted edits stay untouched. If the inbox
   holds notes, sort it first with the `file-cabinet` skill. Run `python <kit>/tools/vault_lint.py` and fix every
   error before starting.
2. **Find the candidates.** Run `python <kit>/tools/vault_audit.py`. It prints the last audit date, then only the
   sections that have candidates: families that overlap, notes nothing links to, long notes, old dated snapshots,
   source, system and SOP notes past their window, and candidate SOPs (only when the profile has an `sop` zone). With
   a guidance zone it adds "Guidance documents on the same subject". It judges nothing and writes nothing.
3. **Decide per candidate.** Read the notes, summary first and then the body; a title is not enough and the list is
   only a prompt. Choose one:

   | Decision | When |
   |---|---|
   | Merge | Notes say overlapping things about one subject and none is a snapshot, meeting or source |
   | Condense | One note repeats itself or carries narrative, and a shorter form keeps every fact |
   | Retire | A note is superseded, or a snapshot has been replaced |
   | Link | Related notes that stay apart: add `related` both ways |
   | Offer an SOP | A "candidate SOPs" entry that is a repeatable process: propose a title and write it only on the user's yes, citing the note as `related` |
   | Ask the owner | A "Guidance documents on the same subject" entry: read both documents, then tell the user how they overlap and ask which stands (a supersede, a link with `related`, or both kept). Change nothing yourself |
   | Leave | It is long or alone for a good reason, or only the user can judge it. Say why in the report |

   Keep the list of decisions and reasons in scratch space, never in the vault.
4. **Merge and condense** under Rules 1 to 3. A survivor that needs a new title is renamed only with
   `python <kit>/tools/vault_rename.py "Old" "New"` (dry run first, then `--apply`), never by hand.
5. **Fact-check** each survivor and condensed note (strict profile).
6. **Retire** each merged note: move it to the archive zone (`git mv`), add a last line
   `Retired YYYY-MM-DD: merged into [[Survivor]]`, repoint links in live notes to the survivor, and name in the
   report every guidance document that still cites it.
7. **Lint and index.** Run `python <kit>/tools/vault_lint.py` (0 errors) and `python <kit>/tools/vault_index.py`. Never
   bypass the pre-commit gate.
8. **Commit each family** with `git commit --only -- <paths>`, listing the files you changed by name (including
   moved and retired ones). Never `git add -A`, `.` or `commit -a`.
9. **Log the audit.** Append one row to the audit log (`_meta/audit-log.md`), creating it with a header row if
   missing: `| YYYY-MM-DD | scope | merged | condensed | archived | notes |`, with counts. Commit it by name. The
   router reads the newest row; a report-only pass adds none.
10. **Report**, one line per family (merged, condensed, retired, linked, left and why), notes whose source needs a
    live look, documents that cite a retired note, and the next audit date.

## Also check

- A `summary` a merge or edit made untrue: rewrite it.
- `topics` words used once, or two spellings of one: unify them. Three or more live notes on a topic with no hub: offer
  one if the profile has a `topics` zone.
- A source, system or SOP past its window: re-verify it (an SOP by dry-running its steps), say it is unconfirmed, or
  propose retiring it.

## Never

- Merge, condense, retire or delete a guidance document, even when the audit flags a pair: ask the owner.
- Delete a note, merge a snapshot, meeting or source, or drop a `Source:` line.
- Rename a note by hand, or commit with a lint error.
- Skip the fact check on a rewritten note (strict), or log a pass that changed nothing.
- Put a secret, personal data or row-level value into a note while merging; remove it instead.
