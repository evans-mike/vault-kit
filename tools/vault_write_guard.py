"""Claude Code PreToolUse hook that keeps credentials and personal data out of the vault.

    python tools/vault_write_guard.py        (one JSON payload on stdin)

Register it for the write tools only (see docs/agent-hooks.md). A vault can sit in a synced folder that
copies a file the moment it is written, so the scan runs before the write.

What it does, for Write, Edit, MultiEdit and NotebookEdit:

- Finds the vault: the `VAULT_KIT_VAULT` environment variable, else `vault:` in
  `~/.config/vault-kit/config.yml` (`vault_profile.resolve_vault`). A result that only fell back to the
  session's folder, with no `.obsidian/` inside, means "no vault": exit 0 and nothing else, so a session in
  an unrelated repository is never touched. `VAULT_HOOKS=off` also exits 0.
- Judges a path by where it lands: `~`, a relative path (against the payload's `cwd`), `..`, symlinks and
  junctions are resolved first, and an ancestor that is the same folder as the vault (`os.path.samefile`)
  counts as inside it. A write to `.git` inside the vault is not decided here (no output).
- Computes the file's text after the call (Write: the content; Edit and MultiEdit: each old -> new applied,
  and an `old_string` that is not found is appended so its new text is still scanned; NotebookEdit: the new
  source appended), scans it with `vault_sensitive`, and subtracts what the existing file already holds, so
  an edit that keeps an old address never blocks. The email allow lists are the kit's file plus the
  profile's `allowlist`.
- New findings: prints a PreToolUse `deny` that lists rule, location and length for each finding and a short
  policy. It never contains a matched value or an exception's text.
- A clean write to a note (a plain-title `.md` directly inside an enabled zone folder, a valid name for the
  profile's `names` style, not `claude.md` or `agents.md`; for the guidance zone `<folder>/<name>/<name>.md`)
  prints an `allow`. Any other clean write prints nothing, so it keeps the normal permission prompt. An
  allow skips that prompt but never overrides a deny or ask rule the user configured.
- A path that names the vault folder (its last two path components) but resolves outside it, or cannot be
  resolved, is denied: a spelling the guard cannot follow is the one most likely to be a bypass.

Exit codes. Only 2 blocks a tool call; anything else lets it through.

- 0: done, or nothing to do (other event or tool, no vault, `VAULT_HOOKS=off`, a write outside the vault).
  The decision, if any, is the JSON on stdout.
- 1: the payload could not be read. Fails open, so a run on an unrelated tool is not blocked.
- 2: once a write is known to target the vault, any internal failure (unreadable profile, scanner error)
  blocks the write with a message that carries no content.

The guard covers the write tools only: a shell command that writes into the vault is not scanned. The git
pre-commit gate (`vault_gate.py`) is the backstop for what reaches a commit.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_profile  # noqa: E402

NOTE_NAME = re.compile(r'^[A-Za-z0-9](?:[^\\/:*?"<>|#\[\],.^%]*[^\\/:*?"<>|#\[\],.^% ])?\.md$')
INSTRUCTION_NAMES = ("claude.md", "agents.md")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
POLICY = (
    "The vault holds notes and guidance only. Credentials never belong in it, and neither does personal "
    "data (pay, HR matters, home details), customer or row-level data, or a mirrored page from a work "
    "system: write a count, a pointer or the check that reproduces it instead. Do not route around this check."
)


def find_vault(cwd: Optional[str], env: Optional[Dict[str, str]] = None,
               config_file: Optional[Path] = None) -> Optional[Path]:
    """Returns the resolved vault folder, or None when this machine has no vault for the session."""
    environ = os.environ if env is None else env
    here = Path(cwd) if cwd and Path(cwd).is_dir() else Path.cwd()
    try:
        found = vault_profile.resolve_vault(cwd=here, env=environ, config_file=config_file)
    except vault_profile.ProfileError:
        return None
    explicit = bool((environ.get(vault_profile.VAULT_ENV) or "").strip())
    if not explicit and found == here and not (here / ".obsidian").is_dir():
        return None
    return found.resolve() if found.is_dir() else None


def native_path(raw: str) -> Path:
    """Expands `~`, drops a `\\\\?\\` prefix, and turns a Git Bash path such as /c/Users/x into C:/Users/x on Windows."""
    if raw.startswith("~"):
        raw = os.path.expanduser(raw)
    m = re.match(r"^[\\/]{2}[?.][\\/](?!UNC[\\/])(.*)$", raw, re.S | re.I)
    if m:
        raw = m.group(1)
    if os.name == "nt":
        m = re.match(r"^/([A-Za-z])(/.*)?$", raw)
        if m:
            raw = f"{m.group(1)}:{m.group(2) or '/'}"
    return Path(raw)


def names_vault(raw: str, root: Path) -> bool:
    """Says whether a path's text holds the vault's own `<parent>/<vault folder>` pair of names."""
    pair = [root.parent.name.lower(), root.name.lower()]
    parts = [p.lower() for p in re.split(r"[\\/]+", raw)]
    return any(parts[i:i + 2] == pair for i in range(len(parts) - 1))


def landing(raw: str, cwd: Optional[str]) -> Optional[Path]:
    """Returns where a path argument actually lands (`..` and links resolved), or None if unknowable."""
    p = native_path(raw)
    if not p.is_absolute():
        if not cwd:
            return None
        p = native_path(cwd) / p
    return p.resolve()


def _parts_by_identity(path: Path, root: Path) -> Optional[Tuple[str, ...]]:
    """Finds `root` among `path`'s ancestors by file identity, for a spelling the text compare misses."""
    for ancestor in (path, *path.parents):
        try:
            if os.path.samefile(ancestor, root):  # a missing ancestor raises OSError, so it is skipped
                return path.relative_to(ancestor).parts
        except (OSError, ValueError):
            continue
    return None


