"""Lettura dei transcript JSONL di Claude Code, con dedup per message.id.

Un messaggio API viene scritto in più righe con lo stesso message.id: vale
l'ultima, perché è quella con l'usage finale. Il contenuto dei messaggi non
viene mai letto né stampato, solo i campi di metadati e usage.
"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

BROKEN_LIMIT = 0.01  # oltre l'1% di righe rotte la lettura si ferma


@dataclass(frozen=True)
class AssistantMessage:
    message_id: str
    model: str
    session_id: str
    timestamp: str
    is_sidechain: bool
    effort: str | None
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    source: str


@dataclass
class ReadStats:
    lines: int = 0  # righe non vuote
    broken: int = 0  # righe non JSON (o JSON non oggetto)
    assistant_lines: int = 0  # righe assistant con message.id valido
    unique: int = 0  # message.id distinti


def iter_lines(path, stats: ReadStats | None = None) -> Iterator[dict]:
    """Rende gli oggetti JSON di un file, riga per riga.

    Salta le righe vuote e quelle che iniziano con `#`; le righe rotte non sollevano, vengono contate
    in `stats` se passato.
    """
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            if not raw.strip() or raw.startswith("#"):
                continue  # vuote e intestazione `# synthetic` delle fixture
            if stats is not None:
                stats.lines += 1
            try:
                obj = json.loads(raw)
            except ValueError:
                obj = None
            if not isinstance(obj, dict):
                if stats is not None:
                    stats.broken += 1
                continue
            yield obj


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _parse(obj: dict, source: str) -> AssistantMessage | None:
    if obj.get("type") != "assistant":
        return None
    msg = obj.get("message")
    if not isinstance(msg, dict):
        return None
    message_id = msg.get("id")
    if not isinstance(message_id, str) or not message_id:
        return None
    usage = msg.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    effort = obj.get("effort")
    return AssistantMessage(
        message_id=message_id,
        model=str(msg.get("model") or ""),
        session_id=str(obj.get("sessionId") or ""),
        timestamp=str(obj.get("timestamp") or ""),
        is_sidechain=bool(obj.get("isSidechain", False)),
        effort=effort if isinstance(effort, str) else None,
        input_tokens=_int(usage.get("input_tokens")),
        output_tokens=_int(usage.get("output_tokens")),
        cache_creation_input_tokens=_int(usage.get("cache_creation_input_tokens")),
        cache_read_input_tokens=_int(usage.get("cache_read_input_tokens")),
        source=source,
    )


def read_messages_with_stats(
    paths: Iterable[str | Path],
) -> tuple[list[AssistantMessage], ReadStats]:
    """Messaggi assistant deduplicati per message.id su tutti i file.

    Tiene l'ultima occorrenza; l'ordine è quello di prima comparsa.
    ValueError se le righe rotte superano l'1% delle righe non vuote.
    """
    stats = ReadStats()
    by_id: dict[str, AssistantMessage] = {}
    for path in paths:
        for obj in iter_lines(path, stats):
            m = _parse(obj, str(path))
            if m is None:
                continue
            stats.assistant_lines += 1
            # riassegnare una chiave esistente non cambia la sua posizione
            by_id[m.message_id] = m
    stats.unique = len(by_id)
    if stats.lines and stats.broken / stats.lines > BROKEN_LIMIT:
        raise ValueError(
            "righe rotte oltre soglia: %d su %d (limite %.0f%%)"
            % (stats.broken, stats.lines, BROKEN_LIMIT * 100)
        )
    return list(by_id.values()), stats


def read_messages(paths: Iterable[str | Path]) -> list[AssistantMessage]:
    return read_messages_with_stats(paths)[0]


def iter_transcripts(root: str | Path) -> list[Path]:
    """I *.jsonl sotto root, ricorsivamente, in ordine."""
    return sorted(Path(root).rglob("*.jsonl"))
