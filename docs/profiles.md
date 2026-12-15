# Profiles

A profile is one small file per vault, kept in the vault at `<vault>/.vault-kit.yml`. It never holds notes or
secrets. `tools/vault_profile.py` reads and validates it; `tools/vault_lint.py` and `tools/vault_index.py` use it.

## Finding the vault

An agent resolves the vault in this order and stops at the first match:

1. A path the user names, or the working directory when it holds a `.obsidian/` folder or a `.vault-kit.yml` file.
2. A path declared in the agent's instruction file, or the `VAULT_KIT_VAULT` environment variable.
3. `~/.config/vault-kit/config.yml` with `vault: <path>`.
4. Ask once, and offer to record the answer.

This is the discovery order used by both agent skills and `tools/vault_profile.py` (`resolve_vault`), which
`vault_lint.py` and `vault_index.py` call when `--vault` is omitted (falling back to the working directory when
none of steps 1 to 3 match).

## Finding the profile

1. `--profile FILE`, when given.
2. `<vault>/.vault-kit.yml`.
3. `profiles/strict.yml` of this kit, so a vault with no profile is checked as a strict one.

## The file format

A small subset of YAML, read without any library:

- `key: value` lines and one level of nesting (a key with nothing after it, then indented `key: value` lines).
- Scalars: plain words, `"double"` or `'single'` quoted text, whole numbers, `true`, `false`, `null` or `~`.
- Inline lists only: `[type, summary, created]`. Block lists (`- item`) are refused with the fix.
- `#` comments, on their own line or after a value. Spaces for indentation, never tabs.
- A repeated key, an unknown key and a wrong value are errors, with the line number where there is one.

## Keys

| Key | Values | Default | Meaning |
|---|---|---|---|
| `profile` | `light`, `strict` | required | How much of the kit is on |
| `layout` | `folders`, `hubs` | `folders` | Folder drawers, or flat notes tied to hub notes with `up:` links. The lint warns that `hubs` is not checked yet |
| `zones` | role: folder name, or `null` | required | Maps each zone role to a folder, or turns it off. A role left out is off |
| `fields.required` | list | light: `type`, `created`; strict: plus `summary` | Frontmatter every note needs. Must include `type` and `created` |
| `names` | `title`, `date-title` | `title` | Filename style. `date-title` also allows a leading `YYYY-MM-DD ` |
| `checks.pre_commit_lint` | boolean | strict `true`, light `false` | Whether the pre-commit hook runs the lint: `tools/vault_gate.py run` reads it on every commit, so `false` makes the hook pass every commit. The lint itself always runs when called |
| `checks.retrieval`, `checks.audit_days`, `checks.fact_check` | boolean, days or `null`, boolean | strict `true`, `null`, `true`; light off | Advisory checks. The lint reads `fact_check`; the index reads `fact_check` and `audit_days` (an audit line appears in its router only when `audit_days` is set) |
| `checks.warn_root_files` | boolean | strict `true`, light `false` | Whether the lint warns on Markdown files sitting in the vault root. Turn off for legacy or hybrid vaults adopting zone folders incrementally |
| `tags.vocabulary` | path or `null` | `null` | A file of allowed tags, for vaults that keep one. Not read yet |
| `style_note` | stem or `null` | `null` | A note holding the writing rules agents must follow. Not read yet |
| `allowlist` | path or `null` | `null` | A file of email domains and addresses the scanner never reports, relative to the vault. Added to the kit's allow file |

### Zones

The roles are `inbox`, `notes`, `someday`, `archive`, `topics`, `systems`, `sop` and `guidance`. A value is one
folder name: no slash, no colon, not starting with `.` or `_` (those folders are never notes), and no two roles
share a folder (compared without case). At least one zone must be on.

| Role | Takes these `type`s | Names checked |
|---|---|---|
| `inbox` | any type a filed zone takes | no (working names) |
| `notes`, `someday` | `note`, `meeting`, `source` | yes |
| `topics` | `topic` | yes |
| `systems` | `system` | yes |
| `sop` | `sop` | yes |
| `archive` | any type a filed zone takes | yes |
| `guidance` | formal documents, one folder each: see [guidance.md](guidance.md). `vault_lint.py` skips the folder with one warning; `vault_guidance.py` lints it | by `vault_guidance.py` |

A type no enabled zone takes is unknown everywhere: a profile with no `systems` zone does not accept
`type: system`, even in the inbox.

## Changes to the draft schema

- The schema is no longer a draft: keys, values and defaults above are checked by `tools/vault_profile.py`.
- `names: title` now refuses a name that starts with a date; `names: date-title` allows it. A vault that keeps
  dated meeting notes needs `date-title`, so `profiles/example-vault.yml` now says so.
- `someday` is a zone role the lint reads like `notes`. `light.yml` already used it.

Examples: [profiles/light.yml](../profiles/light.yml), [profiles/strict.yml](../profiles/strict.yml),
[profiles/example-vault.yml](../profiles/example-vault.yml).
