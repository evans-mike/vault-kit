---
name: file-cabinet
description: >-
  Manage a portable Obsidian filing cabinet backed by vault-kit profiles (light or strict).
  Use whenever the user asks to save, file, capture, or remember reference information for later
  ("file this", "save for later", "note that..."), look up or recall prior notes
  ("what do I have on X?", "check my cabinet for Y"), sweep or triage inbox notes
  ("process my inbox", "sweep inbox", "organize loose notes"), retire/archive notes,
  or check tickler/resurface dates ("what's due for review?", "check my tickler", `review_on`).
  Strictly for reference filing and knowledge retrieval, not task lists or project management.
---

# File Cabinet

Maintain a fast, trustworthy Obsidian filing cabinet driven by a per-vault `.vault-kit.yml` profile:
easy to put things away in under a minute, easy to find months later, and clean enough to pass `vault_lint.py`.

## Philosophy

- **60-second filing rule:** Keep filing effortless. Use flat zones and single-level topic folders rather than deep hierarchies.
- **Profile-driven rigor:** The same skill serves a `light` personal reference cabinet (`Inbox/`, `Reference/`, `Someday/`, `Archive/`) and a `strict` knowledge base (`inbox/`, `notes/`, `archive/`, plus optional `topics`, `systems`, `sop`, `guidance`).
- **Optional tickler (`review_on`):** Any note may carry `review_on: YYYY-MM-DD` so it resurfaces on request.
- **Not a task manager:** Avoid next-action lists, recurring due-date schedules, Kanban boards, or project-management bloat.

## Vault & Profile Discovery

Resolve the target Obsidian vault in this order and stop at the first match:

1. **Explicit path or active workspace:** A vault path named in the user's prompt, or the current working directory when it contains a `.obsidian/` folder.
2. **Agent instructions or environment:** A vault path declared in the agent's instruction file (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`), or the `VAULT_KIT_VAULT` environment variable.
3. **User config fallback:** `~/.config/vault-kit/config.yml` containing `vault: <path>`.
4. **First-run prompt:** Ask the user once for their vault path and offer to record it.

Once the vault root is known, resolve its profile:

1. Read `<vault>/.vault-kit.yml` if present (honoring `profile`, `layout`, `zones`, `fields.required`, `names`, and `checks`).
2. If absent and `<vault>/_hubs/Index.md` exists, note that the vault uses a `hubs` layout (`_hubs/` + `up:` links) and offer to create `.vault-kit.yml`.
3. If absent and `<vault>/Reference/` or `<vault>/Inbox/` exists, default to the `light` folder zones (`Inbox`, `Reference`, `Someday`, `Archive`).
4. On a fresh vault with none of the above, ask whether the user wants a `light` or `strict` profile (and `folders` vs. `hubs` layout) and confirm before writing `.vault-kit.yml`.

### Verify Required Zone Directories (Prompt Before Creating)

Before creating or moving any note, check whether the directories required by the resolved profile exist in `<vault>`:

- **`folders` layout:** The enabled zone folders in `zones` (for example `Inbox/`, `Reference/`, `Someday/`, `Archive/`, plus confirm before creating a brand-new single-level topic subfolder).
- **`hubs` layout:** `_hubs/`, `_hubs/Index.md`, and `_hubs/Inbox.md`.

If any required directory or starter file is missing, **stop and prompt the user first**: list the exact missing paths and ask for confirmation before creating them (or offer to adjust `.vault-kit.yml`).

## Note Contract

Keep every note aligned with the vault's profile and `docs/note-contract.md`:

| Field | `light` | `strict` | Rule |
|---|---|---|---|
| `type` | required | required | `note`, `meeting`, `source`, or an enabled zone type (`topic`, `system`, `sop`) |
| `summary` | optional (recommended) | required | One sentence, subject first, under 200 characters |
| `created` | required | required | `YYYY-MM-DD`; never changes when moved or merged |
| `keys` | optional | optional | Exact identifiers the note discusses, inline list (`[id-1, id-2]`) |
| `topics` | optional | optional | Lowercase kebab-case words; reuse existing ones before coining new ones |
| `related` | optional | optional | Bare stems of related notes (`[Note One, Note Two]`) |
| `review_on` | optional | optional | `YYYY-MM-DD` tickler date |
| `verified` | n/a | `source`, `system`, `sop` | `YYYY-MM-DD` when the live source or steps were last confirmed |
| `fact_checked` | n/a | optional | Set only by the `fact-check` skill, never by hand |

- **Filenames:** Plain Title Case, 2–6 words (~45 chars max), unique across the vault, no `: / \ ? * " < > | # [ ] , . ^`.
  - `names: title`: no leading date.
  - `names: date-title`: leading `YYYY-MM-DD Title.md` is allowed (for dated notes or flat vaults).
  - Inbox captures may keep a working name; the sweep gives them a clean title.
