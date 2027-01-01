"""Prompt classifier: five classes, rule-based, Italian and English.

Rules are evaluated in order: empty, ack (context, only if words <= ACK_MAX_WORDS), frontier,
routine (verb at the head, short), hard, context_short, hard_length, standard.
The prompt text is never logged or printed.
"""

from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

CLASSES = ("context", "routine", "standard", "hard", "frontier")

CONTEXT_MAX_WORDS = 8  # assunzione senza fonte; da calibrare sui propri log
HARD_MIN_WORDS = 60  # assunzione senza fonte; da calibrare sui propri log
ACK_MAX_WORDS = 15  # assunzione: copre conferme di 13 parole; da calibrare sui log
ROUTINE_MAX_WORDS = 30  # assunzione senza fonte; da calibrare sui propri log

# Acknowledgement / deictic openers (prompt must START with one of these).
ACK_IT = (
    "fallo",
    "si",
    "ok",
    "procedi",
    "continua",
    "quello",
    "questo",
    "correggi quello",
    "riprendi",
    "vai",
)
ACK_EN = ("do it", "yes", "continue", "that", "fix that")

FRONTIER_IT = (
    "dimostra",
    "progetta da zero",
    "strategia",
    "analisi approfondita",
    "confronta le alternative",
    "red team",
)
FRONTIER_EN = (
    "prove",
    "design from scratch",
    "strategy",
    "in-depth analysis",
    "trade-offs",
)

HARD_IT = (
    "architettura",
    "refactor",
    "debug",
    "perche fallisce",
    "piano",
    "migra",
)
HARD_EN = (
    "architecture",
    "refactor",
    "debug",
    "why does it fail",
    "plan",
    "migrate",
)

ROUTINE_IT = (
    "rinomina",
    "formatta",
    "traduci",
    "elenca",
    "cerca",
    "conta",
    "aggiorna la data",
    "correggi il refuso",
)
ROUTINE_EN = (
    "rename",
    "format",
    "translate",
    "list",
    "find",
    "count",
    "fix typo",
)

FUNCTION_WORDS_IT = frozenset({"il", "la", "che", "di", "per", "non", "è"})


class Classification(NamedTuple):
    cls: str
    lang: str
    rule: str
    words: int


def _fold(text: str) -> str:
    """Lowercase and strip accents; used only for comparison."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _alternation(terms: tuple[str, ...]) -> str:
    return "|".join(re.escape(_fold(t)).replace(r"\ ", r"\s+") for t in terms)


def _contains(terms: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{_alternation(terms)})\b")


def _starts_with(terms: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(rf"^(?:{_alternation(terms)})\b")


_ACK = _starts_with(ACK_IT + ACK_EN)
_FRONTIER = _contains(FRONTIER_IT + FRONTIER_EN)
_HARD = _contains(HARD_IT + HARD_EN)
_ROUTINE = _starts_with(ROUTINE_IT + ROUTINE_EN)
_LEADING_PUNCT = re.compile(r"^[\W_]+")
_TOKEN = re.compile(r"\w+")


def _detect_lang(prompt: str) -> str:
    tokens = _TOKEN.findall(prompt.lower())
    return "it" if any(t in FUNCTION_WORDS_IT for t in tokens) else "en"


def classify(prompt: str | None) -> Classification:
    """Classify a prompt; empty or None yields context with rule "empty"."""
    if prompt is None or not prompt.strip():
        return Classification("context", "en", "empty", 0)
    words = len(prompt.split())
    lang = _detect_lang(prompt)
    folded = _LEADING_PUNCT.sub("", _fold(prompt.strip()))

    if words <= ACK_MAX_WORDS and _ACK.search(folded):
        return Classification("context", lang, "context_ack", words)
    if _FRONTIER.search(folded):
        return Classification("frontier", lang, "frontier_marker", words)
    # Routine solo con il verbo meccanico in testa: "rinomina la variabile piano"
    # e routine anche se contiene un marker hard; "Debug why ..." no.
    if words <= ROUTINE_MAX_WORDS and _ROUTINE.search(folded):
        return Classification("routine", lang, "routine_verb", words)
    if _HARD.search(folded):
        return Classification("hard", lang, "hard_marker", words)
    if words <= CONTEXT_MAX_WORDS:
        return Classification("context", lang, "context_short", words)
    if words > HARD_MIN_WORDS:
        return Classification("hard", lang, "hard_length", words)
    return Classification("standard", lang, "standard_default", words)
