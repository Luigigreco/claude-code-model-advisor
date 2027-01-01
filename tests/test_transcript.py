"""Test della lettura dei transcript. Tutti i dati sono sintetici."""

import json
from pathlib import Path

import pytest

from model_router.transcripts import (
    iter_transcripts,
    read_messages,
    read_messages_with_stats,
)

FIXTURE = Path(__file__).parent / "fixtures" / "transcript_dup.jsonl"


def asst(mid, out=1, **extra):
    row = {
        "type": "assistant",
        "sessionId": "s-test",
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {
            "id": mid,
            "model": "claude-test-model",
            "usage": {"input_tokens": 1, "output_tokens": out},
        },
    }
    row.update(extra)
    return json.dumps(row)


def write(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_dedup_by_message_id():
    msgs, stats = read_messages_with_stats([FIXTURE])
    assert [m.message_id for m in msgs] == ["msg_a", "msg_b"]
    assert msgs[0].output_tokens == 9
    assert msgs[0].cache_read_input_tokens == 3
    assert msgs[0].effort == "high"
    assert msgs[1].is_sidechain is True and msgs[1].effort is None
    assert (stats.assistant_lines, stats.unique, stats.broken) == (4, 2, 0)


def test_non_assistant_rows_ignored(tmp_path):
    p = write(
        tmp_path / "a.jsonl",
        [
            json.dumps({"type": "user", "message": {"id": "u1"}}),
            json.dumps({"type": "assistant", "message": {"id": ""}}),
            json.dumps({"type": "assistant", "message": {}}),
            asst("m1"),
        ],
    )
    assert [m.message_id for m in read_messages([p])] == ["m1"]


def test_dedup_across_files_keeps_last(tmp_path):
    a = write(tmp_path / "a.jsonl", [asst("m1", 2), asst("m2", 4)])
    b = write(tmp_path / "b.jsonl", [asst("m1", 8)])
    msgs = read_messages([a, b])
    assert [m.message_id for m in msgs] == ["m1", "m2"]
    assert msgs[0].output_tokens == 8
    assert msgs[0].source == str(b)


def test_broken_line_under_threshold_counted(tmp_path):
    lines = [asst("m%d" % i) for i in range(120)]
    lines.insert(50, "{non json")
    lines.insert(10, "")
    msgs, stats = read_messages_with_stats([write(tmp_path / "a.jsonl", lines)])
    assert stats.broken == 1
    assert stats.lines == 121
    assert len(msgs) == 120


def test_broken_over_threshold_raises(tmp_path):
    lines = [asst("m1"), "{rotta", asst("m2")]
    with pytest.raises(ValueError):
        read_messages([write(tmp_path / "a.jsonl", lines)])


def test_missing_usage_fields_are_zero(tmp_path):
    row = {"type": "assistant", "message": {"id": "m1", "usage": {}}}
    row2 = {"type": "assistant", "message": {"id": "m2"}}
    p = write(tmp_path / "a.jsonl", [json.dumps(row), json.dumps(row2)])
    for m in read_messages([p]):
        assert m.input_tokens == m.output_tokens == 0
        assert m.cache_creation_input_tokens == m.cache_read_input_tokens == 0
        assert m.effort is None and m.is_sidechain is False


def test_iter_transcripts_recursive_sorted(tmp_path):
    (tmp_path / "x").mkdir()
    write(tmp_path / "x" / "b.jsonl", [asst("m1")])
    write(tmp_path / "a.jsonl", [asst("m2")])
    write(tmp_path / "c.txt", ["no"])
    assert iter_transcripts(tmp_path) == [
        tmp_path / "a.jsonl",
        tmp_path / "x" / "b.jsonl",
    ]
