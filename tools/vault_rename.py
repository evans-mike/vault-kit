"""Renames a note and rewrites every [[stem]] link and frontmatter `related` entry across the vault.

    python tools/vault_rename.py "Old Title" "New Title" [--vault PATH] [--profile FILE] [--dry-run]

Refuses to rename when the source note is missing, the target name is invalid, or another note already uses
the target stem (compared without case). Rewrites wikilinks outside code blocks and inline code spans,
preserving embeds (`!`), heading/block anchors (`#`, `^`), and aliases (`|`), and updates inline `related:`
lists in frontmatter.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import vault_lint
import vault_profile

_FORBIDDEN = re.compile(r'[:/\\?*"<>|#\[\],.^]')
_RELATED_LINE = re.compile(r'^(\s*related\s*:\s*\[)([^\]]*)(\].*)$')


class RenameError(RuntimeError):
    """A rename that cannot be performed safely."""


@dataclass(frozen=True)
class RenamePlan:
    old_path: Path
    new_path: Path
    old_stem: str
    new_stem: str
    updates: Tuple[Tuple[Path, str, int], ...]  # (path, new_text, replacement_count)


def validate_stem(stem: str) -> str:
    """Validates a target note stem (without `.md`) and returns it, or raises RenameError."""
    if not stem or stem != stem.strip():
        raise RenameError(f"target name {stem!r} must not be empty or have leading/trailing spaces")
    if stem.lower().endswith(".md"):
        stem = stem[:-3]
    if not stem or stem != stem.strip():
        raise RenameError("target name must not be empty")
    if "  " in stem:
        raise RenameError(f"target name {stem!r} contains doubled spaces")
    bad = _FORBIDDEN.search(stem)
    if bad:
        raise RenameError(f"target name {stem!r} contains forbidden character {bad.group(0)!r}")
    return stem


def _find_note(root: Path, notes: Sequence[vault_lint.Note], query: str) -> vault_lint.Note:
    raw = query.strip()
    if not raw:
        raise RenameError("source note name must not be empty")
    as_path = (root / raw)
    if as_path.is_file():
        resolved = as_path.resolve()
        for note in notes:
            if note.path.resolve() == resolved:
                return note
    stem = raw[:-3] if raw.lower().endswith(".md") else raw
    matches = [n for n in notes if n.stem.lower() == stem.lower()]
    if not matches:
        raise RenameError(f"no note named {query!r} found in enabled zones")
    if len(matches) > 1:
        names = ", ".join(n.rel for n in matches)
        raise RenameError(f"more than one note matches {query!r}: {names}")
    return matches[0]


def _rewrite_line_links(line: str, old_lower: str, new_stem: str) -> Tuple[str, int]:
    """Rewrites [[old_stem...]] outside inline code spans on a single line."""
    out: List[str] = []
    i, n, count = 0, len(line), 0
    while i < n:
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            ticks = j - i
            close = line.find("`" * ticks, j)
            if close != -1:
                out.append(line[i:close + ticks])
                i = close + ticks
                continue
            out.append(line[i:j])
            i = j
            continue
        if line.startswith("[[", i):
            close = line.find("]]", i + 2)
            if close != -1:
                inner = line[i + 2:close]
                sep_idx = len(inner)
                for sep in ("|", "#", "^"):
                    pos = inner.find(sep)
                    if pos != -1 and pos < sep_idx:
                        sep_idx = pos
                target = inner[:sep_idx]
                suffix = inner[sep_idx:]
                if target.strip().lower() == old_lower:
                    out.append(f"[[{new_stem}{suffix}]]")
                    count += 1
                    i = close + 2
                    continue
        out.append(line[i])
        i += 1
    return "".join(out), count


def _rewrite_related_line(line: str, old_lower: str, new_stem: str) -> Tuple[str, int]:
    m = _RELATED_LINE.match(line)
    if not m:
        return line, 0
    prefix, body, suffix = m.groups()
    if not body.strip():
        return line, 0
    items = body.split(",")
    new_items: List[str] = []
    count = 0
    for item in items:
        stripped = item.strip()
        lead = item[:len(item) - len(item.lstrip())]
        trail = item[len(item.rstrip()):]
        quote = ""
        inner = stripped
        if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in ("'", '"'):
            quote = stripped[0]
            inner = stripped[1:-1]
        if inner.strip().lower() == old_lower:
            new_items.append(f"{lead}{quote}{new_stem}{quote}{trail}")
            count += 1
        else:
            new_items.append(item)
    return f"{prefix}{','.join(new_items)}{suffix}", count


def rewrite_text(text: str, old_stem: str, new_stem: str) -> Tuple[str, int]:
    """Rewrites links and frontmatter `related` entries in note text; returns (new_text, count)."""
    old_lower = old_stem.lower()
    lines = text.splitlines(keepends=True)
    if not lines:
        return text, 0
    out: List[str] = []
    total = 0
    in_fm = lines[0].rstrip("\r\n") == "---"
    fence: Optional[Tuple[str, int]] = None
    for idx, raw in enumerate(lines):
        ending = "\r\n" if raw.endswith("\r\n") else ("\n" if raw.endswith("\n") else "")
        body = raw[:-len(ending)] if ending else raw
        if idx > 0 and in_fm:
            if body == "---":
                in_fm = False
                out.append(raw)
                continue
            updated, hits = _rewrite_related_line(body, old_lower, new_stem)
            total += hits
            out.append(updated + ending)
            continue
        if idx == 0 and in_fm:
            out.append(raw)
            continue
        marker = vault_lint._fence(body)
        if fence is None and marker is not None:
            fence = marker
            out.append(raw)
            continue
        if fence is not None:
            if marker is not None and marker[0] == fence[0] and marker[1] >= fence[1] and not body.lstrip()[marker[1]:].strip():
                fence = None
            out.append(raw)
            continue
        updated, hits = _rewrite_line_links(body, old_lower, new_stem)
        total += hits
        out.append(updated + ending)
    return "".join(out), total


def plan_rename(root: Path, profile: vault_profile.Profile, old_query: str, new_name: str) -> RenamePlan:
    """Computes the file rename and every note rewrite without modifying disk."""
    root = Path(root)
    notes = vault_lint.load_notes(root, profile)
    target = _find_note(root, notes, old_query)
    new_stem = validate_stem(new_name)
    if target.stem == new_stem:
        raise RenameError(f"note is already named {new_stem!r}")
    for other in notes:
        if other.path.resolve() != target.path.resolve() and other.stem.lower() == new_stem.lower():
            raise RenameError(f"another note already uses the name {new_stem!r}: {other.rel}")
    new_path = target.path.with_name(f"{new_stem}.md")
    if new_path.exists() and not os.path.samefile(new_path, target.path):
        raise RenameError(f"target file already exists: {new_path.relative_to(root).as_posix()}")
    updates: List[Tuple[Path, str, int]] = []
    for note in notes:
        if note.decode_error:
            continue
        try:
            text = note.path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rewritten, count = rewrite_text(text, target.stem, new_stem)
        if count:
            dest = new_path if note.path.resolve() == target.path.resolve() else note.path
            updates.append((dest, rewritten, count))
    return RenamePlan(target.path, new_path, target.stem, new_stem, tuple(updates))


def apply_rename(plan: RenamePlan) -> None:
    """Executes a RenamePlan on disk (handles case-only renames safely on case-insensitive filesystems)."""
    if plan.new_path.exists() and os.path.samefile(plan.old_path, plan.new_path) and plan.old_path.name != plan.new_path.name:
        tmp = plan.old_path.with_name(f".{plan.old_path.name}.vault-kit-rename-tmp")
        plan.old_path.rename(tmp)
        tmp.rename(plan.new_path)
    else:
        plan.old_path.rename(plan.new_path)
    for path, text, _ in plan.updates:
        path.write_text(text, encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("old", help="current note stem or relative path")
    parser.add_argument("new", help="new note stem (without .md)")
    parser.add_argument("--vault", type=Path, default=None, help="the vault folder (default: resolved from cwd, VAULT_KIT_VAULT, or config)")
    parser.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml, else the strict example)")
    parser.add_argument("--dry-run", action="store_true", help="print planned rename and link updates without writing")
    args = parser.parse_args(argv)
    try:
        vault = vault_profile.resolve_vault(args.vault)
        if not vault.is_dir():
            raise RenameError(f"the vault folder {vault} does not exist")
        profile = vault_profile.load_profile(vault_profile.find_profile(vault, args.profile))
        plan = plan_rename(vault, profile, args.old, args.new)
        if not args.dry_run:
            apply_rename(plan)
    except (RenameError, vault_profile.ProfileError, OSError) as error:
        print(f"rename: {error}", file=sys.stderr)
        return 2
    verb = "would rename" if args.dry_run else "renamed"
    print(f"rename: {verb} {plan.old_path.relative_to(vault).as_posix()} -> {plan.new_path.relative_to(vault).as_posix()}")
    total = sum(c for _, _, c in plan.updates)
    if total:
        print(f"rename: {'would update' if args.dry_run else 'updated'} {total} reference(s) in {len(plan.updates)} file(s)")
    else:
        print("rename: no references to update")
    return 0


if __name__ == "__main__":
    sys.exit(main())
