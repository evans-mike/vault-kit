# The note contract

A note is plain Markdown with YAML frontmatter. The contract is small on purpose.

## Fields

| Field | Light | Strict | Rule |
|---|---|---|---|
| `type` | required | required | `note`, `meeting`, `source`, or a zone's type (`topic`, `system`, `sop`) |
| `summary` | optional | required | One sentence, subject first, under 200 characters. Retrieval reads it first |
| `created` | required | required | `YYYY-MM-DD`. Never changes, even when the note is moved or merged |
| `keys` | optional | optional | Exact identifiers the note discusses, as an inline list |
| `topics` | optional | optional | Lowercase kebab-case words, reusing one before coining another |
| `related` | optional | optional | Bare stems of the notes this rests on or produced |
| `review_on` | optional | optional | `YYYY-MM-DD` tickler: the note resurfaces when asked what is due |
| `verified` | n/a | `source`, `system`, `sop` | The day someone opened the live source or followed the steps |
| `fact_checked` | n/a | optional | Set only by the fact-check skill, never by hand |

## Names and links

- A filed note is named for what it holds, in plain Title Case, 2 to 6 words and about 45 characters at most.
- The name has none of `: / \ ? * " < > | # [ ] , . ^`, so it is safe in a filename, a `[[wikilink]]` (where `#` and `^`
  start a heading or block reference) and a YAML list, and no doubled, leading or trailing space.
- Names are unique across the vault. A name changes only through `tools/vault_rename.py`, which renames the note and rewrites every link to it.
- Links are `[[stem]]`, with no path and no alias.
- An inbox capture may keep a working name. The sweep gives it the plain title.

## Rules of the road

- Search before writing: a note already on the topic gets the new bullets, not a duplicate.
- Record what the source states, name the source once, and mark an unknown `_TBD_`.
- A `source` note is a pointer: the link and its gist, never a copy of the page.
- Never put credentials, personal data or customer data in a note.

## What the lint checks

`python tools/vault_lint.py` checks the contract above, read-only, for the zones and fields the profile turns on.
In the inbox, a content problem is a warning, so a quick capture never blocks a commit.

| Check | Severity |
|---|---|
| A secret or personal data in the frontmatter or the body, found by the shared scanner (`tools/vault_sensitive.py`) | Error, everywhere |
| A file that is not UTF-8 or cannot be read; a name used twice (compared without case) | Error, everywhere |
| Frontmatter missing, not closed, repeated keys, a value YAML would read differently (`summary: 'It's'`, an unquoted `: `, an unclosed `[`) | Error; inbox warning |
| A required field missing or empty; a `type` that is not known or does not belong in its zone | Error; inbox warning |
| `created`, `verified`, `fact_checked`, `review_on` not a real `YYYY-MM-DD` date | Error; inbox warning |
| `summary` over 200 characters, on more than one line, or with a double quote outside quotes | Error; inbox warning |
| A `[[link]]`, `![[embed]]` or `related` entry that matches no note | Error; inbox warning |
| A filed note's name: not Title Case, a forbidden character, a leading date without `names: date-title` | Error |
| A name over about 45 characters or 8 words | Warning |
| `verified` older than 90 days (source) or 180 days (system, sop); `fact_checked` older than 180 days; either on a note that does not take it | Warning |
| A Markdown file in the vault root; a folder nested too deep; the `guidance` zone (linted by `vault_guidance.py`, see [guidance.md](guidance.md)) or `layout: hubs` (not linted yet) | Warning |
