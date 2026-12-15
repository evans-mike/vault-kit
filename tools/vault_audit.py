"""Lists the vault's candidates for the periodic audit: overlap, orphans, long notes, stale notes, SOPs.

    python tools/vault_audit.py [--vault PATH] [--profile FILE] [--today YYYY-MM-DD]

Read-only: it prints a Markdown report and writes nothing. It judges nothing either; the audit skill reads
each candidate and decides. The first line says when the last audit was (the newest `| YYYY-MM-DD |` row of
`_meta/audit-log.md`, read by `vault_index.last_audit`) and, when the profile sets `checks.audit_days` and
that many days have passed, that an audit is due. Then one section per kind of candidate, listing only the
sections that have any, and a one-line summary.

- Live notes are every note `vault_lint.load_notes` reads in the profile's zones except the inbox and the
  archive. Zones, thresholds and windows come from the profile and the constants below, never from folder names.
- Families: live notes that overlap, scored by shared title words (a word in many titles is ignored, a rare one
  counts), topics, keys, `related` entries and a direct link. Two notes join a family at MIN_SCORE or more with
  at least one shared title word, topic or key: a link alone never makes a family. Groups are the connected sets.
- Orphans: live notes that no live note, and no guidance document, links to. Links are `[[...]]` anywhere in a
  note (code is skipped as `vault_lint.link_targets` skips it) and `related` entries. The inbox and the archive
  are not link sources: a capture is unfiled and a retired note only points at its survivor.
- Long notes: more than LONG_BODY_LINES non-blank body lines. Dated snapshots: a name that starts with
  YYYY-MM-DD and is older than SNAPSHOT_DAYS (a `meeting` is never a snapshot).
- Past the window: `source`, `system` and `sop` notes older than `vault_lint.FRESHNESS_DAYS`, counted from
  `verified` else `created` as `vault_index` does. A light profile has no `verified`, so it has no such section.
- Candidate SOPs, only when the profile has a `sop` zone: a live note outside that zone, not a `meeting`, that no
  SOP note links to, with at least SOP_MIN_STEPS numbered steps that start with a verb or a heading such as
  "Steps" or "Checklist", outside code blocks.
- The `guidance` zone, when the profile has one, holds documents read directly at any depth. They are link
  sources and link targets as before. They join the overlap check only, as their own section, "Guidance documents
  on the same subject": the same scoring, run over the documents alone (`vault_guidance.load_documents`, the
  document name as title, `superseded` and `withdrawn` ones left out, a document is never grouped with a note).
  The audit never merges a document: the line is for the owner. Documents are never orphans, long notes, old
  snapshots, past-window or SOP candidates: the document lint owns their lifecycle.

Exit 0 once a report is printed, however many candidates there are: they are advice. Exit 2 means the audit
could not run (bad profile, no vault), with `audit: <reason>` on stderr.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_guidance  # noqa: E402
import vault_index  # noqa: E402
import vault_lint  # noqa: E402
import vault_profile  # noqa: E402
from vault_lint import FRESHNESS_DAYS, Note, valid_date  # noqa: E402

EXCLUDED_ZONES = ("inbox", "archive")
RETIRED_STATUSES = ("superseded", "withdrawn")
LONG_BODY_LINES = 250
SNAPSHOT_DAYS = 60
COMMON_TITLE_WORD = 0.08
MIN_SCORE = 3
DIRECT_LINK_SCORE = 2
FAMILY_REASONS_SHOWN = 6
STOP_WORDS = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "vs", "with"}
SOP_MIN_STEPS = 4
STEP_LINE = re.compile(
    r"^\s*\d+[.)]\s+(?:\*\*)?(?:Add|Apply|Ask|Build|Check|Choose|Click|Commit|Confirm|Copy|Create|Delete|Deploy|"
    r"Download|Edit|Enter|Export|Fetch|Find|Go|Grant|Import|Install|Lint|Log|Make|Merge|Move|Navigate|Open|Paste|"
    r"Pick|Push|Read|Remove|Rename|Restart|Review|Revoke|Run|Save|Search|Select|Send|Set|Sign|Stage|Start|Stop|"
    r"Test|Update|Use|Verify|Wait|Write)\b", re.M)
HOW_TO_HEADING = re.compile(
    r"^#{1,4}[ \t].*\b(steps|runbook|checklist|how to|to run|to restore|to set up|to deploy|redeploy)\b", re.I | re.M)

Cache = Dict[Tuple[str, int], object]


# ---- reading links and words ------------------------------------------------------------------

def title_words(note: Note) -> Set[str]:
    """The words of a note's name, lowercase, without a leading date, stop words or one-letter words."""
    title = re.sub(r"^\d{4}-\d{2}-\d{2}\s*", "", note.stem)
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in STOP_WORDS and len(w) > 1}


