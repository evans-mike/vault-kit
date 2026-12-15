"""Lints a vault against its profile: frontmatter, names, links, freshness, secrets.

    python tools/vault_lint.py [--vault PATH] [--profile FILE] [--staged] [--today YYYY-MM-DD]

Read-only. It prints `ERROR <path>: <message>` and `WARN <path>: <message>` lines, errors first, each
group sorted by path, then `lint: N notes, E errors, W warnings`. Exit 1 when there is any error and 0
otherwise, so a warning never fails a commit. Exit 2 means the lint could not run (bad profile, no
vault, git failed), with the reason on stderr.

- The vault defaults to the current directory. The profile defaults to `<vault>/.vault-kit.yml`, else
  the strict example in `profiles/`. The profile decides which folders are zones and what a note needs.
- `--staged` lints what git has staged (the index, exported to a temporary folder), not the working
  tree, so a broken staged note still blocks a commit after the working copy is fixed.
- Inbox captures are drafts: a content problem in one is a warning, not an error. A secret, a duplicate
  name or an unreadable file is an error everywhere.
- A finding never repeats a secret it matched; it names the rule and the line.

Other tools read notes through `load_notes(root, profile)`, which returns `Note` objects.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Dict, Iterator, List, NamedTuple, Optional, Set, Tuple, Union

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_profile  # noqa: E402
import vault_sensitive  # noqa: E402
from leak_scan import find_allow  # noqa: E402

ERROR, WARN = "ERROR", "WARN"
NOTE_TYPES = ("note", "meeting", "source")
ZONE_TYPES = {"notes": NOTE_TYPES, "someday": NOTE_TYPES, "topics": ("topic",),
              "systems": ("system",), "sop": ("sop",)}
FILING_ZONES = tuple(ZONE_TYPES)
LIST_FIELDS = ("keys", "topics", "related", "repos")
SINGLE_FIELDS = ("type", "summary", "created", "verified", "fact_checked", "review_on")
DATE_FIELDS = ("created", "verified", "fact_checked", "review_on")
FRESHNESS_DAYS = {"source": 90, "system": 180, "sop": 180}
FACT_CHECK_DAYS = 180
SUMMARY_MAX = 200
NAME_MAX_CHARS = 45
NAME_MAX_WORDS = 8
NAME_ILLEGAL = re.compile(r'[:/\\?*"<>|#\[\],.^]')
DATE_PREFIX = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
ROOT_OK = {"readme.md", "agents.md", "claude.md"}
FILE_EMBED = re.compile(
    r"\.(?:png|jpe?g|gif|svg|webp|bmp|pdf|mp[34]|m4a|wav|mov|webm|ogg|csv|xlsx?|docx?|pptx?|json|txt|zip"
    r"|excalidraw|drawio|canvas|base)$", re.I)
KEY_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]*")
YAML_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r",
                "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85", "_": "\xa0", "L": " ",
                "P": " "}
HEX_ESCAPES = {"x": 2, "u": 4, "U": 8}
SHOWN_MAX = 60


class Finding(NamedTuple):
    """One lint result: a level (ERROR or WARN), a vault-relative path and a message."""

    level: str
    rel: str
    message: str

    def line(self) -> str:
        return f"{self.level} {self.rel}: {self.message}"


@dataclass
class Note:
    """One note as the lint (and later tools) read it.

    `meta` maps each frontmatter key to a string or a list of strings; `body` is the text after the
    frontmatter, `text` the whole decoded file (BOM removed, newlines normalized to `\\n`).
    `problem` is set when the frontmatter cannot even be split off, `issues` holds parse complaints,
    `quoted` the keys whose value was written in quotes, and `decode_error` is set when the file is
    not valid UTF-8 (the text then holds replacement characters).
    """

    path: Path
    rel: str
    zone: str
    stem: str
    meta: Dict[str, Union[str, List[str]]]
    body: str
    text: str
    has_frontmatter: bool = False
    problem: Optional[str] = None
    issues: List[str] = field(default_factory=list)
    quoted: Set[str] = field(default_factory=set)
    decode_error: Optional[str] = None
    body_line: int = 1

    @property
    def kind(self) -> str:
        """The note's `type`, or an empty string when it has none or holds a list."""
        value = self.meta.get("type")
        return value if isinstance(value, str) else ""


