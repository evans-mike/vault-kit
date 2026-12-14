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
- The name has none of `: / \ ? * " < > | # [ ] , .`, so it is safe in a filename, a `[[wikilink]]` and a YAML list.
- Names are unique across the vault. A name changes only through a rename tool that rewrites every link.
- Links are `[[stem]]`, with no path and no alias.
- An inbox capture may keep a working name. The sweep gives it the plain title.

## Rules of the road

- Search before writing: a note already on the topic gets the new bullets, not a duplicate.
- Record what the source states, name the source once, and mark an unknown `_TBD_`.
- A `source` note is a pointer: the link and its gist, never a copy of the page.
- Never put credentials, personal data or customer data in a note.