def list_field(note: Note, name: str) -> Set[str]:
    """A list-valued frontmatter field as a set; empty when the field is missing or a single value."""
    value = note.meta.get(name)
    return set(value) if isinstance(value, list) else set()


def related_stems(note: Note) -> Set[str]:
    """The stems `related` names, a list or one string, with quotes, brackets, aliases, folders and `.md` dropped."""
    value = note.meta.get("related")
    raw = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    found: Set[str] = set()
    for entry in raw:
        text = str(entry)
        names = [stem for stem, _ in vault_lint.link_targets(text)] or [text]
        for name in names:
            name = re.split(r"[|#]", name.strip().strip("\"'").strip(), maxsplit=1)[0].strip()
            name = name.rsplit("/", 1)[-1]
            if name.lower().endswith(".md"):
                name = name[:-3]
            if name:
                found.add(name)
    return found


def _memo(cache: Optional[Cache], kind: str, note: Note, compute):
    """Returns `compute(note)`, kept in `cache` under (kind, the note's identity) when a cache is given.

    The cache is a dict made once per report and dropped with it: the key holds the note's `id`, which is
    only safe while the report's notes are alive. Without a cache nothing is kept.
    """
    if cache is None:
        return compute(note)
    key = (kind, id(note))
    found = cache.get(key)
    if found is None:
        found = cache[key] = compute(note)
    return found


def _compute_targets(note: Note) -> FrozenSet[str]:
    """The stems a note links to, reading the whole file: the slow part of `targets`."""
    found = {stem for stem, _ in vault_lint.link_targets(note.text)} | related_stems(note)
    return frozenset(found - {note.stem})


def targets(note: Note, cache: Optional[Cache] = None) -> FrozenSet[str]:
    """The stems a note links to: `[[links]]` anywhere in the file (frontmatter included) and `related`."""
    return _memo(cache, "targets", note, _compute_targets)


def words(note: Note, cache: Optional[Cache] = None) -> Set[str]:
    """The title words of a note, kept in the per-report cache like `targets`."""
    return _memo(cache, "words", note, title_words)


def load_guidance(root: Path, profile: "vault_profile.Profile") -> List[Note]:
    """Reads every Markdown file under the guidance zone, at any depth, skipping `.` and `_` folders and files."""
    folder = profile.zone_folder("guidance")
    base = Path(root) / folder if folder else None
    if base is None or not base.is_dir():
        return []
    found = []
    for path in sorted(base.rglob("*.md")):
        parts = path.relative_to(base).parts
        if path.is_file() and not any(part.startswith((".", "_")) for part in parts):
            found.append(vault_lint.parse_note(Path(root), path, "guidance"))
    return found


def load_documents(root: Path, profile: "vault_profile.Profile") -> List[Note]:
    """The guidance documents (`<zone>/<Name>/<Name>.md`) that are still in force, as notes.

    A `superseded` or `withdrawn` document is left out: it overlaps its successor by design. Empty when the
    zone is off.
    """
    found = []
    for doc in vault_guidance.load_documents(root, profile)[0]:
        if doc.note is not None and str(doc.meta.get("status") or "").strip().lower() not in RETIRED_STATUSES:
            found.append(doc.note)
    return found


def document_line(members: Sequence[Note]) -> str:
    """One line for a group of overlapping documents: each with its type and status."""
    shown = [f"[[{m.stem}]] ({m.meta.get('type') or 'no type'}, {m.meta.get('status') or 'no status'})"
             for m in members]
    return "- " + (" and ".join(shown) if len(shown) == 2 else ", ".join(shown))


