"""Loads a vault profile: the small file that says which parts of the kit a vault turns on.

    from vault_profile import load_profile, find_profile
    profile = load_profile(find_profile(vault_path))
    profile.enabled_zones()        # {"inbox": "inbox", "notes": "notes", ...}

A profile is YAML, but only a tiny subset of it, read here without any library:

- `key: value` lines, and one level of nesting (a key with nothing after it, then indented `key: value` lines);
- scalars: plain words, "double quoted" and 'single quoted' text, whole numbers, `true`, `false`, `null` or `~`;
- inline lists such as `[type, summary, created]`;
- `#` comments, on their own line or after a value.

Anything else is refused with the line number: tabs, block lists (`- item`), a second level of nesting,
a repeated key. The values are checked too, so a typo in a key or an unknown zone fails loudly instead of
quietly turning a check off. See docs/profiles.md for the schema.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

HERE = Path(__file__).resolve().parent
PROFILE_FILE = ".vault-kit.yml"
USER_CONFIG = Path.home() / ".config" / "vault-kit" / "config.yml"
VAULT_ENV = "VAULT_KIT_VAULT"
EXAMPLE_DIR = HERE.parent / "profiles"
DEFAULT_PROFILE = EXAMPLE_DIR / "strict.yml"

PROFILES = ("light", "strict")
LAYOUTS = ("folders", "hubs")
NAMES = ("title", "date-title")
ZONE_ROLES = ("inbox", "notes", "someday", "archive", "topics", "systems", "sop", "guidance")
DEFAULT_REQUIRED = {"light": ("type", "created"), "strict": ("type", "summary", "created")}
ALWAYS_REQUIRED = ("type", "created")
KEYS = {
    "profile": None, "layout": None, "zones": None, "names": None, "style_note": None, "allowlist": None,
    "fields": ("required",),
    "checks": ("pre_commit_lint", "retrieval", "audit_days", "fact_check", "warn_root_files"),
    "tags": ("vocabulary",),
}

_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_FIELD_NAME = re.compile(r"[a-z][a-z0-9_]*")
_FOLDER_ILLEGAL = re.compile(r'[/\\:*?"<>|]')
_ESCAPES = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "/": "/"}


class ProfileError(ValueError):
    """A profile that cannot be read, or does not follow the schema."""


@dataclass(frozen=True)
class Profile:
    """A validated profile, with every optional key filled in."""

    name: str
    layout: str
    zones: Dict[str, Optional[str]]
    required: Tuple[str, ...]
    names: str
    pre_commit_lint: bool
    retrieval: bool
    audit_days: Optional[int]
    fact_check: bool
    tags_vocabulary: Optional[str]
    style_note: Optional[str]
    allowlist: Optional[str]
    source: str = "<profile>"
    warn_root_files: bool = True

    def zone_folder(self, role: str) -> Optional[str]:
        """Returns the folder a zone role maps to, or None when the role is off."""
        return self.zones.get(role)

    def enabled_zones(self) -> Dict[str, str]:
        """Returns {role: folder} for the zones that are on, in the schema's role order."""
        return {role: self.zones[role] for role in ZONE_ROLES if self.zones.get(role)}


# ---- the YAML-subset reader -------------------------------------------------------------------

def _fail(source: str, number: Optional[int], message: str) -> ProfileError:
    return ProfileError(f"{source}:{number}: {message}" if number else f"{source}: {message}")


def _strip_comment(text: str) -> str:
    """Cuts a `#` comment off a line, leaving a `#` inside quotes or glued to a word."""
    quote = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote == '"':
            if ch == "\\":
                i += 1
            elif ch == '"':
                quote = None
        elif quote == "'":
            if ch == "'":
                quote = None
        elif ch in "\"'" and (i == 0 or text[i - 1] in " \t[,:"):
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1] in " \t"):
            return text[:i]
        i += 1
    return text