@dataclass
class LintResult:
    findings: List[Finding]
    notes: List[Note]

    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.level == ERROR]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.level == WARN]


# ---- reading frontmatter ----------------------------------------------------------------------

def _hex_value(digits: str, width: int) -> str:
    """Returns the character a `\\xNN`, `\\uNNNN` or `\\UNNNNNNNN` escape names, or "" when it is malformed."""
    if len(digits) != width or not re.fullmatch(r"[0-9A-Fa-f]+", digits):
        return ""
    try:
        return chr(int(digits, 16)) or "\0"
    except ValueError:
        return ""


def _scan_quoted(text: str, start: int) -> Tuple[str, Optional[int], Optional[str]]:
    """Reads a quoted scalar at `start`: (value, index after the closing quote or None, escape problem)."""
    quote, out, problem, i, n = text[start], [], None, start + 1, len(text)
    while i < n:
        ch = text[i]
        if quote == '"' and ch == "\\":
            if i + 1 >= n:
                return "".join(out), None, problem
            code = text[i + 1]
            width = HEX_ESCAPES.get(code, 0)
            char = _hex_value(text[i + 2:i + 2 + width], width) if width else YAML_ESCAPES.get(code, "")
            used = 2 + width
            if not char:
                problem = problem or "has a backslash that YAML rejects in double quotes (write two backslashes)"
                char, used = code, 2
            out.append(char)
            i += used
        elif ch == quote:
            if quote == "'" and text[i + 1:i + 2] == "'":
                out.append("'")
                i += 2
            else:
                return "".join(out), i + 1, problem
        else:
            out.append(ch)
            i += 1
    return "".join(out), None, problem


def _only_comment(rest: str) -> bool:
    """Says whether what follows a closed value is nothing, or a comment set off by a space."""
    return not rest.strip() or (rest[0] in " \t" and rest.lstrip().startswith("#"))


