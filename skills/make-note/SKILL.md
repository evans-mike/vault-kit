---
name: make-note
description: Use when the user wants to park, save, capture or write down something (a meeting, an idea, a link to a source, how a system works); asks what they already know or have noted on a topic, or what was decided about it; or asks to sort, triage or sweep the inbox, rename a note, or retire an old note. Triggers include "park this", "save this", "jot this down", "make a note", "note for later", "notes from my call with", "what do I have on X", "have I noted X", "sort my inbox", "sweep" and "archive that note".
---

# Make Note

A file cabinet for notes: capture fast, file later, find again, retire without deleting. This skill never writes
formal documents; a decision that needs its own record is a document, and one that came up in a meeting is a
`meeting` note here. "Remember this" means the agent's own memory, not the vault, unless the user says vault or notes.

## Setup

- **The vault** is resolved in the order of `docs/profiles.md`, "Finding the vault": a path the user names (or the
  working directory when it holds `.obsidian/`), then `VAULT_KIT_VAULT`, then `vault:` in
  `~/.config/vault-kit/config.yml`, else ask once and offer to record the answer. Quote paths: they may have spaces.
- **The profile** is `<vault>/.vault-kit.yml`. Read it before the first write. It maps each zone role to a folder
  name (or turns it off), sets the required fields and says whether the commit gate is on. Never assume a folder
  name: say "the inbox zone" and use what the profile names. A zone that is off does not exist for you.
- **The kit's tools** are `<kit>/tools/<script>.py`, where `<kit>` is `VAULT_KIT_HOME`, else `kit:` in
  `~/.config/vault-kit/config.yml`. Used here: `vault_lint.py`, `vault_index.py`, `vault_rename.py`, `vault_gate.py`.
- **Light and strict.** Light needs `type` and `created`, and has no lint gate. Strict also needs `summary`, adds
  `verified` and `fact_checked`, and runs the lint on every commit. Follow the profile, not these defaults.

## The note

- `docs/note-contract.md` is authoritative for the fields, the name rules and what the lint checks. Read it; this
  skill does not restate it.
- **Name a filed note as a plain Title Case title** for what it holds (`Alpha Note`), 2 to 6 words, none of the
  forbidden characters. A dated event is `YYYY-MM-DD Title` only when the profile says `names: date-title`; date it
  the day it happened, never from `created`, and ask when the date is unknown. Names are unique across the vault.
- **Links** are `[[stem]]`, no path, no alias. Frontmatter `related` holds bare stems.
- Add `keys`, `topics` and `related` only where the user's words or the text give a value. Reuse an existing
  `topics` word before coining one.
- Record what the user said or the source states, and name the source once ("Source: <person>, <date>"). Mark an
  unknown `_TBD_` and ask rather than inventing an open question.
- Turn "Friday" into a date and check the weekday. Leave "Q1 close" as said.
- A `source` note is a pointer: the link and its gist, never a copy of the page.
- Start a kept note from the kit's template for its type, leaving empty sections out.

## Capture

