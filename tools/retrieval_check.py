"""Checks that a question finds the note it should, using only what a searcher reads before opening a note.

    python tools/retrieval_check.py [--vault PATH] [--profile FILE] [--questions FILE]
                                    [--top N] [--min R] [-v]

Each question in the questions file names the note or notes a good search should return. The check ranks
every live note against the question and passes it when an expected note lands in the top N. A failure
means the note's summary, keys or topics lack the words a person would ask with: reword the summary or add
keys or topics, never change the question.

- Questions are a JSON list of `{"q": "...", "expect": ["Note Name", ...]}`, with an optional `"top": N`
  that overrides `--top` for that question. The default file is `<vault>/_meta/retrieval-questions.json`
  (the `_meta` folder is never a zone, and the file stays in the vault, not in this kit); `--questions`
  names another. `expect` may also be one name instead of a list.
- A row is a live note: every note `vault_lint.load_notes` reads in the profile's zones except the inbox
  and the archive. Its text is the note name, `summary`, `keys` and `topics`, never the body.
- When the profile has the guidance zone, every guidance document (`<zone>/<Name>/<Name>.md`, read by
  `vault_guidance.load_documents`) is a row too. Its text is the document name (the folder stem), `summary`,
  `keys` and `topics` if present, plus its `type` and `title` words: a document has no `keys`, so the title
  and summary carry it. A document whose `status` is `superseded` or `withdrawn` is not searchable, as the
  archive is not. A document named like a live note is not added: the note keeps the name. With the zone off
  (or no zone folder on disk) nothing changes. `expect` may name a document.
- The ranker is plain keyword matching, repeatable run to run: lowercase words, a crude stemmer (plurals,
  -ing, -ed, a trailing e), question and stop words dropped, and each word weighted by its rarity across
  the rows, `ln(1 + rows / rows containing the word)`. A tie counts against the expected note, so a
  question every row ties on ranks last, not first. With several expected notes the best placed counts.
- Output: each failure with the question's words the expected row lacks, then a pass rate line and the
  mean reciprocal rank. `-v` also lists the passes with their rank.
- Exit 0 when the pass rate is at least `--min` (default 1.0), 1 when it falls short. Exit 2 means the check
  could not run (bad profile, no vault, no live notes, an unreadable or invalid questions file, or an
  expected name that is neither a live note nor a searchable document), with the reason on stderr: a renamed or retired note is a data error,
  never a silent miss.
- Read-only, no network, and not part of the commit gate: it is advice, not an invariant. It runs when
  asked, so the profile's `checks.retrieval` flag is not read here.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_guidance  # noqa: E402
import vault_lint  # noqa: E402
import vault_profile  # noqa: E402
from vault_lint import Note  # noqa: E402

QUESTIONS_FILE = "_meta/retrieval-questions.json"
EXCLUDED_ZONES = ("inbox", "archive")
RETIRED_STATUSES = ("superseded", "withdrawn")
DEFAULT_TOP = 3
SHOWN = 3
STOPWORDS = frozenset("""
a about after all also an and any are as at be been but by can could did do does for from had has have how i
if in into is it its me my no not of on or our per should so than that the their then there these they this
those to us vs was we were what when where which who whom why will with would you your
""".split())


class Question(NamedTuple):
    q: str
    expect: List[str]
    top: Optional[int]


class Result(NamedTuple):
    question: Question
    rank: int
    passed: bool
    shown: List[str]
    missing: List[str]


def stem(word: str) -> str:
    """A crude stem: plural, -ing, -ed and a trailing e removed, so both sides of a match agree."""
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("sses", "xes", "ches", "shes", "zes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[:-len(suffix)]
            break
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


def words(text: object) -> List[str]:
    """The lowercase words of `text` that carry meaning, as written, in order."""
    found = re.findall(r"[a-z0-9]+", str(text).lower())
    return [w for w in found if w not in STOPWORDS and (len(w) > 1 or w.isdigit())]


def tokens(text: object) -> List[str]:
    """The stems of the meaningful words in `text`, in order."""
    return [stem(w) for w in words(text)]


def _flat(value: object) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value)
    return str(value or "")


def live(notes: Sequence[Note]) -> List[Note]:
    """The notes a search can return: filed notes, not the inbox or the archive."""
    return [n for n in notes if n.zone not in EXCLUDED_ZONES]


def row_text(note: Note) -> str:
    """What a searcher sees of one note before opening it: name, summary, keys and topics."""
    meta = note.meta
    parts = [note.stem, _flat(meta.get("summary")), _flat(meta.get("keys")), _flat(meta.get("topics"))]
    if note.zone == "guidance":
        parts += [_flat(meta.get("type")), _flat(meta.get("title"))]
    return " ".join(parts)


def searchable_documents(root: Path, profile: "vault_profile.Profile") -> List[Note]:
    """The guidance documents a search can return, as notes; none when the zone is off.

    A document that is `superseded` or `withdrawn` is left out, like the archive.
    """
    documents, _ = vault_guidance.load_documents(root, profile)
    found = []
    for doc in documents:
        if doc.note is None or str(doc.meta.get("status") or "").strip().lower() in RETIRED_STATUSES:
            continue
        found.append(doc.note)
    return found


def build_rows(notes: Sequence[Note]) -> Dict[str, FrozenSet[str]]:
    """{note name: the set of stems in its row}."""
    return {n.stem: frozenset(tokens(row_text(n))) for n in notes}


def idf_table(rows: Dict[str, FrozenSet[str]]) -> Dict[str, float]:
    """{stem: weight}: a word found in few rows weighs more than one found in most."""
    counts: Dict[str, int] = {}
    for row in rows.values():
        for token in row:
            counts[token] = counts.get(token, 0) + 1
    return {token: math.log(1 + len(rows) / n) for token, n in counts.items()}


def _score(query: Sequence[str], row: FrozenSet[str], idf: Dict[str, float]) -> float:
    return sum(idf.get(t, 0.0) for t in query if t in row)


def rank_of(expect: Sequence[str], question: str, rows: Dict[str, FrozenSet[str]], idf: Dict[str, float],
            shown: int = SHOWN) -> Tuple[int, List[str], List[str]]:
    """Returns (rank, top names, missing words) for the best-placed expected note.

    Ties count against the expected note. `missing` lists the question's words, as written, that the
    best expected row lacks. `top` holds up to `shown` names that share a word with the question.
    """
    query = list(dict.fromkeys(tokens(question)))
    scores = {name: _score(query, row, idf) for name, row in rows.items()}
    ordered = sorted(scores, key=lambda s: (-scores[s], s))
    best: Optional[Tuple[int, str]] = None
    for name in expect:
        rank = 1 + sum(1 for other, score in scores.items() if other != name and score >= scores[name])
        if best is None or rank < best[0]:
            best = (rank, name)
    assert best is not None
    rank, name = best
    seen: set = set()
    missing: List[str] = []
    for word in words(question):
        s = stem(word)
        if s not in rows[name] and s not in seen:
            seen.add(s)
            missing.append(word)
    top = [s for s in ordered[:shown] if scores[s] > 0]
    return rank, top, missing


def load_questions(path: Path) -> List[Question]:
    """Reads the questions file, or raises ValueError saying what is wrong."""
    try:
        data = json.loads(Path(path).read_bytes().decode("utf-8-sig"))
    except OSError as error:
        raise ValueError(f"cannot read the questions file {path}: {error.strerror or error}") from None
    except ValueError as error:
        raise ValueError(f"cannot read the questions file {path}: {error}") from None
    if not isinstance(data, list) or not data:
        raise ValueError(f"{path} must hold a non-empty JSON list of questions")
    questions = []
    for n, row in enumerate(data, 1):
        if not isinstance(row, dict) or not isinstance(row.get("q"), str) or not row["q"].strip():
            raise ValueError(f"question {n} needs a `q` text")
        expect = row.get("expect")
        expect = [expect] if isinstance(expect, str) else expect
        if not isinstance(expect, list) or not expect or not all(isinstance(e, str) and e for e in expect):
            raise ValueError(f"question {n} ({row['q'][:40]!r}) needs `expect`: a note name or a list of them")
        top = row.get("top")
        if top is not None and (not isinstance(top, int) or isinstance(top, bool) or top < 1):
            raise ValueError(f"question {n} has a bad `top`: it must be a whole number of 1 or more")
        questions.append(Question(row["q"].strip(), list(expect), top))
    return questions


def run(questions: Sequence[Question], rows: Dict[str, FrozenSet[str]], top: int) -> List[Result]:
    """One result per question, in order."""
    idf = idf_table(rows)
    results = []
    for question in questions:
        rank, shown, missing = rank_of(question.expect, question.q, rows, idf)
        limit = question.top if question.top is not None else top
        results.append(Result(question, rank, rank <= limit, shown, missing))
    return results


def _names(names: Sequence[str]) -> str:
    return ", ".join(f"[[{n}]]" for n in names)


def pass_count(results: Sequence[Result]) -> int:
    return sum(1 for r in results if r.passed)


def report(results: Sequence[Result], top: int, verbose: bool) -> List[str]:
    """The output lines: failures (and passes with `verbose`), then the summary line."""
    lines = []
    for r in results:
        if r.passed:
            if verbose:
                lines.append(f"ok   rank {r.rank}: {r.question.q} | expected {_names(r.question.expect)}")
            continue
        lines.append(f"FAIL rank {r.rank}: {r.question.q}")
        lines.append(f"     expected {_names(r.question.expect)}")
        lines.append(f"     top: {_names(r.shown) if r.shown else 'no row shares a word with the question'}")
        if r.missing:
            lines.append(f"     terms not in the expected row: {', '.join(r.missing)}")
    passed = pass_count(results)
    mrr = sum(1 / r.rank for r in results) / len(results)
    lines.append(f"retrieval: {passed} of {len(results)} within top {top} "
                 f"({round(100 * passed / len(results))}%), mean reciprocal rank {mrr:.2f}")
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--vault", type=Path, default=None, help="the vault folder (default: resolved from cwd, VAULT_KIT_VAULT, or ~/.config/vault-kit/config.yml)")
    parser.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml, else the strict example)")
    parser.add_argument("--questions", type=Path, help=f"the questions file (default: <vault>/{QUESTIONS_FILE})")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help="a question passes when an expected note ranks this high (default 3)")
    parser.add_argument("--min", type=float, default=1.0, dest="minimum", help="lowest pass rate that exits 0 (default 1.0)")
    parser.add_argument("-v", "--verbose", action="store_true", help="also list the questions that pass")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    if args.top < 1:
        print("retrieval: --top must be a whole number of 1 or more", file=sys.stderr)
        return 2
    if not 0.0 <= args.minimum <= 1.0:
        print("retrieval: --min must be between 0 and 1", file=sys.stderr)
        return 2
    try:
        vault = vault_profile.resolve_vault(args.vault)
    except vault_profile.ProfileError as error:
        print(f"retrieval: {error}", file=sys.stderr)
        return 2
    if not vault.is_dir():
        print(f"retrieval: the vault folder {vault} does not exist", file=sys.stderr)
        return 2
    try:
        profile = vault_profile.load_profile(vault_profile.find_profile(vault, args.profile))
        questions = load_questions(args.questions or vault / QUESTIONS_FILE)
    except (vault_profile.ProfileError, ValueError) as error:
        print(f"retrieval: {error}", file=sys.stderr)
        return 2
    notes = live(vault_lint.load_notes(vault, profile))
    taken = {n.stem for n in notes}
    notes += [d for d in searchable_documents(vault, profile) if d.stem not in taken]
    rows = build_rows(notes)
    if not rows:
        print(f"retrieval: no live notes under {vault}", file=sys.stderr)
        return 2
    unknown = sorted({e for q in questions for e in q.expect if e not in rows})
    if unknown:
        for name in unknown:
            print(f"retrieval: [[{name}]] is not a live note or guidance document: fix the name in the questions file", file=sys.stderr)
        return 2
    results = run(questions, rows, args.top)
    print("\n".join(report(results, args.top, args.verbose)))
    return 0 if pass_count(results) / len(results) + 1e-9 >= args.minimum else 1


if __name__ == "__main__":
    sys.exit(main())
