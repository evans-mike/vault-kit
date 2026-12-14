# Profiles

**Draft schema. No tool reads a profile yet.** A profile is one small file per vault, kept in the vault at
`<vault>/.vault-kit.yml`. It never holds notes or secrets.

## Finding the vault

An agent resolves the vault in this order and stops at the first match:

1. A path the user names, or the working directory when it holds a `.obsidian/` folder.
2. A path declared in the agent's instruction file, or the `VAULT_KIT_VAULT` environment variable.
3. `~/.config/vault-kit/config.yml` with `vault: <path>`.
4. Ask once, and offer to record the answer.

This is the discovery order of the existing `gtd-cabinet` skill, with a different variable name.

## Keys

| Key | Values | Meaning |
|---|---|---|
| `profile` | `light`, `strict` | How much of the kit is on |
| `layout` | `folders`, `hubs` | Folder drawers, or flat notes tied to hub notes with `up:` links |
| `zones` | role: folder name, or `null` | Maps each zone role to a folder, or turns it off |
| `fields.required` | list | Frontmatter every note needs |
| `names` | `title`, `date-title` | Filename style |
| `checks.pre_commit_lint` | boolean | The one hard gate |
| `checks.retrieval`, `checks.audit_days`, `checks.fact_check` | boolean, days, boolean | Advisory checks |
| `tags.vocabulary` | path or `null` | A file of allowed tags, for vaults that keep one |
| `style_note` | stem or `null` | A note holding the writing rules agents must follow |
| `allowlist` | path or `null` | Email domains the scanner never reports |

Examples: [profiles/light.yml](../profiles/light.yml), [profiles/strict.yml](../profiles/strict.yml),
[profiles/example-vault.yml](../profiles/example-vault.yml).