"Park this": write one note in the inbox zone as `YYYY-MM-DD-<slug>.md` (today, or the meeting's date) with
`type`, `created` and, in a strict profile, `summary`, then short bullets. Working names are fine there.

- Search first (see Search). A note already on the topic gets the bullets appended; never duplicate.
- Appending to a note that carries `fact_checked` changes its claims: see Fact check.
- Capture does not commit. The sweep does.
- A hand-made inbox file with no frontmatter keeps its body and gains the required fields only when it stays.

## Sweep

"Sort my inbox", "sweep": file every inbox note, one at a time.

1. **Commit the inbox as it is**, by name (see Commit), so a merge or move can be undone. An inbox lint warning does
   not block.
2. **Search for the topic.** If a note covers it, merge the bullets under their own heading, keep that note's
   `created`, remove the inbox file, and name the source (`Source: inbox note, <date>`). A dated snapshot (a note
   recording a state as of one date) is never merged into: file the new note beside it and link the two with
   `related`. Otherwise move the note to the zone its `type` belongs to (see `docs/profiles.md`, Zones), under its
   plain title. A note first written in the inbox has no inbound links, so `git mv` is enough.
3. Add the fields the text supports and fix `related` and links. In a strict profile, rewrite a `summary` that
   restates the title or that a merge made stale, and no other.
4. When three or more live notes share a `topics` word and no hub exists, offer a hub in the topics zone. Create it
   only when the user says yes.
5. **Fact check** each note the sweep wrote from sources or merged into, strict profile only (see Fact check).
6. Run `python <kit>/tools/vault_index.py` (strict) and `python <kit>/tools/vault_lint.py`. Fix every error in the
   file that raised it, then commit the swept files by name with a plain subject such as `Sweep 3 inbox notes`.
7. Report what went where, one line per note, plus any offer or question. A capture that holds a secret stays in the
   inbox and is reported, never filed.

## Search

"What do I have on X", and before any write.

1. Read the generated indexes first (`index.md`, `index-<kind>.md`, strict profile). They hold every note's summary
   and can lag: run `vault_index.py` first if you wrote or moved a note this session. Without them, list the zones
   and read filenames and frontmatter.
2. An exact identifier: search the `keys:` lines for it.
3. Otherwise search the text of every zone, skipping `_`-prefixed folders, `.obsidian` and `.git`. Try the user's own
   words, then the obvious synonym.
4. Read a hit's summary first, then open the one or two that matter, and cite each as `[[stem]]`.
5. When relying on a note, report its `verified` and `fact_checked` dates (strict) and call one past its window, or
   with none, unconfirmed. A note never outranks the live system.
6. Say when nothing matched, and what you searched.

## Rename

Never rename a note by hand: links break. Write a mapping file of old stem to new stem, run
`python <kit>/tools/vault_rename.py MAPPING.json` (a dry run, read what it would change), then add `--apply`, then
lint. A note still in the inbox with no links may be moved with `git mv`.

## Retire

When the user says a note is superseded or obsolete:

1. Search the vault for `[[<stem>]]` and name every file still linking to it, so the user can update a document that
   cites it as current.
2. `git mv` it to the archive zone (if the profile has none, ask before creating one).
3. Add a blank line and a last line `Retired YYYY-MM-DD: <reason in the user's words, shortened>`, keeping the file's
   own line endings.
4. Lint, then commit by name. Never delete a note. Links go by stem, so none break.

## Fact check

Strict profile with `checks.fact_check` on only; a light profile has no `fact_checked` field, so skip this section.
A change to what a note claims is checked before commit by the `vault-fact-check` skill.

- **Check** a note written from sources, bullets appended or merged, a figure, name, flow or setting added or
  corrected, a note condensed.
- **Do not check** a typo, formatting, a link or `related` change, a rename, a retire, or a capture left in the inbox.
  A `meeting` note records what was said, so only its identifiers and figures are checked.
- If the user says "skip the fact check", leave `fact_checked` as it was.

## Commit

- Commit the files you changed **by name**, using `git commit --only -- <paths>`. Never `git add -A`, `git add .` or
  `git commit -a`: another person's or an editor's uncommitted edits would ride along.
- The pre-commit lint (when the profile turns it on; `python <kit>/tools/vault_gate.py install` writes the hook)
  refuses an error and accepts a warning. If it refuses over a file you did not touch, stop and report it.
- Never bypass the hook with `--no-verify`.

## Never

- Write credentials, personal data or customer data into a note. If asked to park a secret, write nothing: say it
  belongs in a secret store, offer a note that names only where it lives, and do not repeat the value.
- Write a note into a document zone, or edit the generated `index.md` and `index-<kind>.md` by hand.
- Delete a note, or rename one without the rename tool.
