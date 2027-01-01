"""Riconciliatore: confronta i consigli del log con le deleghe nei transcript.

Uso:
    python3 src/reconcile.py --log BASE --transcripts DIR --out F --summary F2

Legge BASE e BASE.N (log ruotato), abbina ogni riga al messaggio utente del
transcript tramite sessione e prefisso di sha256, e scrive per ogni riga
matched, delegated, followed, delegated_model. Il testo dei prompt non viene
mai scritto: serve solo a calcolare l'hash.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BROKEN_LIMIT = 0.01
DELEGATION_TOOLS = ("Agent", "Task")


def _log_paths(base: str) -> list[str]:
    """BASE.N dal piu' vecchio (N alto) al piu' recente, poi BASE."""
    rotated = []
    for path in glob.glob(glob.escape(base) + ".*"):
        m = re.fullmatch(r"\.(\d+)", path[len(base) :])
        if m:
            rotated.append((int(m.group(1)), path))
    rotated.sort(reverse=True)
    paths = [p for _, p in rotated]
    if os.path.isfile(base):
        paths.append(base)
    return paths


def read_log(base: str) -> tuple[list[dict], int, int]:
    """Ritorna (righe valide, righe rotte, righe totali non vuote)."""
    rows: list[dict] = []
    broken = total = 0
    for path in _log_paths(base):
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                total += 1
                try:
                    obj = json.loads(s)
                except ValueError:
                    broken += 1
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
                else:
                    broken += 1
    return rows, broken, total


_REMINDER_RE = re.compile(r"\n?<system-reminder>.*?</system-reminder>\n?", re.DOTALL)


def _strip_reminders(text: str) -> str | None:
    """Toglie i segmenti system-reminder; None se non resta nulla."""
    if "<system-reminder>" not in text:
        return text or None
    cleaned = _REMINDER_RE.sub("", text)
    return cleaned if cleaned.strip() else None


def _user_text(event: dict) -> str | None:
    """Testo di un messaggio utente, None se non e' un prompt."""
    msg = event.get("message")
    if not isinstance(msg, dict):
        return None
    content = msg.get("content")
    if isinstance(content, str):
        return _strip_reminders(content)
    if isinstance(content, list):
        parts = [
            t
            for b in content
            if isinstance(b, dict)
            and b.get("type") == "text"
            and isinstance(b.get("text"), str)
            and (t := _strip_reminders(b["text"])) is not None
        ]
        return "\n".join(parts) if parts else None
    return None


def _queued_prompt(event: dict) -> str | None:
    """Prompt generati dal sistema (task-notification, loop): attachment queued_command."""
    att = event.get("attachment")
    if not isinstance(att, dict) or att.get("type") != "queued_command":
        return None
    prompt = att.get("prompt")
    if not isinstance(prompt, str) or not prompt:
        return None
    return _strip_reminders(prompt)


def _skipped(event: dict) -> bool:
    """Eventi di sidechain o meta: non sono prompt ne deleghe del turno."""
    return event.get("isSidechain") is True or event.get("isMeta") is True


def _delegations(event: dict) -> list[dict]:
    msg = event.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, list):
        return []
    return [
        b
        for b in content
        if isinstance(b, dict)
        and b.get("type") == "tool_use"
        and b.get("name") in DELEGATION_TOOLS
    ]


def load_sessions(root: str) -> dict[str, list[dict]]:
    """Eventi per sessionId, nell'ordine di riga dei file."""
    sessions: dict[str, list[dict]] = {}
    paths = sorted(
        glob.glob(os.path.join(glob.escape(root), "**", "*.jsonl"), recursive=True)
    )
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    ev = json.loads(s)
                except ValueError:
                    continue
                if isinstance(ev, dict) and isinstance(ev.get("sessionId"), str):
                    sessions.setdefault(ev["sessionId"], []).append(ev)
    return sessions


def _enqueued_prompt(event: dict) -> str | None:
    """Prompt accodato (queue-operation enqueue): unica traccia di certi prompt."""
    if event.get("type") != "queue-operation" or event.get("operation") != "enqueue":
        return None
    content = event.get("content")
    if not isinstance(content, str) or not content:
        return None
    return _strip_reminders(content)


