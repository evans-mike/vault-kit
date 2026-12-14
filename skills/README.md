# Skills

**None extracted yet.** Skills here are for Claude Code (`~/.claude/skills/<name>/`) and Antigravity
(`~/.gemini/config/skills/<name>/`); both read a `SKILL.md` with `name` and `description` frontmatter.
Whether Antigravity accepts that format as is has not been tested.

## Planned

| Skill | Does | Profile |
|---|---|---|
| `file-cabinet` | File, find, sweep and retire notes; resolves the vault and its profile | light and strict |
| `fact-check` | A fresh agent checks a changed note against its sources and stamps `fact_checked` | strict |
| `audit` | Finds overlapping notes, merges and condenses them without losing a fact | strict |
| `briefing` | "Where did I leave off?" from recent notes, open items and uncommitted changes | both |

Each skill gets its vault from the profile and never carries a path, a name or an identifier from any one vault.
See [../docs/extraction-plan.md](../docs/extraction-plan.md).
