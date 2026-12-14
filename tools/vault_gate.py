"""The commit gate: a git pre-commit hook that refuses a commit while the vault lint reports an error.

    python tools/vault_gate.py install   [--vault PATH] [--profile FILE] [--force]
    python tools/vault_gate.py uninstall [--vault PATH]
    python tools/vault_gate.py run       [--vault PATH] [--profile FILE]

`install` writes the hook into the vault's repository; `run` is what the hook calls; `uninstall` removes it.
The gate works under any agent tool because it is a git hook. It protects commits only, not uncommitted edits.

- The hook lints the staged files (the git index, which is what the commit will record), through
  `vault_lint.py --staged`. Fixing a file after staging it does not pass: stage it again.
- The profile decides whether the gate is on: `checks.pre_commit_lint: false` (the light profile's default)
  makes `run` pass every commit. The profile is read from the vault each time, so turning it on or off needs
  no reinstall.
- A commit that stages nothing under the vault folder is not linted. That matters when the vault is a folder
  inside a larger repository.
- Warnings never refuse. A gate that cannot run (no Python, a bad profile, git failing, the kit moved) refuses
  rather than pass silently: exit 1 from `run`.
- `install` bakes this machine's paths into the hook (the kit's folder and the vault's), so the hook is
  per machine and must not be committed. It refuses to write into a folder inside the working tree (a
  `core.hooksPath` such as `_tools/hooks`), and it never overwrites a `pre-commit` hook it did not write
  unless `--force`, which first keeps the old one as `pre-commit.before-vault-kit`.
- Exit codes for `install` and `uninstall`: 0 done, 2 refused or could not run, with the reason on stderr.
  Never bypass the hook with `--no-verify`.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_lint  # noqa: E402
import vault_profile  # noqa: E402

HOOK_NAME = "pre-commit"
HOOK_MARK = "# vault-kit gate"
MARK_LINES = 5
BACKUP_NAME = "pre-commit.before-vault-kit"
MIN_PYTHON = "3, 9"

HOOK_TEMPLATE = """#!/bin/sh
{mark}: refuses a commit while the vault lint reports an error.
# Written by `vault_gate.py install`; run `vault_gate.py uninstall` to remove it and install again to change it.
# It holds paths that belong to this machine, so never commit it.
PY=
for candidate in python python3 py; do
  if "$candidate" -c 'import sys; sys.exit(sys.version_info < ({min_python}))' >/dev/null 2>&1; then
    PY=$candidate
    break
  fi
done
if [ -z "$PY" ]; then
  echo "vault-kit: no Python 3.9 or later was found as python, python3 or py, so the lint could not run. Commit refused." >&2
  exit 1
fi
GATE={gate}
if [ ! -f "$GATE" ]; then
  echo "vault-kit: $GATE is missing (was the kit moved?), so the lint could not run. Commit refused." >&2
  echo "Run vault_gate.py install again from the kit's new location." >&2
  exit 1
fi
exec "$PY" "$GATE" run --vault {vault}{profile}
"""

REFUSED = """vault-kit: lint failed, commit refused.
Fix the files named above, stage them again (git add <file>) and retry.
The lint reads the staged version of each file, not the working copy.
If a named file is one you did not touch, stop and report it."""


class GateError(RuntimeError):
    """The gate could not do what was asked."""


def say(message: str) -> None:
    print(message, file=sys.stderr)


def git(cwd: Path, *args: str) -> str:
    """Runs git in `cwd` and returns its output; any failure is a GateError carrying git's reason."""
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise GateError(f"git could not run: {error}") from None
    if done.returncode != 0:
        raise GateError(done.stderr.decode("utf-8", errors="replace").strip() or "git failed")
    return done.stdout.decode("utf-8", errors="replace")


def staged_paths(vault: Path) -> List[str]:
    """The paths staged under the vault folder (the folder is the pathspec, so a vault inside a larger repository is scoped)."""
    out = git(vault, "diff", "--cached", "--name-only", "-z", "--", ".")
    return [path for path in out.split("\0") if path]


def run_gate(vault: Path, profile_file: Optional[Path] = None) -> int:
    """What the hook does: 0 to let the commit through, 1 to refuse it."""
    vault = Path(vault)
    if not vault.is_dir():
        say(f"vault-kit: the vault folder {vault} does not exist, so the lint could not run. Commit refused.")
        return 1
    try:
        profile = vault_profile.load_profile(vault_profile.find_profile(vault, profile_file))
    except vault_profile.ProfileError as error:
        say(f"vault-kit: {error}\nThe lint could not run. Commit refused.")
        return 1
    if not profile.pre_commit_lint:
        return 0
    try:
        staged = staged_paths(vault)
    except GateError as error:
        say(f"vault-kit: could not read the staged files: {error}\nThe lint could not run. Commit refused.")
        return 1
    if not staged:
        return 0
    argv = ["--vault", str(vault), "--staged"] + (["--profile", str(profile_file)] if profile_file else [])
    code = vault_lint.main(argv)
    if code == 0:
        return 0
    if code == 1:
        say(REFUSED)
    else:
        say("vault-kit: the lint could not run. Commit refused.")
    return 1


