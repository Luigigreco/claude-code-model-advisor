"""Exclusion rules: decide when the router hook must stay silent.

Rules come from a local JSON file (never versioned). Every failure to load
yields None, so the caller stays silent instead of raising.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

DEFAULT_FILENAME = "exclusions.local.json"


@dataclass(frozen=True)
class Exclusions:
    cwd_contains: tuple[str, ...]
    prompt_prefixes: tuple[str, ...]
    entrypoints: tuple[str, ...]


def _str_tuple(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return tuple(value)


def load_exclusions(path: str | Path) -> Exclusions | None:
    """Read the JSON file; return None on any problem (never raises)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # schema_version e' facoltativo; se c'e' deve valere 1.
    if not isinstance(data, dict) or data.get("schema_version", 1) != 1:
        return None
    fields: dict[str, tuple[str, ...]] = {}
    for key in ("cwd_contains", "prompt_prefixes", "entrypoints"):
        parsed = _str_tuple(data.get(key, []))
        if parsed is None:
            return None
        fields[key] = parsed
    return Exclusions(**fields)


def _prompt_matches(prompt: str, prefix: str) -> bool:
    text = prompt.strip().lower()
    pre = prefix.strip().lower()
    if not pre or not text.startswith(pre):
        return False
    rest = text[len(pre) :]
    return rest == "" or rest[0].isspace()


def is_excluded(
    excl: Exclusions,
    cwd: str | None,
    prompt: str | None,
    entrypoint: str | None = None,
) -> bool:
    if cwd:
        norm = cwd if cwd.endswith("/") else cwd + "/"
        if any(frag and frag in norm for frag in excl.cwd_contains):
            return True
    if prompt and prompt.strip():
        if any(_prompt_matches(prompt, p) for p in excl.prompt_prefixes):
            return True
    return bool(entrypoint) and entrypoint in excl.entrypoints