def _prompts(events: list[dict]) -> list[tuple[int, str]]:
    """(indice evento, sha256 esadecimale) dei prompt utente.

    Gli enqueue entrano solo se il loro sha non compare fra i prompt consegnati
    (user, queued_command): altrimenti spezzerebbero il turno.
    """
    out = []
    for i, ev in enumerate(events):
        if _skipped(ev):
            continue
        if ev.get("type") == "user":
            text = _user_text(ev)
        elif ev.get("type") == "attachment":
            text = _queued_prompt(ev)
        else:
            continue
        if text is not None:
            out.append((i, hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()))
    delivered = {digest for _, digest in out}
    for i, ev in enumerate(events):
        if _skipped(ev):
            continue
        text = _enqueued_prompt(ev)
        if text is None:
            continue
        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        if digest not in delivered:
            out.append((i, digest))
    out.sort(key=lambda t: t[0])
    return out


def _default_map() -> str | None:
    home = os.environ.get("MODEL_ROUTER_HOME") or os.path.join(
        os.path.expanduser("~"), ".claude", "model-router"
    )
    path = os.path.join(home, "router-map.json")
    return path if os.path.isfile(path) else None


def _normalizer(map_path: str | None = None):
    from model_router.routermap import load_map

    to_id: dict[str, str] = {}
    for fields in load_map(map_path)["classes"].values():
        mid, alias = fields.get("model"), fields.get("alias")
        if isinstance(mid, str):
            to_id[mid.lower()] = mid.lower()
            if isinstance(alias, str):
                to_id[alias.lower()] = mid.lower()

    def norm(value):
        if not isinstance(value, str):
            return None
        v = value.strip().lower()
        return to_id.get(v, v) or None

    return norm


def reconcile_row(
    row: dict, sessions: dict, prompts: dict, norm, used: dict | None = None
) -> dict:
    out = dict(row)
    out.update(matched=False, delegated=None, followed=None, delegated_model=None)
    sid, sha = row.get("session_id"), row.get("prompt_sha")
    if not isinstance(sid, str) or not isinstance(sha, str) or not sha:
        return out
    events = sessions.get(sid)
    if not events:
        return out
    plist = prompts[sid]
    sha = sha.lower()
    # Righe ripetute per (sessione, sha): ognuna consuma la occorrenza successiva.
    skip = 0
    if used is not None:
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
        calls = []
        for ev in events[idx + 1 : end]:
            if ev.get("type") == "assistant" and not _skipped(ev):
                calls.extend(_delegations(ev))
        out["matched"] = True
        out["delegated"] = bool(calls)
        inp = calls[0].get("input") if calls else None
        model = inp.get("model") if isinstance(inp, dict) else None
        out["delegated_model"] = model if isinstance(model, str) else None
        advised = norm(row.get("model"))
        got = norm(model)
        out["followed"] = bool(calls) and got is not None and got == advised
        return out
    return out


def _open_private(path: str):
    """Apre in scrittura con permessi 0600: il report contiene testo in chiaro.

    Su un file non regolare (es. /dev/null) non cambia i permessi ne' tronca.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            os.fchmod(fd, 0o600)  # il file poteva avere permessi piu' larghi
            os.ftruncate(fd, 0)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "w", encoding="utf-8", errors="replace")


def run(
    log: str,
    transcripts: str,
    out_path: str,
    summary_path: str,
    map_path: str | None = None,
) -> int:
    if not _log_paths(log):
        sys.stderr.write("nessun log trovato: ne %s ne %s.N\n" % (log, log))
        return 2
    if not os.path.isdir(transcripts):
        sys.stderr.write("cartella transcript assente: %s\n" % transcripts)
        return 2
    rows, broken, total = read_log(log)
    if total and broken / total > BROKEN_LIMIT:
        sys.stderr.write(
            "righe rotte nel log: %d su %d (oltre l'1%%)\n" % (broken, total)
        )
        return 1
    sessions = load_sessions(transcripts)
    prompts = {sid: _prompts(evs) for sid, evs in sessions.items()}
    norm = _normalizer(map_path if map_path else _default_map())
    used: dict = {}
    results = [reconcile_row(r, sessions, prompts, norm, used) for r in rows]
    with _open_private(out_path) as fh:
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=True) + "\n")
    n = len(results)
    matched = sum(1 for r in results if r["matched"])
    summary = {
        "rows": n,
        "matched": matched,
        "match_rate": matched / n if n else 0.0,
        "broken_lines": broken,
        "delegated": sum(1 for r in results if r["delegated"] is True),
        "followed": sum(1 for r in results if r["followed"] is True),
    }
    with _open_private(summary_path) as fh:
        json.dump(summary, fh)
        fh.write("\n")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", required=True)
    ap.add_argument("--transcripts", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--map", default=None)
    args = ap.parse_args(argv)
    return run(args.log, args.transcripts, args.out, args.summary, args.map)


if __name__ == "__main__":
    sys.exit(main())
