"""Renames guidance documents (a folder and the file inside it) and rewrites every reference to them.

    python tools/vault_rename_docs.py MAPPING.json [--vault PATH] [--profile FILE] [--apply] [--allow-dirty]
                                      [--list FILE]
    python tools/vault_rename_docs.py "Old Name" "New Name" [--vault PATH] [--apply] ...   (one document)

MAPPING.json is `{"Old Name": "New Name"}`: the document names (folder names), without `.md`. A dry run is the
default and changes nothing. Exit 0 when the mapping is fine (and, with `--apply`, done), 1 when the mapping is
invalid or a hazard refuses it, 2 when the tool could not run (bad profile, no guidance zone, no vault, an
unreadable mapping, uncommitted changes, a journal for a different mapping).

This is the document half of `vault_rename.py`, which renames notes. It imports that tool's link rewriting, hazard
check, atomic write and dirty-tree check, so a link is matched and rewritten the same way in both:

- A document is `<guidance folder>/<Name>/<Name>.md`. Renaming moves the file inside the folder first, then the
  folder, so a crash leaves a state this tool recognizes and finishes. Only documents are renamed: a note is
  renamed with `vault_rename.py`. The H1 title and `title` field are not changed; edit them by hand if the
  title should follow.
- A new name must pass `vault_lint.name_problems` (the rule the lint uses), must not be `README` or `index`, must
  differ from the old name by more than letter case (a case-only rename is refused: rename through a temporary
  name), and must be unused by any `.md` file or guidance folder in the vault in any letter case.
  A chain (A to B, B to C), a swap and a duplicate new name are refused.
- References are rewritten in every `.md` file of every enabled zone, at any depth, including the other
  documents, their `scripts/` readmes and the document's own file: `[[Name]]`, `[[Name|alias]]`,
  `[[Name#Heading]]`, `![[Name]]` and `related:` entries. Code spans and fenced blocks are left alone.
- HAZARD: a Markdown link `](Name.md)` to a renamed document. A new name with spaces breaks it, so a hazard
  refuses `--apply` until the link becomes a `[[link]]`.
- `--apply` plans everything in memory, refuses when a file it would touch has uncommitted changes in git
  (unless `--allow-dirty`), saves the journal `.vault-rename-docs-journal.json` in the vault root, renames, rewrites
  each file through a temporary copy and a swap, and deletes the journal. After a crash, run the identical
  command again to finish. A journal for a different mapping, or an unfinished note rename, makes it refuse.
- The tool never stages anything. `--list FILE` writes the vault-relative paths touched, for
  `git add --pathspec-from-file`. Close the editor first (Obsidian) so it does not write the old name back.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_lint  # noqa: E402
import vault_profile  # noqa: E402
import vault_rename as vr  # noqa: E402
from vault_lint import ERROR  # noqa: E402
from vault_rename import HazardError, MappingError, UnsafeError  # noqa: E402

JOURNAL = ".vault-rename-docs-journal.json"
FORBIDDEN = ("readme", "index")
DONE, INNER, TODO = "done", "inner", "todo"


@dataclass
class DocMove:
    """One document's rename: where it is now (`state`) and its folder and file names."""

    old: str
    new: str
    state: str  # todo: nothing moved; inner: the file is renamed, the folder is not; done: both are


@dataclass
class DocPlan:
    vault: Path
    profile: vault_profile.Profile
    mapping: Dict[str, str]
    resuming: bool
    moves: List[DocMove]
    rewrites: List[vr.Rewrite]
    hazards: List[Tuple[str, str]]
    unreadable: List[Path]
    zone: str


# ---- validating -------------------------------------------------------------------------------

def _state(base: Path, old: str, new: str) -> Optional[str]:
    """Says how far a document's rename has got, from the exact names on disk; None when it is not a document."""
    def has(folder: str, name: str) -> bool:
        path = base / folder
        return path.is_dir() and name in {e.name for e in path.iterdir()} and (path / name).is_file()

    if has(old, f"{old}.md"):
        return TODO
    if has(old, f"{new}.md"):
        return INNER
    if has(new, f"{new}.md") and not (base / old).exists():
        return DONE
    return None


