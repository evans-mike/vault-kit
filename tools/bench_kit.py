"""Benchmark the whole kit on a synthetic vault, so you can tell whether it is getting lighter.

    python tools/bench_kit.py [--notes 500] [--runs 5] [--guidance] [--seed 1] [--strict]
                              [--save [FILE]] [--compare [FILE]] [--no-static]

It builds a deterministic vault in a temporary folder (the strict profile, every zone filled, links, keys,
summaries, a git repository around it) and times the real scripts as subprocesses, which is what a person or
a hook actually runs: the lint (full and staged), the indexes, the audit, the retrieval check, the guidance
lint, the commit gate on a staged note, a three-note rename dry run, the write guard on a clean and a denied
write, the session briefing, the leak scan on staged files, the skills check and the bare Python start. It
prints the median wall time, the peak memory where it is cheap to read (the subprocess's peak working set on
Windows, `n/a` elsewhere), the step's budget and OK or OVER.

A budget is a light-flow target in seconds, not a rule, and it assumes the default of 500 notes. A step over
budget is printed OVER and is a candidate to strip if it is a nice-to-have. Exit 0 unless a scripted outcome
fails (a clean write must pass the guard, a credential-shaped write must be denied, a broken staged note must
block the gate, the lint must be clean, the briefing must name the vault) or, with --strict, a step is OVER.
Per-call hooks (the write guard, the session briefing) have the strictest budgets.

`--save` appends one CSV row (date, git short hash, notes, guidance documents, then milliseconds per step) to
~/.config/vault-kit/bench.csv or the file you name; `--compare` prints the last two rows with the percent
change per step and marks a step more than 20 percent slower. `--compare` alone reads the file and runs
nothing. Numbers are machine-specific: compare rows from one machine only.

Nothing is written outside the temporary folder and the CSV file. Python's cache for the subprocesses is
redirected into the temporary folder, and HOME and the git config are pointed at it too. Standard library only.
This tool is not part of any gate or hook.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

TOOLS = Path(__file__).resolve().parent
KIT = TOOLS.parent
PY = sys.executable
DEFAULT_CSV = Path.home() / ".config" / "vault-kit" / "bench.csv"
SEED = 1
REGRESSION_PERCENT = 20.0
CSV_LEAD = ["date", "commit", "notes", "guidance_docs"]

# Step names, in the order they print and the order the CSV columns follow.
FLOOR = "python start (floor)"
LINT = "vault_lint"
LINT_STAGED = "vault_lint --staged"
INDEX = "vault_index"
AUDIT = "vault_audit"
RETRIEVAL = "retrieval_check"
GUIDANCE = "vault_guidance"
GATE = "vault_gate run (staged note)"
RENAME = "vault_rename dry run (3 notes)"
GUARD_CLEAN = "write guard: clean Write"
GUARD_DENIED = "write guard: denied Write"
SESSION = "vault_session briefing"
LEAK = "leak_scan --staged"
SKILLS = "check_skills"
ALL_STEPS = [FLOOR, LINT, LINT_STAGED, INDEX, AUDIT, RETRIEVAL, GUIDANCE, GATE, RENAME, GUARD_CLEAN,
             GUARD_DENIED, SESSION, LEAK, SKILLS]

# Seconds a step should stay under at the default 500 notes so the flow feels light. The per-call hooks and the
# Python start are the strictest because they run on every tool call or every session. Tuned 2026-12-15 against
# the first baseline on a quiet machine: the two staged steps write the whole index to a temporary folder, about
# 2.7 ms a file on Windows, so they get 2.5 s; the rest were met as first set.
BUDGET: Dict[str, float] = {
    FLOOR: 0.15,
    GUARD_CLEAN: 0.40,
    GUARD_DENIED: 0.40,
    SESSION: 0.60,
    LINT: 1.50,
    LINT_STAGED: 2.50,
    INDEX: 2.50,
    AUDIT: 2.00,
    RETRIEVAL: 1.50,
    GUIDANCE: 1.50,
    GATE: 2.50,
    RENAME: 2.00,
    LEAK: 0.80,
    SKILLS: 0.60,
}

# Steps that run on every tool call or session start: the strictest budgets, and a regression here costs most.
PER_CALL = (FLOOR, GUARD_CLEAN, GUARD_DENIED, SESSION)

# ---------------------------------------------------------------- synthetic data

ADJ = ["Amber", "Brisk", "Cedar", "Dusty", "Eager", "Fabled", "Gentle", "Hollow", "Ivory", "Jolly", "Keen", "Lunar",
       "Mellow", "Nimble", "Opal", "Plain", "Quiet", "Rustic", "Silver", "Tidy", "Umber", "Velvet", "Wistful",
       "Yellow", "Zesty"]
NOUN1 = ["Anchor", "Beacon", "Canyon", "Delta", "Ember", "Forge", "Garden", "Harbor", "Island", "Junction", "Kettle",
         "Lantern", "Meadow", "Narrows", "Orchard", "Pasture", "Quarry", "Ridge", "Summit", "Timber", "Upland",
         "Valley", "Willow", "Yard", "Zephyr"]
NOUN2 = ["Ledger", "Router", "Catalog", "Archive", "Planner", "Gateway", "Monitor", "Registry", "Scheduler",
         "Tracker", "Library", "Journal", "Index", "Manifest", "Pipeline", "Console", "Compass", "Digest", "Report",
         "Roster", "Schema", "Ticker", "Vault", "Window", "Workbook"]
NOUN3 = ["Alpha", "Bravo", "Cobalt", "Dune", "Echo", "Fjord", "Glacier", "Heron", "Indigo", "Jasper", "Kestrel",
         "Lotus", "Marsh", "Nectar", "Onyx", "Prairie", "Quartz", "Raven", "Sable", "Tundra"]
TOPICS = ["billing", "claims", "cleanup", "deploys", "forecasts", "handoffs", "inventory", "intake", "metrics",
          "onboarding", "patching", "pricing", "quotas", "reviews", "routing", "schedules", "staffing", "testing",
          "uploads", "workflows"]
VERBS = ["handles", "tracks", "explains", "records", "coordinates", "documents", "summarizes", "checks"]
FACTS = ["runs every morning before the first review", "keeps a copy of the last three results",
         "is owned by the platform group and reviewed monthly", "waits for the upstream feed before it starts",
         "writes a short log that the next step reads", "retries twice and then asks a person",
         "uses the shared calendar for hand-offs", "stores only counts and pointers, never the raw rows",
         "was last changed after the quarter close", "lists its inputs in the table below"]


def pick_names(count: int, rng: random.Random) -> List[str]:
    """Returns `count` distinct plain Title Case names of three words (four when three cannot make enough)."""
    lists = [ADJ, NOUN1, NOUN2]
    total = len(ADJ) * len(NOUN1) * len(NOUN2)
    if count > total:
        lists.append(NOUN3)
        total *= len(NOUN3)
    if count > total:
        raise ValueError(f"cannot make {count} distinct names (the most is {total})")
    names = []
    for index in rng.sample(range(total), count):
        parts = []
        for words in reversed(lists):
            index, rest = divmod(index, len(words))
            parts.append(words[rest])
        names.append(" ".join(reversed(parts)))
    return names


class VaultInfo(NamedTuple):
    path: Path
    notes: List[str]          # the live notes, in creation order
    inbox: List[str]
    archive: List[str]
    docs: List[str]           # guidance documents
    questions: List[dict]


def profile_text(guidance: bool) -> str:
    """Returns the strict profile, with the guidance zone on when asked."""
    text = (KIT / "profiles" / "strict.yml").read_text(encoding="utf-8")
    if guidance:
        text = re.sub(r"(?m)^(\s*guidance:\s*)null", r"\1guidance", text, count=1)
    return text


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def note_text(name: str, summary: str, created: str, keys: Sequence[str] = (), topics: Sequence[str] = (),
              related: Sequence[str] = (), body: Sequence[str] = ()) -> str:
    head = ["---", "type: note", f"summary: {summary}", f"created: {created}"]
    if keys:
        head.append(f"keys: [{', '.join(keys)}]")
    if topics:
        head.append(f"topics: [{', '.join(topics)}]")
    if related:
        head.append(f"related: [{', '.join(related)}]")
    return "\n".join(head + ["---", "", f"# {name}", "", *body, ""])


def document_text(kind: str, name: str, summary: str, created: str, number: Optional[int], link: str) -> str:
    """Fills one of the kit's own guidance templates, so the document is as valid as the template."""
    text = (KIT / "templates" / "guidance" / f"{kind}.md").read_text(encoding="utf-8")
    for token, value in (("{{title}}", name), ("{{date}}", created), ("{{author}}", "Pat Example")):
        text = text.replace(token, value)
    text = re.sub(r"(?m)^summary:[ \t]*$", f"summary: {summary}", text, count=1)
    if kind == "adr" and number is not None:
        text = re.sub(r"(?m)^number:[ \t]*$", f"number: ADR-{number:03d}", text, count=1)
        text = text.replace("ADR-_TBD_", f"ADR-{number:03d}")
    return text.replace("## Revision history", f"See [[{link}]] for the background.\n\n## Revision history", 1)


