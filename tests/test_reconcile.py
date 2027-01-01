import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = str(Path(__file__).resolve().parent.parent / "src" / "reconcile.py")
TS = "2026-01-01T10:00:00+00:00"
OK = {"type": "text", "text": "ok"}


def sha(text, n=16):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:n]


def row(sid, text, model="haiku", n=16):
    return {
        "ts": TS,
        "session_id": sid,
        "prompt_sha": sha(text, n),
        "phase": "trial",
        "class": "routine",
        "arm": "treated",
        "advised": True,
        "action": "consiglio",
        "model": model,
        "effort": "low",
        "context_dependent": False,
        "seed": 1,
    }


def user(sid, content):
    return {"type": "user", "sessionId": sid, "message": {"content": content}}


def asst(sid, content):
    return {"type": "assistant", "sessionId": sid, "message": {"content": content}}


def call(name, model):
    inp = {"subagent_type": "x", "prompt": "y"}
    if model:
        inp["model"] = model
    return {"type": "tool_use", "id": "t1", "name": name, "input": inp}


def write_jsonl(path, items):
    path.write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")


def run(tmp_path, extra_log_lines=None, extra=()):
    cmd = [
        sys.executable,
        SCRIPT,
        "--log",
        str(tmp_path / "logs" / "router.jsonl"),
        "--transcripts",
        str(tmp_path / "tr"),
        "--out",
        str(tmp_path / "out.jsonl"),
        "--summary",
        str(tmp_path / "sum.json"),
        *extra,
    ]
    return subprocess.run(cmd, capture_output=True, text=True)


def load(tmp_path):
    lines = (tmp_path / "out.jsonl").read_text(encoding="utf-8").splitlines()
    rows = {r["session_id"]: r for r in map(json.loads, lines)}
    summary = json.loads((tmp_path / "sum.json").read_text(encoding="utf-8"))
    return rows, summary


