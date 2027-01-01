import pytest

from model_router.classifier import (
    CLASSES,
    CONTEXT_MAX_WORDS,
    Classification,
    classify,
)

IT_CONTEXT = [
    "fallo",
    "sì",
    "si",
    "procedi",
    "continua",
    "correggi quello",
    "ok vai avanti con tutto quello che hai descritto nel piano di prima",
]
EN_CONTEXT = [
    "do it",
    "yes",
    "continue",
    "fix that",
    "that one please, and then update every remaining file in the module accordingly",
]
LONG_TEXT_IT = (
    "Rifattorizza il modulo dei pagamenti separando la validazione in classi "
    "distinte e aggiungi test unitari per ogni ramo del flusso di rimborso"
)
LONG_TEXT_EN = (
    "Please write a small helper that reads the configuration file from disk "
    "and returns the values as a dictionary keyed by section name"
)


@pytest.mark.parametrize(("prompt", "lang"), [(p, "it") for p in IT_CONTEXT])
def test_context_italiano(prompt, lang):
    assert lang == "it"
    assert classify(prompt).cls == "context"


@pytest.mark.parametrize(("prompt", "lang"), [(p, "en") for p in EN_CONTEXT])
def test_context_english(prompt, lang):
    assert lang == "en"
    assert classify(prompt).cls == "context"


def test_long_non_deictic_is_not_context():
    assert classify(LONG_TEXT_IT).cls != "context"
    assert classify(LONG_TEXT_EN).cls != "context"


def test_accent_insensitive_ack_with_punctuation():
    res = classify("...Sì, procedi pure con la modifica che abbiamo discusso ieri sera")
    assert (res.cls, res.rule) == ("context", "context_ack")


def test_ack_must_be_at_start():
    text = "Per favore non dire ok a tutto senza leggere prima il resto del documento"
    assert classify(text).rule != "context_ack"


@pytest.mark.parametrize("prompt", ["", "   \n", None])
def test_empty_is_context(prompt):
    res = classify(prompt)
    assert (res.cls, res.rule, res.words) == ("context", "empty", 0)


def test_context_boundary_words():
    nine = " ".join(["parola"] * (CONTEXT_MAX_WORDS + 1))
    eight = " ".join(["parola"] * CONTEXT_MAX_WORDS)
    assert classify(eight).cls == "context"
    assert classify(nine).cls == "standard"


@pytest.mark.parametrize(
    "prompt",
    [
        "Rinomina la variabile nel file di configurazione con un nome migliore",
        "Rename the variable in the configuration file with a better name",
    ],
)
def test_routine(prompt):
    res = classify(prompt)
    assert (res.cls, res.rule) == ("routine", "routine_verb")


@pytest.mark.parametrize("prompt", [LONG_TEXT_IT, LONG_TEXT_EN])
def test_standard(prompt):
    res = classify(prompt)
    assert (res.cls, res.rule) == ("standard", "standard_default")


@pytest.mark.parametrize(
    "prompt",
    [
        "Fai il debug della funzione che calcola il totale degli ordini ricevuti",
        "We need to migrate the storage layer to the new interface this week",
    ],
)
def test_hard_marker(prompt):
    res = classify(prompt)
    assert (res.cls, res.rule) == ("hard", "hard_marker")


def test_hard_by_length():
    prompt = " ".join(["elemento"] * 61)
    res = classify(prompt)
    assert (res.cls, res.rule, res.words) == ("hard", "hard_length", 61)


def test_routine_too_long_falls_to_standard():
    prompt = "traduci " + " ".join(["elemento"] * 35)
    assert classify(prompt).cls == "standard"


@pytest.mark.parametrize(
    "prompt",
    [
        "Costruisci una strategia per ridurre i costi di manutenzione del sistema",
        "Please prove that the algorithm always terminates on finite input",
    ],
)
def test_frontier(prompt):
    res = classify(prompt)
    assert (res.cls, res.rule) == ("frontier", "frontier_marker")


def test_frontier_beats_hard():
    res = classify("Progetta da zero la nuova architettura del modulo di report")
    assert res.cls == "frontier"


def test_lang_detection():
    assert classify("Aggiorna il testo che compare nella pagina iniziale").lang == "it"
    assert classify("Update the text shown on the landing page today").lang == "en"


def test_result_shape():
    res = classify(LONG_TEXT_EN)
    assert isinstance(res, Classification)
    assert res.cls in CLASSES
    assert res.rule
    assert res.words == len(LONG_TEXT_EN.split())


@pytest.mark.parametrize(
    "prompt,lang",
    [("rinomina questa variabile", "it"), ("rename this variable", "en")],
)
def test_short_mechanical_prompt_is_routine(prompt, lang):
    # il verbo meccanico vince sulla soglia di 8 parole
    assert classify(prompt).cls == "routine"
