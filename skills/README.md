# Skills

Skills here are for Claude Code (`~/.claude/skills/<name>/`) and Antigravity
(`~/.gemini/config/skills/<name>/`); both read a `SKILL.md` with `name` and `description` frontmatter.

## Status

| Skill | Does | Profile | Status |
|---|---|---|---|
| `file-cabinet` | File, find, sweep, retire, and tickler-check notes; resolves the vault and `.vault-kit.yml` profile | light and strict | Built ([file-cabinet/SKILL.md](file-cabinet/SKILL.md)) |
| `fact-check` | A fresh agent checks a changed note against its sources and stamps `fact_checked` | strict | Planned |
| `audit` | Finds overlapping notes, merges and condenses them without losing a fact | strict | Planned |
| `briefing` | "Where did I leave off?" from recent notes, open items and uncommitted changes | both | Planned |

Each skill gets its vault from the profile and never carries a path, a name or an identifier from any one vault.
See [../docs/extraction-plan.md](../docs/extraction-plan.md).
