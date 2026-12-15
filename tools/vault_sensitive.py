"""Finds credentials and personal data in text bound for a vault or a repository.

A vault can sit in a synced folder that copies a file the moment it is written, so the scan runs
before the write (from an agent hook) and before a commit (from a git hook). It reports only
what is new relative to the file as it stands, so an address already in a note never blocks an
edit to it.

Every rule blocks. Patterns that cannot tell a row-level value from an aggregate or
a platform id, such as money amounts or long digit runs, are left out deliberately:
the vault is full of counts and ids, and a rule that fires on them is noise that
writers learn to ignore. A prod money figure is sensitive by its environment and
period, not its shape, so the `file-cabinet` and `doc-arch` skills carry that rule.

A finding never exposes its value outside this module. `describe` reports the
rule, the location and the length, so the guard cannot copy the value it is
protecting into a transcript or a log.
"""

from __future__ import annotations

import base64
import bisect
import functools
import re
from collections.abc import Callable
from collections import namedtuple
from pathlib import Path

ALLOW_FILE = Path(__file__).resolve().parent / "vault_sensitive_allow.txt"

RULE_NAMES = {
    "jwt": "a signed JSON web token",
    "bearer": "a literal bearer token",
    "basic-auth": "a literal basic-auth header",
    "private-key": "a private key",
    "conn-secret": "a password or account key",
    "sas-sig": "a storage SAS signature",
    "databricks-pat": "a Databricks personal access token",
    "ado-pat": "an Azure DevOps personal access token",
    "github-token": "a GitHub token",
    "slack-token": "a Slack token",
    "stripe-key": "a Stripe live key",
    "google-api-key": "a Google API key",
    "aws-key": "an AWS access key",
    "aad-secret": "an Entra ID client secret",
    "ssn": "a US social security number",
    "card": "a payment card number",
    "email": "a personal email address",
}

# Rules that find a credential, as opposed to personal data. A shell command that names the
# vault is judged on these alone.
CREDENTIAL_RULES = frozenset(RULE_NAMES) - {"ssn", "card", "email"}

