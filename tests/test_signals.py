"""Test dei segnali. Tutti i dati sono sintetici."""

import json
from pathlib import Path

from model_router.signals import SIGNALS, count_signals, extract_signals

FIXTURE = Path(__file__).parent / "fixtures" / "signals_session.jsonl"
TYPED = {"origin": "human", "promptSource": "typed"}


def write(tmp_path, rows):
    p = tmp_path / "s.jsonl"
    p.write_text("# synthetic\n" + "\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def asst(mid, content=None, **extra):
    msg = {"id": mid, "model": "claude-test-model", "content": content or []}
    msg.update(extra)
    return {
        "type": "assistant",
        "sessionId": "s-test",
        "timestamp": "t",
        "message": msg,
    }


def user(content, **extra):
    row = {
        "type": "user",
        "sessionId": "s-test",
        "timestamp": "t",
        "message": {"role": "user", "content": content},
    }
    row.update(extra)
    return row


def names(path):
    return [e.name for e in extract_signals([path])]


def test_fixture_counts():
    counts = count_signals(extract_signals([FIXTURE]))
    assert counts == {
        "interruzione_utente": 1,
        "correzione_utente": 1,
        "richiesta_rifacimento": 1,
        "tool_error_con_retry": 1,
        "cambio_modello_manuale": 1,
        "risposta_troncata": 1,
        "ripresa_tema_stesso_messaggio": 1,
    }


def test_count_has_all_keys():
    counts = count_signals([])
    assert tuple(counts) == SIGNALS
    assert len(counts) == 7
    assert set(counts.values()) == {0}


def test_interruzione(tmp_path):
    pos = write(
        tmp_path, [user([{"type": "text", "text": "[Request interrupted by user]"}])]
    )
    assert names(pos) == ["interruzione_utente"]
    neg = write(
        tmp_path, [user([{"type": "text", "text": "ciao [Request interrupted"}])]
    )
    assert names(neg) == []


def test_correzione(tmp_path):
    rows = [asst("m1"), user("no, sbagliato", **TYPED)]
    assert names(write(tmp_path, rows)) == ["correzione_utente"]
    assert names(write(tmp_path, [asst("m1"), user("va bene così", **TYPED)])) == []


def test_correzione_richiede_assistant_precedente(tmp_path):
    assert names(write(tmp_path, [user("no, sbagliato", **TYPED)])) == []


def test_prompt_non_digitato_non_e_correzione(tmp_path):
    rows = [
        asst("m1"),
        user("no, sbagliato", origin={"kind": "peer"}, promptSource="typed"),
        user("no, sbagliato", isMeta=True, **TYPED),
        user("no, sbagliato"),
    ]
    assert names(write(tmp_path, rows)) == []


def test_origin_dict_human_e_queued(tmp_path):
    row = user("rifai", origin={"kind": "human"}, promptSource="queued")
    assert names(write(tmp_path, [row])) == ["richiesta_rifacimento"]


def test_rifacimento(tmp_path):
    assert names(write(tmp_path, [user("riprova", **TYPED)])) == [
        "richiesta_rifacimento"
    ]
    assert names(write(tmp_path, [user("fai una prova", **TYPED)])) == []
    lungo = "rifai " + "x" * 200
    assert names(write(tmp_path, [user(lungo, **TYPED)])) == []


def test_tool_error_con_retry(tmp_path):
    use = [{"type": "tool_use", "id": "t1", "name": "ToolA", "input": {}}]
    err = [
        {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "e"}
    ]
    retry = [{"type": "tool_use", "id": "t2", "name": "ToolA", "input": {}}]
    other = [{"type": "tool_use", "id": "t2", "name": "ToolB", "input": {}}]
    pos = write(tmp_path, [asst("m1", use), user(err), asst("m2", retry)])
    assert names(pos) == ["tool_error_con_retry"]
    neg = write(tmp_path, [asst("m1", use), user(err), asst("m2", other)])
    assert names(neg) == []


def test_cambio_modello(tmp_path):
    pos = write(tmp_path, [user("<command-name>/model</command-name>")])
    assert names(pos) == ["cambio_modello_manuale"]
    assert names(write(tmp_path, [user("<command-name>/help</command-name>")])) == []


def test_troncata_e_sidechain(tmp_path):
    pos = write(tmp_path, [asst("m1", stop_reason="max_tokens")])
    assert names(pos) == ["risposta_troncata"]
    side = asst("m1", stop_reason="max_tokens")
    side["isSidechain"] = True
    assert names(write(tmp_path, [side])) == []


def test_ripresa(tmp_path):
    assert names(write(tmp_path, [user("come dicevo", **TYPED)])) == [
        "ripresa_tema_stesso_messaggio"
    ]


def test_prev_model_e_id(tmp_path):
    rows = [
        asst("m1"),
        asst("m2", stop_reason="end_turn"),
        user([{"type": "text", "text": "[Request interrupted by user]"}]),
    ]
    (ev,) = extract_signals([write(tmp_path, rows)])
    assert ev.prev_model == "claude-test-model"
    assert ev.prev_message_id == "m2"
    (first,) = extract_signals(
        [
            write(
                tmp_path,
                [user([{"type": "text", "text": "[Request interrupted by user]"}])],
            )
        ]
    )
    assert first.prev_model is None and first.prev_message_id is None