def guidance_links(documents: Sequence[Note]) -> List[Tuple[str, FrozenSet[str]]]:
    """Returns [(stem, targets)] for guidance files, which count as link sources only."""
    return [(d.stem, targets(d)) for d in documents]


def inbound(live: Sequence[Note], extra: Sequence[Tuple[str, FrozenSet[str]]] = (),
            cache: Optional[Cache] = None) -> Dict[str, Set[str]]:
    """Returns {stem: stems that link to it} for the live notes, from live notes and from `extra` pairs."""
    cache = {} if cache is None else cache
    found: Dict[str, Set[str]] = {n.stem: set() for n in live}
    for note in live:
        for target in targets(note, cache):
            if target in found:
                found[target].add(note.stem)
    for source, linked in extra:
        for target in linked:
            if target in found and target != source:
                found[target].add(source)
    return found


# ---- families ---------------------------------------------------------------------------------

def shared(a: Note, b: Note, common: Set[str], cache: Optional[Cache] = None) -> Tuple[int, int, List[str]]:
    """Returns (score, content, reasons) for how much two notes overlap.

    `content` counts the shared title words, topics and keys: a link or a shared `related` entry alone never
    makes two notes a family, because one document cites many notes.
    """
    reasons: List[str] = []
    score = content = 0
    for label, left, right, about in (
        ("title word", words(a, cache) - common, words(b, cache) - common, True),
        ("topic", list_field(a, "topics"), list_field(b, "topics"), True),
        ("key", list_field(a, "keys"), list_field(b, "keys"), True),
        ("related target", list_field(a, "related"), list_field(b, "related"), False),
    ):
        both = left & right
        score += len(both)
        content += len(both) if about else 0
        reasons += [f"{label} `{x}`" for x in sorted(both)]
    if b.stem in targets(a, cache) or a.stem in targets(b, cache):
        score += DIRECT_LINK_SCORE
        reasons.append("linked")
    return score, content, reasons


def families(live: Sequence[Note], cache: Optional[Cache] = None) -> List[Tuple[List[Note], List[str]]]:
    """Returns [(members, reasons)] for groups of live notes whose overlap reaches MIN_SCORE, largest first."""
    cache = {} if cache is None else cache
    counts = Counter(w for n in live for w in words(n, cache))
    common = {w for w, n in counts.items() if n > max(3, COMMON_TITLE_WORD * len(live))}
    parent = {n.stem: n.stem for n in live}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    why: Dict[Tuple[str, str], List[str]] = {}
    for index, a in enumerate(live):
        for b in live[index + 1:]:
            score, content, reasons = shared(a, b, common, cache)
            if score >= MIN_SCORE and content:
                parent[find(a.stem)] = find(b.stem)
                why.setdefault((a.stem, b.stem), reasons)
    groups: Dict[str, List[Note]] = {}
    for note in live:
        groups.setdefault(find(note.stem), []).append(note)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        stems = {m.stem for m in members}
        reasons = sorted({r for (x, y), rs in why.items() if x in stems and y in stems for r in rs})
        out.append((sorted(members, key=lambda m: m.stem), reasons))
    return sorted(out, key=lambda g: (-len(g[0]), g[0][0].stem))


# ---- the other candidates ---------------------------------------------------------------------

def body_lines(note: Note) -> int:
    """Non-blank lines after the frontmatter."""
    return sum(1 for line in note.body.splitlines() if line.strip())


def name_date(note: Note) -> Optional[date]:
    """The date a name starts with, or None when it has none or the digits are not a real date."""
    match = re.match(r"\d{4}-\d{2}-\d{2}", note.stem)
    try:
        return date.fromisoformat(match.group(0)) if match else None
    except ValueError:  # a name such as 2026-13-45 is not a date
        return None


def strip_code(body: str) -> str:
    """Removes fenced blocks and inline code spans, closing a fence the way `vault_lint.link_targets` does."""
    kept: List[str] = []
    fence: Optional[Tuple[str, int]] = None
    for line in body.split("\n"):
        if fence:
            stripped = line.strip()
            if len(stripped) >= fence[1] and not stripped.strip(fence[0]):
                fence = None
            continue
        opened = vault_lint._fence(line)
        if opened:
            fence = opened
            continue
        kept.append(vault_lint._strip_inline_code(line))
    return "\n".join(kept)


