"""Claude Code SessionStart hook that tells the agent about the vault.

    python tools/vault_session.py        (one JSON payload on stdin)

Register it for the startup, resume, clear and compact sources (compaction drops anything injected
earlier). It makes no network call. It prints one JSON object whose `additionalContext` holds:

- the vault's path and the inbox count (skipped when the profile turns the inbox zone off);
- the files changed since the last commit, from a read-only `git status --porcelain -uall` (`.obsidian/`
  is ignored). Every git call shares a time budget, and a call that overruns is killed with its child
  processes; the briefing then says git did not answer;
- an audit-due line, only when the profile sets `checks.audit_days`: days since the newest row of
  `_meta/audit-log.md` (read by `vault_index.last_audit`), or "none recorded yet";
- the notes whose `repos:` frontmatter names the repository the session is in. The name comes from the git
  common directory, so a worktree anywhere on disk gets the same name as its main checkout. Nothing is
  listed when the session is inside the vault itself;
- one usage line: search `index.md` and grep `keys:` first, name the kit's skills, stage files by name.

The vault is found as the write guard finds it: `VAULT_KIT_VAULT`, else `vault:` in
`~/.config/vault-kit/config.yml`, else the session's folder when it holds `.obsidian/`. No vault, a bad
profile or any other error prints nothing. It always exits 0: a broken vault must never stop a session.
`VAULT_HOOKS=off` turns it off.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_profile  # noqa: E402
import vault_write_guard  # noqa: E402

LISTED = 8
GIT = ("git",)
TOTAL_BUDGET = 6.0  # seconds for every git call together
PER_CALL = 4.0
_deadline: Optional[float] = None
_gave_up = False


def start_clock() -> None:
    """Starts the overall git time budget (once per run)."""
    global _deadline, _gave_up
    _deadline = time.monotonic() + TOTAL_BUDGET
    _gave_up = False


def git_gave_up() -> bool:
    """True when a git call timed out or the budget ran out."""
    return _gave_up


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kills `proc` and every process it started."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=3)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def _git(cwd: Path, *args: str) -> Optional[str]:
    """Runs a read-only git query in `cwd`; None when it fails or the time budget is spent."""
    global _gave_up
    if _deadline is None:
        start_clock()
    left = _deadline - time.monotonic()
    if left <= 0:
        _gave_up = True
        return None
    cmd = (*GIT, "--no-optional-locks", "-c", "core.quotepath=false", "-C", str(cwd)) + args
    extra = {"start_new_session": True} if os.name != "nt" else {}
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, **extra)
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        out, _ = proc.communicate(timeout=min(PER_CALL, left))
    except subprocess.TimeoutExpired:
        _gave_up = True
        _kill_tree(proc)
        try:
            proc.communicate(timeout=1)
        except Exception:
            pass
        return None
    except Exception:
        _kill_tree(proc)
        return None
    return out.decode("utf-8", errors="replace") if proc.returncode == 0 else None


def changed_files(root: Path) -> Optional[List[str]]:
    """Returns the paths git reports as changed in the vault, or None when it cannot say."""
    out = _git(root, "status", "--porcelain", "-uall", "--", ".")
    if out is None:
        return None
    paths = [line[3:].split(" -> ")[-1].strip().strip('"') for line in out.splitlines() if line.strip()]
    return [p for p in paths if not p.startswith(".obsidian/") and "/.obsidian/" not in p]


def repo_identity(cwd: Optional[str]) -> Optional[Tuple[str, Path]]:
    """Returns (repository name, main checkout folder) for the repo holding `cwd`, or None.

    Found through the git common directory, so a worktree anywhere on disk resolves to the same name as
    its main checkout. A repository whose git folder is kept elsewhere (`notes.git`) is named for that folder.
    """
    if not cwd or not Path(cwd).is_dir():
        return None
    out = _git(Path(cwd), "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not out or not out.strip():
        return None
    common = Path(out.strip())
    if common.name == ".git":
        return common.parent.name, common.parent
    name = common.name[:-4] if common.name.endswith(".git") else common.name
    return name, common.parent


def _markdown_in(folder: Path) -> List[Path]:
    """Lists a zone's Markdown files: its own and those one folder down, skipping `.` and `_` folders."""
    found: List[Path] = []
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return found
    for entry in entries:
        if entry.name.startswith((".", "_")):
            continue
        if entry.is_dir():
            try:
                found += [p for p in sorted(entry.iterdir())
                          if p.name.lower().endswith(".md") and not p.name.startswith((".", "_")) and p.is_file()]
            except OSError:
                continue
        elif entry.name.lower().endswith(".md") and entry.is_file():
            found.append(entry)
    return found


