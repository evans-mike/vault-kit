---
name: file-cabinet
description: >-
  Use when the user wants to park, save, capture, file, or remember reference information for later
  ("park this", "save this", "jot this down", "make a note", "file this", "notes from my call with");
  asks what they already know or have noted on a topic ("what do I have on X", "have I noted X");
  asks to sort, triage, or sweep the inbox, rename a note, retire/archive an old note, or check
  tickler/resurface dates ("what's due for review?", "check my tickler", `review_on`).
  Strictly for reference filing and knowledge retrieval, not task lists or project management.
---

# File Cabinet

A portable Obsidian filing cabinet driven by `<vault>/.vault-kit.yml`: capture fast, file later, find again,
and retire without deleting. Never writes formal documents (decisions needing their own record are documents;
a decision from a meeting is a `meeting` note here). "Remember this" means the agent's own memory, not the
vault, unless the user says vault or notes.

## Setup

- **Vault discovery** follows `docs/profiles.md`: a path the user names (or cwd when it holds `.obsidian/`),
  then agent instructions (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`) or `VAULT_KIT_VAULT`, then `vault:` in
  `~/.config/vault-kit/config.yml`, else ask once and offer to record it. Quote paths (they may have spaces).
- **Profile:** read `<vault>/.vault-kit.yml` before the first write. Never assume folder names; use the zone
  folders mapped in `zones`. A zone set to `null` or omitted does not exist.
- **Kit tools:** `<kit>/tools/<script>.py`, where `<kit>` is `VAULT_KIT_HOME`, else `kit:` in
  `~/.config/vault-kit/config.yml`. Used here: `<kit>/tools/vault_lint.py`, `<kit>/tools/vault_index.py`,
  `<kit>/tools/vault_rename.py`, `<kit>/tools/vault_gate.py`.
- **Light vs. strict:** `light` requires `type` and `created` with no commit gate; `strict` also requires
  `summary`, adds `verified` and `fact_checked`, and runs the pre-commit lint gate. Follow the profile.
- **Prompt before creating missing directories:** before creating or moving any note, check that required zone
  folders exist (and confirm before creating a brand-new topic subfolder or scaffolding a fresh vault).

## Note Contract

`docs/note-contract.md` is authoritative. Key rules:

- **Names:** plain Title Case (`Alpha Note`), 2–6 words, unique across the vault, no `: / \ ? * " < > | # [ ] , . ^`.
  Use `YYYY-MM-DD Title` only when `names: date-title` (date by the event, not `created`, and ask if unknown).
- **Links:** bare `[[stem]]`, no path and no alias. Frontmatter `related` holds bare stems.
- **Fields:** add `keys`, `topics` (lowercase kebab-case; reuse before coining), `related`, and `review_on`
  (`YYYY-MM-DD` tickler) only when the user's words or source give a value.
- **Facts & sources:** record what the user or source states, name the source once (`Source: <person>, <date>`),
  mark unknowns `_TBD_`, turn relative weekdays ("Friday") into real dates, and keep `source` notes as pointers
  (link + gist, never a copy of the page).

## Procedures

### 1. Capture & File

- **Search first** (see Search). If a living note already covers the topic, append under a clear heading and keep
  its original `created` date. Never merge into a dated snapshot — file beside it and link via `related`.
- **Quick park (`inbox`):** when the destination is unclear or rushed, write to the inbox zone as
  `YYYY-MM-DD-<slug>.md` with required fields (`type`, `created`, plus `summary` in `strict`). Capture does not commit.
- **Direct file:** when the target zone/drawer is obvious, file straight to `notes` (reusing an existing topic
  subfolder before proposing a new one), `someday`, or an enabled specialized zone (`topics`, `systems`, `sop`).
- Set `review_on: YYYY-MM-DD` only when the user mentions a future revisit, renewal, or check-in date.
- Appending to a note with `fact_checked` triggers Fact Check (strict profile).

### 2. Search & Recall

1. **Read generated indexes first** (`index.md`, `index-<kind>.md`) when present. Run
   `python <kit>/tools/vault_index.py` (with `--no-git` if the vault is not a git repo) first if notes changed this session.
2. **Exact identifier:** search `keys:` lines first.
3. **Active zones first:** search filenames, frontmatter, and bodies across active zones (skipping `_`-prefixed
   folders, `.obsidian`, `.git`, and `archive`). Try the user's words, then obvious synonyms.
4. **Archive fallback:** check `archive` only if nothing active matches or the user asks — label archived hits clearly.
5. **Synthesize concisely:** cite notes as `[[stem]]` with clickable links; in `strict`, report `verified`/`fact_checked`
   dates and call stale or unverified notes unconfirmed. Say clearly when nothing matched and what was searched.

### 3. Inbox Sweep (Triage)

1. Work in batches of **5–10 inbox notes** (report total remaining if larger). If the vault is a git repo, commit
   the inbox as-is by name first so moves/merges can be undone.
2. Propose one crisp decision per item and **wait for confirmation** before moving/editing:
   - **File / Merge:** target zone and topic folder (with clean Title Case name), or existing living note to merge into
     (keep original `created`, cite `Source: inbox note, <date>`). Never merge into a dated snapshot.
   - **Move to `someday`** (when enabled) for non-urgent ideas.
   - **Set `review_on`** (`YYYY-MM-DD`) when a future resurface date applies.
   - **Retire to `archive`** to keep history without deleting.
3. Apply confirmed changes. When 3+ live notes share a `topics` word and `topics` zone is enabled without a hub,
   offer to create one (only on yes).
4. In `strict`, run Fact Check on notes written from sources or merged into.
5. Run `python <kit>/tools/vault_lint.py` and `python <kit>/tools/vault_index.py` (`--no-git` if non-git). Fix any
   errors, commit swept files by name if git-backed, and report one line per note. A capture with a secret stays in
   the inbox and is reported, never filed.

### 4. Tickler / Resurface Check (`review_on`)

1. Scan active zones (or up-to-date `index.md`) for `review_on <= today` plus any requested lookahead window.
2. Group into **Overdue / Due Today** (oldest first) and **Upcoming** (soonest first), showing link, zone/drawer,
   `review_on` date, and `summary`.
3. Offer per-item actions (**Clear `review_on`**, **Snooze**, **Update**, or **Retire to `archive`**) and apply only
   after confirmation.

### 5. Rename

Never rename a filed note by hand — links break. Use `<kit>/tools/vault_rename.py`:

- Single note: `python <kit>/tools/vault_rename.py "Old Title" "New Title" --dry-run`, inspect output, then omit `--dry-run`.
- Batch renames: write a `MAPPING.json` (`{"Old": "New"}`), run `python <kit>/tools/vault_rename.py MAPPING.json` (dry run), then add `--apply`.
- Run `python <kit>/tools/vault_lint.py` afterward. An inbox note with no inbound links may be moved directly.

### 6. Retire

1. Search the vault for `[[<stem>]]` and list any notes still linking to it.
2. Move the note to the `archive` zone (ask before creating one if missing; use `git mv` if git-backed).
3. Append a blank line and `Retired YYYY-MM-DD: <short reason>`, preserving line endings.
4. Lint and (if git-backed) commit by name. Never delete a note.

## Fact Check (Strict Only)

When `checks.fact_check` is on, run the `vault-fact-check` skill before commit for notes written from sources,
appended/merged bullets, or added/corrected figures, names, flows, or settings. Skip for typos, formatting, link/
`related` edits, renames, retires, inbox captures, or when the user says "skip the fact check".

## Commit (Git-Backed Vaults Only)

Do not assume a vault is a git repository unless `.git/` exists or `checks.pre_commit_lint` is `true`. When committing:

- Commit changed files **by name** (`git commit --only -- <paths>`); never `git add -A`, `git add .`, or `git commit -a`.
- The pre-commit gate (`python <kit>/tools/vault_gate.py install`) refuses errors and accepts warnings. Never use `--no-verify`.

## Guardrails

- **Never write credentials, personal data, or customer data** into a note. Refuse to store secrets, offer a pointer
  naming only where the secret lives, and never repeat the value.
- **Never delete notes permanently**, edit generated `index.md`/`index-<kind>.md` by hand, edit unrelated notes or
  hand-curated rollups, or turn the cabinet into a task manager.
