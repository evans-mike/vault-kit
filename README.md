# vault-kit

[![CI](https://github.com/evans-mike/vault-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/evans-mike/vault-kit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+ stdlib only](https://img.shields.io/badge/Python-3.10%2B%20stdlib%20only-3776AB.svg)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/tests-1%2C702%20passing-brightgreen.svg)](tools/)

**A portable, zero-dependency "file cabinet" for Obsidian vaults — with the lint, indexes, commit gate, hooks, and AI agent skills that keep it trustworthy.**

One layout, one note contract, a stdlib-only Python toolkit, and six portable agent skills driven by a tiny per-vault `.vault-kit.yml` profile. The same kit powers a lightweight personal GTD reference cabinet (`profile: light`) and a strict architecture knowledge base (`profile: strict`).

---

## Why vault-kit?

- **Zero runtime dependencies:** Pure Python 3 standard library (no PyYAML, no virtualenv, no package drift across macOS, Linux, or Windows).
- **One contract, two profiles:** Start lightweight (`Inbox/`, `Reference/`, `Someday/`, `Archive/`) with zero commit friction, or turn on strict summaries, freshness checks, pre-commit linting, and formal guidance documents.
- **Built for humans + AI agents:** Generated `index.md` / `index-<kind>.md` routers let Claude Code and Antigravity scan summaries before opening files, while `vault_write_guard.py` and `vault_lint.py` block secrets and broken links.
- **Safe by default:** Never overwrites hand-written indexes or foreign git hooks, dry-runs renames by default with crash-recovery journals, and refuses rather than silently passing when a gate cannot run.

---

## Quick Start

```bash
# 1. Clone vault-kit
git clone https://github.com/evans-mike/vault-kit.git
cd vault-kit

# 2. Try it on the bundled sample vault
python3 tools/vault_lint.py --vault examples/sample-vault
python3 tools/retrieval_check.py --vault examples/sample-vault -v

# 3. Copy a starter profile into your own Obsidian vault
cp profiles/light.yml /path/to/your/vault/.vault-kit.yml   # or profiles/strict.yml

# 4. Lint your vault and generate index.md + index-<kind>.md
python3 tools/vault_lint.py --vault /path/to/your/vault
python3 tools/vault_index.py --vault /path/to/your/vault
```

> **Tip:** Save your default paths once in `~/.config/vault-kit/config.yml` (`vault: ...` and `kit: ...`) — or set `VAULT_KIT_VAULT` / `VAULT_KIT_HOME` — so both CLI tools and agent skills find your vault automatically from any directory.

---

## The Five Layers

| # | Layer | What it holds | Docs |
|---|---|---|---|
| **1** | **Layout** | Zone roles: `inbox`, `notes`, `archive`, plus optional `someday`, `topics`, `systems`, `sop`, `guidance` | [docs/golden-structure.md](docs/golden-structure.md) |
| **2** | **Note contract** | Minimal YAML frontmatter (`type`, `created`, `summary`), Title Case names, bare `[[stem]]` links | [docs/note-contract.md](docs/note-contract.md) |
| **3** | **Checks & tools** | Lint, generated indexes, pre-commit gate, safe rename, audit, retrieval check, benchmarks | [tools/](tools/) |
| **4** | **Agent surface** | Six portable skills for Claude Code & Antigravity + Claude Code write-guard & session hooks | [skills/README.md](skills/README.md), [docs/agent-hooks.md](docs/agent-hooks.md) |
| **5** | **Profile** | Per-vault `.vault-kit.yml` choosing `light` or `strict`, zone folders, naming style, and checks | [docs/profiles.md](docs/profiles.md), [profiles/](profiles/) |

### `light` vs. `strict` Profiles

| Capability | `light` (`profiles/light.yml`) | `strict` (`profiles/strict.yml`) |
|---|---|---|
| **Best for** | Personal GTD reference cabinet | Team / work / architecture knowledge base |
| **Default zones** | `Inbox`, `Reference`, `Someday`, `Archive` | `inbox`, `notes`, `archive` (+ optional `topics`, `systems`, `sop`, `guidance`) |
| **Required fields** | `type`, `created` | `type`, `summary`, `created` |
| **Pre-commit lint gate** | Off (`pre_commit_lint: false`) | On (`pre_commit_lint: true`) |
| **Root-file warnings** | Off (`warn_root_files: false`) | On (`warn_root_files: true`) |
| **Freshness & fact-checks** | Off | On (`verified`, `fact_checked`, `audit_days`) |

---

## Tools (`tools/`)

All tools run directly with `python3 tools/<script>.py` and require no third-party packages:

| Tool | Purpose |
|---|---|
| `vault_profile.py` | Reads and validates `.vault-kit.yml` (built-in YAML-subset parser, no PyYAML) and resolves vault paths |
| `vault_lint.py` | Read-only frontmatter, zone, filename, `[[link]]`, freshness, and secret/PII linter (`--staged` supported) |
| `vault_index.py` | Generates router `index.md` and per-kind `index-<kind>.md` tables (never overwrites hand-written files) |
| `vault_gate.py` | Installs/runs a portable git `pre-commit` lint hook respecting `checks.pre_commit_lint` |
| `vault_rename.py` | Safely renames notes and rewrites all `[[stem]]` links, embeds, and `related:` entries (dry-run default, `--apply`) |
| `vault_audit.py` | Surfaces overlapping note families, orphans, long notes, stale snapshots, and candidate SOPs |
| `retrieval_check.py` | Tests whether real user questions rank the right note in the top *N* from index metadata alone ([docs](docs/retrieval-check.md)) |
| `vault_guidance.py` & `vault_rename_docs.py` | Optional guidance add-on for formal ADRs, designs, proposals, assessments, standards, and reviews ([docs](docs/guidance.md)) |
| `vault_write_guard.py` & `vault_session.py` | Claude Code `PreToolUse` secret/PII write guard and `SessionStart` vault briefing hooks ([docs](docs/agent-hooks.md)) |
| `vault_sensitive.py` & `leak_scan.py` | Shared credential, PII, and external deny-list scanner powering both vault lint and this repo's commit hook |
| `check_skills.py` & `check_mermaid.mjs` | Validates skill frontmatter, byte budgets, tool refs, and Mermaid diagram syntax |
| `bench_kit.py` | Kit-wide synthetic benchmark tracking latency and peak memory against budgets ([docs](docs/benchmarks.md)) |

---

## Agent Skills (`skills/`)

Compatible with **Claude Code** (`~/.claude/skills/<name>/`) and **Antigravity** (`~/.gemini/config/skills/<name>/`):

| Skill | Purpose | Profiles |
|---|---|---|
| [`file-cabinet`](skills/file-cabinet/SKILL.md) | Capture, file, search, inbox sweep, `review_on` tickler check, rename, and retire notes | `light`, `strict` |
| [`audit`](skills/audit/SKILL.md) | Merge and condense overlapping notes without losing facts; logs audits to `_meta/audit-log.md` | `light`, `strict` |
| [`where-was-i`](skills/where-was-i/SKILL.md) | Session catch-up briefing from `index.md`, uncommitted edits, and recent commits | `light`, `strict` |
| [`vault-fact-check`](skills/vault-fact-check/SKILL.md) | Fresh-agent verification of note claims against primary sources (`fact_checked` stamp) | `strict` |
| [`doc-guidance`](skills/doc-guidance/SKILL.md) | Draft, review, approve, and supersede formal ADRs, designs, proposals, and assessments | `strict` + `guidance` |
| [`drawing-mermaid-diagrams`](skills/drawing-mermaid-diagrams/SKILL.md) | Author readable, parse-verified Mermaid diagrams for Obsidian and wikis | `light`, `strict` |

---

## Contributing & Leak Prevention

This repository is public — once a secret or private name is pushed, it cannot be recalled. Set up the local pre-commit leak scan before your first commit:

```bash
# 1. Enable the repository pre-commit hook
git config core.hooksPath .githooks

# 2. Create a local deny list OUTSIDE the repo
mkdir -p ~/.config/vault-kit
cp tools/deny.example.txt ~/.config/vault-kit/deny.txt
# Edit ~/.config/vault-kit/deny.txt with private names/patterns to keep out
# (Or set VAULT_KIT_NO_DENYLIST=1 to run only the credential & PII scanner)
```

Never bypass hooks with `--no-verify`. Run the full validation suite before opening a PR:

```bash
python3 -m unittest discover -s tools -p "test_*.py"
python3 tools/check_skills.py
python3 tools/leak_scan.py --all
```

---

## License

MIT — see [LICENSE](LICENSE).