def _read_quoted(text: str, start: int, source: str, number: int) -> Tuple[str, int]:
    """Reads a quoted scalar beginning at `start`; returns (value, index after the closing quote)."""
    quote, out, i = text[start], [], start + 1
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == "\\":
            if i + 1 >= len(text) or text[i + 1] not in _ESCAPES:
                raise _fail(source, number, "a double-quoted value has an escape YAML does not know")
            out.append(_ESCAPES[text[i + 1]])
            i += 2
        elif ch == quote:
            if quote == "'" and text[i + 1:i + 2] == "'":
                out.append("'")
                i += 2
            else:
                return "".join(out), i + 1
        else:
            out.append(ch)
            i += 1
    raise _fail(source, number, "a quoted value is not closed on its line")


def _plain(text: str, source: str, number: int) -> Any:
    """Converts an unquoted scalar: null, a boolean, a whole number or a string."""
    if text in ("", "~", "null", "Null", "NULL"):
        return None
    if text in ("true", "True", "TRUE"):
        return True
    if text in ("false", "False", "FALSE"):
        return False
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    if text[0] in "{&*!|>%@`" or text.startswith(("- ", "? ")):
        raise _fail(source, number, f"a value starting with `{text[0]}` is not supported: quote it")
    if ": " in text or text.endswith(":"):
        raise _fail(source, number, "an unquoted value holds a colon and space: quote it")
    return text


def _flow_list(text: str, source: str, number: int) -> List[Any]:
    """Reads an inline list of scalars such as `[a, "b c", 3]`."""
    items: List[Any] = []
    i, n = 1, len(text)
    while True:
        while i < n and text[i] in " \t":
            i += 1
        if i >= n:
            raise _fail(source, number, "a `[` list is not closed with `]` on its line")
        if text[i] == "]":
            i += 1
            break
        if text[i] in "\"'":
            value, i = _read_quoted(text, i, source, number)
            items.append(value)
        else:
            j = i
            while j < n and text[j] not in ",]":
                j += 1
            item = text[i:j].strip()
            if not item or "[" in item:
                raise _fail(source, number, "an inline list holds an empty or nested item")
            items.append(_plain(item, source, number))
            i = j
        while i < n and text[i] in " \t":
            i += 1
        if i < n and text[i] == ",":
            i += 1
        elif i < n and text[i] != "]":
            raise _fail(source, number, "an inline list item is followed by text instead of `,` or `]`")
    if text[i:].strip():
        raise _fail(source, number, "text follows the closing `]` of an inline list")
    return items


def _value(text: str, source: str, number: int) -> Any:
    """Converts the text after `key:` (comment already removed) into a Python value."""
    text = text.strip()
    if text[:1] in ("\"", "'"):
        value, end = _read_quoted(text, 0, source, number)
        if text[end:].strip():
            raise _fail(source, number, "text follows the closing quote of a value")
        return value
    if text[:1] == "[":
        return _flow_list(text, source, number)
    return _plain(text, source, number) if text else None


def parse_yaml_subset(text: str, source: str = "<profile>") -> Dict[str, Any]:
    """Reads the YAML subset described in the module docstring into nested dicts and lists."""
    data: Dict[str, Any] = {}
    section: Optional[str] = None
    child_indent: Optional[int] = None
    for number, raw in enumerate(text.lstrip("﻿").splitlines(), 1):
        lead = raw[:len(raw) - len(raw.lstrip(" \t"))]
        if "\t" in lead:
            raise _fail(source, number, "indent with spaces, not tabs")
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        content = line.lstrip(" ")
        indent = len(line) - len(content)
        if content == "-" or content.startswith("- "):
            raise _fail(source, number, "block lists (`- item`) are not supported: write the list as `[a, b]`")
        key, colon, rest = content.partition(":")
        key = key.strip()
        if not colon or not _KEY.fullmatch(key) or (rest and rest[0] not in " \t"):
            raise _fail(source, number, "expected `key: value`")
        value_text = rest.strip()
        if indent == 0:
            if key in data:
                raise _fail(source, number, f"key `{key}` appears twice")
            section, child_indent = (key, None) if not value_text else (None, None)
            data[key] = _value(value_text, source, number) if value_text else None
            continue
        if section is None:
            raise _fail(source, number, "indented line with no section above it (one level of nesting only)")
        if child_indent is None:
            child_indent = indent
        elif indent != child_indent:
            raise _fail(source, number, "inconsistent indentation (one level of nesting only)")
        if data[section] is None:
            data[section] = {}
        if key in data[section]:
            raise _fail(source, number, f"key `{section}.{key}` appears twice")
        data[section][key] = _value(value_text, source, number) if value_text else None
    return data