def audit_line(root: Path, profile: "vault_profile.Profile", today: Optional[date] = None) -> Optional[str]:
    """Returns a line saying the periodic audit is due, or None (not due, not enabled, nothing to audit)."""
    if profile.audit_days is None:
        return None
    zones = profile.enabled_zones()
    if not any(_markdown_in(root / folder) for role, folder in zones.items() if role not in ("inbox", "archive")):
        return None
    import vault_index  # imported here: it pulls in the lint
    last = vault_index.last_audit(root)
    if last is None:
        return "Vault audit due: none recorded yet. Run the audit skill when there is time, or when asked."
    days = ((today or date.today()) - date.fromisoformat(last)).days
    if days > profile.audit_days:
        return f"Vault audit due: the last one was {last}, {days} days ago. Offer to run the audit skill."
    return None


def usage_line(profile: "vault_profile.Profile") -> str:
    """Returns the closing line: how to search the vault and which kit skills apply."""
    skills = "the file-cabinet skill to park or find a note"
    if profile.fact_check:
        skills += ", vault-fact-check before committing a changed claim"
    if profile.audit_days is not None:
        skills += ", audit for the periodic condense pass"
    return (f"Search the vault before answering from memory: read index.md (every note's summary), grep `keys:` "
            f"for an exact identifier, then open one or two notes. Use {skills}. "
            "Stage vault files by name, never `git add -A`: the owner's own edits may sit uncommitted beside yours.")


def vault_lines(root: Path, profile: "vault_profile.Profile") -> List[str]:
    """Returns the lines describing the vault's own state."""
    head = f"Vault: {root}."
    inbox = profile.zone_folder("inbox")
    if inbox:
        count = len(_markdown_in(root / inbox))
        head += f" Inbox: {f'{count} unsorted' if count else 'empty'}."
    lines = [head]
    audit = audit_line(root, profile)
    if audit:
        lines.append(audit)
    changed = changed_files(root)
    if changed:
        shown = ", ".join(f"`{p}`" for p in changed[:LISTED])
        more = f", and {len(changed) - LISTED} more" if len(changed) > LISTED else ""
        noun = "file" if len(changed) == 1 else "files"
        lines.append(f"Changed since the last commit: {len(changed)} {noun} ({shown}{more}). "
                     "Some may be the owner's own edits: leave them uncommitted unless you wrote them.")
    elif changed is not None:
        lines.append("No changes since the last commit.")
    if git_gave_up():
        lines.append("Git unavailable: it did not answer in time, so the vault's change state is not reported.")
    lines.append(usage_line(profile))
    return lines


def _is_vault_itself(root: Path, cwd: Optional[str], identity: Tuple[str, Path]) -> bool:
    """Says whether the session is inside the vault or in the repository that holds it."""
    try:
        if cwd and Path(cwd).resolve().is_relative_to(root):
            return True
    except (OSError, ValueError):
        pass
    try:
        return os.path.samefile(identity[1], root)
    except OSError:
        return False


def notes_for_repo(root: Path, profile: "vault_profile.Profile", name: str) -> List[Tuple[str, str]]:
    """Returns (stem, summary) for each live note whose `repos` names `name`, sorted by stem."""
    import vault_lint
    found = []
    for note in vault_lint.load_notes(root, profile):
        if note.zone == "archive":
            continue
        repos = note.meta.get("repos") or []
        if isinstance(repos, str):
            repos = [repos]
        if name in repos:
            summary = note.meta.get("summary")
            found.append((note.stem, summary if isinstance(summary, str) else ""))
    return sorted(found)


def repo_lines(root: Path, profile: "vault_profile.Profile", cwd: Optional[str]) -> List[str]:
    """Returns the lines about the repository the session is in: the notes written for it."""
    identity = repo_identity(cwd)
    if identity is None or _is_vault_itself(root, cwd, identity):
        return []
    name = identity[0]
    notes = notes_for_repo(root, profile, name)
    if not notes:
        return []
    lines = [f"Notes for this repo ({name}):"]
    lines += [f"- [[{stem}]]: {summary}" for stem, summary in notes[:LISTED]]
    if len(notes) > LISTED:
        lines.append(f"- and {len(notes) - LISTED} more notes name this repo")
    return lines


def main() -> int:
    """Prints the vault briefing as SessionStart context; never fails."""
    try:
        if (os.environ.get("VAULT_HOOKS") or "").strip().lower() == "off":
            return 0
        start_clock()
        try:
            payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        except Exception:
            payload = {}
        cwd = payload.get("cwd") if isinstance(payload, dict) else None
        cwd = cwd if isinstance(cwd, str) else None
        root = vault_write_guard.find_vault(cwd)
        if root is None:
            return 0
        profile = vault_profile.load_profile(vault_profile.find_profile(root))
        lines = vault_lines(root, profile)
        try:
            lines += repo_lines(root, profile, cwd)
        except Exception:
            pass
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": "\n".join(lines)}}))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
