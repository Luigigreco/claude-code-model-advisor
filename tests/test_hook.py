import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = str(Path(__file__).resolve().parent.parent / "src" / "hook.py")
MAP = (
    Path(__file__).resolve().parent.parent / "src" / "model_router" / "router-map.json"
)
SEED = "seed-t"
ROUTINE = "rinomina questa variabile"


def make_mr(tmp_path, phase="active", excl='{"cwd_contains": ["/nomatch/"]}'):
    mr = tmp_path / "mr"
    mr.mkdir(exist_ok=True)
    (mr / "router-map.json").write_text(MAP.read_text(encoding="utf-8"))
    cfg = {"phase": phase, "trial_fraction": 0.5, "seed": SEED}
    (mr / "config.json").write_text(json.dumps(cfg))
    if excl is not None:
        (mr / "exclusions.local.json").write_text(excl, encoding="utf-8")
    return mr


def run(mr, payload, hashseed="0", extra=None, raw=None):
    env = dict(os.environ, MODEL_ROUTER_HOME=str(mr), PYTHONHASHSEED=hashseed)
    env.pop("MODEL_ROUTER_DISABLE", None)
    env.update(extra or {})
    data = raw if raw is not None else json.dumps(payload)
    res = subprocess.run(
        [sys.executable, HOOK], input=data.encode(), env=env, capture_output=True
    )
    return res


def payload(sid="s1", cwd="/x/proj/", prompt=ROUTINE):
    return {"session_id": sid, "cwd": cwd, "prompt": prompt}


def rows(mr):
    p = mr / "logs" / "router.jsonl"
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def expected_arm(sid):
    h = int(hashlib.sha256((sid + SEED).encode()).hexdigest()[:8], 16)
    return "treated" if h % 100 < 50 else "control"


@pytest.mark.parametrize("bad", ["{not json", "", "[]", "null"])
def test_broken_input_fail_open(tmp_path, bad):
    mr = make_mr(tmp_path)
    res = run(mr, None, raw=bad)
    assert res.returncode == 0
    assert res.stdout == b"" and res.stderr == b""
    assert rows(mr) == []


def test_known_positive_advises(tmp_path):
    mr = make_mr(tmp_path)
    res = run(mr, payload())
    out = json.loads(res.stdout)
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert out["hookSpecificOutput"]["additionalContext"]


def test_kill_switch_silent_and_no_log(tmp_path):
    mr = make_mr(tmp_path)
    res = run(mr, payload(), extra={"MODEL_ROUTER_DISABLE": "1"})
    assert res.returncode == 0 and res.stdout == b""
    assert rows(mr) == []


def test_log_row_has_no_prompt_text_and_is_small(tmp_path):
    mr = make_mr(tmp_path, phase="trial")
    run(mr, payload(sid="s" * 6000, prompt="rinomina ZZQMARKER " * 5000))
    raw = (mr / "logs" / "router.jsonl").read_bytes().splitlines()
    assert len(raw) == 1 and len(raw[0]) + 1 < 4096
    assert b"ZZQMARKER" not in raw[0]
    row = json.loads(raw[0])
    for k in (
        "ts session_id prompt_sha phase class arm advised eligible action model "
        "effort context_dependent seed"
    ).split():
        assert k in row
    assert len(row["session_id"]) == 128


def test_rotation_above_threshold(tmp_path):
    mr = make_mr(tmp_path)
    logs = mr / "logs"
    logs.mkdir()
    big = logs / "router.jsonl"
    big.write_bytes(b"x" * (5 * 1024 * 1024) + b"\n")
    for i in range(1, 21):
        (logs / f"router.jsonl.{i}").write_text(f"{i}\n")
    run(mr, payload())
    assert not (logs / "router.jsonl.21").exists()
    assert (logs / "router.jsonl.1").stat().st_size > 5 * 1024 * 1024
    assert (logs / "router.jsonl.20").read_text() == "19\n"
    assert (logs / "router.jsonl.2").read_text() == "1\n"
    assert len(rows(mr)) == 1


def test_no_rotation_below_threshold(tmp_path):
    mr = make_mr(tmp_path)
    logs = mr / "logs"
    logs.mkdir()
    (logs / "router.jsonl").write_text('{"m": 0}\n')
    run(mr, payload())
    assert not (logs / "router.jsonl.1").exists()
    assert len((logs / "router.jsonl").read_text().splitlines()) == 2


def test_arms_deterministic_treated_advised_control_silent(tmp_path):
    sids = [f"sess-{i}" for i in range(12)]
    assert {expected_arm(s) for s in sids} == {"treated", "control"}
    for sid in sids:
        seen = []
        for hs in ("1", "2"):
            sub = tmp_path / f"{sid}-{hs}"
            sub.mkdir()
            mr = make_mr(sub, phase="trial")
            res = run(mr, payload(sid=sid), hashseed=hs)
            row = rows(mr)[0]
            seen.append(row["arm"])
            if row["arm"] == "treated":
                assert res.stdout and row["advised"] is True
            else:
                assert res.stdout == b"" and row["advised"] is False
        assert seen == [expected_arm(sid)] * 2