- **Links:** Bare `[[stem]]` with no path and no alias.
- **Body:** `# Title`, concise fact bullets, and a `Source:` line when applicable. A `source` note is a pointer (link + gist), not a copy of the page.

## Procedures

### 1. Capture & File

Use when the user asks to save, file, record, or remember something for later.

1. **Search before writing.**
   - Check generated `index.md` / `index-<kind>.md` first if present, then search active zones for an existing note on the same subject.
   - Update or append to an existing living note rather than creating a duplicate fragment (keep `created` unchanged).
2. **Choose the zone and folder.**
   - Inspect existing topic folders in the `notes` zone (or `_hubs/` in `hubs` layout) and reuse an existing one before proposing a new one.
   - File directly to `notes` (or `someday`, `topics`, `systems`, `sop` when enabled and obvious).
   - File to `inbox` when the destination is unclear, rushed, or spans multiple areas.
   - Set `review_on: YYYY-MM-DD` only when the user mentions a future revisit, renewal, or check-in date.
3. **Write or update the note.**
   - Follow the note contract for the active profile; omit optional fields rather than inventing placeholder values.
   - If `vault-kit`'s `tools/vault_lint.py` is available and the profile is `strict` (or the user asks), run it to verify the note is clean.
4. **Verify and report.**
   - Confirm the file exists at the expected path and reply with a clickable link, whether it was created or updated, and the chosen zone/drawer.

### 2. Recall & Lookup

Use when the user asks what they have saved on a topic, system, decision, tool, or person.

1. **Read generated indexes first when present.**
   - Check `<vault>/index.md` and `<vault>/index-<kind>.md` to narrow candidate notes from summaries before opening full files.
2. **Search active zones first.**
   - Search filenames, frontmatter (`summary`, `keys`, `topics`, `related`), and note bodies across active zones (`notes`, `someday`, `inbox`, plus any enabled `topics`, `systems`, `sop`).
   - Skip `archive` unless the user asks for archived notes or no active match exists.
3. **Fallback to `archive` only if needed.**
   - Label any archived hits clearly so retired facts are never mixed silently with current ones.
4. **Synthesize concisely.**
   - Summarize the relevant facts with clickable links to each source note and its `created`/`verified` date.
   - Flag stale notes (old `verified` date or past `review_on` date) so the user knows what to re-verify.

### 3. Inbox Sweep (Triage)

Use when the user asks to process or sweep their inbox or organize loose notes.

1. **Collect inbox items in small batches.**
   - Gather notes in the `inbox` zone (or linked to `[[Inbox]]` in `hubs` layout).
   - Work in batches of **5–10 items** at a time (report total remaining count if larger).
2. **Propose one crisp decision per item.**
   - Present a concise table or numbered list with one concrete recommendation per item:
     - **File** — target zone and existing topic folder (or proposed new folder), or existing living note to merge into, plus a clean Title Case filename if the capture used a working name.
     - **Move to `someday`** — when the `someday` zone is enabled and the item is a non-urgent idea.
     - **Set `review_on`** — attach a `YYYY-MM-DD` resurface date (combinable with File or Someday).
     - **Retire to `archive`** — keep history out of active search without deleting.
3. **Wait for confirmation, then apply.**
   - Do not move, rename, merge, or edit inbox notes until the user confirms or adjusts the batch.
   - Apply approved changes, update frontmatter to satisfy the active profile, and summarize with clickable links.

### 4. Tickler / Resurface Check

Use when the user asks what is due for review or wants to check their tickler.

1. **Scan active notes for `review_on`.**
   - Check `index.md` if up to date, or scan frontmatter across active zones (skipping `archive` unless requested).
   - Select notes where `review_on <= today`, plus any notes within a user-requested lookahead window (e.g., next 7 or 30 days).
2. **Group and present clearly.**
   - **Overdue / Due Today** (`review_on <= today`), oldest first.
   - **Upcoming** (within requested lookahead), soonest first.
   - Show each note's clickable link, zone/drawer, `review_on` date, and `summary` (or one-line gist).
3. **Offer crisp per-item actions.**
   - **Clear `review_on`**, **Snooze** (new date), **Update**, or **Retire to `archive`**.
   - Apply changes only after confirmation.

## Guardrails

- **Prompt before creating missing directories.** Never silently scaffold missing zone folders or new topic drawers.
- **Never permanently delete notes without explicit confirmation.** Retire unneeded notes to `archive` so history is preserved.
- **Never write secrets, credentials, or personal/customer data** into any note. Redact or refuse sensitive values.
- **Do not assume the vault is a git repository** unless `checks.pre_commit_lint` is `true` or `.git/` is present.
- **Never edit unrelated notes or hand-curated rollup files.** Touch only the notes targeted by the current request.
- **Stay out of task management.** Keep only reference material and optional `review_on` resurface dates.
