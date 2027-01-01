"""Hook UserPromptSubmit del router: consiglia delega o /model, fail-open.

Qualsiasi errore termina con exit 0 e nessun output. Scrive solo sotto
MODEL_ROUTER_HOME (default ~/.claude/model-router).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROTATE_BYTES = 5 * 1024 * 1024
MAX_ROTATED = 20
MAX_LINE = 4096
TAIL_BYTES = 256 * 1024
SEED_MAX = 64
DEFAULTS = {"phase": "observe", "trial_fraction": 0.5, "seed": ""}


def _mr_home() -> str:
    env = os.environ.get("MODEL_ROUTER_HOME")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".claude", "model-router")


def _config(mr: str) -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(os.path.join(mr, "config.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return cfg
    if isinstance(data, dict):
        if isinstance(data.get("phase"), str):
            cfg["phase"] = data["phase"]
        frac = data.get("trial_fraction")
        if isinstance(frac, (int, float)) and not isinstance(frac, bool):
            cfg["trial_fraction"] = frac
        if data.get("seed") is not None:
            cfg["seed"] = str(data["seed"])
    return cfg


def _arm(phase: str, session_id: str, seed: str, fraction: float) -> str:
    if phase == "active":
        return "treated"
    if phase == "trial":
        digest = hashlib.sha256((session_id + seed).encode()).hexdigest()
        return "treated" if int(digest[:8], 16) % 100 < fraction * 100 else "control"
    return "none"


def _do_rotate(path: str) -> None:
    last = "%s.%d" % (path, MAX_ROTATED)
    if os.path.exists(last):
        os.remove(last)
    for n in range(MAX_ROTATED - 1, 0, -1):
        src = "%s.%d" % (path, n)
        if os.path.exists(src):
            os.replace(src, "%s.%d" % (path, n + 1))
    os.replace(path, path + ".1")


def _rotate(path: str) -> None:
    try:
        if os.path.getsize(path) < ROTATE_BYTES:
            return
    except OSError:
        return
    lock = os.path.join(os.path.dirname(path), ".rotate.lock")
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            # Ri-controllo sotto lock: un altro processo puo' aver ruotato.
            if os.path.getsize(path) < ROTATE_BYTES:
                return
        except OSError:
            return
        _do_rotate(path)
    finally:
        os.close(fd)  # chiude e rilascia il lock


def _log(mr: str, row: dict) -> None:
    logs = os.path.join(mr, "logs")
    os.makedirs(logs, mode=0o700, exist_ok=True)
    path = os.path.join(logs, "router.jsonl")
    try:
        _rotate(path)
    except Exception:
        pass  # la rotazione non deve impedire la riga di log
    line = (json.dumps(row, ensure_ascii=True) + "\n").encode("utf-8")
    if len(line) >= MAX_LINE:
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def _model_id(model):
    if isinstance(model, str) and model:
        return model
    if isinstance(model, dict) and isinstance(model.get("id"), str) and model["id"]:
        return model["id"]
    return None


def _transcript_model(path: str):
    """Modello dell'ultimo evento assistant non sidechain, dagli ultimi 256 KB."""
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - TAIL_BYTES))
        chunk = fh.read()
    lines = chunk.split(b"\n")
    if size > TAIL_BYTES:
        lines = lines[1:]  # prima riga forse troncata
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "assistant":
            continue
        if ev.get("isSidechain") is True:
            continue
        msg = ev.get("message")
        model = _model_id(msg.get("model")) if isinstance(msg, dict) else None
        if model and model.startswith("claude-"):  # salta "<synthetic>" e simili
            return model
    return None


def _parent_model(data: dict):
    model = _model_id(data.get("model"))
    if model:
        return model
    path = data.get("transcript_path")
    if isinstance(path, str) and path:
        try:
            return _transcript_model(path)
        except Exception:
            return None
    return None


def run() -> str | None:
    if os.environ.get("MODEL_ROUTER_DISABLE") == "1":
        return None
    raw = sys.stdin.read()
    data = json.loads(raw)
    if not isinstance(data, dict):
        return None

    from model_router import decide as decide_mod
    from model_router.classifier import CONTEXT_MAX_WORDS, classify
    from model_router.exclusions import is_excluded, load_exclusions

    mr = _mr_home()
    cfg = _config(mr)
    map_path = os.path.join(mr, "router-map.json")
    if os.path.isfile(map_path):
        decide_mod.use_map(map_path)
    else:
        decide_mod.use_map(None)

    prompt = data.get("prompt")
    prompt = prompt if isinstance(prompt, str) else ""
    session_id = str(data.get("session_id") or "")[:128]
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    entry = os.environ.get("CLAUDE_CODE_ENTRYPOINT")

    cls = classify(prompt)
    phase, seed = cfg["phase"], cfg["seed"]
    arm = _arm(phase, session_id, seed, cfg["trial_fraction"])

    advice = None
    action = "silent"
    error = None
    eligible = False
    excl = load_exclusions(os.path.join(mr, "exclusions.local.json"))
    if excl is None:
        action = "silent_no_exclusions"
    elif is_excluded(excl, cwd, prompt, entry):
        action = "silent_excluded"
    elif cls.cls in ("hard", "standard") and cls.words <= CONTEXT_MAX_WORDS:
        # un subagente non ha il contesto di un prompt breve
        action = "silent_short"
    else:
        # calcolato in ogni gruppo, cosi' eligible non dipende dal sorteggio
        try:
            advice = decide_mod.decide(cls.cls, phase, _parent_model(data))
        except Exception as exc:
            advice = None
            action = "error_decide"
            error = type(exc).__name__
        eligible = bool(arm != "none" and advice and advice["action"] == "delegate")
        if arm != "treated":
            advice = None  # solo il gruppo treated vede il consiglio
        if advice:
            action = advice["action"]

    row = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "prompt_sha": hashlib.sha256(prompt.encode("utf-8", "replace")).hexdigest(),
        "phase": phase,
        "class": cls.cls,
        "arm": arm,
        "advised": bool(advice),
        "eligible": eligible,
        "action": action,
        "model": advice.get("model") if advice else None,
        "effort": advice.get("effort") if advice else None,
        "context_dependent": cls.cls == "context",
        "rule": cls.rule,
        "words": cls.words,
        "seed": seed[:SEED_MAX],
    }
    if error:
        row["error"] = error
    try:
        _log(mr, row)
    except Exception:
        pass
    if not advice:
        return None
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": advice["text"],
            }
        }
    )


def main() -> int:
    try:
        out = run()
        if out:
            sys.stdout.write(out + "\n")
            sys.stdout.flush()
    except BaseException:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
