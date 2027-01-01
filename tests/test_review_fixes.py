"""Test di regressione. Tutti i dati sono sintetici."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import hook
from model_router import decide as decide_mod
from model_router.classifier import classify
from model_router.signals import extract_signals

ROOT = Path(__file__).resolve().parent.parent
HOOK = str(ROOT / "src" / "hook.py")
REC = str(ROOT / "src" / "reconcile.py")
MAP = ROOT / "src" / "model_router" / "router-map.json"
TYPED = {"origin": "human", "promptSource": "typed"}


# routine solo con il verbo in testa
@pytest.mark.parametrize(
    "prompt",
    [
        "Debug why the list view crashes when the cache is empty",
        "refactor the format function",
        "Spiega come funziona la lista degli ordini e come si conta il totale",
    ],
)
def test_routine_verb_not_in_head_is_not_routine(prompt):
    assert classify(prompt).cls != "routine"


@pytest.mark.parametrize(
    "prompt", ["rinomina questa variabile", "rename this variable", "  Rename x"]
)
def test_routine_verb_at_head(prompt):
    assert classify(prompt).cls == "routine"


def test_ack_beats_routine_and_markers_beat_short():
    assert classify("ok rinomina tutto").rule == "context_ack"
    assert classify("debug this now").cls == "hard"


@pytest.mark.parametrize("text", ["no", "No.", "no, sbagliato", "No! è sbagliato"])
def test_correction_plain_no(tmp_path, text):
    assert _signal_names(tmp_path, text) == ["correzione_utente"]


@pytest.mark.parametrize(
    "text",
    [
        "No problem, vai avanti",
        "no worries",
        "nope",
        "no need",
        "No one told me",
        "no thanks",
        "No thank you",
    ],
)
def test_correction_no_problem_is_not(tmp_path, text):
    assert _signal_names(tmp_path, text) == []


def _signal_names(tmp_path, text):
    rows = [
        {"type": "assistant", "sessionId": "s", "message": {"id": "m1", "content": []}},
        {
            "type": "user",
            "sessionId": "s",
            "message": {"content": text},
            **TYPED,
        },
    ]
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return [e.name for e in extract_signals([p])]


# use_map
def test_use_map_switches_and_resets(tmp_path):
    custom = json.loads(MAP.read_text())
    custom["classes"]["routine"]["model"] = "custom-routine-x"
    p = tmp_path / "m.json"
    p.write_text(json.dumps(custom))
    try:
        decide_mod.use_map(str(p))
        assert decide_mod.decide("routine", "active")["model"] == "custom-routine-x"
    finally:
        decide_mod.use_map(None)
    assert decide_mod.decide("routine", "active")["model"] == "claude-haiku-5-5"


def _transcript(path, events):
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return str(path)


def _asst(model, side=False):
    ev = {"type": "assistant", "message": {"model": model}}
    if side:
        ev["isSidechain"] = True
    return ev


def test_parent_model_from_transcript(tmp_path):
    tp = _transcript(
        tmp_path / "t.jsonl",
        [_asst("claude-opus-5-5"), _asst("claude-haiku-5-5", side=True)],
    )
    assert hook._parent_model({"transcript_path": tp}) == "claude-opus-5-5"


def test_parent_model_input_wins_and_dict(tmp_path):
    tp = _transcript(tmp_path / "t.jsonl", [_asst("claude-opus-5-5")])
    assert hook._parent_model({"model": "m1", "transcript_path": tp}) == "m1"
    assert hook._parent_model({"model": {"id": "m2"}}) == "m2"


def test_parent_model_errors_give_none(tmp_path):
    assert hook._parent_model({"transcript_path": str(tmp_path / "nope")}) is None
    assert hook._parent_model({"transcript_path": 5}) is None
    assert hook._parent_model({}) is None


def test_parent_model_reads_only_tail(tmp_path):
    p = tmp_path / "t.jsonl"
    filler = json.dumps({"type": "user", "pad": "x" * 1000})
    lines = [json.dumps(_asst("claude-old-model"))] + [filler] * 400
    lines.append(json.dumps(_asst("claude-new-model")))
    p.write_text("\n".join(lines) + "\n")
    assert hook._parent_model({"transcript_path": str(p)}) == "claude-new-model"


def _mr(tmp_path, phase="active"):
    mr = tmp_path / "mr"
    mr.mkdir()
    (mr / "router-map.json").write_text(MAP.read_text())
    (mr / "config.json").write_text(
        json.dumps({"phase": phase, "trial_fraction": 0.5, "seed": "s" * 100})
    )
    (mr / "exclusions.local.json").write_text('{"cwd_contains": ["/nomatch/"]}')
    return mr


def _hook(mr, payload):
    env = dict(os.environ, MODEL_ROUTER_HOME=str(mr))
    env.pop("MODEL_ROUTER_DISABLE", None)
    return subprocess.run(
        [sys.executable, HOOK],
        input=json.dumps(payload).encode(),
        env=env,
        capture_output=True,
    )


def _log_rows(mr):
    p = mr / "logs" / "router.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def test_hook_uses_transcript_parent_model(tmp_path):
    mr = _mr(tmp_path)
    hard = "Debug why the list view crashes when the cache is empty"
    sonnet = _transcript(tmp_path / "s.jsonl", [_asst("claude-sonnet-5-5")])
    opus = _transcript(tmp_path / "o.jsonl", [_asst("claude-opus-5-5")])
    base = {"session_id": "p", "cwd": "/x/", "prompt": hard}
    out = _hook(mr, {**base, "transcript_path": sonnet}).stdout
    assert b"claude-opus-5-5" in out
    assert _hook(mr, {**base, "transcript_path": opus}).stdout == b""


def test_hook_decide_error_is_logged_without_message(tmp_path):
    mr = _mr(tmp_path)
    (mr / "router-map.json").write_text("{not json SECRETTEXT")
    res = _hook(mr, {"session_id": "e", "cwd": "/x/", "prompt": "rinomina x"})
    assert res.returncode == 0 and res.stdout == b""
    row = _log_rows(mr)[0]
    assert row["action"] == "error_decide"
    assert row["error"] == "ValueError"
    assert "SECRETTEXT" not in json.dumps(row)


def test_hook_log_fields(tmp_path):
    mr = _mr(tmp_path)
    _hook(mr, {"session_id": "f", "cwd": "/x/", "prompt": "ok"})
    row = _log_rows(mr)[0]
    assert row["context_dependent"] is True
    assert row["seed"] == "s" * 64
    assert (mr / "logs").stat().st_mode & 0o777 == 0o700


def test_rotate_rechecks_size_under_lock(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    path = logs / "router.jsonl"
    path.write_bytes(b"x" * 10)
    monkeypatch.setattr(hook, "ROTATE_BYTES", 5)
    calls = []
    real = hook._do_rotate
    monkeypatch.setattr(hook, "_do_rotate", lambda p: (calls.append(p), real(p)))
    hook._rotate(str(path))
    assert calls and (logs / "router.jsonl.1").exists()
    assert (logs / ".rotate.lock").exists()
    # sotto soglia dopo il lock: nessuna rotazione
    path.write_bytes(b"x")
    calls.clear()
    hook._rotate(str(path))
    assert not calls


@pytest.mark.skipif(not os.path.exists("/usr/bin/python3"), reason="no system python")
def test_hook_runs_on_system_python(tmp_path):
    mr = _mr(tmp_path)
    env = dict(os.environ, MODEL_ROUTER_HOME=str(mr))
    res = subprocess.run(
        ["/usr/bin/python3", HOOK],
        input=b'{"prompt":"x"}',
        env=env,
        capture_output=True,
    )
    assert res.returncode == 0 and res.stdout == b""


# reconcile
def _sha(t, n=16):
    return hashlib.sha256(t.encode()).hexdigest()[:n]


def _row(sid, text, model="haiku"):
    return {
        "session_id": sid,
        "prompt_sha": _sha(text),
        "model": model,
        "advised": True,
    }


def _ev(kind, sid, content, **extra):
    return {"type": kind, "sessionId": sid, "message": {"content": content}, **extra}


def _call(model="haiku"):
    return {"type": "tool_use", "name": "Agent", "input": {"model": model}}


def _write(path, items):
    path.write_text("\n".join(json.dumps(i) for i in items) + "\n")


def _reconcile(tmp_path, log_rows, events, extra=()):
    (tmp_path / "logs").mkdir(exist_ok=True)
    (tmp_path / "tr").mkdir(exist_ok=True)
    _write(tmp_path / "logs" / "router.jsonl", log_rows)
    _write(tmp_path / "tr" / "t.jsonl", events)
    res = subprocess.run(
        [
            sys.executable,
            REC,
            "--log",
            str(tmp_path / "logs" / "router.jsonl"),
            "--transcripts",
            str(tmp_path / "tr"),
            "--out",
            str(tmp_path / "out.jsonl"),
            "--summary",
            str(tmp_path / "sum.json"),
            *extra,
        ],
        capture_output=True,
        text=True,
    )
    out = tmp_path / "out.jsonl"
    rows = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
    return res, rows


def test_duplicate_prompt_consumes_occurrences_in_order(tmp_path):
    p = "rinomina la variabile"
    events = [
        _ev("user", "s", p),
        _ev("assistant", "s", [{"type": "text", "text": "ok"}]),
        _ev("user", "s", p),
        _ev("assistant", "s", [_call()]),
    ]
    res, rows = _reconcile(tmp_path, [_row("s", p), _row("s", p)], events)
    assert res.returncode == 0
    assert [r["delegated"] for r in rows] == [False, True]
    assert [r["followed"] for r in rows] == [False, True]


def test_sidechain_and_meta_events_skipped(tmp_path):
    p = "rinomina la variabile"
    events = [
        _ev("user", "s", p),
        _ev("assistant", "s", [_call()], isSidechain=True),
        _ev("user", "s", "meta text", isMeta=True),
        _ev("user", "s", "sidechain text", isSidechain=True),
        _ev("assistant", "s", [{"type": "text", "text": "ok"}]),
    ]
    _, rows = _reconcile(tmp_path, [_row("s", p), _row("s", "meta text")], events)
    assert rows[0]["matched"] and rows[0]["delegated"] is False
    assert rows[1]["matched"] is False


def test_exit_2_without_log_or_transcripts(tmp_path):
    (tmp_path / "tr").mkdir()
    base = [
        sys.executable,
        REC,
        "--out",
        str(tmp_path / "o"),
        "--summary",
        str(tmp_path / "s"),
    ]
    r1 = subprocess.run(
        [
            *base,
            "--log",
            str(tmp_path / "none.jsonl"),
            "--transcripts",
            str(tmp_path / "tr"),
        ],
        capture_output=True,
        text=True,
    )
    assert r1.returncode == 2 and r1.stderr
    (tmp_path / "log.jsonl").write_text("")
    r2 = subprocess.run(
        [
            *base,
            "--log",
            str(tmp_path / "log.jsonl"),
            "--transcripts",
            str(tmp_path / "x"),
        ],
        capture_output=True,
        text=True,
    )
    assert r2.returncode == 2 and r2.stderr


def test_map_option_changes_normalization(tmp_path):
    custom = json.loads(MAP.read_text())
    custom["classes"]["routine"].update(model="custom-r", alias="cr")
    mp = tmp_path / "map.json"
    mp.write_text(json.dumps(custom))
    p = "rinomina la variabile"
    events = [_ev("user", "s", p), _ev("assistant", "s", [_call("cr")])]
    _, rows = _reconcile(
        tmp_path, [_row("s", p, model="custom-r")], events, ["--map", str(mp)]
    )
    assert rows[0]["followed"] is True


# integrazione hook -> reconcile
def test_hook_then_reconcile_followed(tmp_path):
    mr = _mr(tmp_path)
    p = "rinomina questa variabile"
    res = _hook(mr, {"session_id": "int", "cwd": "/x/", "prompt": p})
    assert res.stdout
    events = [_ev("user", "int", p), _ev("assistant", "int", [_call("haiku")])]
    tr = tmp_path / "tr"
    tr.mkdir()
    _write(tr / "t.jsonl", events)
    env = dict(os.environ, MODEL_ROUTER_HOME=str(mr))
    out = subprocess.run(
        [
            sys.executable,
            REC,
            "--log",
            str(mr / "logs" / "router.jsonl"),
            "--transcripts",
            str(tr),
            "--out",
            str(tmp_path / "o.jsonl"),
            "--summary",
            str(tmp_path / "s.json"),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    row = json.loads((tmp_path / "o.jsonl").read_text().splitlines()[0])
    assert row["matched"] is True
    assert row["delegated"] is True
    assert row["followed"] is True
