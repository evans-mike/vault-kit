# vault-kit

A portable "file cabinet" for Obsidian vaults, with the checks and agent skills that keep it trustworthy.

**Status: extracted, 2026-12-15.** All twelve pieces in [docs/extraction-plan.md](docs/extraction-plan.md) are done. The name is provisional, and nothing installs as a package yet: run the scripts from a clone. MIT licensed, see [LICENSE](LICENSE).

## What it is

One layout, one note contract, a few checks and a set of agent skills, set for each vault by a small profile file.
The same kit serves a strict architecture vault, a work journal and a plain personal cabinet.

| Layer | Holds | Where |
|---|---|---|
| 1. Layout | Zones: inbox, notes, archive, and optional topics, systems, SOPs and guidance | [docs/golden-structure.md](docs/golden-structure.md) |
| 2. Note contract | Required fields, plain Title Case names, `[[stem]]` links, one-sentence summaries | [docs/note-contract.md](docs/note-contract.md) |
| 3. Checks | One hard gate (a git pre-commit lint) and advisory checks (retrieval, audit, fact-check) | `tools/` (the lint, indexes and gate are built; the advisory checks are not) |
| 4. Agent surface | Skills and a helper agent for Claude Code and Antigravity; hooks where the tool has them | [skills/](skills/README.md): five skills; [docs/agent-hooks.md](docs/agent-hooks.md) for the Claude Code hooks |
| 5. Profile | Per vault: path, layout mode, zones, light or strict | [docs/profiles.md](docs/profiles.md), `profiles/` |

## What is built

