"""Caricamento della mappa classe -> modello, con override locale opzionale."""

import json
from pathlib import Path

CLASSES = ("routine", "standard", "hard", "frontier")
SCHEMA_VERSION = 1


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON non valido in {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"schema_version deve essere {SCHEMA_VERSION} in {path}")
    if not isinstance(data.get("classes"), dict):
        raise ValueError(f"campo classes mancante o non valido in {path}")
    return data


def load_map(path=None, local_path=None) -> dict:
    """Carica la mappa generica e vi applica l'override locale, se presente."""
    base_path = (
        Path(path) if path is not None else Path(__file__).parent / "router-map.json"
    )
    local = (
        Path(local_path)
        if local_path is not None
        else base_path.parent / "router-map.local.json"
    )
    generic = _read(base_path)
    classes = {name: dict(fields) for name, fields in generic["classes"].items()}
    if local.is_file():
        for name, fields in _read(local)["classes"].items():
            if name in classes and isinstance(fields, dict):
                classes[name].update(fields)
    return {"schema_version": SCHEMA_VERSION, "classes": classes}
