"""Checks the kit's skills for the mistakes that break them or leak a machine: `python tools/check_skills.py`.

For every `skills/<name>/SKILL.md` it reports (one line each, exit 1 when there is any):

- frontmatter missing, a `name` that differs from the folder, or a `description` that is empty or never says
  "Use when" (a description states when to use the skill, never its steps; `>-` and `|` block text is read);
- a file over 12,000 bytes (a skill is read whole each time it loads, so it stays short);
- an absolute path (`C:\\...`, `/Users/...`, `/home/...`): a skill finds the vault from the profile and the kit
  from `VAULT_KIT_HOME`, never from a path written into it;
- a `<kit>/tools/<file>` reference to a file that is not in `tools/`.

Read-only. Private names are caught by `leak_scan.py`, which scans these files like any other.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parent / "skills"
MAX_BYTES = 12000
BLOCK_SCALARS = (">", ">-", ">+", "|", "|-", "|+")
KIT_TOOL = re.compile(r"<kit>/tools/([A-Za-z0-9_.-]+)")
ABSOLUTE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]|/Users/|/home/")


def split_frontmatter(text: str) -> Tuple[Optional[dict], str]:
    """Returns (fields, body); fields is None when the file has no closed `---` block of `key: value` lines."""
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None, text
    for end in range(1, len(lines)):
        if lines[end].rstrip() == "---":
            fields, block = {}, lines[1:end]
            i = 0
            while i < len(block):
                line = block[i]
                i += 1
                key, sep, value = line.partition(":")
                if not (sep and key.strip()) or line.startswith((" ", "\t")):
                    continue
                value = value.strip()
                if value in BLOCK_SCALARS:
                    held = []
                    while i < len(block) and (block[i].startswith((" ", "\t")) or not block[i].strip()):
                        held.append(block[i].strip())
                        i += 1
                    value = (" " if value.startswith(">") else "\n").join(part for part in held if part)
                fields[key.strip()] = value
            return fields, "\n".join(lines[end + 1:])
    return None, text


def skill_problems(skill: Path, tools: Path) -> List[str]:
    """Problems with one skill folder, each starting with the skill's name."""
    name = skill.name
    path = skill / "SKILL.md"
    try:
        data = path.read_bytes()
    except OSError:
        return [f"{name}: SKILL.md is missing"]
    out = []
    if len(data) > MAX_BYTES:
        out.append(f"{name}: SKILL.md is {len(data)} bytes, over the {MAX_BYTES} limit")
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    fields, _ = split_frontmatter(text)
    if fields is None:
        out.append(f"{name}: no frontmatter block (`---` ... `---`)")
    else:
        if fields.get("name") != name:
            out.append(f"{name}: frontmatter name is {fields.get('name')!r}, not the folder name")
        description = fields.get("description", "")
        if not description:
            out.append(f"{name}: the description is empty")
        elif "Use when" not in description:
            out.append(f"{name}: the description must say \"Use when ...\" (when to use the skill, not what it does)")
    for number, line in enumerate(text.split("\n"), 1):
        if ABSOLUTE.search(line):
            out.append(f"{name}: line {number} holds an absolute path")
    for tool in sorted(set(KIT_TOOL.findall(text))):
        if not (tools / tool).is_file():
            out.append(f"{name}: refers to <kit>/tools/{tool}, which is not in tools/")
    return out


def problems(skills: Path = SKILLS, tools: Path = HERE) -> List[str]:
    """Problems with every skill folder (a folder starting with `.` or `_` is skipped)."""
    out: List[str] = []
    for skill in sorted(p for p in Path(skills).iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
        out += skill_problems(skill, Path(tools))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--skills", type=Path, default=SKILLS, help="the skills folder (default: this kit's)")
    parser.add_argument("--tools", type=Path, default=HERE, help="the tools folder skills may refer to (default: this kit's)")
    args = parser.parse_args(argv)
    if not args.skills.is_dir():
        print(f"skills: the folder {args.skills} does not exist", file=sys.stderr)
        return 2
    found = problems(args.skills, args.tools)
    for line in found:
        print(line)
    count = sum(1 for p in args.skills.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    print(f"skills: {count} checked, {len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
