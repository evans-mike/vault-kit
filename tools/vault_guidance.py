"""Lints the guidance zone: formal documents kept one folder each (proposal, design, ADR, assessment, reference, review).

    python tools/vault_guidance.py [--vault PATH] [--profile FILE] [--staged] [--today YYYY-MM-DD]

Read-only. It prints `ERROR <path>: <message>` and `WARN <path>: <message>` lines, errors first, then
`guidance: N documents, E errors, W warnings; next ADR number ADR-NNN`. Exit 1 when there is any error and 0
otherwise, so a warning never fails. Exit 2 means it could not run (bad profile, no vault, git failed).

- It is active only when the profile turns the `guidance` zone on (`zones: guidance: guidance`). Otherwise it
  prints one line saying so and exits 0.
- It is NOT part of the pre-commit gate: the gate stays the note lint (`vault_lint.py`). Run this tool by hand, or
  from a skill, after writing a document. See docs/guidance.md.
- `--staged` lints what git has staged (the index), the way `vault_lint.py --staged` does.

What it checks, per document (the contract is docs/guidance.md):

- Layout: one folder per document, the file named for the folder, no loose Markdown in the zone, no `README.md` or
  `index.md`, no notes inside a document folder; the name follows the vault's name rule (`vault_lint.name_problems`)
  and is unique across the vault.
- Header: required frontmatter fields, a known `type` and `status`, a quoted `version`, real dates, `approver` and
  `approved` once approved, a one-line `summary` under 200 characters, `related` entries that resolve.
- Frontmatter and the field table under the H1 agree on every shared field, and `updated` is the date of the
  newest revision-history row, which is the last section.
- ADRs: `number` is `ADR-NNN` and unique; gaps are a warning; `supersedes` and `superseded_by` resolve, agree with
  each other and with `status`, and never form a loop.
- References: an approved standard has `review_by`; one past its date is a warning.
- Warnings only: a `fact_checked` date that is old or older than the last revision, a missing `summary` on a draft,
  a missing Why this document or Executive writeup section.
- Secrets and personal data anywhere in the file, found by the shared scanner (`vault_sensitive.py`).

Other tools read documents through `load_documents(root, profile)`, which returns `Document` objects.
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_lint  # noqa: E402
import vault_profile  # noqa: E402
import vault_sensitive  # noqa: E402
from vault_lint import ERROR, WARN, Finding, Note  # noqa: E402

TYPES = {
    "proposal": "Proposal",
    "design": "Solution design",
    "adr": "Decision record",
    "assessment": "Assessment",
    "reference": "Reference / standard",
    "review": "Architecture review",
}
STATUSES = ("draft", "review", "approved", "superseded", "withdrawn")
REQUIRED = ("title", "type", "status", "version", "created", "updated", "author")
DATE_FIELDS = ("created", "updated", "approved", "review_by", "fact_checked")
LIST_FIELDS = ("partners", "related", "supersedes", "superseded_by", "tags")
SINGLE_FIELDS = ("title", "summary", "type", "status", "version", "created", "updated", "author", "approver",
                 "approved", "number", "review_by", "fact_checked")
# frontmatter key -> field-table label, for the scalar fields both places must agree on
TABLE_SCALARS = {"status": "Status", "version": "Version", "created": "Created", "updated": "Last revised",
                 "author": "Author", "approver": "Approver", "approved": "Approved", "review_by": "Review by",
                 "number": "Number"}
TABLE_LISTS = {"partners": "Partners", "related": "Related", "supersedes": "Supersedes",
               "superseded_by": "Superseded by"}
CORE_ROWS = ("Type", "Status", "Version", "Created", "Last revised", "Author")
FORBIDDEN_NAMES = ("readme", "index")
FACT_CHECK_DAYS = 180
SUMMARY_MAX = 200
ADR_NUMBER = re.compile(r"ADR-([0-9]{3,})")
VERSION = re.compile(r"[0-9]+\.[0-9]+")
PLACEHOLDER = re.compile(r"\{\{[^}\n]*\}\}")
BLANK = re.compile(r"_TBD")
HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
HISTORY = "Revision history"


@dataclass
class Document:
    """One guidance document as the lint reads it: its folder name, its file, and the parsed note."""

    folder: str
    rel: str
    note: Optional[Note]
    path: Optional[Path] = None

    @property
    def meta(self):
        return self.note.meta if self.note else {}


@dataclass
class GuidanceResult:
    findings: List[Finding]
    documents: List[Document]
    next_adr: int = 1
    active: bool = True

    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.level == ERROR]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.level == WARN]


# ---- finding the documents --------------------------------------------------------------------

def guidance_folder(profile: "vault_profile.Profile") -> Optional[str]:
    """The folder the profile maps the guidance zone to, or None when the zone is off."""
    return profile.zone_folder("guidance")


def _entries(folder: Path):
    return vault_lint._entries(folder)


def _skipped(name: str) -> bool:
    return vault_lint._skipped(name)


def load_documents(root: Path, profile: "vault_profile.Profile") -> Tuple[List[Document], List[Finding]]:
    """Reads every document folder of the guidance zone; returns (documents, layout findings).

    A document is `<zone>/<Name>/<Name>.md`. A folder starting with `.` or `_` is never a document. A folder
    with no correctly named file is reported and is not read further. Loose Markdown files in the zone are
    reported too.
    """
    root = Path(root)
    folder = guidance_folder(profile)
    docs: List[Document] = []
    findings: List[Finding] = []
    if not folder or not (root / folder).is_dir():
        return docs, findings
    notes_folder = profile.zone_folder("notes") or "notes"
    for entry in _entries(root / folder):
        if _skipped(entry.name):
            continue
        rel = f"{folder}/{entry.name}"
        if entry.is_file():
            if entry.name.lower().endswith(".md"):
                findings.append(Finding(ERROR, rel, f"a document lives in its own folder: "
                                                    f"`{folder}/{entry.name[:-3]}/{entry.name}`"))
            continue
        if not entry.is_dir():
            continue
        children = _entries(entry)
        names = [c.name for c in children if c.is_file()]
        markdown = [n for n in names if n.lower().endswith(".md")]
        for n in markdown:
            if n.lower()[:-3] in FORBIDDEN_NAMES:
                findings.append(Finding(ERROR, f"{rel}/{n}", "never name a document `README.md` or `index.md`: "
                                                              "name the file for the folder"))
        want = f"{entry.name}.md"
        if want not in names:
            others = [n for n in markdown if n.lower()[:-3] not in FORBIDDEN_NAMES]
            if others:
                shown = ", ".join(f"`{n}`" for n in others)
                findings.append(Finding(ERROR, rel, f"holds {shown} but no `{want}`: the file must be named "
                                                    "exactly for its folder"))
            else:
                findings.append(Finding(ERROR, rel, f"no `{want}` inside the folder"))
            continue
        for n in markdown:
            if n != want and n.lower()[:-3] not in FORBIDDEN_NAMES:
                findings.append(Finding(WARN, f"{rel}/{n}", f"a document folder holds one document: this file is "
                                                            f"not read (move it to `scripts/` or the notes zone)"))
        for child in children:
            if child.is_dir() and child.name == notes_folder and not _skipped(child.name):
                for stray in sorted(child.rglob("*.md")):
                    findings.append(Finding(ERROR, stray.relative_to(root).as_posix(),
                                            "belongs in the vault's notes zone: a document folder holds "
                                            "`scripts/` and `assets/` only"))
        path = entry / want
        docs.append(Document(entry.name, f"{rel}/{want}", vault_lint.parse_note(root, path, "guidance"), path))
    return docs, findings


# ---- reading the document body ----------------------------------------------------------------

def headings(body: str) -> List[Tuple[int, str, int]]:
    """Returns (level, title, line index) for each heading outside a code fence."""
    out: List[Tuple[int, str, int]] = []
    fence = None
    for index, line in enumerate(body.split("\n")):
        if fence:
            stripped = line.strip()
            if len(stripped) >= fence[1] and not stripped.strip(fence[0]):
                fence = None
            continue
        fence = vault_lint._fence(line)
        if fence:
            continue
        match = HEADING.match(line)
        if match:
            out.append((len(match.group(1)), match.group(2), index))
    return out


def split_cells(line: str) -> List[str]:
    """Splits a Markdown table row into trimmed cells, honoring `\\|`."""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", text)]


def table_rows(lines: List[str]) -> List[List[str]]:
    """Returns the cells of each data row of the tables in `lines`, without header and separator rows."""
    rows = []
    for line in lines:
        if not line.strip().startswith("|"):
            continue
        cells = split_cells(line)
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c) and any(cells):
            continue
        rows.append(cells)
    return rows


def field_table(body: str) -> Tuple[Optional[str], Dict[str, str]]:
    """Returns (the H1 text or None, {label: value}) from the field table under the H1."""
    lines = body.split("\n")
    marks = headings(body)
    h1 = next(((title, index) for level, title, index in marks if level == 1), None)
    if h1 is None:
        return None, {}
    after = [index for level, _, index in marks if level <= 2 and index > h1[1]]
    stop = after[0] if after else len(lines)
    rows: Dict[str, str] = {}
    for cells in table_rows(lines[h1[1] + 1:stop]):
        if len(cells) >= 2 and cells[0] and cells[0].lower() != "field":
            rows.setdefault(cells[0], cells[1])
    return h1[0], rows


def revision_rows(body: str) -> Tuple[Optional[List[List[str]]], bool]:
    """Returns (the data rows of the Revision history table or None when absent, whether it is the last H2)."""
    lines = body.split("\n")
    marks = [(level, title, index) for level, title, index in headings(body) if level == 2]
    for position, (_, title, index) in enumerate(marks):
        if title == HISTORY:
            end = marks[position + 1][2] if position + 1 < len(marks) else len(lines)
            rows = [r for r in table_rows(lines[index + 1:end]) if r and r[0].lower() != "version"]
            return rows, position == len(marks) - 1
    return None, True


def _empty(value: str) -> bool:
    return value.strip() in ("", "—", "-", "–")


def _text(meta, key: str) -> str:
    value = meta.get(key)
    return value if isinstance(value, str) else ""


def _items(meta, key: str) -> List[str]:
    value = meta.get(key)
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, str) and value else []


def _plain(value: str) -> str:
    """A table cell without Markdown emphasis or code ticks, for comparing with frontmatter."""
    return re.sub(r"[*`]", "", value).strip()


def _cell_list(cell: str) -> List[str]:
    """Splits a table cell holding names: `[[a]], [[b]]` gives stems, `Name (team), Name2` splits outside brackets."""
    if _empty(cell):
        return []
    links = re.findall(r"\[\[([^\]|#^]+?)(?:[|#^][^\]]*)?\]\]", cell)
    if links:
        return [link.strip() for link in links]
    parts, depth, current = [], 0, ""
    for ch in cell:
        depth += (ch in "([") - (ch in ")]")
        if ch == "," and depth <= 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    parts.append(current)
    return [p.strip() for p in parts if p.strip()]


def _adr_numbers(values: List[str]) -> List[str]:
    return [m.group(0) for v in values for m in ADR_NUMBER.finditer(v)]


# ---- the checks -------------------------------------------------------------------------------

@dataclass
class Context:
    profile: "vault_profile.Profile"
    today: date
    stems: Set[str]
    lowered: Dict[str, str]
    allow: tuple


def _check_name(doc: Document, ctx: Context) -> List[Finding]:
    out = [Finding(level, doc.rel, message)
           for level, message in vault_lint.name_problems(doc.folder, ctx.profile, "guidance")]
    if doc.folder.lower() in FORBIDDEN_NAMES:
        out.append(Finding(ERROR, doc.rel, "never name a document `README` or `index`: ten of them look "
                                           "the same in a switcher or a search"))
    if ctx.profile.names == "date-title" and vault_lint.DATE_PREFIX.match(doc.folder):
        out.append(Finding(WARN, doc.rel, "a document name carries no date: its creation date lives in `created`"))
    return out


def _check_header(doc: Document, ctx: Context) -> List[Finding]:
    note = doc.note
    out: List[Finding] = []

    def add(message: str, level: str = ERROR) -> None:
        out.append(Finding(level, doc.rel, message))

    if note.decode_error:
        add(note.decode_error)
        return out
    if note.problem:
        add(note.problem)
        return out
    if not note.has_frontmatter:
        add("no frontmatter")
        return out
    for issue in note.issues:
        add(f"frontmatter {issue}")
    meta = note.meta
    for key in SINGLE_FIELDS:
        if isinstance(meta.get(key), list):
            add(f"`{key}` must be a single value, not a list")
    for key in LIST_FIELDS:
        if isinstance(meta.get(key), str) and meta[key]:
            add(f"`{key}` must be a list like `[a, b]`")
    for key in REQUIRED:
        if meta.get(key) in (None, "", []):
            add(f"missing `{key}`")
    kind, status = _text(meta, "type"), _text(meta, "status")
    if kind and kind not in TYPES:
        add(f"type `{kind}` is not a guidance type (known: {', '.join(TYPES)})")
    if status and status not in STATUSES:
        add(f"status `{status}` is not a known status (known: {', '.join(STATUSES)})")
    version = _text(meta, "version")
    if version:
        if "version" not in note.quoted:
            add('`version` must be quoted, as `version: "0.1"` (YAML reads 0.10 as 0.1)')
        if not VERSION.fullmatch(version):
            add(f"`version` is not `major.minor`, such as 0.1 or 1.0")
    for key in DATE_FIELDS:
        value = _text(meta, key)
        if value and not vault_lint.valid_date(value):
            add(f"`{key}` is not a YYYY-MM-DD date")
    created, updated = _text(meta, "created"), _text(meta, "updated")
    if (vault_lint.valid_date(created) and vault_lint.valid_date(updated) and updated < created):
        add("`updated` is earlier than `created`")
    if status == "approved":
        if not _text(meta, "approver"):
            add("approved without an `approver`")
        if not _text(meta, "approved"):
            add("approved without an `approved` date")
    summary = _text(meta, "summary")
    if not summary:
        add("no `summary` yet", ERROR if status in ("review", "approved") else WARN)
    if len(summary) > SUMMARY_MAX:
        add(f"`summary` is longer than {SUMMARY_MAX} characters ({len(summary)})")
    if '"' in summary and "summary" not in note.quoted:
        add("`summary` has a double quote outside quotes: leave it out, or wrap the whole value in quotes")
    for entry in dict.fromkeys(_items(meta, "related")):
        if entry not in ctx.stems:
            add(f"related `{entry}` matches no note or document")
    for target, embed in dict.fromkeys(vault_lint.link_targets(note.body)):
        if target not in ctx.stems:
            what = f"embed ![[{target}]]" if embed else f"link [[{target}]]"
            hint = (f" (`{ctx.lowered[target.lower()]}` exists: names are case-sensitive in links)"
                    if target.lower() in ctx.lowered else "")
            add(f"{what} matches no note or document{hint}")
    leftover = PLACEHOLDER.search(note.text)
    if leftover:
        add(f"the template placeholder `{leftover.group(0)}` was never replaced")
    return out


def _check_table(doc: Document, ctx: Context) -> List[Finding]:
    """The field table and the frontmatter must say the same thing."""
    note = doc.note
    meta = note.meta
    out: List[Finding] = []

    def add(message: str, level: str = ERROR) -> None:
        out.append(Finding(level, doc.rel, message))

    h1, rows = field_table(note.body)
    if h1 is None:
        add("no H1 title")
    elif _text(meta, "title") and h1 != _text(meta, "title"):
        add("frontmatter `title` and the H1 differ")
    if not rows:
        add("no field table under the H1")
        return out
    for label in CORE_ROWS:
        if label not in rows:
            add(f"the field table has no `{label}` row")
    kind = _text(meta, "type")
    if kind in TYPES and "Type" in rows and _plain(rows["Type"]) != TYPES[kind]:
        add(f"the field table's Type is `{_plain(rows['Type'])}`, but `{kind}` is `{TYPES[kind]}`")
    for key, label in TABLE_SCALARS.items():
        if label not in rows:
            continue
        want, have = _text(meta, key), "" if _empty(rows[label]) else _plain(rows[label])
        if want != have:
            add(f"frontmatter {key} and the field table's {label} differ")
    for key, label in TABLE_LISTS.items():
        if label not in rows:
            continue
        mine = sorted(_items(meta, key))
        if key in ("supersedes", "superseded_by"):
            theirs, mine = sorted(_adr_numbers([rows[label]])), sorted(_adr_numbers(mine))
        else:
            theirs = sorted(_cell_list(rows[label]))
        if mine != theirs:
            add(f"frontmatter {key} and the field table's {label} differ")
    return out


def _check_history(doc: Document, ctx: Context) -> List[Finding]:
    note, meta = doc.note, doc.note.meta
    out: List[Finding] = []

    def add(message: str) -> None:
        out.append(Finding(ERROR, doc.rel, message))

    rows, is_last = revision_rows(note.body)
    if rows is None:
        add(f"no `## {HISTORY}` section")
        return out
    if not is_last:
        add(f"`## {HISTORY}` must be the last section")
    dated = []
    for cells in rows:
        if len(cells) < 2 or not VERSION.fullmatch(cells[0]) or not vault_lint.valid_date(cells[1]):
            add(f"a revision-history row needs a `major.minor` version and a YYYY-MM-DD date: `{' | '.join(cells)[:40]}`")
        else:
            dated.append((cells[1], cells[0]))
    if not rows:
        add("the revision history has no rows: a document starts with an `Initial draft` row")
    if dated:
        newest = max(dated, key=lambda pair: pair[0])
        # ties keep the later row, which is the one written last
        for pair in dated:
            if pair[0] == newest[0]:
                newest = pair
        updated = _text(meta, "updated")
        if vault_lint.valid_date(updated) and updated != newest[0]:
            add(f"`updated` is {updated}, but the newest revision-history row is {newest[0]}")
        version = _text(meta, "version")
        if VERSION.fullmatch(version) and version != newest[1]:
            add(f"`version` is {version}, but the newest revision-history row is {newest[1]}")
    return out


def _check_sections(doc: Document) -> List[Finding]:
    titles = {title for level, title, _ in headings(doc.note.body) if level == 2}
    kind = _text(doc.note.meta, "type")
    out = []
    if "Why this document" not in titles:
        out.append(Finding(WARN, doc.rel, "no `## Why this document` section"))
    if kind in TYPES and kind != "reference" and "Executive writeup" not in titles:
        out.append(Finding(WARN, doc.rel, "no `## Executive writeup` section"))
    return out


def _check_kind_fields(doc: Document, ctx: Context) -> List[Finding]:
    """Fields that belong to one type: `number`, `supersedes`, `superseded_by` (adr) and `review_by` (reference)."""
    meta = doc.note.meta
    kind, status = _text(meta, "type"), _text(meta, "status")
    out: List[Finding] = []

    def add(message: str, level: str = ERROR) -> None:
        out.append(Finding(level, doc.rel, message))

    if kind != "adr":
        for key in ("number", "supersedes", "superseded_by"):
            if meta.get(key):
                add(f"`{key}` is only for decision records (`type: adr`)", WARN)
    if kind != "reference" and meta.get("review_by"):
        add("`review_by` is only for references (`type: reference`)", WARN)
    if kind == "reference":
        due = _text(meta, "review_by")
        if status == "approved" and not due:
            add("an approved standard has no `review_by`")
        elif due and vault_lint.valid_date(due) and status == "approved" and due < ctx.today.isoformat():
            add(f"`review_by` {due} has passed: re-check the standard against current practice", WARN)
    return out


def _adr_number(doc: Document) -> Optional[int]:
    return _num(_text(doc.meta, "number"))


def _num(entry: str) -> Optional[int]:
    """The number in an `ADR-NNN` entry, or None when it is not one."""
    match = ADR_NUMBER.fullmatch(entry.strip())
    return int(match.group(1)) if match else None


def _loops(edges: Dict[int, List[int]]) -> List[List[int]]:
    """Returns each distinct cycle in a graph of {number: numbers it supersedes}, smallest member first."""
    found: List[List[int]] = []
    state: Dict[int, int] = {}

    def visit(node: int, path: List[int]) -> None:
        state[node] = 1
        for nxt in edges.get(node, []):
            if state.get(nxt) == 1:
                cycle = path[path.index(nxt):]
                low = cycle.index(min(cycle))
                cycle = cycle[low:] + cycle[:low]
                if cycle not in found:
                    found.append(cycle)
            elif nxt not in state:
                visit(nxt, path + [nxt])
        state[node] = 2

    for node in sorted(edges):
        if node not in state:
            visit(node, [node])
    return found


def _check_adrs(docs: List[Document]) -> List[Finding]:
    """Numbering, supersede links and the status they imply, across every decision record."""
    adrs = [d for d in docs if d.note and _text(d.meta, "type") == "adr" and d.note.has_frontmatter]
    out: List[Finding] = []
    by_number: Dict[int, Document] = {}
    for doc in adrs:
        number = _text(doc.meta, "number")
        if not number:
            out.append(Finding(ERROR, doc.rel, "ADR has no `number`"))
        elif _num(number) is None:
            out.append(Finding(ERROR, doc.rel, f"`number` `{number}` is not `ADR-NNN` (three or more digits)"))
        elif _num(number) in by_number:
            out.append(Finding(ERROR, doc.rel, f"number {number} is also used by {by_number[_num(number)].rel}"))
        else:
            by_number[_num(number)] = doc
    if by_number:
        top = max(by_number)
        missing = [n for n in range(1, top) if n not in by_number]
        if missing:
            shown = ", ".join(f"ADR-{n:03d}" for n in missing[:5]) + (", ..." if len(missing) > 5 else "")
            out.append(Finding(WARN, by_number[top].rel,
                               f"ADR numbers skip {shown}: a number is never reused, so a gap is fine only if "
                               "that record was never written"))
    edges: Dict[int, List[int]] = {}
    for doc in adrs:
        me = _adr_number(doc)
        status = _text(doc.meta, "status")
        lists = {"supersedes": _items(doc.meta, "supersedes"), "superseded_by": _items(doc.meta, "superseded_by")}
        for key, entries in lists.items():
            for entry in entries:
                n = _num(entry)
                if n is None:
                    out.append(Finding(ERROR, doc.rel, f"`{key}` entry `{entry}` is not `ADR-NNN`"))
                elif n not in by_number:
                    out.append(Finding(ERROR, doc.rel, f"`{key}` names {entry}, which no document carries"))
                elif n == me:
                    out.append(Finding(ERROR, doc.rel, f"`{key}` names the record itself"))
                else:
                    other = by_number[n]
                    back = "superseded_by" if key == "supersedes" else "supersedes"
                    if me is not None and me not in [_num(e) for e in _items(other.meta, back)]:
                        verb = "supersedes" if key == "supersedes" else "is superseded by"
                        out.append(Finding(ERROR, doc.rel, f"{verb} {entry}, but {other.rel} does not list "
                                                           f"{_text(doc.meta, 'number')} in `{back}`"))
        if status == "superseded" and not lists["superseded_by"]:
            out.append(Finding(ERROR, doc.rel, "status is superseded but `superseded_by` is empty"))
        if lists["superseded_by"] and status != "superseded":
            out.append(Finding(ERROR, doc.rel, f"`superseded_by` is set, so the status must be `superseded`, "
                                               f"not `{status}`"))
        if me is not None:
            edges[me] = [n for n in (_num(e) for e in lists["supersedes"]) if n is not None]
    for cycle in _loops(edges):
        label = " -> ".join(f"ADR-{n:03d}" for n in cycle + cycle[:1])
        out.append(Finding(ERROR, by_number[cycle[0]].rel, f"the supersede chain loops back on itself ({label})"))
    return out


def _check_freshness(doc: Document, ctx: Context) -> List[Finding]:
    meta = doc.note.meta
    checked = _text(meta, "fact_checked")
    if not ctx.profile.fact_check or not vault_lint.valid_date(checked):
        return []
    out = []
    age = (ctx.today - date.fromisoformat(checked)).days
    if age > FACT_CHECK_DAYS:
        out.append(Finding(WARN, doc.rel, f"`fact_checked` is {age} days old: re-check it "
                                          f"(older than {FACT_CHECK_DAYS} days)"))
    updated = _text(meta, "updated")
    if vault_lint.valid_date(updated) and updated > checked:
        out.append(Finding(WARN, doc.rel, f"revised on {updated}, after its fact check on {checked}: check it again"))
    return out


def _check_secrets(doc: Document, ctx: Context) -> List[Finding]:
    return [Finding(ERROR, doc.rel, f"line {hit.line}: {vault_sensitive.RULE_NAMES[hit.rule]} (rule `{hit.rule}`)")
            for hit in vault_sensitive.scan(doc.note.text, ctx.allow)]


def lint_document(doc: Document, ctx: Context) -> List[Finding]:
    """Returns every finding for one document except the ones that need the whole zone (ADR numbers)."""
    out = _check_name(doc, ctx) + _check_secrets(doc, ctx)
    header = _check_header(doc, ctx)
    out += header
    note = doc.note
    if note.decode_error or note.problem or not note.has_frontmatter:
        return out
    out += _check_table(doc, ctx) + _check_history(doc, ctx) + _check_sections(doc)
    out += _check_kind_fields(doc, ctx) + _check_freshness(doc, ctx)
    return out


def _order(finding: Finding) -> Tuple[int, str, str]:
    return (0 if finding.level == ERROR else 1, finding.rel, finding.message)


def lint_guidance(root: Path, profile: "vault_profile.Profile", today: Optional[date] = None,
                  allow=None) -> GuidanceResult:
    """Lints the guidance zone of the vault at `root`. With the zone off it returns an inactive, empty result."""
    root = Path(root)
    if not guidance_folder(profile):
        return GuidanceResult([], [], 1, False)
    docs, findings = load_documents(root, profile)
    notes = vault_lint.load_notes(root, profile)
    note_stems = {n.stem: n.rel for n in notes}
    doc_stems = {d.folder: d.rel for d in docs}
    stems = {**note_stems, **doc_stems}
    owners: Dict[str, str] = {}
    for stem, rel in note_stems.items():
        owners.setdefault(stem.lower(), rel)
    ctx = Context(profile, today or date.today(), set(stems), {s.lower(): s for s in stems},
                  vault_lint.load_allow(root, profile) if allow is None else allow)
    for doc in docs:
        key = doc.folder.lower()
        if key in owners:
            findings.append(Finding(ERROR, doc.rel, f"name `{doc.folder}` is also used by {owners[key]}"))
        else:
            owners[key] = doc.rel
        findings += lint_document(doc, ctx)
    findings += _check_adrs(docs)
    numbers = [n for n in (_adr_number(d) for d in docs if _text(d.meta, "type") == "adr") if n]
    return GuidanceResult(sorted(set(findings), key=_order), docs, (max(numbers) + 1) if numbers else 1)


# ---- the generated index ----------------------------------------------------------------------

def _cell(text: object) -> str:
    return " ".join(str(text or "").split()).replace("|", "\\|") or "—"


def build_index(root: Path, profile: "vault_profile.Profile", stamp: str,
                today: Optional[date] = None) -> Optional[Tuple[int, str]]:
    """Returns (document count, text of `index-guidance.md`), or None when the zone is off or empty.

    Lists every document with its type, status and summary, counts the statuses, and keeps the ADR log in number
    order with the next free number. Standards past `review_by` are named. `stamp` is the generated-file line.
    """
    if not guidance_folder(profile):
        return None
    today = today or date.today()
    docs, _ = load_documents(root, profile)
    docs = [d for d in docs if d.note and d.note.has_frontmatter]
    if not docs:
        return None
    counts: Dict[str, int] = {}
    for doc in docs:
        status = _text(doc.meta, "status") or "unknown"
        counts[status] = counts.get(status, 0) + 1
    lines = ["# Guidance", "", stamp, "",
             f"{len(docs)} documents: " + ", ".join(f"{counts[s]} {s}" for s in (*STATUSES, "unknown") if s in counts)
             + ".", "", "| document | type | status | version | updated | open blanks | summary |",
             "|---|---|---|---|---|---|---|"]
    for doc in sorted(docs, key=lambda d: (_text(d.meta, "type"), d.folder)):
        lines.append(f"| [[{doc.folder}]] | {_cell(_text(doc.meta, 'type'))} | {_cell(_text(doc.meta, 'status'))} | "
                     f"{_cell(_text(doc.meta, 'version'))} | {_cell(_text(doc.meta, 'updated'))} | "
                     f"{len(BLANK.findall(doc.note.body))} | {_cell(_text(doc.meta, 'summary'))} |")
    adrs = sorted((d for d in docs if _text(d.meta, "type") == "adr"),
                  key=lambda d: (_adr_number(d) or 10 ** 9, d.folder))
    numbers = [n for n in (_adr_number(d) for d in adrs) if n]
    lines += ["", "## Decision log", ""]
    if adrs:
        lines += ["| number | decision | status | supersedes | superseded by |", "|---|---|---|---|---|"]
        for doc in adrs:
            lines.append(f"| {_cell(_text(doc.meta, 'number'))} | [[{doc.folder}]] | {_cell(_text(doc.meta, 'status'))} | "
                         f"{_cell(', '.join(_items(doc.meta, 'supersedes')))} | "
                         f"{_cell(', '.join(_items(doc.meta, 'superseded_by')))} |")
    lines.append(f"Next free ADR number: ADR-{(max(numbers) + 1) if numbers else 1:03d}.")
    due = sorted((_text(d.meta, "review_by"), d.folder) for d in docs
                 if _text(d.meta, "type") == "reference" and _text(d.meta, "status") == "approved"
                 and vault_lint.valid_date(_text(d.meta, "review_by"))
                 and _text(d.meta, "review_by") <= today.isoformat())
    if due:
        lines += ["", "## Standards past their review date", ""]
        lines += [f"- [[{stem}]] (review by {when})" for when, stem in due]
    return len(docs), "\n".join(lines) + "\n"


# ---- command line -----------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--vault", type=Path, default=None,
                        help="the vault folder (default: resolved from cwd, VAULT_KIT_VAULT, or ~/.config/vault-kit/config.yml)")
    parser.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml, else the strict example)")
    parser.add_argument("--staged", action="store_true", help="lint the staged files (the git index), not the working tree")
    parser.add_argument("--today", type=vault_lint.iso_date, help="measure ages from this date (default: today)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    try:
        vault = vault_profile.resolve_vault(args.vault)
    except vault_profile.ProfileError as error:
        print(f"guidance: {error}", file=sys.stderr)
        return 2
    if not vault.is_dir():
        print(f"guidance: the vault folder {vault} does not exist", file=sys.stderr)
        return 2
    try:
        profile = vault_profile.load_profile(vault_profile.find_profile(vault, args.profile))
        if not guidance_folder(profile):
            print("guidance: the profile has no guidance zone (set `zones: guidance: guidance`); nothing to lint")
            return 0
        if args.staged:
            with tempfile.TemporaryDirectory() as scratch:
                result = lint_guidance(vault_lint.export_index(vault, Path(scratch)), profile, args.today)
        else:
            result = lint_guidance(vault, profile, args.today)
    except vault_profile.ProfileError as error:
        print(f"guidance: {error}", file=sys.stderr)
        return 2
    except vault_lint.StagedError as error:
        print(f"guidance: could not read the staged files: {error}", file=sys.stderr)
        return 2
    for finding in result.findings:
        print(finding.line())
    print(f"guidance: {len(result.documents)} documents, {len(result.errors)} errors, {len(result.warnings)} warnings; "
          f"next ADR number ADR-{result.next_adr:03d}")
    return 1 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())