def test_excluded_cwd_is_silent(tmp_path):
    mr = make_mr(tmp_path, excl='{"cwd_contains": ["/clienti/"]}')
    assert run(mr, payload(cwd="/x/other/")).stdout
    res = run(mr, payload(cwd="/x/clienti/acme"))
    assert res.returncode == 0 and res.stdout == b""
    assert rows(mr)[-1]["action"] == "silent_excluded"


@pytest.mark.parametrize("txt", [None, "{not json"])
def test_missing_exclusions_silent_no_exclusions(tmp_path, txt):
    mr = make_mr(tmp_path, excl=txt)
    res = run(mr, payload())
    assert res.stdout == b""
    assert rows(mr)[-1]["action"] == "silent_no_exclusions"


def test_observe_phase_never_advises(tmp_path):
    mr = make_mr(tmp_path, phase="observe")
    assert run(mr, payload()).stdout == b""
    assert rows(mr)[0]["arm"] == "none"


SIDS = [f"sess-{i}" for i in range(12)]
STANDARD = "aggiungi un controllo sul valore vuoto nella funzione che legge il file"
HIGH_MODEL = "claude-opus-5-5"
LOW_MODEL = "claude-haiku-5-5"


def run_arms(tmp_path, prompt, model=None, phase="trial", **kw):
    """Una esecuzione per sessione; rende (riga, stdout) e copre i due gruppi."""
    assert {expected_arm(s) for s in SIDS} == {"treated", "control"}
    mr = make_mr(tmp_path, phase=phase, **kw)
    out = []
    for sid in SIDS:
        data = payload(sid=sid, prompt=prompt)
        if model:
            data["model"] = model
        res = run(mr, data)
        assert res.returncode == 0
        out.append((rows(mr)[-1], res.stdout))
    assert len(rows(mr)) == len(SIDS)
    if phase == "trial":
        assert [r["arm"] for r, _ in out] == [expected_arm(s) for s in SIDS]
    return out


@pytest.mark.parametrize(
    "prompt,cls,model",
    [(ROUTINE, "routine", HIGH_MODEL), (STANDARD, "standard", HIGH_MODEL)],
)
def test_eligible_in_both_arms_advice_only_to_treated(tmp_path, prompt, cls, model):
    for row, stdout in run_arms(tmp_path, prompt, model):
        assert row["class"] == cls
        assert row["eligible"] is True
        if row["arm"] == "treated":
            assert row["advised"] is True and row["action"] == "delegate" and stdout
        else:
            assert row["advised"] is False and row["action"] == "silent"
            assert row["model"] is None and row["effort"] is None
            assert stdout == b""


@pytest.mark.parametrize(
    "prompt,cls,model,action",
    [
        ("debug del modulo", "hard", LOW_MODEL, "silent_short"),
        ("controlla il risultato", "context", HIGH_MODEL, "silent"),
        (STANDARD, "standard", None, "silent"),
    ],
)
def test_not_eligible_silent_in_both_arms(tmp_path, prompt, cls, model, action):
    for row, stdout in run_arms(tmp_path, prompt, model):
        assert row["class"] == cls
        assert row["eligible"] is False and row["advised"] is False
        assert row["action"] == action
        assert stdout == b""


def test_excluded_cwd_is_not_eligible(tmp_path):
    out = run_arms(tmp_path, ROUTINE, HIGH_MODEL, excl='{"cwd_contains": ["/x/proj/"]}')
    for row, stdout in out:
        assert row["action"] == "silent_excluded"
        assert row["eligible"] is False and stdout == b""


def test_frontier_advised_to_treated_but_never_eligible(tmp_path):
    prompt = "dimostra che la somma di due numeri pari resta sempre un numero pari"
    for row, stdout in run_arms(tmp_path, prompt, HIGH_MODEL):
        assert row["class"] == "frontier" and row["eligible"] is False
        if row["arm"] == "treated":
            assert row["advised"] is True and stdout
            assert row["action"] == "advise_model_command"
        else:
            assert row["advised"] is False and row["action"] == "silent"
            assert stdout == b""


def test_observe_phase_is_not_eligible(tmp_path):
    for row, stdout in run_arms(tmp_path, ROUTINE, HIGH_MODEL, phase="observe"):
        assert row["arm"] == "none"
        assert row["eligible"] is False and stdout == b""


def test_decide_error_is_logged_in_both_arms(tmp_path):
    mr = make_mr(tmp_path, phase="trial")
    (mr / "router-map.json").write_text("{not json")
    assert {expected_arm(s) for s in SIDS} == {"treated", "control"}
    for sid in SIDS:
        assert run(mr, payload(sid=sid)).stdout == b""
        row = rows(mr)[-1]
        assert row["action"] == "error_decide" and row["error"]
        assert row["eligible"] is False and row["advised"] is False