def validate(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str],
             resuming: bool = False) -> Tuple[List[str], List[DocMove]]:
    """Returns (problems, moves). Problems are one line each, without repeats."""
    zone = profile.zone_folder("guidance")
    if not mapping:
        return ["the mapping is empty"], []
    base = vault / zone
    problems: List[str] = []
    moves: List[DocMove] = []
    taken = {p.stem.lower(): p for p in vr.vault_files(vault)}
    folders = {e.name.lower(): e for e in base.iterdir()} if base.is_dir() else {}  # a plain file named like the folder blocks it too
    for old, new in mapping.items():
        state = _state(base, old, new) if base.is_dir() else None
        if state is None or (state != TODO and not resuming):
            problems.append(f"{old}: no such document ({zone}/{old}/{old}.md)")
        else:
            moves.append(DocMove(old, new, state))
        if new == old:
            problems.append(f"{old}: the new name is the old name")
        elif new.lower() == old.lower():
            problems.append(f"{old}: {new!r} differs only by letter case: rename through a temporary name")
        problems += [f"{old}: {message} ({new!r})" for level, message in vault_lint.name_problems(new, profile, "guidance")
                     if level == ERROR]
        if new.lower() in FORBIDDEN:
            problems.append(f"{old}: never name a document `README` or `index` ({new!r})")
        if new.lower() != old.lower():
            own = base / old
            for owner in (taken.get(new.lower()), folders.get(new.lower())):
                if owner is None:
                    continue
                inside_own = owner == own or own in owner.parents
                done_here = resuming and (owner == base / new or (base / new) in owner.parents)
                if not inside_own and not done_here:
                    problems.append(f"{old}: {new!r} is already used by {owner.relative_to(vault).as_posix()}")
    return list(dict.fromkeys(problems + vr.chain_problems(mapping))), moves


# ---- planning ---------------------------------------------------------------------------------

def journal_pending(vault: Path, mapping: Dict[str, str]) -> bool:
    """True when an unfinished journal for this mapping exists; UnsafeError when it is for another mapping."""
    if (vault / vr.JOURNAL).is_file():
        raise UnsafeError(f"an unfinished note rename is recorded in {vr.JOURNAL}: finish it with vault_rename.py first")
    path = vault / JOURNAL
    if not path.is_file():
        return False
    try:
        same = json.loads(path.read_text(encoding="utf-8")).get("mapping") == mapping
    except (OSError, ValueError, AttributeError):
        raise UnsafeError(f"{JOURNAL} cannot be read: finish the earlier rename by hand, then delete the journal") from None
    if not same:
        raise UnsafeError(f"an unfinished rename is recorded in {JOURNAL} for a different mapping: finish it by "
                          "running its own mapping again (or, once its half-done files are checked by hand, "
                          "delete the journal)")
    return True


def moved_path(vault: Path, zone: str, path: Path, moves: List[DocMove]) -> Path:
    """Where `path` will be once every document is renamed."""
    try:
        parts = list(path.relative_to(vault).parts)
    except ValueError:
        return path
    if len(parts) >= 3 and parts[0] == zone:
        for move in moves:
            if parts[1] == move.old and move.state != DONE:
                if len(parts) == 3 and parts[2] == f"{move.old}.md":
                    parts[2] = f"{move.new}.md"
                parts[1] = move.new
                return vault.joinpath(*parts)
    return path


def make_plan(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str]) -> DocPlan:
    """Works out everything an apply would do, changing nothing. Raises MappingError or UnsafeError."""
    vault = Path(vault)
    zone = profile.zone_folder("guidance")
    if not zone:
        raise UnsafeError("the profile has no guidance zone (set `zones: guidance: guidance`): nothing to rename")
    resuming = journal_pending(vault, mapping)
    problems, moves = validate(vault, profile, mapping, resuming)
    if problems:
        raise MappingError("\n".join(problems))
    known = {p.stem for p in vr.vault_files(vault)}
    rewrites: List[vr.Rewrite] = []
    hazards: List[Tuple[str, str]] = []
    unreadable: List[Path] = []
    for path in vr.scan_targets(vault, profile):
        try:
            text = path.read_bytes().decode("utf-8")
        except (UnicodeDecodeError, OSError):
            unreadable.append(path)
            continue
        hazards += [(path.relative_to(vault).as_posix(), link) for link in vr.link_hazards(text, mapping)]
        new, count = vr.rewrite_text(text, mapping, known)
        if count:
            rewrites.append(vr.Rewrite(path, moved_path(vault, zone, path, moves), new, count))
    return DocPlan(vault, profile, mapping, resuming, moves, rewrites, hazards, unreadable, zone)


def _rel(vault: Path, path: Path) -> str:
    return path.relative_to(vault).as_posix()


def _report(plan: DocPlan, applied: bool, notes: List[str]) -> vr.Report:
    vault = plan.vault
    moved = [(f"{plan.zone}/{m.old}", f"{plan.zone}/{m.new}") for m in plan.moves]
    return vr.Report(renamed=len(plan.moves), files=len(plan.rewrites),
                     references=sum(r.count for r in plan.rewrites), hazards=plan.hazards,
                     paths=[_rel(vault, r.final if applied else r.path) for r in plan.rewrites],
                     unreadable=[vr.display(vault, p) for p in plan.unreadable], moved=moved,
                     resuming=plan.resuming, notes=notes)


def plan(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str]) -> vr.Report:
    """Returns what an apply would do, changing nothing."""
    return _report(make_plan(vault, profile, mapping), False, [])


# ---- applying ---------------------------------------------------------------------------------