def parts_in(path: Optional[Path], root: Path) -> Optional[Tuple[str, ...]]:
    """Returns `path`'s components under the vault, or None when it is outside or under `.git`."""
    if path is None:
        return None
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        parts = _parts_by_identity(path, root)
        if parts is None:
            return None
    return None if ".git" in parts else parts


def inside(path: Path, root: Path) -> bool:
    """Says whether `path` is in the vault tree at all, `.git` included."""
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return _parts_by_identity(path, root) is not None


def is_note(parts: Tuple[str, ...], profile: "vault_profile.Profile") -> bool:
    """Says whether `parts` name a note or a guidance document, the only files written unprompted.

    A note is a plain-title `.md` directly in an enabled zone folder whose name the profile's `names`
    style accepts. A document is the file inside its own folder, in the guidance zone, that shares the
    folder's name. `claude.md` and `agents.md` never qualify.
    """
    import vault_lint  # imported here: only a write into the vault needs it
    if not parts or parts[-1].lower() in INSTRUCTION_NAMES or not NOTE_NAME.match(parts[-1]):
        return False
    zones = profile.enabled_zones()
    guidance = zones.get("guidance")
    if len(parts) == 3 and guidance and parts[0].lower() == guidance.lower():
        return parts[2] == f"{parts[1]}.md"  # NOTE_NAME already refuses a name starting with `_` or `.`
    if len(parts) != 2:
        return False
    for role, folder in zones.items():
        if role == "guidance" or parts[0].lower() != folder.lower():
            continue
        problems = vault_lint.name_problems(parts[1][:-3], profile, role)
        return not any(level == vault_lint.ERROR for level, _ in problems)
    return False