# ---- validation -------------------------------------------------------------------------------

def _choice(value: Any, allowed: Tuple[str, ...], name: str, source: str) -> str:
    if value not in allowed:
        raise _fail(source, None, f"`{name}` must be one of {', '.join(allowed)}, not {value!r}")
    return value


def _flag(value: Any, name: str, source: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(source, None, f"`{name}` must be true or false, not {value!r}")
    return value


def _text_or_none(value: Any, name: str, source: str) -> Optional[str]:
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise _fail(source, None, f"`{name}` must be text or null, not {value!r}")
    return value


def _folder(role: str, value: Any, source: str) -> Optional[str]:
    """Checks one zone's folder name: a plain single folder, not a path, and not one the kit ignores."""
    if value is None:
        return None
    problem = None
    if not isinstance(value, str) or isinstance(value, bool):
        problem = "must be a folder name or null"
    elif not value.strip() or value != value.strip():
        problem = "must not be empty or have leading or trailing spaces"
    elif _FOLDER_ILLEGAL.search(value) or value in (".", ".."):
        problem = "must be one folder name: no slash, colon or other path character"
    elif value[0] in "._":
        problem = "must not start with `.` or `_`: those folders are never notes"
    if problem:
        raise _fail(source, None, f"`zones.{role}` {problem}, not {value!r}")
    return value


def _check_keys(data: Dict[str, Any], source: str) -> None:
    for key, value in data.items():
        if key not in KEYS:
            raise _fail(source, None, f"unknown key `{key}` (known: {', '.join(sorted(KEYS))})")
        allowed = KEYS[key]
        if allowed is None:
            continue
        if value is not None and not isinstance(value, dict):
            raise _fail(source, None, f"`{key}` must hold indented `key: value` lines")
        for sub in value or {}:
            if sub not in allowed:
                raise _fail(source, None, f"unknown key `{key}.{sub}` (known: {', '.join(allowed)})")


def _required(value: Any, profile_name: str, source: str) -> Tuple[str, ...]:
    if value is None:
        return DEFAULT_REQUIRED[profile_name]
    if not isinstance(value, list) or not value:
        raise _fail(source, None, "`fields.required` must be a list such as [type, summary, created]")
    for item in value:
        if not isinstance(item, str) or not _FIELD_NAME.fullmatch(item):
            raise _fail(source, None, f"`fields.required` holds {item!r}, which is not a lowercase field name")
    if len(set(value)) != len(value):
        raise _fail(source, None, "`fields.required` names a field twice")
    missing = [name for name in ALWAYS_REQUIRED if name not in value]
    if missing:
        raise _fail(source, None, f"`fields.required` must include {', '.join(ALWAYS_REQUIRED)} "
                                  f"(missing {', '.join(missing)})")
    return tuple(value)


def build_profile(data: Dict[str, Any], source: str = "<profile>") -> Profile:
    """Validates parsed profile data and returns a Profile, or raises ProfileError."""
    _check_keys(data, source)
    if data.get("profile") is None:
        raise _fail(source, None, "`profile` is required: light or strict")
    name = _choice(data["profile"], PROFILES, "profile", source)
    zones_in = data.get("zones")
    if not isinstance(zones_in, dict) or not zones_in:
        raise _fail(source, None, "`zones` is required: indented `role: folder` lines")
    zones: Dict[str, Optional[str]] = {role: None for role in ZONE_ROLES}
    for role, folder in zones_in.items():
        if role not in zones:
            raise _fail(source, None, f"unknown zone `{role}` (known: {', '.join(ZONE_ROLES)})")
        zones[role] = _folder(role, folder, source)
    taken: Dict[str, str] = {}
    for role in ZONE_ROLES:
        folder = zones[role]
        if folder and folder.lower() in taken:
            raise _fail(source, None, f"zones `{taken[folder.lower()]}` and `{role}` use the same folder {folder!r}")
        if folder:
            taken[folder.lower()] = role
    if not taken:
        raise _fail(source, None, "`zones` turns every zone off, so there is nothing to read")
    fields = data.get("fields") or {}
    checks = data.get("checks") or {}
    tags = data.get("tags") or {}
    days = checks.get("audit_days")
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or days < 1):
        raise _fail(source, None, f"`checks.audit_days` must be a whole number of days or null, not {days!r}")
    flags = {}
    for key, default in (("pre_commit_lint", name == "strict"), ("retrieval", name == "strict"),
                         ("fact_check", name == "strict"), ("warn_root_files", name == "strict")):
        flags[key] = default if key not in checks or checks[key] is None else _flag(checks[key], f"checks.{key}", source)
    return Profile(
        name=name,
        layout=_choice(data.get("layout", "folders"), LAYOUTS, "layout", source),
        zones=zones,
        required=_required(fields.get("required"), name, source),
        names=_choice(data.get("names", "title"), NAMES, "names", source),
        pre_commit_lint=flags["pre_commit_lint"],
        retrieval=flags["retrieval"],
        audit_days=days,
        fact_check=flags["fact_check"],
        warn_root_files=flags["warn_root_files"],
        tags_vocabulary=_text_or_none(tags.get("vocabulary"), "tags.vocabulary", source),
        style_note=_text_or_none(data.get("style_note"), "style_note", source),
        allowlist=_text_or_none(data.get("allowlist"), "allowlist", source),
        source=source,
    )