# ---- the hook file ----------------------------------------------------------------------------

def sh_quote(text: str) -> str:
    """Quotes text as one shell word, whatever it holds."""
    return "'" + text.replace("'", "'\\''") + "'"


def hook_text(vault: Path, profile_file: Optional[Path] = None) -> str:
    gate = Path(__file__).resolve().as_posix()
    profile = f" --profile {sh_quote(Path(profile_file).resolve().as_posix())}" if profile_file else ""
    return HOOK_TEMPLATE.format(mark=HOOK_MARK, min_python=MIN_PYTHON, gate=sh_quote(gate),
                                vault=sh_quote(Path(vault).resolve().as_posix()), profile=profile)


def is_ours(path: Path) -> bool:
    """Whether the file's first lines carry this gate's mark."""
    try:
        with open(path, "rb") as handle:
            head = b"".join(handle.readline() for _ in range(MARK_LINES))
    except OSError:
        return False
    return HOOK_MARK.encode() in head


def hooks_dir(vault: Path) -> Path:
    """The folder git runs this vault's hooks from, honoring `core.hooksPath`; refuses one inside the working tree."""
    top = Path(git(vault, "rev-parse", "--path-format=absolute", "--show-toplevel").strip())
    git_dir = Path(git(vault, "rev-parse", "--path-format=absolute", "--absolute-git-dir").strip())
    hooks = Path(git(vault, "rev-parse", "--path-format=absolute", "--git-path", "hooks").strip())
    inside = hooks.resolve().is_relative_to(top.resolve()) and not hooks.resolve().is_relative_to(git_dir.resolve())
    if inside:
        raise GateError(f"git runs hooks from {hooks}, a folder inside the working tree, where the hook (which holds "
                        f"this machine's paths) would be committed. Unset it with `git config --unset core.hooksPath`, "
                        f"or point it outside the repository, and install again")
    return hooks


def free_name(folder: Path, name: str) -> Path:
    candidate, n = folder / name, 0
    while candidate.exists():
        n += 1
        candidate = folder / f"{name}.{n}"
    return candidate


def install(vault: Path, profile_file: Optional[Path] = None, force: bool = False) -> str:
    """Writes the hook; returns a line saying what was done. Raises GateError when it must not."""
    vault = Path(vault)
    if not vault.is_dir():
        raise GateError(f"the vault folder {vault} does not exist")
    profile = vault_profile.load_profile(vault_profile.find_profile(vault, profile_file))
    hooks = hooks_dir(vault)
    target = hooks / HOOK_NAME
    kept = ""
    if target.exists() and not is_ours(target):
        if not force:
            raise GateError(f"{target} already exists and was not written by this tool; move it, or pass --force "
                            f"to keep it as {BACKUP_NAME} and install the gate")
        backup = free_name(hooks, BACKUP_NAME)
        shutil.move(str(target), str(backup))
        kept = f" The old hook is kept as {backup.name}."
    hooks.mkdir(parents=True, exist_ok=True)
    target.write_bytes(hook_text(vault, profile_file).encode("utf-8"))
    os.chmod(target, 0o755)
    note = "" if profile.pre_commit_lint else (" The profile has `checks.pre_commit_lint` off, so the hook passes every "
                                              "commit until it is turned on.")
    return f"gate: installed {target} for the vault {vault}.{kept}{note}"


def uninstall(vault: Path) -> str:
    """Removes the hook this tool wrote; leaves any other hook alone."""
    vault = Path(vault)
    if not vault.is_dir():
        raise GateError(f"the vault folder {vault} does not exist")
    target = hooks_dir(vault) / HOOK_NAME
    if not target.exists():
        return f"gate: no gate is installed at {target}"
    if not is_ours(target):
        raise GateError(f"{target} was not written by this tool, so it was left alone")
    target.unlink()
    return f"gate: removed {target}"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("install", "write the pre-commit hook"), ("uninstall", "remove the hook this tool wrote"),
                       ("run", "what the hook calls: lint the staged files")):
        command = sub.add_parser(name, help=text)
        command.add_argument("--vault", type=Path, default=Path.cwd(), help="the vault folder (default: the current directory)")
        if name != "uninstall":
            command.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml)")
        if name == "install":
            command.add_argument("--force", action="store_true", help="keep an existing pre-commit hook as a backup and replace it")
    args = parser.parse_args(argv)
    for out in (sys.stdout, sys.stderr):
        if hasattr(out, "reconfigure"):
            out.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    if args.command == "run":
        return run_gate(args.vault, args.profile)
    try:
        if args.command == "install":
            print(install(args.vault, args.profile, args.force))
        else:
            print(uninstall(args.vault))
    except (GateError, vault_profile.ProfileError) as error:
        say(f"gate: {error}")
        return 2
    except OSError as error:
        say(f"gate: {error.strerror or error}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