def rename_documents(vault: Path, zone: str, moves: List[DocMove]) -> None:
    """Renames each document's file, then its folder. Safe to repeat after a crash."""
    base = vault / zone
    for move in moves:
        folder = base / move.old
        if move.state == TODO and (folder / f"{move.old}.md").exists():
            vr._retry(lambda f=folder, m=move: (f / f"{m.old}.md").rename(f / f"{m.new}.md"))
        if move.state != DONE and folder.is_dir():
            vr._retry(lambda f=folder, m=move: f.rename(base / m.new))


def apply(vault: Path, profile: vault_profile.Profile, mapping: Dict[str, str], allow_dirty: bool = False) -> vr.Report:
    """Renames the documents, then rewrites the references. Everything is worked out in memory first."""
    vault = Path(vault)
    todo = make_plan(vault, profile, mapping)
    if todo.hazards and not todo.resuming:
        raise HazardError(todo.hazards)
    notes: List[str] = []
    if not todo.resuming and not allow_dirty:
        touched = [vault / todo.zone / m.old for m in todo.moves] + [r.path for r in todo.rewrites]
        notes = vr.check_clean(vault, touched)
    if not todo.resuming:
        (vault / JOURNAL).write_text(json.dumps({"mapping": mapping}, indent=1), encoding="utf-8", newline="\n")
    rename_documents(vault, todo.zone, todo.moves)
    for item in todo.rewrites:
        vr.write_atomic(item.final, item.text.encode("utf-8"))
    (vault / JOURNAL).unlink(missing_ok=True)
    return _report(todo, True, notes)


# ---- command line -----------------------------------------------------------------------------

def _print_result(report: vr.Report, applied: bool) -> None:
    head = "APPLIED" if applied else "DRY RUN"
    what = "documents renamed" if applied else "documents"
    print(f"{head}: {report.renamed} {what}, {report.references} references in {report.files} files")
    for note in report.notes:
        print(f"  NOTE: {note}")
    for path, hazard in report.hazards:
        print(f"  HAZARD (Markdown link {'now has' if applied else 'will gain'} spaces): {path}: {hazard}")
    vr.print_paths(report, applied)
    if applied:
        print("Next: run `python tools/vault_guidance.py`, then commit the paths above by name.")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("mapping", nargs="+", metavar="MAPPING.json | OLD NEW",
                        help='a JSON file of {"Old Name": "New Name"}, or one old and one new document name')
    parser.add_argument("--vault", type=Path, default=None,
                        help="the vault folder (default: resolved from cwd, VAULT_KIT_VAULT, or ~/.config/vault-kit/config.yml)")
    parser.add_argument("--profile", type=Path, help="the profile file (default: <vault>/.vault-kit.yml, else the strict example)")
    parser.add_argument("--apply", action="store_true", help="rename and rewrite (the default is a dry run)")
    parser.add_argument("--dry-run", action="store_true", help="accepted for habit: a dry run is already the default")
    parser.add_argument("--allow-dirty", action="store_true", help="rewrite files even with uncommitted changes")
    parser.add_argument("--list", type=Path, help="write the vault-relative paths touched, for git add --pathspec-from-file")
    args = parser.parse_args(argv)
    if len(args.mapping) > 2:
        parser.error("give a mapping file, or one old name and one new name")
    if args.dry_run and args.apply:
        parser.error("--dry-run and --apply cannot be combined")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    try:
        vault = vault_profile.resolve_vault(args.vault)
    except vault_profile.ProfileError as error:
        print(f"rename-docs: {error}", file=sys.stderr)
        return 2
    if not vault.is_dir():
        print(f"rename-docs: the vault folder {vault} does not exist", file=sys.stderr)
        return 2
    try:
        profile = vault_profile.load_profile(vault_profile.find_profile(vault, args.profile))
        mapping = (vr.load_mapping(Path(args.mapping[0])) if len(args.mapping) == 1
                   else {args.mapping[0]: args.mapping[1]})
        report = apply(vault, profile, mapping, args.allow_dirty) if args.apply else plan(vault, profile, mapping)
    except vault_profile.ProfileError as error:
        print(f"rename-docs: {error}", file=sys.stderr)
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
        print(f"rename-docs: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"rename-docs: stopped partway ({error}); run the same command again to finish", file=sys.stderr)
        return 2
    _print_result(report, args.apply)
    if args.list:
        listed, inbox = vr.touched(report, vault, profile.zone_folder("inbox"))
        args.list.write_text("\n".join(listed) + "\n", encoding="utf-8", newline="\n")
        print(f"LIST: {len(listed)} paths written to {args.list}")
        if inbox:
            print("  NOT LISTED, inbox captures the rename edited (stage them only after a sweep commits them): "
                  + ", ".join(inbox))
    return 1 if report.hazards and not args.apply and not report.resuming else 0


if __name__ == "__main__":
    sys.exit(main())
