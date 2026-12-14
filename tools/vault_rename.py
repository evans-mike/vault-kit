"""Renames notes and rewrites every reference to them, driven by the vault profile.

    python tools/vault_rename.py MAPPING.json [--vault PATH] [--profile FILE] [--apply] [--allow-dirty]
                                 [--record FILE] [--list FILE]
    python tools/vault_rename.py "Old Name" "New Name" [--vault PATH] [--apply] ...   (one note, no file)

MAPPING.json is `{"old name": "new name"}`, both without `.md`. A dry run is the default (`--dry-run` is accepted
and means the same; a run that renames needs `--apply`): it changes nothing,
counts the references, lists hazards and prints every path it would change. Exit 0 when the mapping is fine
(and, with `--apply`, done), 1 when the mapping is invalid or a hazard refuses it, 2 when the tool could not
run (bad profile, no vault, an unreadable mapping, uncommitted changes, a journal for a different mapping).

- The zones come from the profile. A note is any `.md` file `vault_lint.load_notes` reads in an enabled zone
  other than guidance. References are rewritten in every `.md` file of every enabled zone, at any depth, and
  in all of the guidance zone's files, which are scanned but never renamed (document renaming is a later piece).
  Folders that start with `.` or `_`, `node_modules`, `__pycache__`, files that are not Markdown and generated
  index files (carrying the `vault_index.py` stamp) are never touched.
- A new name must pass `vault_lint.name_problems` (the lint's name rule; an inbox note is held to the filed
  rule too), be unused by any `.md` in the vault in any letter case (apart from the note being renamed, so a
  case-only change such as `Alpha note` to `Alpha Note` is allowed), and differ from its old name. A new name that
  is also an old name (a chain A to B, B to C, or a swap), a duplicate new name and an old
  name with no note are refused. `INVALID mapping` then prints one line per problem and nothing changes.
- A link is matched as a whole target, the text between `[[` and the first `|`, `#`, `^` or `]]`: `[[Name]]`,
  `[[Name|alias]]`, `[[Name#Heading]]`, `[[Name^block]]`, `![[Name]]`, `[[folder/Name]]` and `[[Name.md]]` are
  renamed, `[[Name Longer]]` is not. A `related:` entry (inline or block list) is renamed when it is the whole
  name. A link inside a fenced code block or an inline code span is an example, not a link, and is left alone.
  An old name with a hyphen is also rewritten elsewhere as a whole word, unless a file extension other than
  `.md` follows it or it sits inside a longer note name. A name with no hyphen is rewritten only inside `[[...]]`
  and on `related:` lines, so prose that uses the word is left alone.
- HAZARD: a Markdown link `](old.md)` to a renamed note. A new name with spaces breaks it, and a name with no
  hyphen is not rewritten there. A hazard refuses `--apply` (exit 1, nothing changed) and makes a dry run exit 1;
  turn the link into a `[[link]]` first. A resumed run only reports hazards.
- `--apply` plans everything in memory, refuses when a file it would touch has uncommitted changes in git
  (untracked counts) unless `--allow-dirty` (a vault outside git skips the check, with a note), saves the
  journal `.vault-rename-journal.json` in the vault root, renames the notes, rewrites each file through a
  temporary copy and a swap (never half written; line endings and a BOM are kept) and deletes the journal. A
  rename is retried on a PermissionError. After a crash, run the identical command again: it finishes with the
  identical result. A journal for a different mapping makes the tool refuse.
- A file that is not UTF-8 is reported by path and left alone. `--record FILE` writes the old-to-new table after
  a successful apply. `--list FILE` writes the vault-relative paths touched (inbox captures left out) for
  `git add --pathspec-from-file`. The tool never stages anything.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_index  # noqa: E402
import vault_lint  # noqa: E402
import vault_profile  # noqa: E402
from vault_lint import ERROR, Note  # noqa: E402

JOURNAL = ".vault-rename-journal.json"
TEMP_SUFFIX = ".vault-rename-tmp"
RETRIES = 4
SKIP_DIRS = {"node_modules", "__pycache__"}
WIKI_TARGET = re.compile(r"(!?\[\[)([^\[\]|#^\\\n]*)(?=[|#^\\]|\]\])")
WIKI_SPAN = re.compile(r"!?\[\[[^\[\]\n]*\]\]")
RELATED = re.compile(r"^related:[ \t]*(.*)$")
BLOCK_ITEM = re.compile(r"^(\s*-\s+)(.*)$")
INLINE_ENTRY = re.compile(r"[^,\[\]]+")
LINE = re.compile(r"[^\n]*\n|[^\n]+")


class MappingError(ValueError):
    """The mapping is invalid: the message holds one problem per line. Exit 1."""


class HazardError(Exception):
    """Markdown links that an apply would break. Exit 1."""

    def __init__(self, hazards: List[Tuple[str, str]]) -> None:
        super().__init__(f"{len(hazards)} hazards")
        self.hazards = hazards


class UnsafeError(RuntimeError):
    """The tool could not run safely (unreadable mapping, dirty tree, foreign journal). Exit 2."""


@dataclass
class Move:
    source: Path
    target: Path
    todo: bool


@dataclass
class Rewrite:
    path: Path
    final: Path
    text: str
    count: int


@dataclass
class Plan:
    vault: Path
    profile: vault_profile.Profile
    mapping: Dict[str, str]
    resuming: bool
    moves: List[Move]
    rewrites: List[Rewrite]
    hazards: List[Tuple[str, str]]
    unreadable: List[Path]


@dataclass
class Report:
    renamed: int
    files: int
    references: int
    hazards: List[Tuple[str, str]]
    paths: List[str]
    unreadable: List[str]
    moved: List[Tuple[str, str]]
    resuming: bool
    notes: List[str]


# ---- finding files ----------------------------------------------------------------------------

def _skip_dir(name: str) -> bool:
    return name.startswith((".", "_")) or name in SKIP_DIRS


def _walk(base: Path, skip: Callable[[str], bool]) -> Iterable[Path]:
    """Yields the Markdown files under `base`, in name order, pruning every folder `skip` names."""
    for dirpath, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not skip(d))
        for name in sorted(files):
            if name.lower().endswith(".md"):
                yield Path(dirpath) / name


def _is_generated_index(path: Path) -> bool:
    name = path.name.lower()
    return (name == "index.md" or name.startswith("index-")) and vault_index.is_generated(path)


def vault_files(vault: Path) -> List[Path]:
    """Every `.md` file in the vault except under hidden folders, `node_modules` and `__pycache__`."""
    return list(_walk(vault, lambda d: d.startswith(".") or d in SKIP_DIRS))


def scan_targets(vault: Path, profile: vault_profile.Profile) -> List[Path]:
    """The files whose references are rewritten: every `.md` of every enabled zone, at any depth."""
    found = set()
    for folder in profile.enabled_zones().values():
        found.update(p for p in _walk(vault / folder, _skip_dir) if not _is_generated_index(p))
    return sorted(found)


# ---- validating the mapping -------------------------------------------------------------------

def chain_problems(mapping: Dict[str, str]) -> List[str]:
    """Problems where a new name is also an old name (chained or swapped), or two new names collide in any case."""
    problems = []
    olds = {old.lower(): old for old in mapping}
    for old, new in mapping.items():
        other = olds.get(new.lower())
        if other is not None and other != old:
            problems.append(f"{old}: chained or swapped mapping, the new name {new!r} is also the old name "
                            f"{other!r}; split it into separate runs")
    lowered = [new.lower() for new in mapping.values()]
    for new in sorted({n for n in mapping.values() if lowered.count(n.lower()) > 1}, key=str.lower):
        problems.append(f"duplicate new name {new!r} (names that differ only by case collide)")
    return problems


def validate(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str], notes: List[Note],
             resuming: bool = False) -> List[str]:
    """Returns every problem with the mapping, one line each, without repeats."""
    if not mapping:
        return ["the mapping is empty"]
    problems: List[str] = []
    by_stem: Dict[str, List[Note]] = {}
    for note in notes:
        by_stem.setdefault(note.stem, []).append(note)
    taken = {p.stem.lower(): p for p in vault_files(vault)}
    for old, new in mapping.items():
        if resuming and old not in by_stem and new in by_stem:
            continue  # renamed by the run being resumed
        if old not in by_stem:
            problems.append(f"{old}: no such note")
        elif len(by_stem[old]) > 1:
            problems.append(f"{old}: the name is used by {', '.join(n.rel for n in by_stem[old])}")
        if new == old:
            problems.append(f"{old}: the new name is the old name")
        problems += [f"{old}: {message} ({new!r})" for level, message in vault_lint.name_problems(new, profile, "notes")
                     if level == ERROR]
        owner = taken.get(new.lower())
        if owner is not None and new.lower() != old.lower():
            problems.append(f"{old}: {new!r} is already used by {owner.relative_to(vault).as_posix()}")
    return list(dict.fromkeys(problems + chain_problems(mapping)))


# ---- rewriting text ---------------------------------------------------------------------------

def _alternation(names: Iterable[str]) -> str:
    return "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))


def swap_target(core: str, mapping: Dict[str, str]) -> Optional[str]:
    """Returns `core` (a link target or list entry) with whole path parts renamed, or None when none is an old name."""
    parts, changed = core.split("/"), False
    for i, part in enumerate(parts):
        stem, ext = (part[:-3], part[-3:]) if part.lower().endswith(".md") else (part, "")
        if stem in mapping:
            parts[i], changed = mapping[stem] + ext, True
    return "/".join(parts) if changed else None


def inline_code_spans(line: str) -> List[Tuple[int, int]]:
    """The (start, end) of each inline code span on a line: a run of backticks up to the next run of the same length.

    A run with no matching closing run is plain text, as in Markdown.
    """
    spans, i, n = [], 0, len(line)
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        width, k, close = j - i, j, -1
        while k < n and close < 0:
            if line[k] != "`":
                k += 1
                continue
            m = k
            while m < n and line[m] == "`":
                m += 1
            if m - k == width:
                close = m
            k = m
        if close < 0:
            i = j
        else:
            spans.append((i, close))
            i = close
    return spans


def rewrite_link_targets(text: str, mapping: Dict[str, str]) -> Tuple[str, int]:
    """Renames whole `[[target]]`s: the text up to the first `|`, `#`, `^` or `]]`, as a name, `folder/name` or `name.md`.

    A link inside a fenced code block or an inline code span is an example, not a link (the lint skips it too),
    so it is left alone.
    """
    count = 0

    def fix(match: "re.Match[str]") -> str:
        nonlocal count
        raw = match.group(2)
        core = raw.strip()
        new = swap_target(core, mapping) if core else None
        if new is None:
            return match.group(0)
        count += 1
        return match.group(1) + raw.replace(core, new, 1)

    out: List[str] = []
    fence: Optional[Tuple[str, int]] = None
    for line in LINE.findall(text):
        if fence:
            stripped = line.strip()
            if len(stripped) >= fence[1] and not stripped.strip(fence[0]):
                fence = None
            out.append(line)
            continue
        fence = vault_lint._fence(line.rstrip("\r\n"))
        if fence or "[[" not in line:
            out.append(line)
            continue
        pieces, last = [], 0
        for start, end in inline_code_spans(line):
            pieces.append(WIKI_TARGET.sub(fix, line[last:start]))
            pieces.append(line[start:end])
            last = end
        pieces.append(WIKI_TARGET.sub(fix, line[last:]))
        out.append("".join(pieces))
    return "".join(out), count


def longer_known(mapping: Dict[str, str], known: Iterable[str]) -> Dict[str, List[str]]:
    """{old name: known names that are longer and contain it}, so a name inside a longer one is left alone."""
    known = list(known)
    return {old: [s for s in known if len(s) > len(old) and old in s] for old in mapping}


def _inside_longer(text: str, start: int, end: int, longer: Dict[str, List[str]]) -> bool:
    word = text[start:end]
    for stem in longer.get(word, ()):
        offset = stem.find(word)
        while offset != -1:
            if start - offset >= 0 and text.startswith(stem, start - offset):
                return True
            offset = stem.find(word, offset + 1)
    return False


def bare_sub(line: str, regex: "re.Pattern[str]", table: Dict[str, str], longer: Dict[str, List[str]]) -> Tuple[str, int]:
    """Replaces regex matches found in `table`, outside `[[...]]` and never inside a longer known name."""
    spans = [m.span() for m in WIKI_SPAN.finditer(line)]
    out, last, count = [], 0, 0
    for match in regex.finditer(line):
        start, end = match.span()
        if any(a <= start < b for a, b in spans) or _inside_longer(line, start, end, longer):
            continue
        out.append(line[last:start])
        out.append(table[match.group(0)])
        last, count = end, count + 1
    out.append(line[last:])
    return "".join(out), count


def _swap_entry(raw: str, mapping: Dict[str, str]) -> Tuple[str, int]:
    """Returns (a `related:` entry with its old name renamed, 1 or 0) when the entry is a whole name."""
    inner = raw.strip().strip("\"'").strip()
    new = swap_target(inner, mapping) if inner else None
    return (raw.replace(inner, new, 1), 1) if new is not None else (raw, 0)


def _rewrite_lines(text: str, mapping: Dict[str, str],
                   bare: Optional[Callable[[str], Tuple[str, int]]]) -> Tuple[str, int]:
    """Renames whole `related:` entries, inline (`[a, b]`) or as a block list, and passes other lines to `bare`."""
    out, count, block = [], 0, False
    fence: Optional[Tuple[str, int]] = None
    for line in LINE.findall(text):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        if fence:
            stripped = body.strip()
            if len(stripped) >= fence[1] and not stripped.strip(fence[0]):
                fence = None
            in_code = True
        else:
            fence = vault_lint._fence(body)
            in_code = fence is not None
        match = None if in_code else RELATED.match(body)
        if match:
            tally = [0]

            def entry(found: "re.Match[str]") -> str:
                new, n = _swap_entry(found.group(0), mapping)
                tally[0] += n
                return new

            rest = INLINE_ENTRY.sub(entry, match.group(1))
            count += tally[0]
            body = body[:len(body) - len(match.group(1))] + rest
            block = match.group(1).strip() == ""
        elif block and BLOCK_ITEM.match(body):
            lead, item = BLOCK_ITEM.match(body).groups()  # type: ignore[union-attr]
            new, n = _swap_entry(item, mapping)
            count += n
            body = lead + new
        else:
            block = False
            if bare is not None:
                body, n = bare(body)
                count += n
        out.append(body + ending)
    return "".join(out), count


def rewrite_text(text: str, mapping: Dict[str, str], known: Iterable[str] = ()) -> Tuple[str, int]:
    """Returns (text with each old name replaced, the number of replacements).

    `known` is every note and document name in the vault: a name that sits inside a longer known name is left alone.
    """
    text, count = rewrite_link_targets(text, mapping)
    hyphenated = {old: new for old, new in mapping.items() if "-" in old}
    bare: Optional[Callable[[str], Tuple[str, int]]] = None
    if hyphenated:
        regex = re.compile(rf"(?<![\w-])(?:{_alternation(hyphenated)})(?![\w-])(?!\.(?!md\b)\w)")
        longer = longer_known(hyphenated, known)
        bare = lambda line: bare_sub(line, regex, hyphenated, longer)  # noqa: E731
    text, more = _rewrite_lines(text, mapping, bare)
    return text, count + more


def link_hazards(text: str, mapping: Dict[str, str]) -> List[str]:
    """Markdown links `](...)` that name an old note: a new name with spaces would break them."""
    if not mapping:
        return []
    pattern = rf"\]\(<?(?![^)\n]*://)(?:[^)\n]*/)?(?<![\w-])(?:{_alternation(mapping)})(?![\w-])(?:\.md)?(?:[#?][^)\n]*)?>?\)"
    return [m.group(0) for m in re.finditer(pattern, text)]


# ---- planning ---------------------------------------------------------------------------------

def journal_pending(vault: Path, mapping: Dict[str, str]) -> bool:
    """True when an unfinished journal for this mapping exists; UnsafeError when it is for another mapping."""
    path = vault / JOURNAL
    if not path.is_file():
        return False
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        same = saved.get("mapping") == mapping
    except (OSError, ValueError, AttributeError):
        raise UnsafeError(f"{JOURNAL} cannot be read: finish the earlier rename by hand, then delete the journal") from None
    if not same:
        raise UnsafeError(f"an unfinished rename is recorded in {JOURNAL} for a different mapping: finish it by "
                          "running its own mapping again (or, once its half-done files are checked by hand, "
                          "delete the journal)")
    return True


def _moves(notes: List[Note], mapping: Dict[str, str]) -> List[Move]:
    """Returns a Move for each mapped note; one whose new name already exists was renamed by a resumed run."""
    by_stem = {note.stem: note.path for note in notes}
    moves = []
    for old, new in mapping.items():
        if old in by_stem:
            moves.append(Move(by_stem[old], by_stem[old].with_name(f"{new}.md"), True))
        elif new in by_stem:
            moves.append(Move(by_stem[new].with_name(f"{old}.md"), by_stem[new], False))
    return moves


def _scan(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str], moves: List[Move]):
    """Returns (rewrites, hazards, unreadable) for every scanned file."""
    known = {p.stem for p in vault_files(vault)}
    renamed = {move.source: move.target for move in moves}
    rewrites: List[Rewrite] = []
    hazards: List[Tuple[str, str]] = []
    unreadable: List[Path] = []
    for path in scan_targets(vault, profile):
        try:
            text = path.read_bytes().decode("utf-8")
        except (UnicodeDecodeError, OSError):
            unreadable.append(path)
            continue
        hazards += [(path.relative_to(vault).as_posix(), link) for link in link_hazards(text, mapping)]
        new, count = rewrite_text(text, mapping, known)
        if count:
            rewrites.append(Rewrite(path, renamed.get(path, path), new, count))
    return rewrites, hazards, unreadable


def make_plan(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str]) -> Plan:
    """Works out everything an apply would do, changing nothing. Raises MappingError or UnsafeError."""
    vault = Path(vault)
    resuming = journal_pending(vault, mapping)
    notes = vault_lint.load_notes(vault, profile)
    problems = validate(vault, profile, mapping, notes, resuming)
    if problems:
        raise MappingError("\n".join(problems))
    moves = _moves(notes, mapping)
    rewrites, hazards, unreadable = _scan(vault, profile, mapping, moves)
    return Plan(vault, profile, mapping, resuming, moves, rewrites, hazards, unreadable)


def _rel(vault: Path, path: Path) -> str:
    return path.relative_to(vault).as_posix()


def display(vault: Path, path: Path) -> str:
    """A vault-relative path with forward slashes, or the absolute path for a file outside the vault."""
    try:
        return Path(path).resolve().relative_to(Path(vault).resolve()).as_posix()
    except ValueError:
        return str(path)


def _report(plan: Plan, applied: bool, notes: Sequence[str] = ()) -> Report:
    vault = plan.vault
    paths = [_rel(vault, r.final if applied else r.path) for r in plan.rewrites]
    return Report(renamed=len(plan.mapping), files=len(plan.rewrites),
                  references=sum(r.count for r in plan.rewrites), hazards=plan.hazards, paths=paths,
                  unreadable=[display(vault, p) for p in plan.unreadable],
                  moved=[(_rel(vault, m.source), _rel(vault, m.target)) for m in plan.moves],
                  resuming=plan.resuming, notes=list(notes))


def plan(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str]) -> Report:
    """Returns what an apply would do, changing nothing."""
    return _report(make_plan(vault, profile, mapping), False)


# ---- safety -----------------------------------------------------------------------------------

def _retry(action: Callable[[], object]) -> object:
    """Runs `action`, trying again on a PermissionError (a Windows sync client can hold a file briefly)."""
    for attempt in range(RETRIES):
        try:
            return action()
        except PermissionError:
            if attempt == RETRIES - 1:
                raise
            time.sleep(0.5 * (attempt + 1))
    return None


def write_atomic(path: Path, data: bytes) -> None:
    """Writes bytes to a temporary file beside `path`, then swaps it in, so a crash never leaves half a file."""
    path = Path(path)
    temp = path.with_name(path.name + TEMP_SUFFIX)
    temp.write_bytes(data)
    try:
        try:
            shutil.copymode(path, temp)
        except OSError:
            pass
        _retry(lambda: os.replace(temp, path))
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _git(cwd: Path, *args: str) -> Optional[bytes]:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def dirty_paths(vault: Path, paths: Iterable[Path]) -> Optional[List[Path]]:
    """Returns the paths with uncommitted changes (untracked counts), or None when git cannot say."""
    top = _git(vault, "rev-parse", "--show-toplevel")
    status = _git(vault, "status", "--porcelain", "-z", "--untracked-files=all", "--", ".")
    if not top or not top.strip() or status is None:
        return None
    root = Path(top.decode("utf-8", "replace").strip()).resolve()
    entries, dirty, i = status.decode("utf-8", "replace").split("\0"), set(), 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) > 3:
            dirty.add((root / entry[3:]).resolve())
            if entry[0] in "RC" or entry[1] in "RC":
                if i < len(entries) and entries[i]:
                    dirty.add((root / entries[i]).resolve())
                i += 1
    wanted = {Path(p).resolve() for p in paths}
    return sorted(p for p in wanted if any(d == p or p in d.parents or d in p.parents for d in dirty))


def check_clean(vault: Path, paths: Iterable[Path]) -> List[str]:
    """Raises UnsafeError naming each path with uncommitted changes. Returns a note when git could not be asked."""
    dirty = dirty_paths(vault, paths)
    if dirty is None:
        return ["the uncommitted-changes check was skipped: the vault is not in a git repository "
                "(or git could not be run)"]
    if dirty:
        listed = "\n".join(f"  {display(vault, p)}" for p in dirty)
        raise UnsafeError("uncommitted changes in files this rename would touch (commit or stash them, or pass "
                          f"--allow-dirty to rewrite them anyway):\n{listed}")
    return []


def journal_write(vault: Path, mapping: Dict[str, str], renames: List[List[str]]) -> None:
    (vault / JOURNAL).write_text(json.dumps({"mapping": mapping, "renames": renames}, indent=1),
                                 encoding="utf-8", newline="\n")


def apply(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str], allow_dirty: bool = False) -> Report:
    """Renames the notes, then rewrites the references. Everything is worked out in memory first.

    A crash leaves the journal; applying the same mapping again finishes the job.
    """
    vault = Path(vault)
    todo = make_plan(vault, profile, mapping)
    if todo.hazards and not todo.resuming:
        raise HazardError(todo.hazards)
    notes: List[str] = []
    if not todo.resuming and not allow_dirty:
        touched_paths = [p for m in todo.moves for p in (m.source, m.target)] + [r.path for r in todo.rewrites]
        notes = check_clean(vault, touched_paths)
    if not todo.resuming:
        journal_write(vault, mapping, [[_rel(vault, m.source), _rel(vault, m.target)] for m in todo.moves])
    for move in todo.moves:
        if move.todo and move.source.exists():
            _retry(lambda m=move: m.source.rename(m.target))
    for item in todo.rewrites:
        write_atomic(item.final, item.text.encode("utf-8"))
    (vault / JOURNAL).unlink(missing_ok=True)
    return _report(todo, True, notes)


# ---- output -----------------------------------------------------------------------------------

def record(path: Path, mapping: Dict[str, str], today: Optional[date] = None) -> None:
    """Writes the old-to-new map as a Markdown table."""
    rows = "\n".join(f"| {old} | {new} |" for old, new in sorted(mapping.items()))
    Path(path).write_text(f"# Note renames, {(today or date.today()).isoformat()}\n\n"
                          "Notes were renamed. A pointer to an old name resolves through this table.\n\n"
                          f"| Old name | New name |\n|---|---|\n{rows}\n", encoding="utf-8", newline="\n")


def touched(report: Report, vault: Path, inbox: Optional[str], record_path: Optional[Path] = None
            ) -> Tuple[List[str], List[str]]:
    """Returns (paths to stage, inbox captures left out) for `git add --pathspec-from-file`.

    An inbox capture is left out: it is uncommitted until a sweep files it, so staging it by name would
    commit a capture the rename only edited.
    """
    names = [p for pair in report.moved for p in pair] + report.paths
    if record_path is not None:
        try:
            names.append(Path(record_path).resolve().relative_to(Path(vault).resolve()).as_posix())
        except ValueError:
            pass
    unique = list(dict.fromkeys(names))
    in_inbox = (lambda n: inbox is not None and n.startswith(inbox + "/"))
    return [n for n in unique if not in_inbox(n)], [n for n in unique if in_inbox(n)]


def print_paths(report: Report, applied: bool, out: Callable[[str], None] = print) -> None:
    """Prints the exact paths changed (or that would be), and any file skipped as non-UTF-8."""
    names = [p for pair in report.moved for p in pair] + report.paths
    out(f"{'CHANGED PATHS' if applied else 'WOULD CHANGE'} (stage these by name; nothing is staged for you):")
    for name in dict.fromkeys(names):
        out(f"  {name}")
    for name in report.unreadable:
        out(f"  NOT UTF-8, NOT REWRITTEN (check by hand for old names): {name}")


def load_mapping(path: Path) -> Dict[str, str]:
    """Reads the mapping file; UnsafeError when it is not a JSON object of strings."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as error:
        raise UnsafeError(f"{path}: cannot read the mapping ({error.strerror or error})") from None
    except ValueError:
        raise UnsafeError(f"{path}: the mapping is not valid JSON (UTF-8)") from None
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise UnsafeError(f'{path}: the mapping must be a JSON object of names, {{"old name": "new name"}}')
    return data


