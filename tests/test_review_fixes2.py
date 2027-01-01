"""Altri test di regressione. Tutti i dati sono sintetici."""

import json

import pytest

import hook
from model_router.classifier import classify

from test_hook import make_mr, payload, rows, run


@pytest.mark.parametrize(
    "prompt", ["formatta il file", "rinomina la variabile piano", "rename the plan var"]
)
def test_routine_wins_over_hard_marker(prompt):
    assert classify(prompt).cls == "routine"


@pytest.mark.parametrize(
    "prompt",
    [
        "Debug why the list view crashes when the cache is empty",
        "refactor the format function",
    ],
)
def test_hard_verb_not_routine(prompt):
    assert classify(prompt).cls != "routine"


def test_frontier_still_beats_routine():
    # caso riportato: "strategy" e un termine frontier, quindi vince su "formatta"
    assert classify("formatta strategy.py").cls == "frontier"


def test_long_ack_is_not_context_ack():
    assert classify("ok " + "parola " * 20).rule != "context_ack"
    assert classify("ok vai").rule == "context_ack"


def _ev(model, mid):
    return json.dumps({"type": "assistant", "message": {"id": mid, "model": model}})


def test_transcript_skips_synthetic(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text(_ev("claude-real-1", "a") + "\n" + _ev("<synthetic>", "b") + "\n")
    assert hook._transcript_model(str(p)) == "claude-real-1"


def test_short_hard_is_silent(tmp_path):
    mr = make_mr(tmp_path, "active")
    res = run(mr, payload(prompt="debug this now"))
    assert res.returncode == 0 and res.stdout == b""
    row = rows(mr)[0]
    assert row["action"] == "silent_short"
    assert row["rule"] == "hard_marker"
    assert row["words"] == 3
    assert len(json.dumps(row)) < 4096


def test_routine_short_still_advised(tmp_path):
    mr = make_mr(tmp_path, "active")
    assert run(mr, payload()).stdout


def test_rotate_failure_still_logs(tmp_path, monkeypatch):
    def boom(path):
        raise OSError("x")

    monkeypatch.setattr(hook, "_do_rotate", boom)
    p = tmp_path / "logs"
    p.mkdir()
    (p / "router.jsonl").write_bytes(b"x" * hook.ROTATE_BYTES)
    hook._log(str(tmp_path), {"a": 1})
    assert (p / "router.jsonl").read_bytes().endswith(b'{"a": 1}\n')
