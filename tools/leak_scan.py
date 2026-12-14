"""Scans a repository's files for what must never be published: a deny-list term, a credential, personal data.

    python tools/leak_scan.py --staged        # what the next commit would add (the git hook runs this)
    python tools/leak_scan.py --all           # every tracked file, from the working tree

Two scans per file, on its path and its text:

1. **Deny list.** Terms that identify the author's employer, systems or private material, kept in a
   file OUTSIDE this repository so the list itself is never published. Lines are plain text (matched
   case-insensitively as a substring) or `re:<pattern>`; blank lines and `#` comments are ignored.
   Looked up in order: `--denylist PATH`, `$VAULT_KIT_DENYLIST`, `~/.config/vault-kit/deny.txt`.
2. **Scanner.** `vault_sensitive.py`: tokens, keys, connection strings, private keys, card and SSN
   numbers, and personal email addresses, minus the allow file (`$VAULT_KIT_ALLOW`, else
   `tools/allow.txt` if present, else `tools/vault_sensitive_allow.txt`).

A finding is reported as `path:line: what`. It never prints the matched text and never prints a
deny-list entry (only its line number in the deny file), so the output is safe to paste anywhere.

Exit 0: clean. Exit 1: a finding. Exit 3: no deny list can be found. That is deliberate: a guard that
silently has nothing to check is worse than one that stops. A contributor with no employer to hide sets
`VAULT_KIT_NO_DENYLIST=1`, and only the scanner runs.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_sensitive  # noqa: E402

DEFAULT_DENYLIST = Path.home() / ".config" / "vault-kit" / "deny.txt"
EXEMPT_FILE = HERE / "scan_exempt.txt"
MAX_BYTES = 2_000_000


def load_exempt(path: Path) -> set[str]:
    """Returns the repository paths exempt from the SCANNER (never from the deny list).

    These are the scanner's own source and test fixtures, which hold deliberate fake secrets. One
    exact path per line; a `#` starts a comment.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {line.split("#", 1)[0].strip() for line in lines if line.split("#", 1)[0].strip()}


def find_denylist(explicit: str | None) -> Path | None:
    for candidate in (explicit, os.environ.get("VAULT_KIT_DENYLIST"), str(DEFAULT_DENYLIST)):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def load_denylist(path: Path) -> list[tuple[int, re.Pattern[str]]]:
    """Returns (line number in the deny file, compiled pattern) for each entry."""
    entries = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        pattern = line[3:] if line.startswith("re:") else re.escape(line)
        entries.append((number, re.compile(pattern, re.I)))
    return entries


def find_allow() -> Path:
    for candidate in (os.environ.get("VAULT_KIT_ALLOW"), str(HERE / "allow.txt")):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return HERE / "vault_sensitive_allow.txt"


def git(*args: str, cwd: Path, raw: bool = False):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True)
    return done.stdout if raw else done.stdout.decode("utf-8", errors="replace")


def repo_root() -> Path:
    return Path(git("rev-parse", "--show-toplevel", cwd=Path.cwd()).strip())


def files(root: Path, staged: bool):
    """Yields (path, bytes) for each file to scan: the index's copy when staged, else the working tree's."""
    if staged:
        names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", cwd=root).split("\0")
        for name in filter(None, names):
            yield name, git("show", f":{name}", cwd=root, raw=True)
    else:
        for name in filter(None, git("ls-files", "-z", cwd=root).split("\0")):
            try:
                yield name, (root / name).read_bytes()
            except OSError:
                continue


def masked(path: str, deny) -> str:
    """Returns the path with every deny-list match replaced by ***, so a report never carries a term."""
    for _, pattern in deny:
        path = pattern.sub("***", path)
    return path


def scan_file(path: str, data: bytes, deny, allow, exempt: frozenset[str] = frozenset()) -> list[str]:
    problems = []
    shown = masked(path, deny)
    for number, pattern in deny:
        if pattern.search(path):
            problems.append(f"{shown}: the file name matches deny-list line {number}")
    if b"\0" in data[:8192] or len(data) > MAX_BYTES:
        return problems
    text = data.decode("utf-8", errors="replace")
    for number, pattern in deny:
        lines = sorted({text.count("\n", 0, m.start()) + 1 for m in pattern.finditer(text)})
        for line in lines:
            problems.append(f"{shown}:{line}: matches deny-list line {number}")
    if path not in exempt:
        for finding in vault_sensitive.scan(text, allow):
            problems.append(f"{shown}:{finding.line}: {vault_sensitive.RULE_NAMES[finding.rule]}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--all", action="store_true")
    parser.add_argument("--denylist")
    args = parser.parse_args(argv)
    try:
        root = repo_root()
    except (subprocess.CalledProcessError, OSError):
        print("leak_scan: not inside a git repository", file=sys.stderr)
        return 3
    deny_path = find_denylist(args.denylist)
    if deny_path is None and not os.environ.get("VAULT_KIT_NO_DENYLIST"):
        print("leak_scan: no deny list found, so nothing identifies what must stay out.\n"
              f"  Create {DEFAULT_DENYLIST} (see tools/deny.example.txt), or set VAULT_KIT_DENYLIST.\n"
              "  With no employer or private material to hide, set VAULT_KIT_NO_DENYLIST=1.", file=sys.stderr)
        return 3
    deny = load_denylist(deny_path) if deny_path else []
    allow = vault_sensitive.load_allow(find_allow())
    exempt = frozenset(load_exempt(EXEMPT_FILE))
    problems: list[str] = []
    for path, data in files(root, args.staged):
        problems.extend(scan_file(path, data, deny, allow, exempt))
    if problems:
        print("leak_scan: do not commit or publish yet.")
        print("\n".join(f"  {p}" for p in problems))
        return 1
    print(f"leak_scan: clean ({'staged files' if args.staged else 'tracked files'}, "
          f"{len(deny)} deny-list entries{'' if deny_path else ', none loaded'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
