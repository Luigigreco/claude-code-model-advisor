"""Decisione di routing: silenzio, consiglio di delega o avviso /model."""

from __future__ import annotations

from functools import lru_cache

from model_router.routermap import CLASSES, load_map

PHASES = ("trial", "active")
_UNKNOWN = -1

_FRONTIER_TEXT = "Complex task: consider /model to switch to the frontier model."


_map_path: str | None = None


def use_map(path=None) -> None:
    """Imposta il file della mappa usato da decide() e svuota la cache."""
    global _map_path
    _map_path = path
    _class_map.cache_clear()


@lru_cache(maxsize=1)
def _class_map() -> dict:
    return load_map(_map_path)["classes"]


def _rank(model_id) -> int:
    """Rango di costo della classe del modello, -1 se sconosciuto."""
    if not isinstance(model_id, str) or not model_id:
        return _UNKNOWN
    needle = model_id.lower()
    classes = _class_map()
    for idx, name in enumerate(CLASSES):
        entry = classes.get(name, {})
        for key in ("model", "alias"):
            value = entry.get(key)
            if isinstance(value, str) and value and value.lower() in needle:
                return idx
    return _UNKNOWN


def _delegate(classe: str) -> dict:
    entry = _class_map()[classe]
    model, effort = entry["model"], entry["effort"]
    return {
        "action": "delegate",
        "class": classe,
        "model": model,
        "effort": effort,
        "text": (
            f"{classe.capitalize()} task: consider delegating it to a subagent "
            f"with model {model} and {effort} effort."
        ),
    }


def decide(classe, fase, parent_model=None):
    """Restituisce None (silenzio) oppure un dict con il consiglio."""
    if fase not in PHASES or classe not in CLASSES:
        return None
    parent = _rank(parent_model)
    if classe == "routine":
        if parent == _UNKNOWN or parent > CLASSES.index("routine"):
            return _delegate("routine")
        return None
    if classe == "standard":
        if parent > CLASSES.index("standard"):
            return _delegate("standard")
        return None
    if classe == "hard":
        if parent != _UNKNOWN and parent < CLASSES.index("hard"):
            return _delegate("hard")
        return None
    if parent == CLASSES.index("frontier"):
        return None
    return {
        "action": "advise_model_command",
        "class": "frontier",
        "text": _FRONTIER_TEXT,
    }