def _print_result(report: Report, applied: bool, args: argparse.Namespace) -> None:
    head = "APPLIED" if applied else "DRY RUN"
    what = "notes renamed" if applied else "notes"
    print(f"{head}: {report.renamed} {what}, {report.references} references in {report.files} files")
    if args.record and not applied:
        print("  --record is only written with --apply; nothing was written")
    for note in report.notes:
        print(f"  NOTE: {note}")
    for path, hazard in report.hazards:
        print(f"  HAZARD (Markdown link {'now has' if applied else 'will gain'} spaces): {path}: {hazard}")
    print_paths(report, applied)


def _write_list(report: Report, args: argparse.Namespace, profile: vault_profile.Profile, applied: bool) -> None:
    listed, inbox = touched(report, args.vault, profile.zone_folder("inbox"), args.record if applied else None)
    args.list.write_text("\n".join(listed) + "\n", encoding="utf-8", newline="\n")
    verb = "written" if applied else "written for a dry run: nothing was changed, these paths would be"
    print(f"LIST: {len(listed)} paths {verb} to {args.list}")
    if inbox:
        print("  NOT LISTED, inbox captures the rename edited (stage them only after a sweep commits them): "
              + ", ".join(inbox))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("mapping", nargs="+", metavar="MAPPING.json | OLD NEW",
                        help='a JSON file of {"old name": "new name"}, or one old name and one new name, all without .md')
    parser.add_argument("--vault", type=Path, default=Path.cwd(), help="the vault folder (default: the current directory)")
    parser.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml, else the strict example)")
    parser.add_argument("--apply", action="store_true", help="rename and rewrite (the default is a dry run)")
    parser.add_argument("--dry-run", action="store_true", help="accepted for habit: a dry run is already the default")
    parser.add_argument("--allow-dirty", action="store_true", help="rewrite files even with uncommitted changes")
    parser.add_argument("--record", type=Path, help="write the old-to-new map here after a successful apply")
    parser.add_argument("--list", type=Path, help="write the vault-relative paths touched, for git add --pathspec-from-file")
    args = parser.parse_args(argv)
    if len(args.mapping) > 2:
        parser.error("give a mapping file, or one old name and one new name")
    if args.dry_run and args.apply:
        parser.error("--dry-run and --apply cannot be combined")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    if not args.vault.is_dir():
        print(f"rename: the vault folder {args.vault} does not exist", file=sys.stderr)
        return 2
    try:
        profile = vault_profile.load_profile(vault_profile.find_profile(args.vault, args.profile))
        mapping = load_mapping(Path(args.mapping[0])) if len(args.mapping) == 1 else {args.mapping[0]: args.mapping[1]}
        report = apply(args.vault, profile, mapping, args.allow_dirty) if args.apply else plan(args.vault, profile, mapping)
    except vault_profile.ProfileError as error:
        print(f"rename: {error}", file=sys.stderr)
        return 2
    except MappingError as problem:
        print("INVALID mapping, nothing was changed:")
        for line in str(problem).splitlines():
            print(f"  {line}")
        return 1
    except HazardError as refused:
        print("REFUSED, nothing was changed: these Markdown links would break (turn each into a [[link]] first):")
        for path, hazard in refused.hazards:
            print(f"  HAZARD: {path}: {hazard}")
        return 1
    except UnsafeError as error:
        print(f"rename: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"rename: stopped partway ({error}); run the same command again to finish", file=sys.stderr)
        return 2
    if args.apply and args.record:
        try:
            record(args.record, mapping)
        except OSError as error:
            print(f"rename: the notes were renamed but the record could not be written ({error})", file=sys.stderr)
            return 2
    _print_result(report, args.apply, args)
    if args.list:
        _write_list(report, args, profile, args.apply)
    return 1 if report.hazards and not args.apply and not report.resuming else 0


if __name__ == "__main__":
    sys.exit(main())