def build_six(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    p = {k: "prova neutra " + k for k in "abcdef"}
    p["f2"] = "prova neutra f seconda"
    tr = tmp_path / "tr"
    write_jsonl(
        tr / "a.jsonl", [user("s-a", p["a"]), asst("s-a", [OK, call("Agent", "haiku")])]
    )
    write_jsonl(tr / "b.jsonl", [user("s-b", p["b"]), asst("s-b", [OK])])
    write_jsonl(
        tr / "c.jsonl",
        [
            user("s-c", [{"type": "text", "text": p["c"]}]),
            asst("s-c", [OK, call("Task", "sonnet")]),
        ],
    )
    write_jsonl(
        tr / "d.jsonl",
        [
            user("s-d", p["d"]),
            asst(
                "s-d",
                [OK, {"type": "tool_use", "id": "r", "name": "Read", "input": {}}],
            ),
            user("s-d", [{"type": "tool_result", "tool_use_id": "r", "content": "x"}]),
            asst("s-d", [OK, call("Agent", "haiku")]),
        ],
    )
    write_jsonl(
        tr / "f.jsonl",
        [
            user("s-f", p["f"]),
            asst("s-f", [OK]),
            user("s-f", p["f2"]),
            asst("s-f", [OK, call("Agent", "haiku")]),
        ],
    )
    base = tmp_path / "logs" / "router.jsonl"
    write_jsonl(base, [row(s, p[s[-1]]) for s in ("s-a", "s-b", "s-c")])
    rotated = tmp_path / "logs" / "router.jsonl.1"
    write_jsonl(rotated, [row(s, p[s[-1]]) for s in ("s-d", "s-e", "s-f")])
    return p


def test_six_cases(tmp_path):
    build_six(tmp_path)
    res = run(tmp_path)
    assert res.returncode == 0, res.stderr
    rows, summary = load(tmp_path)
    assert rows["s-a"]["delegated"] is True
    assert rows["s-a"]["followed"] is True
    assert rows["s-a"]["delegated_model"] == "haiku"
    assert rows["s-b"]["delegated"] is False
    assert rows["s-b"]["followed"] is False
    assert rows["s-b"]["delegated_model"] is None
    assert rows["s-c"]["delegated"] is True
    assert rows["s-c"]["followed"] is False
    assert rows["s-c"]["delegated_model"] == "sonnet"
    assert rows["s-d"]["delegated"] is True
    assert rows["s-d"]["followed"] is True
    assert rows["s-e"]["matched"] is False
    assert rows["s-e"]["delegated"] is None
    assert rows["s-e"]["followed"] is None
    assert rows["s-f"]["matched"] is True
    assert rows["s-f"]["delegated"] is False
    assert summary["rows"] == 6
    assert summary["matched"] == 5
    assert abs(summary["match_rate"] - 5 / 6) < 1e-9
    assert summary["broken_lines"] == 0
    assert summary["delegated"] == 3
    assert summary["followed"] == 2


def test_full_64_char_sha(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    text = "prova neutra lunga"
    write_jsonl(
        tmp_path / "tr" / "x.jsonl",
        [user("s-x", text), asst("s-x", [call("Agent", "haiku")])],
    )
    write_jsonl(tmp_path / "logs" / "router.jsonl", [row("s-x", text, n=64)])
    assert run(tmp_path).returncode == 0
    rows, _ = load(tmp_path)
    assert rows["s-x"]["matched"] is True
    assert rows["s-x"]["followed"] is True


def test_alias_equals_id(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    text = "prova neutra alias"
    write_jsonl(
        tmp_path / "tr" / "x.jsonl",
        [user("s-x", text), asst("s-x", [call("Agent", "Claude-Haiku-5-5")])],
    )
    write_jsonl(tmp_path / "logs" / "router.jsonl", [row("s-x", text, model="haiku")])
    assert run(tmp_path).returncode == 0
    rows, _ = load(tmp_path)
    assert rows["s-x"]["followed"] is True
    assert rows["s-x"]["delegated_model"] == "Claude-Haiku-5-5"


def test_too_many_broken_lines(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    good = [row("s-x", "prova neutra g")] * 5
    base = tmp_path / "logs" / "router.jsonl"
    write_jsonl(base, good)
    with open(base, "a", encoding="utf-8") as fh:
        fh.write("{non json\n[1, 2]\n")
    res = run(tmp_path)
    assert res.returncode == 1
    assert "rotte" in res.stderr


def test_few_broken_lines_tolerated(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    base = tmp_path / "logs" / "router.jsonl"
    write_jsonl(base, [row("s-x", "prova neutra h")] * 200)
    with open(base, "a", encoding="utf-8") as fh:
        fh.write("{non json\n\n")
    assert run(tmp_path).returncode == 0
    _, summary = load(tmp_path)
    assert summary["broken_lines"] == 1
    assert summary["rows"] == 200


def test_prompt_text_not_in_output(tmp_path):
    build_six(tmp_path)
    res = run(tmp_path)
    assert res.returncode == 0
    blob = (tmp_path / "out.jsonl").read_text() + (tmp_path / "sum.json").read_text()
    blob += res.stdout + res.stderr
    assert "prova neutra" not in blob


def test_empty_log_gives_zero_rate(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "router.jsonl").write_text("", encoding="utf-8")
    assert run(tmp_path).returncode == 0
    _, summary = load(tmp_path)
    assert summary["rows"] == 0
    assert summary["match_rate"] == 0.0


def _user_text(content):
    sys.path.insert(0, str(Path(SCRIPT).parent))
    import reconcile

    return reconcile._user_text({"message": {"content": content}})


def test_user_text_drops_reminder_block():
    rem = "<system-reminder>\ncontesto\nhook\n</system-reminder>"
    text = _user_text([{"type": "text", "text": "ciao"}, {"type": "text", "text": rem}])
    assert text == "ciao"
    assert (
        hashlib.sha256(text.encode()).hexdigest() == hashlib.sha256(b"ciao").hexdigest()
    )


def test_user_text_without_reminder_unchanged():
    blocks = [{"type": "text", "text": " a "}, {"type": "text", "text": "b\n"}]
    assert _user_text(blocks) == " a \nb\n"


def test_user_text_only_reminder_is_none():
    rem = "<system-reminder>x</system-reminder>"
    assert _user_text([{"type": "text", "text": rem}]) is None
    assert _user_text(rem + "\n") is None


def _queued(sid, prompt, **extra):
    ev = {
        "type": "attachment",
        "sessionId": sid,
        "attachment": {
            "type": "queued_command",
            "prompt": prompt,
            "commandMode": "task-notification",
        },
    }
    ev.update(extra)
    return ev


def test_queued_command_attachment_matches(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    write_jsonl(tmp_path / "tr" / "a.jsonl", [_queued("s-q", "notifica di sistema")])
    write_jsonl(tmp_path / "logs" / "router.jsonl", [row("s-q", "notifica di sistema")])
    res = run(tmp_path)
    assert res.returncode == 0, res.stderr
    rows, summary = load(tmp_path)
    assert rows["s-q"]["matched"] is True
    assert summary["matched"] == 1


def test_queued_command_meta_or_sidechain_not_matched(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    write_jsonl(
        tmp_path / "tr" / "a.jsonl",
        [
            _queued("s-m", "prompt meta", isMeta=True),
            _queued("s-c", "prompt side", isSidechain=True),
        ],
    )
    write_jsonl(
        tmp_path / "logs" / "router.jsonl",
        [row("s-m", "prompt meta"), row("s-c", "prompt side")],
    )
    res = run(tmp_path)
    assert res.returncode == 0, res.stderr
    rows, summary = load(tmp_path)
    assert rows["s-m"]["matched"] is False
    assert rows["s-c"]["matched"] is False
    assert summary["matched"] == 0


def _enqueue(sid, content):
    return {
        "type": "queue-operation",
        "operation": "enqueue",
        "timestamp": TS,
        "sessionId": sid,
        "content": content,
    }


def test_enqueue_only_matches(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    write_jsonl(tmp_path / "tr" / "a.jsonl", [_enqueue("s-e1", "solo accodato")])
    write_jsonl(tmp_path / "logs" / "router.jsonl", [row("s-e1", "solo accodato")])
    res = run(tmp_path)
    assert res.returncode == 0, res.stderr
    rows, summary = load(tmp_path)
    assert rows["s-e1"]["matched"] is True
    assert summary["matched"] == 1


def test_enqueue_before_delivered_does_not_split_turn(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    write_jsonl(
        tmp_path / "tr" / "a.jsonl",
        [
            _enqueue("s-e2", "prompt accodato e consegnato"),
            _queued("s-e2", "prompt accodato e consegnato"),
            asst("s-e2", [OK, call("Agent", "haiku")]),
        ],
    )
    write_jsonl(
        tmp_path / "logs" / "router.jsonl",
        [row("s-e2", "prompt accodato e consegnato")],
    )
    res = run(tmp_path)
    assert res.returncode == 0, res.stderr
    rows, _ = load(tmp_path)
    assert rows["s-e2"]["matched"] is True
    assert rows["s-e2"]["delegated"] is True
    assert rows["s-e2"]["followed"] is True


def test_enqueue_non_string_content_ignored(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    write_jsonl(
        tmp_path / "tr" / "a.jsonl",
        [_enqueue("s-e3", ["non", "stringa"]), _enqueue("s-e3", None)],
    )
    write_jsonl(tmp_path / "logs" / "router.jsonl", [row("s-e3", "non stringa")])
    res = run(tmp_path)
    assert res.returncode == 0, res.stderr
    rows, summary = load(tmp_path)
    assert rows["s-e3"]["matched"] is False
    assert summary["matched"] == 0


def test_outputs_are_private_and_truncated(tmp_path):
    build_six(tmp_path)
    paths = [tmp_path / "out.jsonl", tmp_path / "sum.json"]
    old = os.umask(0o022)
    try:
        assert run(tmp_path).returncode == 0
        for path in paths:
            assert path.stat().st_mode & 0o777 == 0o600, path.name
            path.write_text("residuo\n" * 1000, encoding="utf-8")
            path.chmod(0o644)
        assert run(tmp_path).returncode == 0
        for path in paths:
            assert path.stat().st_mode & 0o777 == 0o600, path.name
            assert "residuo" not in path.read_text(encoding="utf-8")
    finally:
        os.umask(old)


def test_lone_surrogate_in_user_and_enqueued_prompt(tmp_path):
    (tmp_path / "tr").mkdir()
    (tmp_path / "logs").mkdir()
    text = "prova \ud83d neutra"
    digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]
    write_jsonl(tmp_path / "tr" / "a.jsonl", [user("s-u", text), asst("s-u", [OK])])
    write_jsonl(tmp_path / "tr" / "b.jsonl", [_enqueue("s-q", text)])
    rows_in = [dict(row(sid, "x"), prompt_sha=digest) for sid in ("s-u", "s-q")]
    write_jsonl(tmp_path / "logs" / "router.jsonl", rows_in)
    res = run(tmp_path)
    assert res.returncode == 0, res.stderr
    rows, summary = load(tmp_path)
    assert rows["s-u"]["matched"] is True
    assert rows["s-q"]["matched"] is True
    assert summary["matched"] == 2


def test_out_to_dev_null(tmp_path):
    build_six(tmp_path)
    res = run(tmp_path, extra=["--out", os.devnull])
    assert res.returncode == 0, res.stderr
    summary = json.loads((tmp_path / "sum.json").read_text(encoding="utf-8"))
    assert summary["rows"] == 6
