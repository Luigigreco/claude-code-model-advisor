"""Install or uninstall the router in the local folder.

Usage:
    python3 install.py
    python3 install.py --uninstall
    python3 install.py [--uninstall] --force

Target folder: MODEL_ROUTER_HOME, otherwise ~/.claude/model-router.
It never edits settings.json: it prints the block to add by hand.
The .model-router-install file marks the folders managed by this script.
Without that file, a folder that already holds the code needs --force.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shlex
import shutil
import sys
import tempfile

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
SCRIPTS = ("hook.py", "reconcile.py")
PACKAGE = "model_router"
MARKER = ".model-router-install"


def _absolute(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def default_dir() -> str:
    return _absolute(os.path.join("~", ".claude", "model-router"))


def target_dir() -> str:
    env = os.environ.get("MODEL_ROUTER_HOME")
    return _absolute(env) if env else default_dir()


def _check_target(target: str) -> None:
    # Installare o disinstallare dentro src/ cancellerebbe i sorgenti.
    if os.path.realpath(target) == os.path.realpath(SRC):
        raise ValueError("the target is the source folder")


def _check_owned(target: str, force: bool) -> None:
    # Senza marcatore il codice presente puo' essere dell'utente: non si tocca.
    if force or os.path.lexists(os.path.join(target, MARKER)):
        return
    for name in (*SCRIPTS, PACKAGE):
        if os.path.lexists(os.path.join(target, name)):
            raise ValueError(
                "%s contains %s but not %s: use --force to proceed"
                % (target, name, MARKER)
            )


def _remove(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


def _copy_code(target: str) -> None:
    # Copia in una cartella temporanea e poi sostituisce: l'hook puo' girare
    # mentre si reinstalla.
    with tempfile.TemporaryDirectory(dir=target, prefix=".install-") as staging:
        for name in SCRIPTS:
            shutil.copy(os.path.join(SRC, name), os.path.join(staging, name))
        shutil.copytree(
            os.path.join(SRC, PACKAGE),
            os.path.join(staging, PACKAGE),
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        _remove(os.path.join(target, PACKAGE))
        for name in (PACKAGE, *SCRIPTS):
            os.replace(os.path.join(staging, name), os.path.join(target, name))


def _create_if_missing(path: str, data: dict) -> None:
    try:
        with open(path, "x", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
    except FileExistsError:
        pass  # il file dell'utente resta com'e'


def settings_block(target: str) -> str:
    hook_path = shlex.quote(os.path.join(target, "hook.py"))
    command = "python3 " + hook_path
    # L'hook legge MODEL_ROUTER_HOME a ogni richiesta: fuori dal default va passata.
    if os.path.realpath(target) != os.path.realpath(default_dir()):
        command = "MODEL_ROUTER_HOME=%s %s" % (shlex.quote(target), command)
    # Se hook.py non c'e' piu' il comando esce 0 e non blocca il prompt.
    command = "[ ! -f %s ] || %s" % (hook_path, command)
    hook = {"hooks": [{"type": "command", "command": command}]}
    return json.dumps({"hooks": {"UserPromptSubmit": [hook]}}, indent=2)


def install(target: str, force: bool = False) -> None:
    os.makedirs(target, mode=0o700, exist_ok=True)
    _check_owned(target, force)
    # Prima del codice: un'installazione interrotta si puo' ripetere.
    with open(os.path.join(target, MARKER), "a", encoding="utf-8"):
        pass
    _copy_code(target)
    _create_if_missing(
        os.path.join(target, "config.json"),
        {"phase": "observe", "trial_fraction": 0.5, "seed": secrets.token_hex(8)},
    )
    _create_if_missing(
        os.path.join(target, "exclusions.local.json"),
        {
            "schema_version": 1,
            "cwd_contains": [],
            "prompt_prefixes": [],
            "entrypoints": [],
        },
    )
    print("Installed in " + target)
    print("Add this block by hand to the settings.json of Claude Code:")
    print(settings_block(target))
    print(
        "A new installation starts in the observe phase: "
        "it only logs and suggests nothing."
    )


def uninstall(target: str, force: bool = False) -> None:
    _check_owned(target, force)
    for name in (*SCRIPTS, PACKAGE, MARKER):
        _remove(os.path.join(target, name))
    print("Code removed from " + target)
    print("Config, exclusions, local map and logs stay.")
    print(
        "Remove the hook block by hand from the settings.json of Claude Code "
        "(better before uninstalling)."
    )


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(1, "error: %s\n" % message)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__.splitlines()[0])
    parser.add_argument("--uninstall", action="store_true", help="remove the code")
    parser.add_argument(
        "--force",
        action="store_true",
        help="proceed even on a folder without the marker file",
    )
    args = parser.parse_args(argv)
    try:
        target = target_dir()
        _check_target(target)
        if args.uninstall:
            uninstall(target, args.force)
        else:
            install(target, args.force)
    except (OSError, ValueError, shutil.Error) as exc:
        sys.stderr.write("error: %s\n" % " ".join(str(exc).split()))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