def orphans(live: Sequence[Note], links: Dict[str, Set[str]]) -> List[Note]:
    return sorted((n for n in live if not links[n.stem]), key=lambda n: n.stem)


def long_notes(live: Sequence[Note]) -> List[Note]:
    return sorted((n for n in live if body_lines(n) > LONG_BODY_LINES), key=lambda n: (-body_lines(n), n.stem))


def old_snapshots(live: Sequence[Note], today: date) -> List[Tuple[Note, int]]:
    """Returns [(note, age in days)] for dated notes (never a meeting) older than SNAPSHOT_DAYS, oldest first."""
    found = []
    for note in live:
        named = name_date(note)
        if note.kind != "meeting" and named and (today - named).days > SNAPSHOT_DAYS:
            found.append((note, (today - named).days))
    return sorted(found, key=lambda pair: (-pair[1], pair[0].stem))


def past_window(live: Sequence[Note], today: date) -> List[Tuple[Note, str, str, int]]:
    """Returns [(note, label, date, age in days)] for source, system and sop notes past their freshness window.

    The date is `verified` when it is a real date, else `created`, the rule `vault_index` uses.
    """
    found = []
    for note in live:
        window = FRESHNESS_DAYS.get(note.kind)
        stamp = vault_index.date_of(note)
        if not window or not stamp or not valid_date(stamp):
            continue
        days = (today - date.fromisoformat(stamp)).days
        if days > window:
            label = "verified" if stamp == vault_index.text_of(note, "verified") else "created"
            found.append((note, label, stamp, days))
    return sorted(found, key=lambda row: row[0].stem)


def sop_candidates(live: Sequence[Note], cache: Optional[Cache] = None) -> List[Tuple[Note, List[str]]]:
    """Returns [(note, reasons)] for live notes that read like a procedure and that no SOP note cites.

    A note reads like a procedure with at least SOP_MIN_STEPS numbered steps that start with an imperative
    verb, or a heading such as "Steps" or "Redeploy checklist", outside its code. Meetings and notes already
    in the `sop` zone never qualify, nor does a note an SOP links to: that note is the SOP's source.
    """
    cache = {} if cache is None else cache
    cited: Set[str] = set()
    for note in live:
        if note.zone == "sop":
            cited |= targets(note, cache)
    found = []
    for note in live:
        if note.zone == "sop" or note.kind == "meeting" or note.stem in cited:
            continue
        body = strip_code(note.body)
        reasons = []
        steps = len(STEP_LINE.findall(body))
        if steps >= SOP_MIN_STEPS:
            reasons.append(f"{steps} numbered steps that start with a verb")
        heading = HOW_TO_HEADING.search(body)
        if heading:
            reasons.append(f"heading `{heading.group(0).lstrip('# \t').strip()}`")
        if reasons:
            found.append((note, reasons))
    return sorted(found, key=lambda pair: pair[0].stem)


# ---- the report -------------------------------------------------------------------------------

def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def audit_lines(root: Path, profile: "vault_profile.Profile", today: date, live_count: int) -> List[str]:
    """The first lines: the last audit and how long ago, and a due line when `checks.audit_days` says so."""
    audited = vault_index.last_audit(root)
    if audited is None:
        lines = ["Last audit: no audit recorded."]
    else:
        lines = [f"Last audit: {audited} ({plural((today - date.fromisoformat(audited)).days, 'day')} ago)."]
    limit = profile.audit_days
    if limit is not None and live_count:
        if audited is None:
            lines.append(f"Audit due: none recorded, and the profile asks for one every {plural(limit, 'day')}.")
        elif (today - date.fromisoformat(audited)).days > limit:
            lines.append(f"Audit due: last audit was more than {plural(limit, 'day')} ago.")
    return lines


def section(title: str, rows: Sequence[str], count: Optional[int] = None) -> List[str]:
    """A titled list with its count, or nothing at all when there are no rows."""
    return ["", f"## {title} ({len(rows) if count is None else count})", ""] + list(rows) if rows else []