def _skip_space(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t":
        i += 1
    return i


UNCLOSED_QUOTE = "has an opening quote with no closing quote on its line (YAML rejects it)"
UNCLOSED_LIST = "has a `[` list that is not closed with `]` on its line (YAML reads it differently)"


def _parse_flow_list(text: str) -> Tuple[List[str], Optional[str]]:
    """Reads `[a, "b c"] # comment` into (items, problem)."""
    items: List[str] = []
    i, n = 1, len(text)
    while True:
        i = _skip_space(text, i)
        if i >= n:
            return items, UNCLOSED_LIST
        if text[i] == "]":
            i += 1
            break
        if text[i] in "\"'":
            value, end, problem = _scan_quoted(text, i)
            if end is None:
                return items, UNCLOSED_QUOTE
            if problem:
                return items, problem
            items.append(value)
            i = end
        else:
            j = i
            while j < n and text[j] not in ",]":
                j += 1
            item = text[i:j].strip()
            if j >= n:
                return items, UNCLOSED_LIST
            if not item:
                return items, "has an empty list item (YAML rejects it)"
            if "[" in item or "{" in item or "}" in item:
                return items, "holds a nested list: write bare names like `[a, b]`, no brackets inside"
            if re.search(r"[ \t]#", item):
                return items, "has a comment inside the list, which hides its closing `]`"
            if ": " in item or item.endswith(":") or item[0] in "%@`&*!|>#:" or item.startswith(("- ", "? ")):
                return items, "has a list item that YAML reads as syntax (a colon, or a leading symbol): quote the item"
            items.append(item)
            i = j
        i = _skip_space(text, i)
        if i < n and text[i] == ",":
            i += 1
        elif i < n and text[i] != "]":
            return items, "has text after a quoted list item (YAML rejects it)"
    if not _only_comment(text[i:]):
        return items, "has text after the closing `]` (YAML rejects it)"
    return items, None


def _parse_value(text: str) -> Tuple[Union[str, List[str]], Optional[str]]:
    """Reads the text after `key:` into (value, problem), where a problem says YAML would disagree."""
    if not text or text[0] == "#":
        return "", None
    first = text[0]
    if first in "\"'":
        value, end, problem = _scan_quoted(text, 0)
        if end is None:
            return value, UNCLOSED_QUOTE
        if not _only_comment(text[end:]):
            return value, "has text after its closing quote (YAML rejects it)"
        return value, problem
    if first == "[":
        return _parse_flow_list(text)
    match = re.search(r"[ \t]#", text)
    plain = (text[:match.start()] if match else text).rstrip()
    if first in "{@`%*&!|>,]}" or plain.startswith(("- ", "? ")) or plain in ("-", "?"):
        return plain, f"starts with `{first}`, which YAML reads as syntax: quote the value"
    if ": " in plain or ":\t" in plain or plain.endswith(":"):
        return plain, "has an unquoted colon and space (YAML reads it as a nested mapping): quote the value"
    return plain, None


def parse_frontmatter(lines: List[str], first_line: int = 2):
    """Reads frontmatter lines into (meta, issues, quoted keys).

    Accepts `key: value`, inline lists and block lists (`- item`, as Obsidian writes them). A repeated
    key, a value YAML would read differently, an indented continuation line and a line that is not
    `key: value` are issues; the first value of a repeated key is kept.
    """
    meta: Dict[str, Union[str, List[str]]] = {}
    issues: List[str] = []
    quoted: Set[str] = set()
    seen: Dict[str, int] = {}
    list_key: Optional[str] = None
    list_indent: Optional[int] = None
    last_key: Optional[str] = None
    for offset, raw in enumerate(lines):
        number = first_line + offset
        text = raw.rstrip()
        if not text.strip() or text.lstrip().startswith("#"):
            continue
        indent = text[:len(text) - len(text.lstrip(" \t"))]
        if "\t" in indent:
            issues.append(f"line {number}: indented with a tab (YAML rejects it)")
            continue
        body = text.lstrip(" ")
        if body == "-" or body.startswith(("- ", "-\t")):
            if list_key is None:
                issues.append(f"line {number}: a list item with no key above it")
                continue
            if list_indent not in (None, len(indent)):
                issues.append(f"line {number}: the items of `{list_key}` are indented differently (YAML rejects it)")
            list_indent = len(indent)
            value, problem = _parse_value(body[1:].strip())
            if problem:
                issues.append(f"line {number}: a list item under `{list_key}` {problem}")
            elif isinstance(value, list):
                issues.append(f"line {number}: a list item under `{list_key}` is itself a list: "
                              "write bare names, no brackets inside")
            elif value != "":
                if meta[list_key] == "":
                    meta[list_key] = []
                meta[list_key].append(value)  # type: ignore[union-attr]
            continue
        if indent:
            where = f"`{last_key}`" if last_key else "a key"
            issues.append(f"line {number}: {where} continues on this indented line: a value is one line, "
                          "and only a list may be nested")
            continue
        colon = body.find(":")
        key = body[:colon].strip() if colon >= 0 else ""
        if colon < 0 or not KEY_NAME.fullmatch(key) or (colon + 1 < len(body) and body[colon + 1] not in " \t"):
            issues.append(f"line {number}: not a `key: value` line")
            list_key = None
            continue
        value_text = body[colon + 1:].strip()
        value, problem = _parse_value(value_text)
        if problem:
            issues.append(f"line {number}: `{key}` {problem}")
        if key in seen:
            issues.append(f"line {number}: duplicate key `{key}` (first on line {seen[key]})")
            list_key = None
            continue
        seen[key] = number
        meta[key] = value
        if value_text[:1] in ("\"", "'"):
            quoted.add(key)
        list_key, list_indent = (key if value == "" and not problem else None), None
        last_key = key
    return meta, issues, quoted


def _split(text: str):
    """Splits a file into (has frontmatter, frontmatter lines, body, body's first line number, problem)."""
    lines = text.split("\n")
    if lines[0].rstrip() != "---":
        return False, [], text, 1, None
    for index in range(1, len(lines)):
        if lines[index].rstrip() == "---":
            return True, lines[1:index], "\n".join(lines[index + 1:]), index + 2, None
    return True, [], text, 1, "frontmatter is not closed (no second `---` line)"


def _read_text(path: Path) -> Tuple[str, Optional[str]]:
    """Returns (text, decode problem). The text never holds a BOM or a carriage return."""
    try:
        data = path.read_bytes()
    except OSError as error:
        return "", f"file cannot be read ({error.strerror or error})"
    problem = None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        text = data.decode("utf-8", errors="replace")
        problem = f"file is not valid UTF-8 (first bad byte at offset {error.start}): re-save it as UTF-8"
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n"), problem


def parse_note(root: Path, path: Path, zone: str) -> Note:
    """Reads one file into a Note."""
    text, decode_error = _read_text(path)
    has, lines, body, body_line, problem = _split(text)
    meta, issues, quoted = parse_frontmatter(lines) if has and not problem else ({}, [], set())
    return Note(path=path, rel=path.relative_to(root).as_posix(), zone=zone, stem=path.name[:-3], meta=meta,
                body=body, text=text, has_frontmatter=has and not problem, problem=problem, issues=issues,
                quoted=quoted, decode_error=decode_error, body_line=body_line)


# ---- finding the notes ------------------------------------------------------------------------

def _entries(folder: Path):
    try:
        return sorted(folder.iterdir(), key=lambda p: p.name)
    except OSError:
        return []


def _skipped(name: str) -> bool:
    return name.startswith((".", "_"))


def _markdown_files(folder: Path) -> Iterator[Path]:
    """Yields the notes of a zone: its own files, then those one folder down, in name order."""
    subfolders = []
    for entry in _entries(folder):
        if _skipped(entry.name):
            continue
        if entry.is_dir():
            subfolders.append(entry)
        elif entry.name.lower().endswith(".md") and entry.is_file():
            yield entry
    for sub in subfolders:
        for entry in _entries(sub):
            if not _skipped(entry.name) and entry.name.lower().endswith(".md") and entry.is_file():
                yield entry


def load_notes(root: Path, profile: "vault_profile.Profile") -> List[Note]:
    """Reads every note in the profile's zones, sorted by path.

    A zone folder holds notes directly and in single-level subfolders. Folders that start with `.` or
    `_`, deeper folders, the guidance zone (linted by `vault_guidance.py`) and files that are not Markdown are left
    out. Note `zone` is the zone role (`notes`), not the folder name.
    """
    root = Path(root)
    notes = []
    for role, folder in profile.enabled_zones().items():
        if role == "guidance" or not (root / folder).is_dir():
            continue
        notes.extend(parse_note(root, path, role) for path in _markdown_files(root / folder))
    return sorted(notes, key=lambda note: note.rel)


def guidance_stems(root: Path, profile: "vault_profile.Profile") -> Dict[str, str]:
    """Returns {stem: path} for guidance documents, so links to them resolve. They are not linted."""
    folder = profile.zone_folder("guidance")
    found: Dict[str, str] = {}
    if not folder or not (Path(root) / folder).is_dir():
        return found
    base = Path(root) / folder
    for entry in _entries(base):
        if _skipped(entry.name):
            continue
        if entry.is_file() and entry.name.lower().endswith(".md"):
            found[entry.name[:-3]] = f"{folder}/{entry.name}"
        elif entry.is_dir() and (entry / f"{entry.name}.md").is_file():
            found[entry.name] = f"{folder}/{entry.name}/{entry.name}.md"
    return found


def structure_findings(root: Path, profile: "vault_profile.Profile") -> List[Finding]:
    """Findings about the vault's shape rather than one note: stray root files, deep folders, skipped zones."""
    root = Path(root)
    out: List[Finding] = []
    if profile.warn_root_files:
        for entry in _entries(root):
            lowered = entry.name.lower()
            if (lowered.endswith(".md") and entry.is_file() and not lowered.startswith("index")
                    and lowered not in ROOT_OK and not _skipped(entry.name)):
                out.append(Finding(WARN, entry.name, "a Markdown file in the vault root is not linted: file it in a zone"))
    for role, folder in profile.enabled_zones().items():
        base = root / folder
        if role == "guidance":
            out.append(Finding(WARN, folder, "the guidance zone is linted by `vault_guidance.py`, not here: "
                                             "its documents are skipped (their names still resolve links)"))
            continue
        for sub in (e for e in _entries(base) if e.is_dir() and not _skipped(e.name)):
            for deep in (e for e in _entries(sub) if e.is_dir() and not _skipped(e.name)):
                out.append(Finding(WARN, f"{folder}/{sub.name}/{deep.name}",
                                   "a folder nested more than one level inside a zone is not scanned"))
    if profile.layout == "hubs":
        out.append(Finding(WARN, vault_profile.PROFILE_FILE,
                           "layout `hubs` is not linted yet (`up:` links are not checked): zones are read as folders"))
    return out


# ---- links ------------------------------------------------------------------------------------

def _fence(line: str) -> Optional[Tuple[str, int]]:
    """Returns (character, length) when the line opens a code fence."""
    stripped = line.lstrip(" \t")
    if stripped[:3] in ("```", "~~~"):
        length = len(stripped) - len(stripped.lstrip(stripped[0]))
        if stripped[0] == "`" and "`" in stripped[length:]:
            return None
        return stripped[0], length
    return None


def _strip_inline_code(line: str) -> str:
    """Removes `code spans` from a line: a run of backticks closes at the next run of the same length."""
    if "`" not in line:
        return line
    runs = [(m.start(), m.end()) for m in re.finditer(r"`+", line)]
    following: List[Optional[int]] = [None] * len(runs)
    last: Dict[int, int] = {}
    for index in range(len(runs) - 1, -1, -1):
        length = runs[index][1] - runs[index][0]
        following[index] = last.get(length)
        last[length] = index
    pieces, position, index = [], 0, 0
    while index < len(runs):
        close = following[index]
        if close is None:
            index += 1
            continue
        pieces.append(line[position:runs[index][0]])
        position = runs[close][1]
        index = close + 1
    pieces.append(line[position:])
    return "".join(pieces)


def _line_links(line: str) -> List[Tuple[str, bool]]:
    """Returns (raw target, is an embed) for each `[[...]]` on a line, in one pass over the line."""
    found: List[Tuple[str, bool]] = []
    i, n, close = 0, len(line), -2
    while True:
        i = line.find("[[", i)
        if i < 0:
            return found
        if close < i + 2:
            close = line.find("]", i + 2)
            if close < 0:
                return found
        if line[close + 1:close + 2] == "]" and close > i + 2:
            found.append((line[i + 2:close].rsplit("[[", 1)[-1], i > 0 and line[i - 1] == "!"))
            i = close + 2
        else:
            i += 1


def link_targets(body: str) -> List[Tuple[str, bool]]:
    """Returns (stem, is an embed) for each note link in a body, ignoring code and file embeds.

    Handles `[[stem]]`, `[[stem|alias]]`, `[[stem#Heading]]`, `[[stem^block]]`, an optional `.md` and
    `![[stem]]` embeds. Fenced blocks and inline code are skipped; so are targets that name a file
    such as an image or a PDF. Work is linear in the length of the text.
    """
    found: List[Tuple[str, bool]] = []
    fence: Optional[Tuple[str, int]] = None
    for line in body.split("\n"):
        if fence:
            stripped = line.strip()
            if len(stripped) >= fence[1] and not stripped.strip(fence[0]):
                fence = None
            continue
        opened = _fence(line)
        if opened:
            fence = opened
            continue
        if "[[" not in line:
            continue
        for raw, embed in _line_links(_strip_inline_code(line)):
            target = re.split(r"\\?\||#|\^", raw, maxsplit=1)[0].strip().rsplit("/", 1)[-1].strip()
            if target.lower().endswith(".md"):
                target = target[:-3]
            if target and not FILE_EMBED.search(target):
                found.append((target, embed))
    return found


# ---- the checks -------------------------------------------------------------------------------

@dataclass
class Context:
    profile: "vault_profile.Profile"
    today: date
    stems: Dict[str, str]
    allow: Tuple[Set[str], Set[str]]
    known_types: Tuple[str, ...]
    lowered: Dict[str, str] = field(default_factory=dict)

    def folder(self, zone: str) -> str:
        return self.profile.zones.get(zone) or zone


def valid_date(value: str) -> bool:
    """Says whether text is a real date written YYYY-MM-DD."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def load_allow(root: Path, profile: "vault_profile.Profile") -> Tuple[Set[str], Set[str]]:
    """Returns the email allow list: the kit's allow file, plus the profile's `allowlist` file if it names one."""
    exact, domains = vault_sensitive.load_allow(find_allow())
    if profile.allowlist:
        more_exact, more_domains = vault_sensitive.load_allow(Path(root) / profile.allowlist)
        exact, domains = exact | more_exact, domains | more_domains
    return exact, domains


def _shown(text: str, ctx: Context) -> str:
    """Returns user text safe to put in a message: cut short, and hidden if it looks like a secret."""
    if vault_sensitive.scan(text[:500], ctx.allow):
        return "<hidden>"
    return text if len(text) <= SHOWN_MAX else text[:SHOWN_MAX - 3] + "..."


def known_types(profile: "vault_profile.Profile") -> Tuple[str, ...]:
    """Returns the note types the profile's filing zones take, in a fixed order."""
    found: List[str] = []
    for role in FILING_ZONES:
        if profile.zone_folder(role):
            found.extend(kind for kind in ZONE_TYPES[role] if kind not in found)
    return tuple(found)


def _zone_types(zone: str, ctx: Context) -> Tuple[str, ...]:
    return ctx.known_types if zone in ("inbox", "archive") else ZONE_TYPES[zone]


def _check_frontmatter(note: Note, ctx: Context, level: str) -> List[Finding]:
    out: List[Finding] = []

    def add(message: str, at: str = level) -> None:
        out.append(Finding(at, note.rel, message))

    if note.problem:
        add(note.problem)
        return out
    if not note.has_frontmatter:
        add("no frontmatter")
        return out
    for issue in note.issues:
        add(f"frontmatter {issue}")
    meta = note.meta
    for key in sorted(set(SINGLE_FIELDS) | (set(ctx.profile.required) - set(LIST_FIELDS))):
        if isinstance(meta.get(key), list):
            add(f"`{key}` must be a single value, not a list")

    def text(key: str) -> str:
        value = meta.get(key)
        return value if isinstance(value, str) else ""

    for key in ctx.profile.required:
        if meta.get(key) in (None, "", []):
            add(f"missing `{key}`")
    kind = text("type")
    if kind and kind not in ctx.known_types:
        add(f"type `{_shown(kind, ctx)}` is not a note type this profile uses (known: {', '.join(ctx.known_types)})")
    elif kind and kind not in _zone_types(note.zone, ctx):
        add(f"type `{kind}` does not belong in `{ctx.folder(note.zone)}/`")
    for key in DATE_FIELDS:
        if text(key) and not valid_date(text(key)):
            add(f"`{key}` is not a YYYY-MM-DD date")
    summary = text("summary")
    if len(summary) > SUMMARY_MAX:
        add(f"`summary` is longer than {SUMMARY_MAX} characters ({len(summary)})")
    if "\n" in summary:
        add("`summary` must be one line")
    if '"' in summary and "summary" not in note.quoted:
        add("`summary` has a double quote outside quotes: leave it out, or wrap the whole value in quotes")
    for key in LIST_FIELDS:
        if isinstance(meta.get(key), str) and meta[key]:
            add(f"`{key}` must be a list like `[a, b]`")
    related = meta.get("related")
    for entry in dict.fromkeys(related if isinstance(related, list) else []):
        if entry not in ctx.stems:
            add(f"related `{_shown(entry, ctx)}` matches no note")
    return out


def _check_links(note: Note, ctx: Context, level: str) -> List[Finding]:
    out = []
    for target, embed in dict.fromkeys(link_targets(note.body)):
        if target in ctx.stems:
            continue
        what = f"embed ![[{_shown(target, ctx)}]]" if embed else f"link [[{_shown(target, ctx)}]]"
        hint = ""
        if target.lower() in ctx.lowered:
            hint = f" (a note named `{ctx.lowered[target.lower()]}` exists: names are case-sensitive in links)"
        out.append(Finding(level, note.rel, f"{what} matches no note{hint}"))
    return out


def _check_freshness(note: Note, ctx: Context) -> List[Finding]:
    """Warnings about stale or misplaced `verified` and `fact_checked` dates; never errors."""
    out: List[Finding] = []
    if not note.has_frontmatter or note.zone == "archive":
        return out
    kind, meta = note.kind, note.meta
    verified, checked = meta.get("verified"), meta.get("fact_checked")
    if isinstance(verified, str) and verified:
        if kind not in FRESHNESS_DAYS:
            out.append(Finding(WARN, note.rel, "`verified` is only for source, system and sop notes"))
        elif valid_date(verified):
            age = (ctx.today - date.fromisoformat(verified)).days
            if age > FRESHNESS_DAYS[kind]:
                out.append(Finding(WARN, note.rel, f"`verified` is {age} days old: a {kind} is checked every "
                                                   f"{FRESHNESS_DAYS[kind]} days"))
    if isinstance(checked, str) and checked:
        if not ctx.profile.fact_check:
            out.append(Finding(WARN, note.rel, "`fact_checked` is set, but this profile does not use the fact check"))
        elif valid_date(checked):
            age = (ctx.today - date.fromisoformat(checked)).days
            if age > FACT_CHECK_DAYS:
                out.append(Finding(WARN, note.rel, f"`fact_checked` is {age} days old: re-check it "
                                                   f"(older than {FACT_CHECK_DAYS} days)"))
    return out


def name_problems(stem: str, profile: "vault_profile.Profile", zone: str) -> List[Tuple[str, str]]:
    """Returns (level, message) pairs for a filed note's name. The inbox keeps its working names.

    The level is ERROR or WARN. The lint and the rename tool share this rule.
    """
    if zone == "inbox":
        return []
    out: List[Tuple[str, str]] = []
    illegal = sorted(set(NAME_ILLEGAL.findall(stem)))
    if illegal:
        out.append((ERROR, f"name has {' '.join('`' + c + '`' for c in illegal)}, "
                           "which breaks a filename, link or list"))
    if stem != stem.strip() or "  " in stem:
        out.append((ERROR, "name has a doubled, leading or trailing space"))
    title = stem.strip()
    if DATE_PREFIX.match(stem):
        if profile.names != "date-title":
            out.append((ERROR, "name starts with a date: drop it, or set `names: date-title` in the profile"))
            return out
        if not valid_date(stem[:10]):
            out.append((ERROR, "the date at the start of the name is not a real date"))
        if stem[10:11] != " ":
            out.append((ERROR, "a dated name is `YYYY-MM-DD Title`: put a space after the date"))
            return out
        title = stem[11:].strip()
    if not title or not (title[0].isupper() or title[0].isdigit()):
        out.append((ERROR, "name is not a plain Title Case title, such as `Policy Breakdown`"))
    if len(title) > NAME_MAX_CHARS:
        out.append((WARN, f"name is longer than about {NAME_MAX_CHARS} characters"))
    if len(title.split()) > NAME_MAX_WORDS:
        out.append((WARN, f"name has more than {NAME_MAX_WORDS} words"))
    return out


def _check_name(note: Note, ctx: Context) -> List[Finding]:
    """Findings on a filed note's name. The inbox keeps its working names."""
    return [Finding(level, note.rel, message) for level, message in name_problems(note.stem, ctx.profile, note.zone)]


def _check_unique(notes: List[Note], external: Dict[str, str]) -> List[Finding]:
    """Findings for a stem used twice, ignoring case. The later path in name order is the one reported."""
    owners = {stem.lower(): rel for stem, rel in external.items()}
    out = []
    for note in notes:
        key = note.stem.lower()
        if key in owners:
            out.append(Finding(ERROR, note.rel, f"name `{note.stem}` is also used by {owners[key]}"))
        else:
            owners[key] = note.rel
    return out


def _check_secrets(note: Note, ctx: Context) -> List[Finding]:
    """Findings for credentials and personal data anywhere in the file, frontmatter included.

    Two hits of one rule on one line give identical findings, which `lint_vault` collapses.
    """
    return [Finding(ERROR, note.rel, f"line {hit.line}: {vault_sensitive.RULE_NAMES[hit.rule]} (rule `{hit.rule}`)")
            for hit in vault_sensitive.scan(note.text, ctx.allow)]


def lint_note(note: Note, ctx: Context) -> List[Finding]:
    """Returns every finding for one note except stem clashes, which need the whole vault."""
    level = WARN if note.zone == "inbox" else ERROR
    out = _check_secrets(note, ctx) + _check_name(note, ctx)
    if note.decode_error:
        return out + [Finding(ERROR, note.rel, note.decode_error)]
    out += _check_frontmatter(note, ctx, level)
    if not note.problem:
        out += _check_links(note, ctx, level)
        out += _check_freshness(note, ctx)
    return out


def _order(finding: Finding) -> Tuple[int, str, str]:
    return (0 if finding.level == ERROR else 1, finding.rel, finding.message)


def lint_vault(root: Path, profile: "vault_profile.Profile", today: Optional[date] = None,
               allow: Optional[Tuple[Set[str], Set[str]]] = None,
               notes: Optional[List[Note]] = None) -> LintResult:
    """Lints the vault at `root` and returns the sorted findings and the notes read.

    Args:
        root: The vault folder.
        profile: A validated profile.
        today: The date freshness is measured from; defaults to today.
        allow: The email allow list; defaults to the kit's allow file plus the profile's.
        notes: Notes already read by `load_notes`, to avoid reading them twice.
    """
    root = Path(root)
    notes = load_notes(root, profile) if notes is None else notes
    external = guidance_stems(root, profile)
    stems = {**external, **{note.stem: note.rel for note in notes}}
    ctx = Context(profile, today or date.today(), stems, load_allow(root, profile) if allow is None else allow,
                  known_types(profile), {stem.lower(): stem for stem in stems})
    findings = structure_findings(root, profile) + _check_unique(notes, external)
    for note in notes:
        findings += lint_note(note, ctx)
    return LintResult(sorted(set(findings), key=_order), notes)


# ---- command line -----------------------------------------------------------------------------

class StagedError(RuntimeError):
    """The staged files could not be exported."""


def _git(vault: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(vault), *args], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise StagedError(str(error)) from None
    if done.returncode != 0:
        raise StagedError(done.stderr.decode("utf-8", errors="replace").strip() or "git failed")
    return done.stdout.decode("utf-8", errors="replace")


def export_index(vault: Path, target: Path) -> Path:
    """Writes the index (what a commit would record) under `target`; returns the vault's folder inside it.

    The vault may be a subfolder of a larger repository, so the folder's path inside the repository is
    appended to the export folder.
    """
    prefix = _git(vault, "rev-parse", "--show-prefix").strip()
    _git(vault, "checkout-index", "-a", "-f", f"--prefix={Path(target).as_posix()}/")
    return Path(target) / prefix if prefix else Path(target)


def iso_date(text: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a YYYY-MM-DD date")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a real date") from None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--vault", type=Path, default=None, help="the vault folder (default: resolved from cwd, VAULT_KIT_VAULT, or ~/.config/vault-kit/config.yml)")
    parser.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml, else the strict example)")
    parser.add_argument("--staged", action="store_true", help="lint the staged files (the git index), not the working tree")
    parser.add_argument("--today", type=iso_date, help="measure freshness from this date (default: today)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    try:
        vault = vault_profile.resolve_vault(args.vault)
    except vault_profile.ProfileError as error:
        print(f"lint: {error}", file=sys.stderr)
        return 2
    if not vault.is_dir():
        print(f"lint: the vault folder {vault} does not exist", file=sys.stderr)
        return 2
    try:
        profile = vault_profile.load_profile(vault_profile.find_profile(vault, args.profile))
        if args.staged:
            with tempfile.TemporaryDirectory() as scratch:
                result = lint_vault(export_index(vault, Path(scratch)), profile, args.today)
        else:
            result = lint_vault(vault, profile, args.today)
    except vault_profile.ProfileError as error:
        print(f"lint: {error}", file=sys.stderr)
        return 2
    except StagedError as error:
        print(f"lint: could not read the staged files: {error}", file=sys.stderr)
        return 2
    for finding in result.findings:
        print(finding.line())
    print(f"lint: {len(result.notes)} notes, {len(result.errors)} errors, {len(result.warnings)} warnings")
    return 1 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())
