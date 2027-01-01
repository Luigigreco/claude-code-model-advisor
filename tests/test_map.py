import json
import re

import pytest

from model_router import load_map
from model_router.routermap import CLASSES


def _write(p, classes, version=1):
    p.write_text(json.dumps({"schema_version": version, "classes": classes}))
    return p


def _generic(tmp_path):
    return _write(
        tmp_path / "router-map.json",
        {
            "routine": {"model": "claude-a", "effort": "low", "source": "s"},
            "hard": {"model": "claude-b", "effort": "high", "source": "s"},
        },
    )


def test_package_map_valid():
    m = load_map()
    assert tuple(m["classes"]) == CLASSES
    for name, c in m["classes"].items():
        assert c["source"]
        assert re.fullmatch(r"claude-[a-z0-9.-]+", c["model"])
        if name != "frontier":
            assert "fable" not in json.dumps(c)


def test_package_map_effort_has_source_and_assumption():
    # ogni effort delegato cita la sua fonte e dichiara l'assunzione
    for c in load_map()["classes"].values():
        assert c["assumption"].strip()
        if c["delivery"] == "delegate":
            assert c["effort"]
            assert c["effort_source"].startswith("https://")


def test_local_overrides_field(tmp_path):
    g = _generic(tmp_path)
    loc = _write(tmp_path / "router-map.local.json", {"hard": {"model": "claude-z"}})
    c = load_map(g, loc)["classes"]["hard"]
    assert c["model"] == "claude-z"
    assert c["effort"] == "high"


def test_local_missing_class_falls_back(tmp_path):
    g = _generic(tmp_path)
    loc = _write(tmp_path / "router-map.local.json", {"hard": {"model": "claude-z"}})
    assert load_map(g, loc)["classes"]["routine"]["model"] == "claude-a"


def test_local_unknown_class_ignored(tmp_path):
    g = _generic(tmp_path)
    loc = _write(tmp_path / "router-map.local.json", {"nuova": {"model": "claude-q"}})
    assert "nuova" not in load_map(g, loc)["classes"]


def test_local_absent_uses_generic(tmp_path):
    g = _generic(tmp_path)
    m = load_map(g)
    assert m["classes"]["hard"]["model"] == "claude-b"
    assert m["schema_version"] == 1


def test_wrong_schema_version_raises(tmp_path):
    g = _write(tmp_path / "router-map.json", {}, version=2)
    with pytest.raises(ValueError):
        load_map(g)


def test_local_wrong_schema_version_raises(tmp_path):
    g = _generic(tmp_path)
    loc = _write(tmp_path / "router-map.local.json", {}, version=2)
    with pytest.raises(ValueError):
        load_map(g, loc)


def test_local_broken_json_raises(tmp_path):
    g = _generic(tmp_path)
    loc = tmp_path / "router-map.local.json"
    loc.write_text("{rotto")
    with pytest.raises(ValueError, match="router-map.local.json"):
        load_map(g, loc)