- `tools/leak_scan.py`: scans a commit for terms you must keep out, credentials and personal data. It runs as this repository's own pre-commit hook.
- `tools/vault_sensitive.py`: the scanner behind it, with 21 tests.
- `tools/vault_profile.py`: reads and validates a vault profile (`.vault-kit.yml`) with a small built-in YAML-subset reader and no PyYAML. Resolves the zone map. 68 tests.
- `tools/vault_lint.py`: the frontmatter lint. Read-only; checks required fields, types against zones, dates, summaries, names, `[[links]]`, freshness and secrets, from the profile. `python tools/vault_lint.py [--vault PATH] [--profile FILE] [--staged]` exits 1 on any error. `load_notes(root, profile)` is the reader the other tools share. 181 tests.
- `tools/vault_index.py`: writes the generated router `index.md` (what needs attention, plus the lint's problems) and one `index-<kind>.md` per kind of note, from the same reader and lint. It never overwrites an index file it did not write. `python tools/vault_index.py [--vault PATH] [--profile FILE] [--no-git] [--dry-run] [--force]`. 102 tests.
- `tools/vault_gate.py`: the commit gate for a vault. `install` writes a git pre-commit hook that lints the staged files and refuses a commit with an error; `uninstall` removes it; `run` is what the hook calls. The profile's `checks.pre_commit_lint` switches it on or off, and it refuses rather than pass when it cannot run. It is a different hook from this repository's own `.githooks/pre-commit` (the leak scan), and it holds this machine's paths, so it is never committed. `python tools/vault_gate.py install --vault PATH [--profile FILE] [--force]`.
- `tools/vault_rename.py`: renames notes and rewrites every `[[link]]`, embed and `related:` entry that names them, in the zones the profile turns on (guidance files are rewritten, never renamed). A dry run is the default; `--apply` refuses uncommitted changes, journals its work so a rerun finishes after a crash, and never stages anything. `python tools/vault_rename.py MAPPING.json [--vault PATH] [--profile FILE] [--apply] [--allow-dirty] [--record FILE] [--list FILE]`, or `python tools/vault_rename.py "Old Name" "New Name" --apply` for one note. A case-only change is allowed, and links inside code are left alone. 167 tests.
- `tools/vault_guidance.py`: the lint for the optional guidance add-on (proposals, designs, ADRs, assessments, references and reviews, one folder per document). Header fields, status, versions, ADR numbers and supersede links, and a secret scan. Only active when the profile turns the `guidance` zone on; not part of the commit gate. 273 tests.
- `tools/vault_rename_docs.py`: renames a guidance document's folder and file together and rewrites every link to it; dry run by default, with a crash-recovery journal. 121 tests. See [docs/guidance.md](docs/guidance.md) and `templates/guidance/`.
- `tools/vault_write_guard.py`: a Claude Code PreToolUse hook that scans every Write, Edit, MultiEdit and NotebookEdit aimed at the vault for credentials and personal data before it lands, denies a write that adds one, and lets a clean note write through without a prompt. Finds the vault from `VAULT_KIT_VAULT` or the user config; silent in any other repository. 145 tests.
- `tools/vault_session.py`: a Claude Code SessionStart hook that tells the agent where the vault is, how full the inbox is, what changed since the last commit, whether an audit is due (only when the profile sets `audit_days`) and which notes name the repository the session is in. Never fails, never touches the network. 102 tests. Register both with the snippet in [docs/agent-hooks.md](docs/agent-hooks.md).
- `tools/vault_audit.py`: prints the candidates for the periodic audit and judges nothing: families of overlapping notes, notes nothing links to, long notes, old dated snapshots, notes past their freshness window and notes that read like a procedure. Guidance documents join the overlap check only, against each other and reported as documents for the owner (the audit never merges them); they are never orphan, long, snapshot or SOP candidates, since the document lint owns their lifecycle. Read-only; the `audit` skill decides what to merge. `python tools/vault_audit.py [--vault PATH] [--profile FILE] [--today YYYY-MM-DD]`. 173 tests.
- `tools/retrieval_check.py`: checks that a question finds the note it should, from what a searcher reads before opening a note (name, summary, `keys`, `topics`; a guidance document's `type` and `title` too). Advice, not a gate: it tells you whether the summaries carry the words people ask with. Questions live in your vault at `_meta/retrieval-questions.json`. `python tools/retrieval_check.py [--vault PATH] [--questions FILE] [--top N] [--min R] [-v]`. See [docs/retrieval-check.md](docs/retrieval-check.md) and `examples/sample-vault/`. 149 tests.
- `tools/bench_kit.py`: a kit-wide benchmark on a synthetic vault in a temporary folder: median time and peak memory of each tool as a subprocess against a light-flow budget (OVER marks a candidate to strip), scripted outcome checks, static weight, and a CSV log you can compare over time. Advice, not a gate. `python tools/bench_kit.py [--notes N] [--runs N] [--guidance] [--strict] [--save [FILE]] [--compare [FILE]]`. See [docs/benchmarks.md](docs/benchmarks.md).
- `skills/`: `file-cabinet`, `vault-fact-check`, `where-was-i` and `drawing-mermaid-diagrams`, each a `SKILL.md` that finds the vault from the profile and the kit from `VAULT_KIT_HOME` (tested on Claude Code and Antigravity). `tools/check_mermaid.mjs` validates diagrams (needs node and the mermaid package; it installs nothing). `python tools/check_skills.py` checks every skill's frontmatter, size, absolute paths and `<kit>/tools/` references. 33 tests.

## Before your first commit

This repository is meant to be shared, so a leak cannot be recalled. Set up the scan once:

1. Enable the hook: `git config core.hooksPath .githooks`
2. Make a deny list **outside** the repository: copy `tools/deny.example.txt` to `~/.config/vault-kit/deny.txt` and replace the examples with the names and patterns you must keep out.
3. With nothing to hide, set `VAULT_KIT_NO_DENYLIST=1` and only the credential and personal-data scan runs.

The hook refuses to run without a deny list rather than pass silently. Never bypass it with `--no-verify`.

## Tests

`python -m unittest discover -s tools -p "test_*.py"`