# Every pattern here is linear in the text: a match can only start where a token starts (a
# lookbehind on the token's own characters), so a long run of token characters is read once
# and not once per position inside it.
SIMPLE_RULES = (
    ("jwt", re.compile(r"(?<![\w-])eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}")),
    ("bearer", re.compile(r"\bBearer\s+((?=[A-Za-z0-9._~+/-]*\d)"
                          r"[A-Za-z0-9._~+/-]{20,}=*)")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")),
    ("sas-sig", re.compile(r"[?&]sig=([A-Za-z0-9%/+]{20,})")),
    ("databricks-pat", re.compile(r"\bdapi[0-9a-f]{32}(?:-\d)?\b")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("slack-token", re.compile(r"\bxox[abprso]-[A-Za-z0-9-]{20,}")),
    ("stripe-key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{16,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])")),
    ("conn-secret", re.compile(r"(?i)(?<![A-Za-z0-9])(?:AccountKey|SharedAccessKey)=[A-Za-z0-9+/]{30,}={0,2}")),
    ("ado-pat", re.compile(r"(?i)(?<![A-Za-z0-9])(?:pat|token|password|pwd|secret|key)[\"'`*]{0,2}[ \t]*[:=][ \t]*"
                           r"[\"']?(?=[a-z2-7]*[2-7])([a-z2-7]{52})(?![A-Za-z0-9])")),
    ("aad-secret", re.compile(r"(?<![\w~.-])[A-Za-z0-9_~.]{3}\dQ~"
                              r"[A-Za-z0-9_~.-]{31,34}(?![\w~.-])")),
)
BASIC_AUTH = re.compile(r"(?i)\bAuthorization[\"'`]?[ \t]*[:=,]?[ \t]*[\"']?Basic[ \t]+([A-Za-z0-9+/]{16,}={0,2})")
CONN_SECRET = re.compile(
    r"(?<![A-Za-z0-9])(?P<key>password|passwd|pwd|account[_-]?key|shared[_-]?access[_-]?key|"
    r"client[_-]?secret|api[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key|secret|token)"
    r"[\"'`]?\*{0,2}[ \t]*[:=]\*{0,2}[ \t]*"
    r"(?:\"(?P<dq>[^\"\n]{4,200})\"|'(?P<sq>[^'\n]{4,200})'|(?P<bare>[^\s'\";,]{6,}))",
    re.I)
WEAK_KEYS = ("secret", "token")
PATH_VALUE = re.compile(r"^(?:[A-Za-z]:)?[/\\~]")
PASSWORD_KEYS = ("password", "passwd", "pwd")
URL_CREDENTIAL = re.compile(r"(?i)(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^\s:/@]*:([^\s/@;]+)@")
# What a value must look like to be a stand-in rather than a credential: an explicit list, so a
# real password that happens to hold a bracket, a dollar sign or only letters is still found.
PLACEHOLDER = re.compile(
    r"^(?i:(?:[*x•.#-]+|redacted|change[-_ ]?me|placeholder|example|sample|dummy|none|null|nil|true|false"
    r"|required|optional|unset|empty|blank|hidden|masked|string|secret|password|passwd|token|tbd|todo|n/?a))$"
    r"|^(?i:your[-_ ].+)$"
    r"|^<[^<>]*>$|^\[[^\[\]]*\]$|^\{\{.*\}\}$"
    r"|^\$\{?[A-Za-z_][\w:.-]*\}?$|^\$\(.*\)$|^%[A-Za-z_]\w*%$"
    r"|^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$|^[a-z]+(?:-[a-z]+)+$"
    r"|^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$|^[A-Za-z_][\w.]*\([^()]*\)$|^[A-Za-z_][\w.]*\[(?:.*\])?$|(?i:environ|getenv)"
    r"|^(?i:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$",
    re.S)
SSN_FORMATTED = re.compile(
    r"(?<![\d-])(?!000|666|9\d\d)\d{3}([- ])(?!00)\d{2}\1(?!0000)\d{4}(?![\d-])")
SSN_BARE = re.compile(r"(?<!\d)\d{9}(?!\d)")
SSN_WORD = re.compile(r"\b(?:ssn|social security|tax id|taxpayer id)\b", re.I)
CARD_DIGITS = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
CARD_PREFIX = re.compile(r"^(?:4|5[1-5]|2(?:2[2-9]|[3-6]\d|7[01]|720)|3[47]|6011|65)")
CARD_WORD = re.compile(r"\b(?:card|visa|mastercard|amex|pan)\b", re.I)
EMAIL = re.compile(
    r"(?<![\w.+%-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
    r"\.[A-Za-z]{2,})(?![\w-])")
KEYWORD_WINDOW = 40


# One match: the rule, its normalised value, and the 1-based line. A namedtuple, not a dataclass:
# `dataclasses` imports `inspect`, which costs about 30 ms on every guard start.
Finding = namedtuple("Finding", "rule value line")


def _line_finder(text: str) -> Callable[[int], int]:
    """Returns a function giving the 1-based line number of a character offset.

    Newline offsets are found once per text, so a text with many matches costs
    one pass rather than one per match, which keeps a large write inside the
    guard's deadline.
    """
    newlines = [m.start() for m in re.finditer("\n", text)]
    return lambda pos: bisect.bisect_left(newlines, pos) + 1


def _near(pattern: re.Pattern[str], text: str, start: int, end: int) -> bool:
    """Says whether `pattern` occurs within the keyword window of a match."""
    return bool(pattern.search(
        text[max(0, start - KEYWORD_WINDOW):end + KEYWORD_WINDOW]))


def _luhn(digits: str) -> bool:
    """Says whether a digit string passes the Luhn checksum."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


@functools.lru_cache(maxsize=None)
def load_allow(path: Path = ALLOW_FILE) -> tuple[set[str], set[str]]:
    """Reads the email allowlist as (exact addresses, domains).

    A line starting with `@` allows that domain and every subdomain, matched
    on label boundaries so `@core.windows.net` covers
    `acct.dfs.core.windows.net` but not `evilcore.windows.net`. A missing file
    allows nothing, which over-blocks rather than exposes. Cached, because
    a baseline scan calls this once per file in the store.
    """
    exact, domains = set(), set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return exact, domains
    for raw in lines:
        entry = raw.split("#", 1)[0].strip().lower()
        if entry.startswith("@"):
            domains.add(entry[1:])
        elif "@" in entry:
            exact.add(entry)
    return exact, domains


def _email_allowed(address: str, host: str, allow: tuple[set[str], set[str]]) -> bool:
    """Says whether an address is on the allowlist by itself or its domain."""
    exact, domains = allow
    return address in exact or any(
        host == d or host.endswith("." + d) for d in domains)


def _is_url_userinfo(text: str, start: int) -> bool:
    """Says whether the match at `start` is the userinfo part of a URL.

    `https://org@dev.azure.com` and `abfss://box@acct.dfs...` are hosts, not
    people. The token is everything back to the last whitespace or bracket,
    and only an address straight after `scheme://` counts, so one in a link's
    path or query, such as a chat link's `?users=`, is still a person.
    """
    head = text[max(0, start - 200):start]
    token = re.split(r"[\s(<\[\"'`]", head)[-1]
    if "://" not in token:
        return False
    return not re.search(r"[/?#=&,]", token.rsplit("://", 1)[1])


def _is_basic_credential(token: str) -> bool:
    """Says whether a Basic header's token decodes to `user:password` text."""
    try:
        decoded = base64.b64decode(token + "=" * (-len(token) % 4), validate=True).decode("utf-8")
    except ValueError:
        return False
    return ":" in decoded and decoded.isprintable()


def _conn_value(text: str, m: re.Match[str]) -> str | None:
    """Returns the credential a keyword assignment holds, or None when it holds a stand-in.

    A quoted value may hold spaces. An unquoted value made only of letters is a word as much
    as a password, so it counts only when it ends its line: `password = Summerhouse` is found,
    `password: stored in Key Vault` is not. `secret` and `token` alone are prose words, so they
    need a value that mixes letters and digits.
    """
    key = re.sub(r"[_-]", "", m.group("key").lower())
    quoted = m.group("dq") or m.group("sq")
    value = quoted or m.group("bare")
    if PLACEHOLDER.search(value) or (key == "pwd" and PATH_VALUE.match(value)):
        return None
    if quoted and re.search(r"\s", value) and key not in PASSWORD_KEYS:
        return None
    if key in WEAK_KEYS and not (len(value) >= 8 and re.fullmatch(r"[A-Za-z0-9_+/=.~-]+", value)
                                 and re.search(r"[A-Za-z]", value) and re.search(r"\d", value)):
        return None
    if not quoted and value.isalpha():
        end = text.find("\n", m.end())
        if text[m.end():end if end >= 0 else len(text)].strip(" \t\r,;)}]"):
            return None
    return value


def scan(text: str, allow: tuple[set[str], set[str]] | None = None) -> list[Finding]:
    """Returns every credential or personal-data match in `text`, in order."""
    allow = load_allow() if allow is None else allow
    line = _line_finder(text)
    found: list[Finding] = []
    for rule, pattern in SIMPLE_RULES:
        for m in pattern.finditer(text):
            found.append(Finding(rule, m.group(0), line(m.start())))
    for m in BASIC_AUTH.finditer(text):
        if _is_basic_credential(m.group(1)):
            found.append(Finding("basic-auth", m.group(1), line(m.start())))
    for m in CONN_SECRET.finditer(text):
        value = _conn_value(text, m)
        if value is not None:
            found.append(Finding("conn-secret", value, line(m.start())))
    for m in URL_CREDENTIAL.finditer(text):
        if not PLACEHOLDER.search(m.group(1)):
            found.append(Finding("conn-secret", m.group(1), line(m.start())))
    for m in SSN_FORMATTED.finditer(text):
        found.append(Finding("ssn", re.sub(r"\D", "", m.group(0)), line(m.start())))
    for m in SSN_BARE.finditer(text):
        if _near(SSN_WORD, text, m.start(), m.end()):
            found.append(Finding("ssn", m.group(0), line(m.start())))
    for m in CARD_DIGITS.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if (13 <= len(digits) <= 19 and CARD_PREFIX.match(digits)
                and _luhn(digits) and _near(CARD_WORD, text, m.start(), m.end())):
            found.append(Finding("card", digits, line(m.start())))
    for m in EMAIL.finditer(text):
        address, host = m.group(0).lower(), m.group(2).lower()
        if _is_url_userinfo(text, m.start()) or _email_allowed(address, host, allow):
            continue
        found.append(Finding("email", address, line(m.start())))
    return sorted(found, key=lambda f: f.line)


def keys(findings: list[Finding]) -> set[tuple[str, str]]:
    """Returns the (rule, value) identities of findings, for use as a baseline."""
    return {(f.rule, f.value) for f in findings}


def new_findings(text: str, baseline: set[tuple[str, str]],
                 allow: tuple[set[str], set[str]] | None = None) -> list[Finding]:
    """Returns findings in `text` whose (rule, value) is not in `baseline`.

    Identity is the rule plus the normalised value, not a substring test: a
    card's digits that already exist as a plain job id are still a new card.
    """
    return [f for f in scan(text, allow) if (f.rule, f.value) not in baseline]


DIGIT_RULES = ("ssn", "card")


def describe(finding: Finding, where: str) -> str:
    """Names a finding's rule, location and length, never any of its value.

    SSN and card values are normalised to their digits, so their length is
    stated in digits: `123-45-6789` is reported as 9 digits, not 9 characters.
    """
    unit = "digits" if finding.rule in DIGIT_RULES else "characters"
    return (f"{where} line {finding.line}: {RULE_NAMES[finding.rule]} "
            f"({len(finding.value)} {unit})")
