import inspect
import json
import re

import pytest

from model_router.decide import decide

OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-5-5"
HAIKU = "claude-haiku-5-5"
FABLE = "claude-fable-5-2"
CLASSES = ("routine", "standard", "hard", "frontier", "context")


def _s(x):
    return "" if not x else json.dumps(x, ensure_ascii=False).lower()


def _fable(t):
    return bool(
        re.search(r"\"model\"\s*:\s*\"[^\"]*fable", t)
        or re.search(r"model:\s*fable", t)
    )


def test_fable_detector_known_positives():
    assert _fable(_s({"model": "fable"}))
    assert _fable("model: fable")
    assert not _fable(_s({"model": "opus"}))


@pytest.mark.parametrize("classe", CLASSES)
def test_observe_is_silent(classe):
    assert decide(classe, "observe") is None
    assert decide(classe, "observe", SONNET) is None


@pytest.mark.parametrize("fase", ["observe", "trial", "active", "boh"])
def test_context_is_silent_in_every_phase(fase):
    assert decide("context", fase) is None
    assert decide("sconosciuta", fase) is None


def test_trial_routine_has_model_and_effort():
    r = decide("routine", "trial")
    assert r["action"] == "delegate" and r["class"] == "routine"
    assert r["model"] == HAIKU and r["effort"] == "low" and r["text"]


def test_active_routine_with_parent_model():
    assert decide("routine", "active", OPUS)["model"] == HAIKU
    assert decide("routine", "active", "modello-ignoto")["model"] == HAIKU


def test_routine_with_haiku_parent_is_silent():
    assert decide("routine", "active", HAIKU) is None
    assert decide("routine", "trial", "haiku") is None


def test_hard_active_with_sonnet_parent_advises_opus():
    r = decide("hard", "active", SONNET)
    assert r["model"] == OPUS and r["effort"] == "high"
    assert not _fable(_s(r))


def test_hard_active_with_opus_parent_is_silent():
    assert decide("hard", "active", OPUS) is None
    assert decide("hard", "active", FABLE) is None
    assert decide("hard", "active") is None
    r = decide("hard", "trial", SONNET)
    assert r["model"] == OPUS and r["effort"] == "high"


def test_standard_delegates_only_with_higher_parent():
    assert decide("standard", "trial", OPUS)["model"] == SONNET
    assert decide("standard", "active", OPUS)["model"] == SONNET
    assert decide("standard", "active", SONNET) is None
    assert decide("standard", "active") is None
    assert decide("standard", "active", "ignoto") is None


@pytest.mark.parametrize("parent_model", [None, OPUS, SONNET, HAIKU, FABLE, "ignoto"])
@pytest.mark.parametrize("classe", CLASSES)
def test_trial_matches_active(classe, parent_model):
    assert decide(classe, "trial", parent_model) == decide(
        classe, "active", parent_model
    )
    assert decide(classe, "observe", parent_model) is None


def test_trial_is_not_silent_on_known_positive():
    # senza un caso non nullo l'uguaglianza passerebbe anche sul solo silenzio
    assert decide("standard", "trial", OPUS) is not None


@pytest.mark.parametrize("fase", ["trial", "active"])
@pytest.mark.parametrize("parent_model", [None, OPUS, SONNET])
def test_frontier_advises_model_command_never_fable_delegation(fase, parent_model):
    r = decide("frontier", fase, parent_model)
    assert r["action"] == "advise_model_command"
    assert "model" not in r
    assert "/model" in _s(r)
    assert not _fable(_s(r))


def test_frontier_silent_when_parent_is_frontier():
    assert decide("frontier", "active", FABLE) is None


def test_signature():
    params = list(inspect.signature(decide).parameters.values())
    assert [p.name for p in params] == ["classe", "fase", "parent_model"]
    assert params[2].default is None


def test_advice_texts_are_in_english():
    assert decide("routine", "active", OPUS)["text"] == (
        f"Routine task: consider delegating it to a subagent with model {HAIKU} "
        "and low effort."
    )
    assert decide("frontier", "active", OPUS)["text"] == (
        "Complex task: consider /model to switch to the frontier model."
    )
