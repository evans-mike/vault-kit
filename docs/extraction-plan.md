# Extraction plan

The kit is extracted from private vault tooling a piece at a time. Each piece is scrubbed of anything specific
to one person or organization, gets its tests, and lands in its own commit. Nothing is copied wholesale.

## Pieces

| # | Piece | Scrub | Status |
|---|---|---|---|
| 1 | Credential and personal-data scanner, with tests | Docstring and test addresses neutralized; the organization's allow file replaced by an example file | Done (21 tests) |
| 2 | Leak scan and this repository's pre-commit hook | New; deny list kept outside the repository | Done (21 tests; 7 deliberate breaks caught) |
| 3 | Frontmatter lint and generated indexes | Zones and types read from the profile; document types moved to the guidance add-on | Not started |
| 4 | Pre-commit lint gate (a git hook) | Generic already; port its tests | Not started |
| 5 | Rename tools (notes, documents) | Whole-link rewriting is generic; scrub examples | Not started |
| 6 | Retrieval check | Ship the tool and a small sample question set, never the author's questions | Not started |
| 7 | Audit tool | Scrub zone names; read them from the profile | Not started |
| 8 | Skills: file-cabinet, fact-check, audit, briefing | Vault path from the profile; remove organization and project names | Not started |
| 9 | Agent hooks: session briefing and write guard | Vault path from the profile; Claude Code only | Not started |
| 10 | Guidance add-on: document templates and the doc skill | Remove organization-specific publishing and ids | Not started |
| 11 | Reconcile with `gtd-cabinet` | One contract, a light and a strict profile; the skills stay separate until the contract is stable | Not started |

## Stays out for good

- Any note, journal entry, memory file or document from a real vault.
- Tools for one organization's systems, such as a SQL runner for a particular warehouse.
- Publishing skills that hold one site's ids.
- Work-journal and resume material.

## How each piece is done

1. Copy the piece into a scratch folder, not into the repository.
2. Scrub it, then run `python tools/leak_scan.py --all` against the scratch copy's staged files.
3. Port or write its tests so they pass without any private file.
4. Commit it alone, with its row in the table above updated in the same commit.
