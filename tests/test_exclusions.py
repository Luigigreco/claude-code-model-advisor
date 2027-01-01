import json

from model_router.exclusions import (
    DEFAULT_FILENAME,
    Exclusions,
    is_excluded,
    load_exclusions,
)

EXCL = Exclusions(
    cwd_contains=("/secret-proj/", "/clienti/"),
    prompt_prefixes=("fix", "/loop", "deploy"),
    entrypoints=("/mytrigger",),
)


def test_cwd_positive_and_negative():
    assert is_excluded(EXCL, "/home/u/clienti/acme", "hello")
    assert not is_excluded(EXCL, "/home/u/other/acme", "hello")


def test_cwd_without_trailing_slash_matches():
    assert is_excluded(EXCL, "/home/u/secret-proj", "hello")


def test_prompt_positive_and_negative():
    assert is_excluded(EXCL, "/x", "fix the build")
    assert is_excluded(EXCL, "/x", "  FIX  ")
    assert is_excluded(EXCL, "/x", "/loop 5m x")
    assert not is_excluded(EXCL, "/x", "please deploy")


def test_prompt_prefix_needs_word_boundary():
    assert not is_excluded(EXCL, "/x", "mappa")
    assert not is_excluded(EXCL, "/x", "deployment")


def test_entrypoint_positive_and_negative():
    assert is_excluded(EXCL, "/x", "hi", "/mytrigger")
    assert not is_excluded(EXCL, "/x", "hi", "/mytrigger2")
    assert not is_excluded(EXCL, "/x", "hi", "cli")


def test_none_and_empty_never_trigger():
    assert not is_excluded(EXCL, None, None, None)
    assert not is_excluded(EXCL, "", "", "")
    empty = Exclusions(("",), ("",), ("",))
    assert not is_excluded(empty, "/x", "hello", "cli")


def test_missing_file_returns_none(tmp_path):
    assert load_exclusions(tmp_path / DEFAULT_FILENAME) is None


def test_broken_json_returns_none(tmp_path):
    p = tmp_path / DEFAULT_FILENAME
    p.write_text("{not json", encoding="utf-8")
    assert load_exclusions(p) is None


def test_wrong_schema_version_returns_none(tmp_path):
    p = tmp_path / DEFAULT_FILENAME
    p.write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    assert load_exclusions(p) is None


def test_bad_key_type_returns_none(tmp_path):
    p = tmp_path / DEFAULT_FILENAME
    p.write_text(
        json.dumps({"schema_version": 1, "cwd_contains": "oops"}), encoding="utf-8"
    )
    assert load_exclusions(p) is None


def test_missing_keys_become_empty_tuples(tmp_path):
    p = tmp_path / DEFAULT_FILENAME
    p.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    assert load_exclusions(p) == Exclusions((), (), ())


def test_full_file_loads(tmp_path):
    p = tmp_path / DEFAULT_FILENAME
    p.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "cwd_contains": ["/clienti/"],
                "prompt_prefixes": ["fix"],
                "entrypoints": ["/mytrigger"],
            }
        ),
        encoding="utf-8",
    )
    assert load_exclusions(p) == Exclusions(("/clienti/",), ("fix",), ("/mytrigger",))


def test_schema_version_optional(tmp_path):
    p = tmp_path / DEFAULT_FILENAME
    p.write_text(json.dumps({"cwd_contains": ["/clienti/"]}), encoding="utf-8")
    assert load_exclusions(p) == Exclusions(("/clienti/",), (), ())
