import glob
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from model_router.report import _open_private, arm_results, mask_models

ROOT = Path(__file__).resolve().parent.parent
TS = "2026-01-01T10:00:00+00:00"
SENTINEL = "SENTINELLA-ZX81"
PROMPT = "come ordino una lista"


def sha(text, n=16):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:n]


def log_row(sid, text, arm="treated"):
    return {
        "ts": TS,
        "session_id": sid,
        "prompt_sha": sha(text),
        "phase": "trial",
        "class": "routine",
        "arm": arm,
        "advised": True,
        "action": "consiglio",
        "model": "haiku",
        "effort": "low",
        "seed": 1,
    }


def write_jsonl(path, items):
    path.write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")


def build(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    reminder = "<system-reminder>\nconsiglio %s additionalContext\n</system-reminder>"
    raw = PROMPT + "\n" + reminder % SENTINEL
    sid = "s1"
    events = [
        {
            "type": "attachment",
            "sessionId": sid,
            "attachment": {
                "type": "hook_additional_context",
                "content": "hook additional context " + SENTINEL,
            },
        },
        {"type": "user", "sessionId": sid, "message": {"content": raw}},
        {
            "type": "assistant",
            "sessionId": sid,
            "message": {
                "model": "claude-haiku-5-5",
                "content": [{"type": "text", "text": "usa sorted()"}],
            },
        },
        {
            "type": "assistant",
            "sessionId": sid,
            "message": {
                "model": "claude-sintetico-9-9",
                "content": [{"type": "text", "text": "fine"}],
            },
        },
        {
            "type": "assistant",
            "sessionId": sid,
            "message": {"model": "<synthetic>", "content": "x"},
        },
    ]
    write_jsonl(tmp_path / "tr" / "a.jsonl", events)
    write_jsonl(tmp_path / "logs" / "router.jsonl", [log_row(sid, PROMPT)])


def run(tmp_path, home=None, extra=(), expect=0):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["MODEL_ROUTER_HOME"] = str(home or tmp_path / "nohome")
    cmd = [
        sys.executable,
        "-m",
        "model_router.report",
        "--transcripts",
        str(tmp_path / "tr"),
        "--log",
        str(tmp_path / "logs" / "router.jsonl"),
        "--out",
        str(tmp_path / "out"),
        *extra,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    assert proc.returncode == expect, proc.stderr
    if expect:
        return proc
    assert PROMPT not in proc.stdout + proc.stderr
    (path,) = glob.glob(str(tmp_path / "out" / "weekly-*.json"))
    return json.loads(Path(path).read_text(encoding="utf-8"))


def test_sample_is_blind(tmp_path):
    build(tmp_path)
    rep = run(tmp_path)
    blob = json.dumps(rep["sample"]).lower()
    for needle in (
        SENTINEL.lower(),
        "system-reminder",
        "additionalcontext",
        "additional context",
        "hook_additional_context",
    ):
        assert needle not in blob


def test_sample_has_clean_prompt_and_response(tmp_path):
    build(tmp_path)
    rep = run(tmp_path)
    assert rep["matched"] == 1 and len(rep["sample"]) == 1
    item = rep["sample"][0]
    assert item["request"] == PROMPT
    assert "usa sorted()" in item["response"]
    assert item["id"] in rep["key"]
    assert rep["key"][item["id"]]["arm"] == "treated"
    assert rep["delegated"] is None and rep["followed"] is None


def test_unknown_models(tmp_path):
    build(tmp_path)
    rep = run(tmp_path)
    assert rep["unknown_models"] == ["claude-sintetico-9-9"]


def test_judge_agent_from_config(tmp_path):
    build(tmp_path)
    assert run(tmp_path)["judge_agent"] is None
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_text(
        json.dumps({"judge_agent": "giudice-finto"}), encoding="utf-8"
    )
    assert run(tmp_path, home)["judge_agent"] == "giudice-finto"


def test_sample_items_have_only_blind_keys(tmp_path):
    build(tmp_path)
    for item in run(tmp_path)["sample"]:
        assert set(item) == {"id", "request", "response"}


def test_system_prompt_matched_but_not_sampled(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    text = "<task-notification>fatto</task-notification>"
    events = [
        {
            "type": "attachment",
            "sessionId": "sq",
            "attachment": {
                "type": "queued_command",
                "prompt": text,
                "commandMode": "task-notification",
            },
        },
        {
            "type": "assistant",
            "sessionId": "sq",
            "message": {
                "model": "claude-haiku-5-5",
                "content": [{"type": "text", "text": "ok"}],
            },
        },
    ]
    write_jsonl(tmp_path / "tr" / "a.jsonl", events)
    write_jsonl(tmp_path / "logs" / "router.jsonl", [log_row("sq", text)])
    rep = run(tmp_path)
    assert rep["matched"] == 1
    assert rep["sample"] == []


def test_include_observe_adds_none_arm(tmp_path):
    build(tmp_path)
    rows = [log_row("s1", PROMPT), log_row("s2", "altra domanda", arm="none")]
    write_jsonl(tmp_path / "logs" / "router.jsonl", rows)
    ev = [
        {"type": "user", "sessionId": "s2", "message": {"content": "altra domanda"}},
        {
            "type": "assistant",
            "sessionId": "s2",
            "message": {"content": [{"type": "text", "text": "ok"}]},
        },
    ]
    write_jsonl(tmp_path / "tr" / "b.jsonl", ev)
    assert len(run(tmp_path)["sample"]) == 1
    rep = run(tmp_path, extra=["--include-observe"])
    assert len(rep["sample"]) == 2
    assert sorted(v["arm"] for v in rep["key"].values()) == ["none", "treated"]


def make_run(sdir, name, agent, ts, usages):
    """meta.json + jsonl sintetici; usages = lista (message_id, in, out, cr, cc)."""
    (sdir / ("agent-%s.meta.json" % name)).write_text(
        json.dumps({"agentType": agent}), encoding="utf-8"
    )
    evs = [{"type": "user", "timestamp": ts}]
    for mid, i, o, cr, cc in usages:
        evs.append(
            {
                "type": "assistant",
                "timestamp": ts,
                "message": {
                    "id": mid,
                    "usage": {
                        "input_tokens": i,
                        "output_tokens": o,
                        "cache_read_input_tokens": cr,
                        "cache_creation_input_tokens": cc,
                    },
                },
            }
        )
    write_jsonl(sdir / ("agent-%s.jsonl" % name), evs)


def test_subagent_tokens_before_after(tmp_path):
    build(tmp_path)
    sdir = tmp_path / "tr" / "x" / "subagents"
    sdir.mkdir(parents=True)
    # before: 100 (msg m1 ripetuto due volte, contato una volta) e 300
    make_run(
        sdir,
        "1",
        "agente-finto-a",
        "2026-01-01T00:00:00Z",
        [("m1", 10, 20, 30, 40), ("m1", 10, 20, 30, 40)],
    )
    make_run(
        sdir,
        "2",
        "agente-finto-b",
        "2026-01-02T00:00:00+00:00",
        [("m2", 100, 100, 50, 50)],
    )
    # after: 1000 e 3000
    make_run(
        sdir, "3", "agente-finto-a", "2026-01-05T00:00:00Z", [("m3", 1000, 0, 0, 0)]
    )
    make_run(
        sdir, "4", "agente-finto-b", "2026-01-06T00:00:00Z", [("m4", 0, 0, 0, 3000)]
    )
    # esclusi: fra le due date, fuori lista, zero token
    make_run(
        sdir, "5", "agente-finto-a", "2026-01-04T00:00:00Z", [("m5", 9999, 0, 0, 0)]
    )
    make_run(sdir, "6", "altro-finto", "2026-01-01T00:00:00Z", [("m6", 7777, 0, 0, 0)])
    make_run(sdir, "7", "agente-finto-a", "2026-01-01T00:00:00Z", [("m7", 0, 0, 0, 0)])
    spec = {
        "interventions": [
            {"date": "2026-01-03T00:00:00Z", "agents": ["agente-finto-a"]},
            {"date": "2026-01-05T00:00:00Z", "agents": ["agente-finto-b"]},
        ]
    }
    f = tmp_path / "iv.json"
    f.write_text(json.dumps(spec), encoding="utf-8")
    sub = run(tmp_path, extra=["--interventions", str(f)])["subagent_tokens"]
    assert sub["before"] == {"mean_tokens": 200.0, "n": 2}
    assert sub["after"] == {"mean_tokens": 2000.0, "n": 2}
    assert sub["agents"] == ["agente-finto-a", "agente-finto-b"]
    assert sub["intervention_dates"] == [
        "2026-01-03T00:00:00Z",
        "2026-01-05T00:00:00Z",
    ]
    assert sub["source"] == "subagents/*.meta.json + usage dedup per message.id"


def test_subagent_tokens_mean_null_when_empty(tmp_path):
    build(tmp_path)
    f = tmp_path / "iv.json"
    f.write_text(
        json.dumps(
            {"interventions": [{"date": "2026-01-03", "agents": ["agente-finto-a"]}]}
        ),
        encoding="utf-8",
    )
    sub = run(tmp_path, extra=["--interventions", str(f)])["subagent_tokens"]
    assert sub["before"] == {"mean_tokens": None, "n": 0}
    assert sub["after"] == {"mean_tokens": None, "n": 0}


def judged(tmp_path, items_by_batch, **extra):
    spec = {"judge_models": ["giudice-finto", "x"], "batches": items_by_batch}
    spec.update(extra)
    f = tmp_path / "j.json"
    f.write_text(json.dumps(spec), encoding="utf-8")
    return f


def test_judgments_counts(tmp_path):
    build(tmp_path)
    cid = run(tmp_path)["sample"][0]["id"]
    f = judged(
        tmp_path,
        [
            [
                {"id": cid, "score": 4, "verdict": "giudicato"},
                {"id": cid, "score": None, "verdict": "non_giudicabile"},
            ],
            [{"id": cid, "score": None, "verdict": "contaminato"}],
            [{"id": cid, "score": 2, "verdict": "giudicato"}],
        ],
        judged_n_pilot=20,
        judged_n_pilot_assumption="ipotesi",
        judged_n_pilot_sensitivity=[10, 20, 40],
    )
    rep = run(tmp_path, extra=["--judgments", str(f)])
    assert rep["judge_batches"] == [1, 1]
    assert rep["judged_n"] == 2
    assert rep["judge_models"] == ["giudice-finto", "x"]
    assert len(rep["cases"]) == 4
    assert all(c["judge_model"] == "giudice-finto" for c in rep["cases"])
    assert rep["judged_n_pilot"] == 20
    assert rep["judged_n_pilot_assumption"] == "ipotesi"
    assert rep["judged_n_pilot_sensitivity"] == [10, 20, 40]


def test_judgments_out_of_sample_fails(tmp_path):
    build(tmp_path)
    f = judged(tmp_path, [[{"id": "inesistente", "verdict": "giudicato"}]])
    proc = run(tmp_path, extra=["--judgments", str(f)], expect=1)
    assert "fuori campione" in proc.stderr


def test_out_sample_is_blind(tmp_path):
    build(tmp_path)
    dest = tmp_path / "blind.json"
    run(tmp_path, extra=["--out-sample", str(dest)])
    text = dest.read_text(encoding="utf-8")
    data = json.loads(text)
    assert len(data) == 1 and set(data[0]) == {"id", "request", "response"}
    for needle in ('"key"', '"arm"', "advised"):
        assert needle not in text


def test_report_files_are_private(tmp_path):
    build(tmp_path)
    dest = tmp_path / "blind.json"
    old = os.umask(0o022)
    try:
        run(tmp_path, extra=["--out-sample", str(dest)])
        (weekly,) = (tmp_path / "out").glob("weekly-*.json")
        for path in (weekly, dest):
            assert path.stat().st_mode & 0o777 == 0o600, path.name
            path.chmod(0o644)
        run(tmp_path, extra=["--out-sample", str(dest)])
        for path in (tmp_path / "out").glob("weekly-*.json"):
            assert path.stat().st_mode & 0o777 == 0o600, path.name
        assert dest.stat().st_mode & 0o777 == 0o600
    finally:
        os.umask(old)


def test_open_private_accepts_non_regular_file():
    with _open_private(os.devnull) as fh:
        fh.write("scartato")


def test_open_private_tightens_and_truncates_existing_file(tmp_path):
    path = tmp_path / "vecchio.txt"
    path.write_text("contenuto precedente molto piu' lungo", encoding="utf-8")
    path.chmod(0o644)
    with _open_private(str(path)) as fh:
        fh.write("nuovo")
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.read_text(encoding="utf-8") == "nuovo"


def test_open_private_creates_private_file(tmp_path):
    path = tmp_path / "nuovo.txt"
    old = os.umask(0o022)
    try:
        with _open_private(str(path)) as fh:
            fh.write("x")
    finally:
        os.umask(old)
    assert path.stat().st_mode & 0o777 == 0o600


SEED = "seed-prova"


def trial_row(sid, text, **changes):
    row = dict(log_row(sid, text), eligible=True, seed=SEED)
    row.update(changes)
    return row


def answer(sid, text):
    return {
        "type": "assistant",
        "sessionId": sid,
        "message": {"content": [{"type": "text", "text": text}]},
    }


def turn(sid, text, reply="risposta", **extra):
    ask = {"type": "user", "sessionId": sid, "message": {"content": text}}
    ask.update(extra)
    return [ask, answer(sid, reply)]


def queued(sid, text, reply="risposta", **attachment):
    att = {"type": "queued_command", "prompt": text, **attachment}
    ask = {"type": "attachment", "sessionId": sid, "attachment": att}
    return [ask, answer(sid, reply)]


def write_session(tmp_path, rows, events):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    write_jsonl(tmp_path / "tr" / "a.jsonl", events)
    write_jsonl(tmp_path / "logs" / "router.jsonl", rows)


def trial_run(tmp_path):
    return run(tmp_path, extra=["--trial-seed", SEED])


def requests(rep):
    return sorted(item["request"] for item in rep["sample"])


def test_trial_seed_filters_rows(tmp_path):
    no_eligible = trial_row("t3", "domanda tre")
    del no_eligible["eligible"]
    rows = [
        trial_row("t1", "domanda uno"),
        trial_row("t2", "domanda due", eligible=False),
        no_eligible,
        trial_row("t4", "domanda quattro", seed="altro-seed"),
        trial_row("t5", "domanda cinque", phase="active"),
    ]
    texts = ["uno", "due", "tre", "quattro", "cinque"]
    events = [
        ev for n, t in enumerate(texts, 1) for ev in turn("t%d" % n, "domanda " + t)
    ]
    write_session(tmp_path, rows, events)
    rep = trial_run(tmp_path)
    assert rep["trial_seed"] == SEED
    assert rep["matched"] == 5
    assert rep["sample_size"] == 1
    assert requests(rep) == ["domanda uno"]


@pytest.mark.parametrize(
    "extra",
    [
        {"origin": {"kind": "task-notification"}},
        {"origin": "task-notification"},
        {"attachment": {"origin": {"kind": "task-notification"}}},
    ],
)
def test_trial_seed_drops_automatic_origin(tmp_path, extra):
    write_session(
        tmp_path,
        [trial_row("o1", "avviso automatico")],
        turn("o1", "avviso automatico", **extra),
    )
    assert trial_run(tmp_path)["sample"] == []
    assert requests(run(tmp_path)) == ["avviso automatico"]


@pytest.mark.parametrize(
    "extra",
    [{}, {"origin": {"kind": "human"}}, {"origin": "human"}, {"attachment": None}],
)
def test_trial_seed_keeps_human_or_missing_origin(tmp_path, extra):
    write_session(
        tmp_path,
        [trial_row("h1", "domanda scritta")],
        turn("h1", "domanda scritta", **extra),
    )
    assert requests(trial_run(tmp_path)) == ["domanda scritta"]


def test_trial_seed_reads_queued_human_request(tmp_path):
    text = "aggiungi un esempio"
    events = queued("q1", text, "ecco l'esempio", origin={"kind": "human"})
    write_session(tmp_path, [trial_row("q1", text)], events)
    (item,) = trial_run(tmp_path)["sample"]
    assert item["request"] == text
    assert item["response"] == "ecco l'esempio"
    rep = run(tmp_path)
    assert rep["matched"] == 1 and rep["sample"] == []
    assert rep["trial_seed"] is None


@pytest.mark.parametrize(
    "attachment",
    [
        {"origin": {"kind": "task-notification"}},
        {"origin": "human"},
        {"origin": ["human"]},
        {"origin": None},
        {},
    ],
)
def test_queued_without_human_origin_never_sampled(tmp_path, attachment):
    text = "messaggio in coda"
    write_session(tmp_path, [trial_row("q2", text)], queued("q2", text, **attachment))
    for rep in (trial_run(tmp_path), run(tmp_path)):
        assert rep["matched"] == 1 and rep["sample"] == []


def test_without_trial_seed_sample_is_unchanged(tmp_path):
    texts = ["prima richiesta", "seconda richiesta", "terza richiesta"]
    events = [
        ev
        for n, t in enumerate(texts)
        for ev in turn("u%d" % n, t, origin={"kind": "task-notification"})
    ]
    plain = [log_row("u%d" % n, t) for n, t in enumerate(texts)]
    write_session(tmp_path, plain, events)
    before = run(tmp_path)
    rows = [
        dict(plain[0], eligible=False),
        dict(plain[1], eligible=True, seed=SEED),
        dict(plain[2], phase="active"),
    ]
    write_jsonl(tmp_path / "logs" / "router.jsonl", rows)
    after = run(tmp_path)
    assert len(before["sample"]) == 3
    assert [i["id"] for i in after["sample"]] == [i["id"] for i in before["sample"]]
    assert after["trial_seed"] is None


def test_trial_seed_pairs_repeated_prompt_in_order(tmp_path):
    text = "riprova il comando"
    rows = [trial_row("r1", text, eligible=False), trial_row("r1", text)]
    events = turn("r1", text, "primo esito") + turn("r1", text, "secondo esito")
    write_session(tmp_path, rows, events)
    (item,) = trial_run(tmp_path)["sample"]
    assert item["response"] == "secondo esito"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("usa claude-sonnet-5-5.", "usa [MODELLO]."),
        ("id claude-haiku-5-5-20261001 ok", "id [MODELLO] ok"),
        ("con Opus 5.5 e sonnet-5.6", "con [MODELLO] e [MODELLO]"),
        ("HAIKU 5, Fable o mYthos", "[MODELLO], [MODELLO] o [MODELLO]"),
        (
            "usa claude-sonnet-5-5, poi Opus 5.5 oppure haiku",
            "usa [MODELLO], poi [MODELLO] oppure [MODELLO]",
        ),
    ],
)
def test_mask_models_replaces_names(text, expected):
    assert mask_models(text) == (expected, True)


@pytest.mark.parametrize(
    "text", ["rinomina la variabile e rilancia i test", "un octopus, versione 5.5", ""]
)
def test_mask_models_leaves_other_text(text):
    assert mask_models(text) == (text, False)


@pytest.mark.parametrize(
    "prompt, reply, field",
    [
        ("usa Opus 5.5 per ordinare", "basta sorted()", "request"),
        ("come ordino", "lo fa claude-sonnet-5-5", "response"),
    ],
)
def test_build_masks_request_and_response(tmp_path, prompt, reply, field):
    write_session(tmp_path, [log_row("m1", prompt)], turn("m1", prompt, reply))
    rep = run(tmp_path)
    (item,) = rep["sample"]
    assert set(item) == {"id", "request", "response"}
    assert "[MODELLO]" in item[field]
    blob = json.dumps(item).lower()
    for needle in ("opus", "sonnet", "claude-", "5.5", "5-5"):
        assert needle not in blob
    assert rep["key"][item["id"]]["masked"] is True


def test_arm_results_counts_by_arm():
    key = {
        "a": {"arm": "treated", "masked": False},
        "b": {"arm": "treated", "masked": True},
        "c": {"arm": "control", "masked": False},
        "d": {"arm": "control", "masked": False},
        "e": {"arm": "none", "masked": False},
    }
    cases = [
        {"id": "a", "verdict": "giudicato", "score": 4},
        {"id": "b", "verdict": "giudicato", "score": 2},
        {"id": "c", "verdict": "giudicato", "score": 3},
        {"id": "d", "verdict": "non_giudicabile", "score": None},
        {"id": "e", "verdict": "giudicato", "score": 1},
        {"id": "assente", "verdict": "giudicato", "score": 1},
    ]
    res = arm_results(cases, key)
    assert res["all"]["treated"] == {"n": 2, "mean_score": 3.0, "low": 1}
    assert res["all"]["control"] == {"n": 1, "mean_score": 3.0, "low": 0}
    assert res["unmasked"]["treated"] == {"n": 1, "mean_score": 4.0, "low": 0}
    assert res["unmasked"]["control"]["n"] == 1
    empty = arm_results([], key)["all"]["treated"]
    assert empty == {"n": 0, "mean_score": None, "low": 0}


def test_judgments_report_results_by_arm(tmp_path):
    build(tmp_path)
    cid = run(tmp_path)["sample"][0]["id"]
    f = judged(tmp_path, [[{"id": cid, "score": 2, "verdict": "giudicato"}]])
    rep = run(tmp_path, extra=["--judgments", str(f)])
    assert rep["judged_by_arm"] == {"treated": 1, "control": 0}
    assert rep["arm_results"] == arm_results(rep["cases"], rep["key"])
    assert rep["arm_results"]["all"]["treated"] == {
        "n": 1,
        "mean_score": 2.0,
        "low": 1,
    }


def test_arm_results_tolerates_missing_score():
    key = {i: {"arm": "treated", "masked": False} for i in "abc"}
    cases = [
        {"id": "a", "verdict": "giudicato", "score": 4},
        {"id": "b", "verdict": "giudicato", "score": None},
        {"id": "c", "verdict": "giudicato"},
    ]
    res = arm_results(cases, key)
    for view in ("all", "unmasked"):
        assert res[view]["treated"] == {"n": 3, "mean_score": 4.0, "low": 0}
    none_scored = arm_results(cases[1:], key)["all"]["treated"]
    assert none_scored == {"n": 2, "mean_score": None, "low": 0}


@pytest.mark.parametrize("extra", [[], ["--include-observe"]])
def test_excluded_rows_never_sampled(tmp_path, extra):
    rows, events = [], []
    cases = [
        ("e1", "silent_excluded", "treated"),
        ("e2", "silent_no_exclusions", "control"),
        ("e3", "silent_excluded", "none"),
        ("e4", "silent_no_exclusions", "none"),
    ]
    for sid, action, arm in cases:
        text = "%s richiesta %s" % (SENTINEL, sid)
        rows.append(dict(log_row(sid, text, arm), action=action))
        events += turn(sid, text, "%s risposta %s" % (SENTINEL, sid))
    rows.append(log_row("ok", "domanda ammessa"))
    events += turn("ok", "domanda ammessa")
    write_session(tmp_path, rows, events)
    dest = tmp_path / "blind.json"
    rep = run(tmp_path, extra=[*extra, "--out-sample", str(dest)])
    assert rep["matched"] == 5
    assert requests(rep) == ["domanda ammessa"]
    assert SENTINEL not in json.dumps(rep)
    assert SENTINEL not in dest.read_text(encoding="utf-8")


def test_excluded_then_admitted_repeated_prompt_keeps_second_reply(tmp_path):
    text = "riprova il comando"
    rows = [dict(log_row("r2", text), action="silent_excluded"), log_row("r2", text)]
    events = turn("r2", text, "primo esito") + turn("r2", text, "secondo esito")
    write_session(tmp_path, rows, events)
    (item,) = run(tmp_path)["sample"]
    assert item["response"] == "secondo esito"


def test_lone_surrogate_in_reply_still_writes_report(tmp_path):
    write_session(
        tmp_path,
        [log_row("u1", "domanda breve")],
        turn("u1", "domanda breve", "prima \ud83d dopo"),
    )
    dest = tmp_path / "blind.json"
    rep = run(tmp_path, extra=["--out-sample", str(dest)])
    (item,) = rep["sample"]
    assert item["response"].startswith("prima ")
    assert item["response"].endswith(" dopo")
    assert json.loads(dest.read_text(encoding="utf-8")) == rep["sample"]


def test_lone_surrogate_in_session_id_still_writes_report(tmp_path):
    sid = "s\ud800"
    write_session(
        tmp_path,
        [log_row(sid, "domanda breve")],
        turn(sid, "domanda breve", "risposta attesa"),
    )
    dest = tmp_path / "blind.json"
    rep = run(tmp_path, extra=["--out-sample", str(dest)])
    (item,) = rep["sample"]
    assert item["response"] == "risposta attesa"
    assert json.loads(dest.read_text(encoding="utf-8")) == rep["sample"]