def report(notes: Sequence[Note], guidance: Sequence[Note], profile: "vault_profile.Profile", today: date,
           root: Path, documents: Sequence[Note] = ()) -> List[str]:
    """Returns the audit report as lines."""
    cache: Cache = {}  # one per report: each file's links are read once, then shared by every section
    live = [n for n in notes if n.zone not in EXCLUDED_ZONES]
    lines = audit_lines(root, profile, today, len(live))
    lines += ["", f"# Vault audit candidates, {today.isoformat()}", "",
              f"{plural(len(live), 'live note')}, {sum(body_lines(n) for n in live)} non-blank body lines. "
              "Candidates only: read each note before merging, condensing or archiving."]

    fams = families(live, cache)
    fam_rows: List[str] = []
    for members, reasons in fams:
        fam_rows.append("- " + ", ".join(f"[[{m.stem}]] ({plural(body_lines(m), 'line')})" for m in members))
        fam_rows.append(f"  - overlap: {'; '.join(reasons[:FAMILY_REASONS_SHOWN])}")
    lines += section("Families that overlap", fam_rows, len(fams))

    doc_fams = families(list(documents), cache)
    doc_rows: List[str] = []
    for members, reasons in doc_fams:
        doc_rows.append(document_line(members))
        doc_rows.append(f"  - overlap: {'; '.join(reasons[:FAMILY_REASONS_SHOWN])}")
        doc_rows.append("  - ask the owner whether one supersedes the other; the audit never merges documents")
    lines += section("Guidance documents on the same subject", doc_rows, len(doc_fams))

    links = inbound(live, guidance_links(guidance), cache)
    lonely = orphans(live, links)
    lines += section("Notes nothing links to",
                     [f"- [[{n.stem}]] ({n.kind or 'no type'}, {n.meta.get('created') or 'no date'})" for n in lonely])

    long_found = long_notes(live)
    lines += section(f"Long notes, over {LONG_BODY_LINES} lines",
                     [f"- [[{n.stem}]] ({plural(body_lines(n), 'line')})" for n in long_found])

    old = old_snapshots(live, today)
    lines += section(f"Dated snapshots older than {SNAPSHOT_DAYS} days",
                     [f"- [[{n.stem}]] ({plural(days, 'day')})" for n, days in old])

    stale = past_window(live, today) if profile.name != "light" else []
    lines += section("Source, system and SOP notes past their window",
                     [f"- [[{n.stem}]] ({n.kind}, last {label} {stamp}, {plural(days, 'day')})"
                      for n, label, stamp, days in stale])

    sops = sop_candidates(live, cache) if profile.zone_folder("sop") else []
    lines += section("Notes that read like a procedure: candidate SOPs",
                     [f"- [[{n.stem}]] ({n.kind}; {', '.join(reasons)})" for n, reasons in sops])

    counts = [("families", len(fams)), ("document overlaps", len(doc_fams)), ("orphans", len(lonely)), ("long", len(long_found)),
              ("snapshots", len(old)), ("past window", len(stale)), ("candidate SOPs", len(sops))]
    total = sum(count for _, count in counts)
    if total:
        detail = ", ".join(f"{count} {name}" for name, count in counts if count)
        lines += ["", f"Summary: {plural(len(live), 'live note')}, {plural(total, 'candidate')} ({detail})."]
    else:
        lines += ["", f"Summary: {plural(len(live), 'live note')}, no candidates."]
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--vault", type=Path, default=None, help="the vault folder (default: resolved from cwd, VAULT_KIT_VAULT, or ~/.config/vault-kit/config.yml)")
    parser.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml, else the strict example)")
    parser.add_argument("--today", type=vault_lint.iso_date, help="measure ages from this date (default: today)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    try:
        vault = vault_profile.resolve_vault(args.vault)
    except vault_profile.ProfileError as error:
        print(f"audit: {error}", file=sys.stderr)
        return 2
    if not vault.is_dir():
        print(f"audit: the vault folder {vault} does not exist", file=sys.stderr)
        return 2
    try:
        profile = vault_profile.load_profile(vault_profile.find_profile(vault, args.profile))
    except vault_profile.ProfileError as error:
        print(f"audit: {error}", file=sys.stderr)
        return 2
    notes = vault_lint.load_notes(vault, profile)
    guidance = load_guidance(vault, profile)
    documents = load_documents(vault, profile)
    print("\n".join(report(notes, guidance, profile, args.today or date.today(), vault, documents)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
