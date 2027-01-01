"""Report settimanale: campione in cieco per il giudice e conteggi di controllo.

Uso:
    PYTHONPATH=src python3 -m model_router.report --transcripts DIR \
        --log FILE --out DIR [--map FILE] [--sample-size N] [--seed S] [--include-observe]
        [--interventions FILE] [--judgments FILE] [--out-sample FILE]
        [--trial-seed S]

Scrive OUT/weekly-<YYYYMMDD>.json. Il campione (`sample`) contiene solo
id opaco, richiesta pulita e risposta: nulla del consiglio dell'hook, del
braccio o del modello (i nomi di modello diventano [MODELLO]).
La chiave di lettura sta in `key`, separata.
Il testo dei prompt non viene mai stampato su stdout/stderr.
Con --trial-seed il campione prende solo le righe utili (`eligible`) del
trial con quel seed, e solo le richieste scritte da una persona.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import random
import re
import sys
from datetime import datetime, timezone

import reconcile
from model_router.routermap import load_map

SCHEMA_VERSION = 1
BROKEN_LIMIT = reconcile.BROKEN_LIMIT
_open_private = reconcile._open_private
# Progetti esclusi: il loro testo non entra nel report.
EXCLUDED_ACTIONS = ("silent_excluded", "silent_no_exclusions")

_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL | re.I)
# L'id `claude-...` precede il nome nudo, altrimenti resterebbe il prefisso.
# Dopo la famiglia si consuma anche la versione che segue (5.5, 5-6, " 5").
_MODEL = re.compile(
    r"\bclaude-(?:[a-z0-9]+(?:[.-][a-z0-9]+)*)?"
    r"|\b(?:opus|sonnet|haiku|fable|mythos)\b(?:[ -]?v?\d+(?:[.-]\d+)*)?",
    re.I,
)
# Marcatori del consiglio iniettato dall'hook (additionalContext): un blocco
# di testo che li contiene viene scartato per intero.
_MARKERS = ("hook additional context", "additionalcontext", "additional context")


def _home() -> str:
    return os.environ.get("MODEL_ROUTER_HOME") or os.path.join(
        os.path.expanduser("~"), ".claude", "model-router"
    )


def _blocks(event: dict) -> list[str]:
    """Testi dei blocchi `text` di un evento (la stringa e' un blocco solo)."""
    msg = event.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [
            b["text"]
            for b in content
            if isinstance(b, dict)
            and b.get("type") == "text"
            and isinstance(b.get("text"), str)
        ]
    return []


def _clean(blocks: list[str]) -> str:
    kept = []
    for text in blocks:
        if any(m in text.lower() for m in _MARKERS):
            if not _REMINDER.sub("", text).strip() or any(
                m in _REMINDER.sub("", text).lower() for m in _MARKERS
            ):
                continue
        text = _REMINDER.sub("", text).strip()
        if text:
            kept.append(text)
    return "\n".join(kept)


def mask_models(text: str) -> tuple[str, bool]:
    """Sostituisce id e famiglie di modello con [MODELLO]; True se ha cambiato."""
    masked, count = _MODEL.subn("[MODELLO]", text)
    return masked, count > 0


def arm_results(cases: list[dict], key: dict) -> dict:
    """Conteggi e punteggi dei giudicati per gruppo, anche senza le voci mascherate."""

    def stat(scores):
        # `_judgments` non valida `score`: n conta tutti, la media solo i numeri.
        nums = [
            s for s in scores if isinstance(s, (int, float)) and not isinstance(s, bool)
        ]
        return {
            "n": len(scores),
            "mean_score": sum(nums) / len(nums) if nums else None,
            "low": sum(1 for s in nums if s in (1, 2)),
        }

    arms = ("treated", "control")
    scores = {view: {arm: [] for arm in arms} for view in ("all", "unmasked")}
    for case in cases:
        entry = key.get(case.get("id"))
        if not entry or case.get("verdict") != "giudicato":
            continue
        arm = entry.get("arm")
        if arm not in arms:
            continue
        scores["all"][arm].append(case.get("score"))
        if entry.get("masked") is not True:
            scores["unmasked"][arm].append(case.get("score"))
    return {
        view: {arm: stat(vals) for arm, vals in by_arm.items()}
        for view, by_arm in scores.items()
    }


def _attachment(event: dict) -> dict:
    att = event.get("attachment")
    return att if isinstance(att, dict) else {}


def _kind(origin):
    """`kind` di un'origine (dict o stringa), o None se non dichiarato."""
    if isinstance(origin, dict):
        return origin.get("kind")
    return origin if isinstance(origin, str) else None


def _automatic(event: dict) -> bool:
    """True se l'evento dichiara un'origine diversa da una persona."""
    origin = event.get("origin")
    if origin is None:
        origin = _attachment(event).get("origin")
    return _kind(origin) not in (None, "human")


def _human_queued(event: dict) -> list[str]:
    """Richiesta scritta da una persona mentre l'assistente lavorava."""
    origin = _attachment(event).get("origin")
    if not isinstance(origin, dict) or origin.get("kind") != "human":
        return []
    text = reconcile._queued_prompt(event)
    return [text] if text else []


def _match(row, sessions, prompts, used):
    """(eventi, indice prompt, fine turno) o None; stessa regola di reconcile."""
    sid, sha = row.get("session_id"), row.get("prompt_sha")
    if not isinstance(sid, str) or not isinstance(sha, str) or not sha:
        return None
    events = sessions.get(sid)
    if not events:
        return None
    plist = prompts[sid]
    sha = sha.lower()
    skip = used.get((sid, sha), 0)
    used[(sid, sha)] = skip + 1
    seen = 0
    for n, (idx, digest) in enumerate(plist):
        if not digest.startswith(sha):
            continue
        if seen < skip:
            seen += 1
            continue
        end = plist[n + 1][0] if n + 1 < len(plist) else len(events)
        return events, idx, end
    return None


def _known(map_path):
    names = []
    for fields in load_map(map_path)["classes"].values():
        for key in ("model", "alias"):
            v = fields.get(key)
            if isinstance(v, str) and v:
                names.append(v.lower())
    return names


def _unknown_models(sessions, map_path) -> list[str]:
    known = _known(map_path)
    found = set()
    for events in sessions.values():
        for ev in events:
            if ev.get("type") != "assistant":
                continue
            msg = ev.get("message")
            model = msg.get("model") if isinstance(msg, dict) else None
            if not isinstance(model, str) or not model.lower().startswith("claude-"):
                continue
            if not any(k in model.lower() for k in known):
                found.add(model)
    return sorted(found)


def _read_jsonl(path: str) -> list[dict]:
    out = []
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    return out


def _judge_agent():
    path = os.path.join(_home(), "config.json")
    try:
        with open(path, encoding="utf-8") as fh:
            value = json.load(fh).get("judge_agent")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value else None


def _parse_ts(value):
    """datetime aware da una stringa ISO 8601 (naive = UTC), o None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _load_json(path, label):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, "%s illeggibile: %s" % (label, exc.__class__.__name__)
    if not isinstance(data, dict):
        return None, "%s: attesa una mappa JSON" % label
    return data, ""


def _run_usage(path):
    """(token totali, primo timestamp) di un transcript di subagente."""
    seen, total, first_ts = set(), 0, None
    for ev in _read_jsonl(path):
        ts = _parse_ts(ev.get("timestamp"))
        if ts is not None and (first_ts is None or ts < first_ts):
            first_ts = ts
        msg = ev.get("message")
        if ev.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            continue
        mid = msg.get("id")
        if mid is not None:
            if mid in seen:
                continue
            seen.add(mid)
        for k in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        ):
            v = usage.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                total += v
    return total, first_ts


def _subagent_tokens(transcripts, spec):
    """Medie dei token dei subagenti prima/dopo gli interventi, o errore."""
    items = spec.get("interventions")
    if not isinstance(items, list) or not items:
        return None, "interventions: lista assente o vuota"
    dates, agents = [], set()
    for it in items:
        dt = _parse_ts(it.get("date")) if isinstance(it, dict) else None
        names = it.get("agents") if isinstance(it, dict) else None
        if dt is None or not isinstance(names, list):
            return None, "interventions: voce senza date ISO o agents"
        dates.append((dt, it["date"]))
        agents.update(n for n in names if isinstance(n, str))
    first = min(d[0] for d in dates)
    last = max(d[0] for d in dates)
    before, after = [], []
    pattern = os.path.join(glob.escape(transcripts), "**", "*.meta.json")
    for meta_path in sorted(glob.glob(pattern, recursive=True)):
        try:
            with open(meta_path, encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or meta.get("agentType") not in agents:
            continue
        tokens, ts = _run_usage(meta_path[: -len(".meta.json")] + ".jsonl")
        if tokens <= 0 or ts is None:
            continue
        if ts < first:
            before.append(tokens)
        elif ts >= last:
            after.append(tokens)

    def stat(vals):
        return {
            "mean_tokens": (sum(vals) / len(vals)) if vals else None,
            "n": len(vals),
        }

    return {
        "before": stat(before),
        "after": stat(after),
        "intervention_dates": [d[1] for d in dates],
        "agents": sorted(agents),
        "source": "subagents/*.meta.json + usage dedup per message.id",
    }, ""


def _judgments(spec, sample_ids):
    """Campi del giudizio (cases, judge_batches, ...) o errore."""
    models = spec.get("judge_models")
    batches = spec.get("batches")
    if not isinstance(models, list) or not models or not isinstance(batches, list):
        return None, "judgments: judge_models o batches mancanti"
    model = models[0]
    cases, counts = [], []
    for batch in batches:
        if not isinstance(batch, list):
            return None, "judgments: lotto non valido"
        n = 0
        for item in batch:
            if not isinstance(item, dict) or item.get("id") not in sample_ids:
                return (
                    None,
                    "judgments: id fuori campione (non si giudica fuori campione)",
                )
            cases.append({**item, "judge_model": model})
            if item.get("verdict") == "giudicato":
                n += 1
        if n:
            counts.append(n)
    out = {
        "cases": cases,
        "judge_models": models,
        "judge_batches": counts,
        "judged_n": sum(counts),
    }
    for k in (
        "judged_n_pilot",
        "judged_n_pilot_assumption",
        "judged_n_pilot_sensitivity",
    ):
        if k in spec:
            out[k] = spec[k]
    return out, ""


def build(
    log,
    transcripts,
    map_path,
    sample_size,
    seed,
    include_observe=False,
    interventions=None,
    judgments=None,
    trial_seed=None,
):
    """Ritorna (report, codice di uscita, messaggio di errore)."""
    if not reconcile._log_paths(log):
        return None, 2, "nessun log trovato: ne %s ne %s.N" % (log, log)
    if not os.path.isdir(transcripts):
        return None, 2, "cartella transcript assente: %s" % transcripts
    rows, broken, total = reconcile.read_log(log)
    if total and broken / total > BROKEN_LIMIT:
        return None, 1, "righe rotte nel log: %d su %d (oltre l'1%%)" % (broken, total)
    sessions = reconcile.load_sessions(transcripts)
    prompts = {sid: reconcile._prompts(evs) for sid, evs in sessions.items()}

    rec_path = os.path.join(os.path.dirname(os.path.abspath(log)), "reconciled.jsonl")
    rec_rows = _read_jsonl(rec_path)
    have_rec = os.path.isfile(rec_path)
    followed_by = {}
    for r in rec_rows:
        followed_by.setdefault(
            (r.get("session_id"), r.get("prompt_sha")), r.get("followed")
        )

    used: dict = {}
    candidates = []
    matched = 0
    for row in rows:
        hit = _match(row, sessions, prompts, used)
        if hit is None:
            continue
        matched += 1
        arms = ("treated", "control") + (("none",) if include_observe else ())
        if row.get("arm") not in arms or row.get("action") in EXCLUDED_ACTIONS:
            continue
        events, idx, end = hit
        blocks = _blocks(events[idx])
        # Filtri dopo _match: saltare righe prima sfaserebbe i prompt ripetuti.
        if trial_seed is not None:
            if (
                row.get("phase") != "trial"
                or row.get("eligible") is not True
                or row.get("seed") != trial_seed
                or _automatic(events[idx])
            ):
                continue
            blocks = blocks or _human_queued(events[idx])
        request = _clean(blocks)
        reply = _clean(
            [
                t
                for ev in events[idx + 1 : end]
                if ev.get("type") == "assistant" and not reconcile._skipped(ev)
                for t in _blocks(ev)
            ]
        )
        if not request:
            continue
        sid, sha = row["session_id"], row["prompt_sha"]
        raw_id = (sid + sha).encode("utf-8", "replace")
        item_id = hashlib.sha256(raw_id).hexdigest()[:12]
        request, request_masked = mask_models(request)
        reply, reply_masked = mask_models(reply)
        candidates.append(
            (
                item_id,
                {"id": item_id, "request": request, "response": reply},
                {
                    "session_id": sid,
                    "prompt_sha": sha,
                    "arm": row.get("arm"),
                    "masked": request_masked or reply_masked,
                    "class": row.get("class"),
                    "advised_model": row.get("model"),
                    "advised_effort": row.get("effort"),
                    "followed": followed_by.get((sid, sha)),
                },
            )
        )
    candidates.sort(key=lambda c: c[0])
    picked = random.Random(seed).sample(candidates, min(sample_size, len(candidates)))
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rows": len(rows),
        "matched": matched,
        "sample_size": len(picked),
        "trial_seed": trial_seed,
        "broken_lines": broken,
        "delegated": (
            sum(1 for r in rec_rows if r.get("delegated") is True) if have_rec else None
        ),
        "followed": (
            sum(1 for r in rec_rows if r.get("followed") is True) if have_rec else None
        ),
        "judge_agent": _judge_agent(),
        "unknown_models": _unknown_models(sessions, map_path),
        "sample": [c[1] for c in picked],
        "key": {c[0]: c[2] for c in picked},
    }
    if interventions is not None:
        spec, err = _load_json(interventions, "interventions")
        if spec is None:
            return None, 1, err
        sub, err = _subagent_tokens(transcripts, spec)
        if sub is None:
            return None, 1, err
        report["subagent_tokens"] = sub
    if judgments is not None:
        spec, err = _load_json(judgments, "judgments")
        if spec is None:
            return None, 1, err
        extra, err = _judgments(spec, {c[0] for c in picked})
        if extra is None:
            return None, 1, err
        report.update(extra)
        results = arm_results(report["cases"], report["key"])
        report["judged_by_arm"] = {
            arm: stat["n"] for arm, stat in results["all"].items()
        }
        report["arm_results"] = results
    return report, 0, ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--transcripts", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--map", default=None)
    ap.add_argument("--sample-size", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--include-observe", action="store_true")
    ap.add_argument("--interventions", default=None)
    ap.add_argument("--judgments", default=None)
    ap.add_argument("--out-sample", default=None)
    ap.add_argument("--trial-seed", default=None)
    args = ap.parse_args(argv)
    map_path = args.map or reconcile._default_map()
    report, code, err = build(
        args.log,
        args.transcripts,
        map_path,
        args.sample_size,
        args.seed,
        args.include_observe,
        args.interventions,
        args.judgments,
        trial_seed=args.trial_seed,
    )
    if report is None:
        sys.stderr.write(err + "\n")
        return code
    os.makedirs(args.out, exist_ok=True)
    name = "weekly-%s.json" % datetime.now(timezone.utc).strftime("%Y%m%d")
    with _open_private(os.path.join(args.out, name)) as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    if args.out_sample:
        with _open_private(args.out_sample) as fh:
            json.dump(report["sample"], fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
