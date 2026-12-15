# Agent hooks

Two small hooks for Claude Code. They keep secrets out of the vault and tell the agent about it at the start
of a session. Both are stdlib Python and make no network call.

| Hook | Event | Script |
| --- | --- | --- |
| Write guard | `PreToolUse` on Write, Edit, MultiEdit, NotebookEdit | `tools/vault_write_guard.py` |
| Session briefing | `SessionStart` | `tools/vault_session.py` |

## Register them

Add this to `~/.claude/settings.json`, with `<kit>` replaced by the kit's folder:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit|NotebookEdit",
        "hooks": [{ "type": "command", "command": "python <kit>/tools/vault_write_guard.py" }]
      }
    ],
    "SessionStart": [
      {
        "matcher": "startup|resume|clear|compact",
        "hooks": [{ "type": "command", "command": "python <kit>/tools/vault_session.py" }]
      }
    ]
  }
}
```

Register the guard for the write tools only. Reads need no hook.

## How the vault is found

1. `VAULT_KIT_VAULT` in the environment.
2. `vault:` in `~/.config/vault-kit/config.yml`.
3. The session's folder, when it holds an `.obsidian/` folder.

Anything else means "no vault": the hook does nothing and exits 0, so a session in an unrelated repository is
never touched. The profile is `<vault>/.vault-kit.yml`, or the strict example when there is none
(see [profiles.md](profiles.md)). `VAULT_HOOKS=off` turns both hooks off.

## The write guard

For a write that lands inside the vault, it works out the file's text after the call and scans it with
`vault_sensitive`. Findings the file already holds are subtracted, so an edit that keeps an old address
never blocks.

- New findings: a `deny` that lists the rule, line and length of each finding and a short policy. It never
  prints a matched value.
- A clean write to a note: an `allow` (no permission prompt). A note is a plain-title `.md` directly in an
  enabled zone folder with a name the profile's `names` style accepts, not `claude.md` or `agents.md`. In the
  guidance zone it is `<folder>/<name>/<name>.md`. A zone the profile turns off is not a note folder, so
  the light profile has no `notes/` and the strict one has no `Someday/`.
- Any other clean write (scripts, templates, `.obsidian/`, deeper folders): no output, so the normal prompt
  applies. An `allow` never overrides a deny or ask rule you configured.
- Email allow lists: the kit's `vault_sensitive_allow.txt` plus the profile's `allowlist` file.
- A path is judged by where it lands: `~`, relative paths (against the session folder), `..`, symlinks and
  junctions are resolved, and an ancestor that is the same folder as the vault counts as inside it. A write
  under the vault's `.git` gets no decision.
- A path that names the vault folder (its last two path components) but lands outside it is denied: a
  spelling the guard cannot follow is the one most likely to be a bypass.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done or nothing to do. A decision, if any, is the JSON on stdout. |
| 1 | The payload could not be read. This fails open, so an unrelated tool is not blocked. |
| 2 | A write known to target the vault hit an internal failure (bad profile, scanner error). The write is blocked with a message that carries no content. |

Only exit 2 blocks a tool call.

### What it does not do

- **Shell writes.** Bash and PowerShell commands, and anything else that writes a file without a write
  tool, are not scanned.
- **UNC spellings.** Windows admin-share spellings such as `\\localhost\C$\...` are not rewritten. A path
  that names the vault by its last two folders but resolves elsewhere is denied, and that covers most of
  them, but the guard does not translate the spelling.
- **Python failing to start.** The kit ships no launcher script, so if `python` is missing from the path
  the hook never runs and the write goes through.
- **A broken user config.** If the vault cannot be found at all, the hook has nothing to guard.

The backstop is the git pre-commit gate (`vault_gate.py`, see the gate's own docs): it lints and scans what
is staged, whatever wrote it.

## The session briefing

Prints one block of context for the agent:

- the vault path and the inbox count (left out when the profile turns the inbox zone off);
- files changed since the last commit, from a read-only `git status` (`.obsidian/` ignored). Git gets a
  shared six-second budget, and a call that overruns is killed with its child processes; the briefing then
  says git did not answer;
- an audit-due line, only when the profile sets `checks.audit_days`: days since the last row of
  `_meta/audit-log.md`, or "none recorded yet";
- notes whose `repos:` frontmatter names the repository the session is in. A worktree gets the same name as
  its main checkout. Nothing is listed when the session is inside the vault's own repository;
- one usage line: search `index.md` and grep `keys:` first, name the kit's skills (`file-cabinet`,
  and `vault-fact-check` and `audit` when the profile uses them), and stage files by name, never
  `git add -A`.

It never fails. No vault, a bad profile or any error prints nothing and exits 0.

## Where this works

Only in tools with hooks, which today means Claude Code. In any other agent tool the skills carry the same
rules in prose, and the git pre-commit gate is the check that does not depend on the tool.