def post_edit(tool: str, tool_input: Dict[str, Any], before: str) -> str:
    """Returns the file's text as it would be after the call.

    An old_string that is not in the file is appended rather than dropped, so a call the tool will
    reject anyway still has its new text scanned.
    """
    if tool == "Write":
        return tool_input.get("content") or ""
    if tool == "NotebookEdit":
        return f"{before}\n{tool_input.get('new_source') or ''}"
    edits = (tool_input.get("edits") or []) if tool == "MultiEdit" else [tool_input]
    text = before
    for edit in edits:
        if not isinstance(edit, dict):
            continue
        old, new = edit.get("old_string") or "", edit.get("new_string") or ""
        if old and old in text:
            text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
        else:
            text = f"{text}\n{new}"
    return text


def decision(kind: str, reason: Optional[str] = None) -> int:
    """Prints a PreToolUse decision and returns the exit code."""
    out = {"hookEventName": "PreToolUse", "permissionDecision": kind}
    if reason:
        out["permissionDecisionReason"] = reason
    print(json.dumps({"hookSpecificOutput": out}))
    return 0


def fail_closed(message: str) -> int:
    """Blocks the call with a content-free message on stderr."""
    print(message, file=sys.stderr)
    return 2


def scan_write(tool: str, tool_input: Dict[str, Any], root: Path, path: Path, parts: Tuple[str, ...]) -> int:
    """Scans one write that lands in the vault and prints the decision."""
    import vault_lint
    import vault_sensitive
    profile = vault_profile.load_profile(vault_profile.find_profile(root))
    allow = vault_lint.load_allow(root, profile)
    before = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    after = post_edit(tool, tool_input, before)
    found = vault_sensitive.new_findings(after, vault_sensitive.keys(vault_sensitive.scan(before)), allow)  # a larger baseline never adds a finding
    if not found:
        return decision("allow") if is_note(parts, profile) else 0
    rel = "/".join(parts)
    if vault_sensitive.scan(rel, allow):
        rel = "<path hidden>"
    lines = "\n".join(f"- {vault_sensitive.describe(f, rel)}" for f in found)
    return decision("deny", "This write to the vault was blocked because it adds what looks like sensitive "
                            f"data, and a synced folder copies a file the moment it is written.\n{lines}\n{POLICY}")


def guard_write(tool: str, tool_input: Dict[str, Any], root: Path, cwd: Optional[str]) -> int:
    """Decides one write tool call. Outside the vault: 0 with no output, leaving the normal flow to decide."""
    raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not raw or not isinstance(raw, str):
        return 0
    path = None
    try:
        path = landing(raw, cwd)
        parts = parts_in(path, root)
    except Exception:
        parts = None
    if parts is None:
        try:
            if path is not None and inside(path, root):
                return 0  # under .git: not decided here
            claims = names_vault(raw, root)
        except Exception:
            claims = False
        if claims:
            return decision("deny", "This write names the vault folder but its path resolves to a place outside "
                                    "the vault or cannot be resolved, so it was blocked rather than left "
                                    "unchecked. Write to the vault by its real path.")
        return 0
    try:
        return scan_write(tool, tool_input, root, path, parts)
    except Exception:
        return fail_closed("The vault write guard failed while checking this write, so the write was blocked.")


def main() -> int:
    """Reads one PreToolUse payload and dispatches it; see the module docstring for the exit codes."""
    if (os.environ.get("VAULT_HOOKS") or "").strip().lower() == "off":
        return 0
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        # a payload that is not an object has no .get(): the AttributeError lands in the except below (exit 1)
        if payload.get("hook_event_name") != "PreToolUse":
            return 0
        tool = payload.get("tool_name")
        tool_input = payload.get("tool_input") or {}
        cwd = payload.get("cwd")
        if not isinstance(tool_input, dict):
            return 1
        if tool not in WRITE_TOOLS:
            return 0
        root = find_vault(cwd if isinstance(cwd, str) else None)
    except Exception:
        return 1
    if root is None:
        return 0
    return guard_write(tool, tool_input, root, cwd if isinstance(cwd, str) else None)


if __name__ == "__main__":
    sys.exit(main())