DOC_KINDS = ["proposal", "design", "adr", "assessment", "reference", "review"]


def make_vault(path: Path, notes: int, guidance: bool = False, seed: int = SEED) -> VaultInfo:
    """Writes a deterministic synthetic vault under `path`: the same arguments always give the same bytes."""
    rng = random.Random(seed)
    inbox_count = max(1, notes // 20)
    archive_count = max(1, notes // 25)
    doc_count = max(1, notes // 10) if guidance else 0
    names = pick_names(notes + archive_count + doc_count, rng)
    live, archived, docs = names[:notes], names[notes:notes + archive_count], names[notes + archive_count:]
    path.mkdir(parents=True, exist_ok=True)
    (path / ".obsidian").mkdir(exist_ok=True)
    write(path / ".vault-kit.yml", profile_text(guidance))
    base = date(2026, 1, 1)

    def summary_for(index: int, name: str) -> Tuple[str, List[str]]:
        topics = rng.sample(TOPICS, 2)
        text = (f"{name} {rng.choice(VERBS)} {topics[0]} and {topics[1]} for the {name.split()[0].lower()} "
                f"team and {rng.choice(FACTS)}.")
        return text, topics

    questions = []
    for index, name in enumerate(live):
        summary, topics = summary_for(index, name)
        others = [live[j] for j in rng.sample(range(notes), min(4, notes)) if j != index][:3]
        body = [f"- {name.split()[1]} {rng.choice(FACTS)}." for _ in range(rng.randint(3, 6))]
        body += [f"- Related: [[{other}]]" for other in others[:2]]
        write(path / "notes" / f"{name}.md",
              note_text(name, summary, (base + timedelta(days=index % 300)).isoformat(), [f"svc-{index:04d}"],
                        topics, others[:2], body))
        if index % max(1, notes // 20) == 0 and len(questions) < 20:
            questions.append({"q": f"Which note {rng.choice(VERBS)} {topics[0]} for {name.lower()}?",
                              "expect": [name]})
    inbox = []
    for index in range(inbox_count):
        name = f"Capture {index + 1:03d}"
        inbox.append(name)
        write(path / "inbox" / f"{name}.md",
              note_text(name, f"A quick capture about {rng.choice(TOPICS)} to sort later.",
                        (base + timedelta(days=index)).isoformat(), body=[f"- {rng.choice(FACTS)}."]))
    for index, name in enumerate(archived):
        summary, topics = summary_for(index, name)
        write(path / "archive" / f"{name}.md",
              note_text(name, summary, (base + timedelta(days=index)).isoformat(), topics=topics,
                        body=[f"- {rng.choice(FACTS)}."]))
    adr_number = 0
    for index, name in enumerate(docs):
        kind = DOC_KINDS[index % len(DOC_KINDS)]
        adr_number += kind == "adr"
        summary, _ = summary_for(index, name)
        write(path / "guidance" / name / f"{name}.md",
              document_text(kind, name, summary, (base + timedelta(days=index % 200)).isoformat(),
                            adr_number if kind == "adr" else None, live[index % notes]))
    questions_file = path / "_meta" / "retrieval-questions.json"
    write(questions_file, json.dumps(questions, indent=2) + "\n")
    return VaultInfo(path, live, inbox, archived, docs, questions)


def bench_env(vault: Path, home: Path, pycache: Path) -> Dict[str, str]:
    """Returns the environment every subprocess gets: the synthetic vault, a scratch home, no deny list, quiet git."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("VAULT_") and k not in
           ("PYTHONPYCACHEPREFIX", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update({"VAULT_KIT_VAULT": str(vault), "VAULT_KIT_NO_DENYLIST": "1", "HOME": str(home),
                "USERPROFILE": str(home), "PYTHONPYCACHEPREFIX": str(pycache), "PYTHONIOENCODING": "utf-8",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
    return env


# ---------------------------------------------------------------- running and measuring

class Result(NamedTuple):
    seconds: float
    code: int
    out: str
    err: str
    peak: Optional[int]       # bytes, or None when it cannot be read cheaply


def peak_memory(proc: "subprocess.Popen") -> Optional[int]:
    """Returns the finished subprocess's peak working set in bytes on Windows, else None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        call = ctypes.WinDLL("kernel32").K32GetProcessMemoryInfo
        call.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        call.restype = wintypes.BOOL
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        if not call(wintypes.HANDLE(int(proc._handle)), ctypes.byref(counters), counters.cb):  # type: ignore[attr-defined]
            return None
        return int(counters.PeakWorkingSetSize) or None
    except Exception:
        return None


def run_once(argv: Sequence[str], env: Dict[str, str], cwd: Path, stdin: Optional[str] = None,
             timeout: int = 300) -> Result:
    """Runs one command to completion; the time includes starting the process, as a person would feel it."""
    start = time.perf_counter()
    proc = subprocess.Popen(list(argv), stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(cwd))
    try:
        out, err = proc.communicate(stdin.encode("utf-8") if stdin is not None else None, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
    seconds = time.perf_counter() - start
    return Result(seconds, proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"),
                  peak_memory(proc))


class Row(NamedTuple):
    name: str
    median: float             # seconds
    peak_mb: Optional[float]
    budget: Optional[float]
    codes_ok: bool            # every run exited with a code the step expects


def median_row(name: str, results: Sequence[Result], expect: Sequence[int]) -> Row:
    peaks = [r.peak for r in results if r.peak]
    return Row(name, statistics.median(r.seconds for r in results),
               statistics.median(peaks) / (1024 * 1024) if peaks else None, BUDGET.get(name),
               all(r.code in expect for r in results))


def over_budget(name: str, seconds: float, budgets: Optional[Dict[str, float]] = None) -> bool:
    limit = (BUDGET if budgets is None else budgets).get(name)
    return limit is not None and seconds > limit


def warm_cache(env: Dict[str, str]) -> None:
    """Compiles the tools into the redirected cache, untimed, so no step pays a cold start a real user would not."""
    subprocess.run([PY, "-m", "compileall", "-q", "-x", r"[\\/]test_", str(TOOLS)], env=env, capture_output=True,
                   timeout=300)


def git(vault: Path, env: Dict[str, str], *args: str, check: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", "-C", str(vault), *args], capture_output=True, env=env, timeout=120)
    if check and done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return done


def init_repo(vault: Path, env: Dict[str, str]) -> None:
    """Makes the vault a git repository with everything committed (before any hook exists)."""
    git(vault, env, "init", "-q")
    for key, value in (("user.name", "bench"), ("user.email", "bench" + "@" + "example.invalid"),
                       ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(vault, env, "config", key, value)
    git(vault, env, "add", "-A")
    git(vault, env, "commit", "-q", "-m", "synthetic vault")


def probe_note(name: str = "Bench Probe") -> str:
    return note_text(name, "A scratch note staged by the benchmark.", "2026-12-01", body=["- a clean line of text"])


class Step(NamedTuple):
    name: str
    argv: List[str]
    stdin: Optional[str] = None
    expect: Tuple[int, ...] = (0,)
    staged: bool = False      # needs a staged probe note while it runs
    cwd: Optional[Path] = None


def guard_payload(vault: Path, rel: str, content: str) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "Write",
            "tool_input": {"file_path": str(vault / rel), "content": content}, "cwd": str(vault)}


def fake_token() -> str:
    """A GitHub-token-shaped string, assembled at run time so this file holds no secret-shaped text."""
    return "gh" + "p_" + "aB3dE5gH7jK9" * 3


def plan(info: VaultInfo, scratch: Path, guidance: bool) -> List[Step]:
    """Returns the steps to time, in print order."""
    vault = info.path
    base = ["--vault", str(vault)]
    mapping = scratch / "rename-map.json"
    pairs = {name: f"{name} Revised" for name in info.notes[:3]}
    write(mapping, json.dumps(pairs))
    clean = guard_payload(vault, f"notes/Bench Clean.md", probe_note("Bench Clean"))
    denied = guard_payload(vault, "notes/Bench Denied.md", probe_note("Bench Denied") + f"- token {fake_token()}\n")
    session = {"hook_event_name": "SessionStart", "source": "startup", "session_id": "bench", "cwd": str(scratch)}
    steps = [
        Step(FLOOR, [PY, "-c", "pass"]),
        Step(LINT, [PY, str(TOOLS / "vault_lint.py"), *base]),
        Step(LINT_STAGED, [PY, str(TOOLS / "vault_lint.py"), *base, "--staged"], staged=True),
        Step(INDEX, [PY, str(TOOLS / "vault_index.py"), *base]),
        Step(AUDIT, [PY, str(TOOLS / "vault_audit.py"), *base]),
        Step(RETRIEVAL, [PY, str(TOOLS / "retrieval_check.py"), *base, "--min", "0"]),
    ]
    if guidance:
        steps.append(Step(GUIDANCE, [PY, str(TOOLS / "vault_guidance.py"), *base]))
    steps += [
        Step(GATE, [PY, str(TOOLS / "vault_gate.py"), "run", *base], staged=True),
        Step(RENAME, [PY, str(TOOLS / "vault_rename.py"), str(mapping), *base]),
        Step(GUARD_CLEAN, [PY, str(TOOLS / "vault_write_guard.py")], json.dumps(clean)),
        Step(GUARD_DENIED, [PY, str(TOOLS / "vault_write_guard.py")], json.dumps(denied)),
        Step(SESSION, [PY, str(TOOLS / "vault_session.py")], json.dumps(session)),
        Step(LEAK, [PY, str(TOOLS / "leak_scan.py"), "--staged"], staged=True, cwd=vault),
        Step(SKILLS, [PY, str(TOOLS / "check_skills.py")]),
    ]
    return steps


def stage_probe(vault: Path, env: Dict[str, str]) -> Path:
    probe = vault / "notes" / "Bench Probe.md"
    write(probe, probe_note())
    git(vault, env, "add", "notes/Bench Probe.md")
    return probe


def unstage_probe(vault: Path, env: Dict[str, str], probe: Path) -> None:
    git(vault, env, "reset", "-q", "--", "notes/Bench Probe.md", check=False)
    probe.unlink()


def time_steps(info: VaultInfo, runs: int, env: Dict[str, str], scratch: Path, guidance: bool) -> List[Row]:
    """Runs every step `runs` times against the synthetic vault and returns one Row each."""
    rows = []
    for step in plan(info, scratch, guidance):
        probe = stage_probe(info.path, env) if step.staged else None
        try:
            results = [run_once(step.argv, env, step.cwd or info.path, step.stdin) for _ in range(runs)]
        finally:
            if probe is not None:
                unstage_probe(info.path, env, probe)
        rows.append(median_row(step.name, results, step.expect))
    return rows


# ---------------------------------------------------------------- scripted checks

class Check(NamedTuple):
    name: str
    ok: bool
    detail: str
    seconds: float


def run_checks(info: VaultInfo, env: Dict[str, str], scratch: Path, guidance: bool) -> List[Check]:
    """Runs the scripted outcome checks on a vault that nothing has timed or indexed yet."""
    vault, found = info.path, []

    def check(name: str):
        def wrap(fn):
            start = time.perf_counter()
            try:
                ok, detail = fn()
            except Exception as error:  # a crashing check is a failing check
                ok, detail = False, f"{type(error).__name__}: {error}"
            found.append(Check(name, bool(ok), detail, time.perf_counter() - start))
            return fn
        return wrap

    def guard(rel: str, text: str) -> Result:
        return run_once([PY, str(TOOLS / "vault_write_guard.py")], env, vault, json.dumps(guard_payload(vault, rel, text)))

    @check("the lint on the synthetic vault is clean")
    def _():
        done = run_once([PY, str(TOOLS / "vault_lint.py"), "--vault", str(vault)], env, vault)
        errors = [line for line in done.out.splitlines() if line.startswith("ERROR")]
        return done.code == 0 and not errors, f"exit {done.code}, {len(errors)} error lines"

    if guidance:
        @check("the guidance lint on the synthetic documents is clean")
        def _():
            done = run_once([PY, str(TOOLS / "vault_guidance.py"), "--vault", str(vault)], env, vault)
            return done.code == 0, f"exit {done.code}"

    @check("a clean write passes the guard")
    def _():
        done = guard("notes/Bench Clean.md", probe_note("Bench Clean"))
        return done.code == 0 and '"deny"' not in done.out, f"exit {done.code}"

    @check("a credential-shaped write is denied")
    def _():
        done = guard("notes/Bench Denied.md", probe_note("Bench Denied") + f"- token {fake_token()}\n")
        return '"deny"' in done.out and fake_token() not in done.out, f"exit {done.code}"

    @check("the session briefing prints the vault line")
    def _():
        payload = {"hook_event_name": "SessionStart", "source": "startup", "session_id": "bench", "cwd": str(scratch)}
        done = run_once([PY, str(TOOLS / "vault_session.py")], env, scratch, json.dumps(payload))
        try:
            context = json.loads(done.out)["hookSpecificOutput"]["additionalContext"]
        except (ValueError, KeyError):
            context = ""
        return done.code == 0 and "Vault:" in context, f"exit {done.code}"

    @check("the rename dry run exits 0 and changes nothing")
    def _():
        mapping = scratch / "check-map.json"
        write(mapping, json.dumps({info.notes[0]: f"{info.notes[0]} Revised"}))
        done = run_once([PY, str(TOOLS / "vault_rename.py"), str(mapping), "--vault", str(vault)], env, vault)
        status = git(vault, env, "status", "--porcelain").stdout.decode("utf-8", "replace").strip()
        return done.code == 0 and not status, f"exit {done.code}, {len(status.splitlines())} changed files"

    @check("a broken staged note blocks the gate commit, even once the working copy is fixed")
    def _():
        install = run_once([PY, str(TOOLS / "vault_gate.py"), "install", "--vault", str(vault)], env, vault)
        if install.code:
            return False, f"install exit {install.code}: {install.err.strip()[:120]}"
        path = vault / "notes" / "Bench Broken.md"
        write(path, "no frontmatter here\n")
        git(vault, env, "add", "notes/Bench Broken.md")
        first = git(vault, env, "commit", "-q", "-m", "broken", check=False)
        write(path, probe_note("Bench Broken"))                          # fixed in the working tree only
        second = git(vault, env, "commit", "-q", "-m", "still broken", check=False)
        git(vault, env, "add", "notes/Bench Broken.md")                  # now stage the fix
        third = git(vault, env, "commit", "-q", "-m", "fixed", check=False)
        ok = first.returncode != 0 and second.returncode != 0 and third.returncode == 0
        return ok, f"exits {first.returncode}, {second.returncode}, {third.returncode} (want nonzero, nonzero, 0)"

    return found


# ---------------------------------------------------------------- static weight

class Weight(NamedTuple):
    files: int
    lines: int
    tool_files: int
    tool_lines: int
    test_files: int
    test_lines: int
    tests: int
    largest: List[Tuple[str, int]]


def count_lines(path: Path) -> int:
    try:
        return len(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return 0


def static_weight(tools: Path = TOOLS) -> Weight:
    """Counts the Python in `tools`; the test count is the number of `def test_` lines, which is close and free."""
    files = sorted(tools.glob("*.py"))
    sizes = {f.name: count_lines(f) for f in files}
    tests = [f for f in files if f.name.startswith("test_")]
    code = [f for f in files if not f.name.startswith("test_")]
    pattern = re.compile(r"^[ \t]+def test_", re.M)
    count = sum(len(pattern.findall(f.read_text(encoding="utf-8", errors="replace"))) for f in tests)
    largest = sorted(sizes.items(), key=lambda item: (-item[1], item[0]))[:5]
    return Weight(len(files), sum(sizes.values()), len(code), sum(sizes[f.name] for f in code), len(tests),
                  sum(sizes[f.name] for f in tests), count, largest)


def import_times(runs: int, env: Dict[str, str], scratch: Path, tools: Path = TOOLS) -> List[Tuple[str, float, Optional[float]]]:
    """Returns (module, median seconds to start Python and import it, peak MB) for each tool module."""
    out = []
    for path in sorted(tools.glob("*.py")):
        if path.name.startswith("test_") or path.stem == Path(__file__).stem:
            continue
        results = [run_once([PY, "-c", f"import {path.stem}"], env, tools) for _ in range(runs)]
        peaks = [r.peak for r in results if r.peak]
        out.append((path.stem, statistics.median(r.seconds for r in results),
                    statistics.median(peaks) / (1024 * 1024) if peaks else None))
    return out


# ---------------------------------------------------------------- output

def strip_candidates(rows: Sequence[Row]) -> List[str]:
    return [r.name for r in rows if over_budget(r.name, r.median)]


def render(rows: Sequence[Row], checks: Sequence[Check], weight: Optional[Weight] = None,
           imports: Optional[Sequence[Tuple[str, float, Optional[float]]]] = None, header: str = "") -> List[str]:
    lines = [header] if header else []
    if rows:
        width = max(len(r.name) for r in rows)
        lines += ["TIMING (median wall time of the runs; peak MB is the subprocess's peak working set)", "",
                  f"{'step':<{width}}  {'median ms':>9}  {'peak MB':>7}  {'budget':>7}  status"]
        for r in rows:
            peak = f"{r.peak_mb:7.1f}" if r.peak_mb is not None else f"{'n/a':>7}"
            budget = f"{r.budget:6.2f}s" if r.budget is not None else f"{'-':>7}"
            status = "FAIL" if not r.codes_ok else ("OVER" if over_budget(r.name, r.median) else "OK")
            lines.append(f"{r.name:<{width}}  {r.median * 1000:9.0f}  {peak}  {budget}  {status}")
        over = strip_candidates(rows)
        bad = [r.name for r in rows if not r.codes_ok]
        lines += ["", f"{len(over)} over budget" + (": " + "; ".join(over) if over else "")]
        if over:
            lines.append("An OVER step is a candidate to strip if it is a nice-to-have.")
            hot = [n for n in over if n in PER_CALL]
            if hot:
                lines.append("Over on a per-call path (felt most): " + "; ".join(hot))
        if bad:
            lines.append("Unexpected exit code from: " + "; ".join(bad))
    if checks:
        lines += ["", "SCRIPTED CHECKS", ""]
        lines += [f"{'PASS' if c.ok else 'FAIL'} {c.name}  ({c.seconds:.1f}s; {c.detail})" for c in checks]
        lines += ["", f"{sum(c.ok for c in checks)} of {len(checks)} scripted checks passed"]
    if weight:
        lines += ["", "STATIC WEIGHT (tools/)", "",
                  f"python files {weight.files}, {weight.lines} lines "
                  f"(tools {weight.tool_files} files, {weight.tool_lines} lines; "
                  f"tests {weight.test_files} files, {weight.test_lines} lines)",
                  f"test methods (counted by `def test_`): {weight.tests}",
                  "largest: " + ", ".join(f"{n} ({c})" for n, c in weight.largest)]
    if imports:
        floor = min(sec for _, sec, _ in imports)
        lines += ["", "IMPORT TIME (Python start plus `import module`, median ms)", ""]
        for name, sec, peak in imports:
            lines.append(f"{name:<22} {sec * 1000:6.0f} ms  (+{(sec - floor) * 1000:4.0f} over the fastest)"
                         + (f"  {peak:.1f} MB" if peak is not None else ""))
    return lines


# ---------------------------------------------------------------- the CSV log

def read_csv(path: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    if not path.is_file():
        return [], []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def csv_row(rows: Sequence[Row], when: str, commit: str, notes: int, docs: int) -> Dict[str, str]:
    out = {"date": when, "commit": commit, "notes": str(notes), "guidance_docs": str(docs)}
    for r in rows:
        out[r.name] = f"{r.median * 1000:.0f}"
    return out


def save_row(path: Path, row: Dict[str, str]) -> None:
    """Appends one row; if the columns changed since the file was made, rewrites it under the union of both."""
    header, old = read_csv(path)
    wanted = CSV_LEAD + ALL_STEPS
    merged = header + [c for c in wanted + [k for k in row if k not in wanted] if c not in header]
    path.parent.mkdir(parents=True, exist_ok=True)
    if merged == header:
        with open(path, "a", newline="", encoding="utf-8") as handle:
            csv.DictWriter(handle, fieldnames=merged, restval="").writerow(row)
        return
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=merged, restval="")
        writer.writeheader()
        writer.writerows(old + [row])


def percent_change(old: float, new: float) -> Optional[float]:
    return None if old <= 0 else (new - old) / old * 100.0


def compare_lines(path: Path, threshold: float = REGRESSION_PERCENT) -> Tuple[List[str], int]:
    """Returns the comparison of the last two rows and the number of regressions (more than `threshold` percent slower)."""
    header, data = read_csv(path)
    if len(data) < 2:
        return [f"compare: {path} holds {len(data)} row{'s' if len(data) != 1 else ''}; two are needed. "
                "Run with --save at least twice."], 0
    old, new = data[-2], data[-1]
    lines = [f"COMPARE {path}", f"old: {old.get('date', '?')} {old.get('commit', '?')}   "
             f"new: {new.get('date', '?')} {new.get('commit', '?')}"]
    if (old.get("notes"), old.get("guidance_docs")) != (new.get("notes"), new.get("guidance_docs")):
        lines.append(f"warning: the sizes differ (notes {old.get('notes')} -> {new.get('notes')}, guidance "
                     f"{old.get('guidance_docs')} -> {new.get('guidance_docs')}); the changes are not comparable")
    lines += ["", f"{'step':<34} {'old ms':>8} {'new ms':>8} {'change':>8}"]
    regressions = 0
    for name in [c for c in header if c not in CSV_LEAD]:
        try:
            before, after = float(old[name]), float(new[name])
        except (KeyError, ValueError, TypeError):
            continue
        pct = percent_change(before, after)
        flag = ""
        if pct is not None and pct > threshold:
            flag, regressions = "  REGRESSION", regressions + 1
        shown = f"{pct:+7.1f}%" if pct is not None else f"{'n/a':>8}"
        lines.append(f"{name:<34} {before:8.0f} {after:8.0f} {shown}{flag}")
    lines += ["", f"{regressions} regression{'s' if regressions != 1 else ''} over {threshold:g} percent"]
    return lines, regressions


# ---------------------------------------------------------------- main

def kit_commit() -> str:
    """Returns the kit's git short hash, with a trailing + when the working tree has uncommitted changes."""
    try:
        head = subprocess.run(["git", "-C", str(KIT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=20)
        if head.returncode:
            return "unknown"
        dirty = subprocess.run(["git", "-C", str(KIT), "status", "--porcelain"], capture_output=True, text=True,
                               timeout=20).stdout.strip()
        return head.stdout.strip() + ("+" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--notes", type=int, default=500, help="live notes in the synthetic vault (default 500)")
    parser.add_argument("--runs", type=int, default=5, help="runs per step; the median is reported (default 5)")
    parser.add_argument("--guidance", action="store_true", help="turn the guidance zone on, with notes/10 documents")
    parser.add_argument("--seed", type=int, default=SEED, help="seed for the generated vault (default 1)")
    parser.add_argument("--strict", action="store_true", help="exit 1 when a step is over budget")
    parser.add_argument("--save", nargs="?", const=str(DEFAULT_CSV), metavar="FILE",
                        help=f"append one row of median milliseconds to FILE (default {DEFAULT_CSV})")
    parser.add_argument("--compare", nargs="?", const=str(DEFAULT_CSV), metavar="FILE",
                        help="print the last two rows with the percent change; alone, it runs nothing")
    parser.add_argument("--no-static", action="store_true", help="skip the static weight and import times")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.notes < 3:
        parser.error("--notes must be at least 3 (the rename dry run takes three)")
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    for out in (sys.stdout, sys.stderr):
        if hasattr(out, "reconfigure"):
            out.reconfigure(encoding="utf-8", errors="replace")
    if args.compare and not args.save:
        text, _ = compare_lines(Path(args.compare))
        print("\n".join(text))
        return 0
    with tempfile.TemporaryDirectory(prefix="vault-kit-bench-") as tmp:
        root = Path(tmp)
        home, scratch = root / "home", root / "scratch"
        home.mkdir()
        scratch.mkdir()
        timed = make_vault(root / "timing", args.notes, args.guidance, args.seed)
        env = bench_env(timed.path, home, root / "pycache")
        init_repo(timed.path, env)
        warm_cache(env)
        rows = time_steps(timed, args.runs, env, scratch, args.guidance)
        fresh = make_vault(root / "checks", args.notes, args.guidance, args.seed)
        check_env = bench_env(fresh.path, home, root / "pycache")
        init_repo(fresh.path, check_env)
        checks = run_checks(fresh, check_env, scratch, args.guidance)
        weight = imports = None
        if not args.no_static:
            weight = static_weight()
            imports = import_times(args.runs, env, scratch)
    header = (f"vault-kit bench: {args.notes} notes, {len(timed.docs)} guidance documents, {args.runs} runs, "
              f"python {sys.version.split()[0]} on {sys.platform}, kit {kit_commit()}")
    print("\n".join(render(rows, checks, weight, imports, header)))
    if args.save:
        save_row(Path(args.save), csv_row(rows, date.today().isoformat(), kit_commit(), args.notes, len(timed.docs)))
        print(f"\nsaved one row to {args.save}")
        if args.compare:
            text, _ = compare_lines(Path(args.compare))
            print("\n" + "\n".join(text))
    failed = any(not c.ok for c in checks) or any(not r.codes_ok for r in rows)
    slow = args.strict and any(over_budget(r.name, r.median) for r in rows)
    return 1 if failed or slow else 0


if __name__ == "__main__":
    sys.exit(main())
