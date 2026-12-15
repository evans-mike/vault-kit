# Skills

Skills here are for Claude Code (`~/.claude/skills/<name>/`) and Antigravity
(`~/.gemini/config/skills/<name>/`); both read a `SKILL.md` with `name` and `description` frontmatter
(tested and working on both).

## Extracted

| Skill | Does | Profile |
|---|---|---|
| [`file-cabinet`](file-cabinet/SKILL.md) | Capture, file, search, sweep, tickler-check (`review_on`), rename, and retire notes; resolves the vault and `.vault-kit.yml` profile | light and strict |
| [`vault-fact-check`](vault-fact-check/SKILL.md) | A fresh agent checks a changed note against its sources and stamps `fact_checked` | strict |
| [`where-was-i`](where-was-i/SKILL.md) | "Where did I leave off?" from the router, uncommitted changes and recent commits; manual steps, no script yet | both |
| [`drawing-mermaid-diagrams`](drawing-mermaid-diagrams/SKILL.md) | Draw diagrams that stay readable and parse; `tools/check_mermaid.mjs` validates them | both |

## Planned

| Skill | Does | Profile |
|---|---|---|
| `audit` | Finds overlapping notes, merges and condenses them without losing a fact | strict |

## How a skill finds things

- **The vault:** the order in [../docs/profiles.md](../docs/profiles.md) ("Finding the vault"). Folder names come from
  the profile, never from the skill.
- **The kit's tools:** `<kit>/tools/<script>`, where `<kit>` is the `VAULT_KIT_HOME` environment variable, else `kit:` in
  `~/.config/vault-kit/config.yml`.
- **No paths, names or identifiers** from any one vault. `python tools/check_skills.py` checks the frontmatter, the
  size, absolute paths and that every `<kit>/tools/` reference exists; `leak_scan.py` catches private names.

See [../docs/extraction-plan.md](../docs/extraction-plan.md).
