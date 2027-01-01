"""Segnali di insoddisfazione estratti dai transcript JSONL.

Sette segnali. Il testo dei prompt viene solo
confrontato con le regex: non è mai stampato, salvato né restituito.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from model_router.transcripts import ReadStats, iter_lines

SIGNALS = (
    "interruzione_utente",
    "correzione_utente",
    "richiesta_rifacimento",
    "tool_error_con_retry",
    "cambio_modello_manuale",
    "risposta_troncata",
    "ripresa_tema_stesso_messaggio",
)

SHORT_PROMPT = 150
INTERRUPT_PREFIX = "[Request interrupted by user"
MODEL_COMMAND = "<command-name>/model</command-name>"

CORRECTION_RE = re.compile(
    r"^\s*(no(?![\w'’])(?!\s+(problem|worries|worry|prob|need|one|thanks|thank\s+you)\b)|sbagliato|errato"
    r"|non è (così|questo)|non va bene|non funziona)",
    re.IGNORECASE,
)
REDO_RE = re.compile(r"\b(rifai|riprova|ripeti|riscrivi|di nuovo)\b", re.IGNORECASE)
RESUME_RE = re.compile(
    r"\b(come dicevo|ti avevo (già )?(detto|chiesto)|ripeto)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class SignalEvent:
    name: str
    session_id: str
    timestamp: str
    prev_model: str | None
    prev_message_id: str | None


def _texts(content) -> list[str]:
    """Testi di un content (stringa o lista di blocchi text)."""
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [
            b["text"]
            for b in content
            if isinstance(b, dict) and isinstance(b.get("text"), str)
        ]
    return []


def _is_typed(obj: dict, content) -> bool:
    if not isinstance(content, str) or obj.get("isMeta") is True:
        return False
    origin = obj.get("origin")
    human = origin == "human" or (
        isinstance(origin, dict) and origin.get("kind") == "human"
    )
    return human and obj.get("promptSource") in ("typed", "queued")


def _blocks(content, kind: str) -> list[dict]:
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == kind]


def _extract_file(path, stats: ReadStats) -> list[SignalEvent]:
    events: list[SignalEvent] = []
    prev_model: dict[str, str | None] = {}  # per sessione
    prev_id: dict[str, str | None] = {}
    tool_names: dict[str, str] = {}  # tool_use_id -> name
    # errori in attesa del messaggio assistant successivo
    pending: list[tuple[str, SignalEvent]] = []  # (tool name, evento)
    target: str | None = None  # message.id dell'assistant che segue l'errore

    for obj in iter_lines(path, stats):
        if obj.get("isSidechain") is True:
            continue
        kind = obj.get("type")
        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue
        sid = str(obj.get("sessionId") or "")
        ts = str(obj.get("timestamp") or "")

        def emit(name: str, sid=sid, ts=ts) -> SignalEvent:
            ev = SignalEvent(name, sid, ts, prev_model.get(sid), prev_id.get(sid))
            events.append(ev)
            return ev

        if kind == "assistant":
            mid = msg.get("id")
            mid = mid if isinstance(mid, str) and mid else None
            content = msg.get("content")
            for b in _blocks(content, "tool_use"):
                if isinstance(b.get("id"), str) and isinstance(b.get("name"), str):
                    tool_names[b["id"]] = b["name"]
            if pending:
                if target is None:
                    target = mid
                if mid is not None and mid == target:
                    used = {b.get("name") for b in _blocks(content, "tool_use")}
                    for item in [p for p in pending if p[0] in used]:
                        events.append(item[1])
                        pending.remove(item)
                else:
                    pending.clear()
                    target = None
            if mid is not None and msg.get("stop_reason") == "max_tokens":
                if mid != prev_id.get(sid):  # una sola volta per messaggio
                    emit("risposta_troncata")
            if mid is not None:
                prev_model[sid] = str(msg.get("model") or "") or None
                prev_id[sid] = mid
            continue

        if kind != "user":
            continue
        content = msg.get("content")
        texts = _texts(content)
        if any(t.startswith(INTERRUPT_PREFIX) for t in texts):
            emit("interruzione_utente")
        if any(MODEL_COMMAND in t for t in texts):
            emit("cambio_modello_manuale")
        for b in _blocks(content, "tool_result"):
            if b.get("is_error") is True:
                name = tool_names.get(str(b.get("tool_use_id")))
                if name:
                    ev = SignalEvent(
                        "tool_error_con_retry",
                        sid,
                        ts,
                        prev_model.get(sid),
                        prev_id.get(sid),
                    )
                    pending.append((name, ev))
                    target = None
        if _is_typed(obj, content) and len(content) < SHORT_PROMPT:
            if CORRECTION_RE.search(content) and prev_id.get(sid) is not None:
                emit("correzione_utente")
            if REDO_RE.search(content):
                emit("richiesta_rifacimento")
            if RESUME_RE.search(content):
                emit("ripresa_tema_stesso_messaggio")
    return events


def extract_signals(paths: Iterable[str | Path]) -> list[SignalEvent]:
    """Eventi di segnale di tutti i file, in ordine di riga.

    Le righe rotte sono contate da `iter_lines` e non sollevano.
    """
    stats = ReadStats()
    out: list[SignalEvent] = []
    for path in paths:
        out.extend(_extract_file(path, stats))
    return out


def count_signals(events: Iterable[SignalEvent]) -> dict[str, int]:
    counts = dict.fromkeys(SIGNALS, 0)
    for ev in events:
        counts[ev.name] += 1
    return counts