def parse_profile(text: str, source: str = "<profile>") -> Profile:
    """Reads and validates profile text."""
    return build_profile(parse_yaml_subset(text, source), source)


def load_profile(path: Path) -> Profile:
    """Reads and validates a profile file; every problem is a ProfileError that names the file."""
    path = Path(path)
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError as error:
        raise ProfileError(f"{path}: cannot read the profile ({error.strerror or error})") from None
    except UnicodeDecodeError:
        raise ProfileError(f"{path}: the profile is not valid UTF-8") from None
    return parse_profile(text, str(path))


def find_profile(vault: Path, explicit: Optional[Path] = None) -> Path:
    """Returns the profile file to use: the named one, else `<vault>/.vault-kit.yml`, else the strict example."""
    if explicit:
        return Path(explicit)
    candidate = Path(vault) / PROFILE_FILE
    return candidate if candidate.is_file() else DEFAULT_PROFILE


def resolve_vault(explicit: Optional[Path] = None, cwd: Optional[Path] = None,
                  env: Optional[Mapping[str, str]] = None, config_file: Optional[Path] = None) -> Path:
    """Resolves the vault path: explicit path, cwd with .obsidian/ or .vault-kit.yml, VAULT_KIT_VAULT, config.yml, else cwd."""
    if explicit is not None:
        return Path(explicit).expanduser()
    here = Path.cwd() if cwd is None else Path(cwd)
    if (here / ".obsidian").is_dir() or (here / PROFILE_FILE).is_file():
        return here
    environ = os.environ if env is None else env
    from_env = (environ.get(VAULT_ENV) or "").strip()
    if from_env:
        return Path(from_env).expanduser()
    cfg = USER_CONFIG if config_file is None else Path(config_file)
    if cfg.is_file():
        try:
            text = cfg.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise ProfileError(f"{cfg}: cannot read the user config ({error})") from None
        data = parse_yaml_subset(text, str(cfg))
        vault_val = _text_or_none(data.get("vault"), "vault", str(cfg))
        if vault_val:
            return Path(vault_val).expanduser()
    return here
