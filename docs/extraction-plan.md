# Extraction plan

The kit is extracted from private vault tooling a piece at a time. Each piece is scrubbed of anything specific
to one person or organization, gets its tests, and lands in its own commit. Nothing is copied wholesale.

## Pieces

| # | Piece | Scrub | Status |
|---|---|---|---|
| 1 | Credential and personal-data scanner, with tests | Docstring and test addresses neutralized; the organization's allow file replaced by an example file | Done (21 tests) |
| 2 | Leak scan and this repository's pre-commit hook | New; deny list kept outside the repository | Done (21 tests; 7 deliberate breaks caught) |
| 3a | Frontmatter lint | Written new, smaller: zones, types and required fields read from the profile, with a YAML-subset profile loader; the lint's duplicate secret rules replaced by the shared scanner; guidance-document rules left out (a guidance zone gets one warning) | Done (249 tests: 68 profile, 181 lint; 79 deliberate breaks caught, 1 equivalent) |
| 3b | Generated indexes | Written new, smaller: router and per-kind indexes with the inbox, changed-files, problems, freshness, review, fact-check and audit lines, from `load_notes` and one lint run; refuses to overwrite a file it did not write. Left out: the "edited since its fact check" line (it needed a `git log` over the whole history, about 1 s, and was stripped from the private tool), open-blank counts and ADR numbers (guidance add-on) | Done (102 tests; 79 deliberate breaks caught; one equivalent break led to removing a redundant guard) |
| 4 | Pre-commit lint gate (a git hook) | Written new as `vault_gate.py` with an installer, so the hook can find the kit from any vault: baked per-machine paths with shell quoting, never overwrites a hook it did not write, refuses a `core.hooksPath` inside the working tree, reads `checks.pre_commit_lint` from the profile, skips commits that stage nothing under the vault, and refuses rather than pass when it cannot run. Private vault hook's `--only` behavior ported as a test | Done (58 tests; 47 deliberate breaks caught; two redundant git flags found by surviving breaks were removed) |
| 5 | Rename tools (notes, documents) | Written new as `vault_rename.py` from the private note renamer: zones and the name rule read from the profile (a public `vault_lint.name_problems` now backs the lint's name check), whole-target link matching (adds `[[Name^block]]`), a journal named for the kit, a hazard that refuses `--apply`, and a git-less vault skipping the dirty check with a note; examples neutral. Guidance-document renaming (the private document renamer) is left to piece 10 | Done (167 tests, including the cases from the simpler tool pushed from another environment: `OLD NEW` shorthand, case-only renames, code left alone) |
| 6 | Retrieval check | Ported the ranker as is (deterministic keyword matching over name, summary, keys and topics); rows come from `load_notes` and the profile's filed zones; questions live in the user's own vault (`_meta/retrieval-questions.json`), never in the kit. The author's questions were never read; `examples/sample-vault/` ships ten neutral notes and ten questions instead. Guidance documents wait for piece 10 | Done (115 tests; 84 deliberate breaks, all caught or equivalent) |
| 7 | Audit tool | Ported the candidate finder (overlap families with the same scoring and thresholds, orphans, long notes, old dated snapshots, notes past their window, candidate SOPs) and made it read zones from the profile; guidance files are link sources only; read-only and judges nothing; the `audit` skill decides. Prints the last audit date from `_meta/audit-log.md` | Done (125 tests; 100 deliberate breaks, all caught or equivalent) |
| 8 | Skills: file-cabinet, fact-check, audit, briefing, and the mermaid skill | Rewritten generic, not copied: vault from the profile, kit from `VAULT_KIT_HOME`, no paths or names; `make-note` and `file-cabinet` reconciled into one canonical `file-cabinet` skill; the fact-check source table keeps only generic rows; `where-was-i` is manual steps (the private gatherer script is not ported); `check_mermaid.mjs` no longer installs packages. `check_skills.py` guards frontmatter, size, paths and tool references | Done: `file-cabinet`, `vault-fact-check`, `where-was-i`, `drawing-mermaid-diagrams` and `audit` (33 checker tests; tested on Claude Code and Antigravity) |
| 9 | Agent hooks: session briefing and write guard | Vault and zones come from the profile and `VAULT_KIT_VAULT`; Claude Code only; no launcher script (the private one existed to survive Python failing to start), no UNC admin-share spellings, no organization-specific lines; the git gate is the backstop. The briefing reuses the lint's reader and the index's last-audit date | Done (guard 145 tests, session 102; about 170 deliberate breaks, all caught or equivalent) |
| 10 | Guidance add-on: document templates and the doc skill | Six document templates, a guidance lint (`vault_guidance.py`), a document rename tool (`vault_rename_docs.py`, reusing the note rename's link rewriting), a guidance index (`index-guidance.md`) and the `doc-guidance` skill; wiki publishing, tracker fields and a commit gate for documents are left out on purpose. Open: `vault_rename_docs.py` lets a rename pass validation when a plain non-Markdown file already has the target name (recoverable, one-line fix); the retrieval check and the audit still ignore guidance documents | Done (guidance 273 tests, rename 120; 400 deliberate breaks, all caught or equivalent) |
| 11 | Reconcile with `gtd-cabinet` | One contract, a light and a strict profile; `gtd-cabinet` workflows folded into `skills/file-cabinet/SKILL.md` | Done |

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
