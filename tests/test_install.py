"""Test dell'installatore: girano sempre con HOME dentro tmp_path."""

import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install.py"
PROMPT = "rinomina questa variabile in tutto il modulo e aggiorna i test"
STRIPPED = ("MODEL_ROUTER_HOME", "MODEL_ROUTER_DISABLE", "CLAUDE_CODE_ENTRYPOINT")


def _env(home, mr_home=None):
    env = {k: v for k, v in os.environ.items() if k not in STRIPPED}
    env["HOME"] = str(home)
    if mr_home is not None:
        env["MODEL_ROUTER_HOME"] = str(mr_home)
    return env


def _run(home, *args, mr_home=None):
    return subprocess.run(
        [sys.executable, str(INSTALL), *args],
        env=_env(home, mr_home),
        cwd=str(home),
        capture_output=True,
        text=True,
    )


def _default_target(home):
    return home / ".claude" / "model-router"


def _installed(tmp_path):
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    return _default_target(tmp_path)


def _user_files(target):
    """Scrive i file dell'utente con contenuti diversi da quelli di default."""
    (target / "logs").mkdir(exist_ok=True)
    contents = {
        "config.json": b'{"phase": "trial", "seed": "mio"}\n',
        "exclusions.local.json": b'{"cwd_contains": ["/privato/"]}\n',
        "router-map.json": b'{"locale": true}\n',
        "logs/router.jsonl": b'{"riga": 1}\n',
    }
    for name, data in contents.items():
        (target / name).write_bytes(data)
    return contents


def test_fresh_install_with_only_home(tmp_path):
    target = _installed(tmp_path)
    for name in ("hook.py", "reconcile.py", "model_router/__init__.py"):
        assert (target / name).is_file()
    assert (target / "model_router" / "router-map.json").is_file()
    assert not (target / "model_router" / "__pycache__").exists()
    assert not (target / "router-map.json").exists()
    config = json.loads((target / "config.json").read_text())
    assert config["phase"] == "observe"
    assert config["trial_fraction"] == 0.5
    assert re.fullmatch(r"[0-9a-f]{16}", config["seed"])
    exclusions = json.loads((target / "exclusions.local.json").read_text())
    assert exclusions == {
        "schema_version": 1,
        "cwd_contains": [],
        "prompt_prefixes": [],
        "entrypoints": [],
    }
    assert target.stat().st_mode & 0o777 == 0o700


def test_installed_hook_logs_with_exclusions(tmp_path):
    target = _installed(tmp_path)
    request = {"session_id": "s1", "cwd": "/x/proj/", "prompt": PROMPT}
    result = subprocess.run(
        [sys.executable, str(target / "hook.py")],
        input=json.dumps(request),
        env=_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    lines = (target / "logs" / "router.jsonl").read_text().splitlines()
    action = json.loads(lines[-1])["action"]
    assert action != "silent_no_exclusions"
    assert not action.startswith("error")


def test_second_install_keeps_user_files_and_refreshes_code(tmp_path):
    target = _installed(tmp_path)
    contents = _user_files(target)
    (target / "hook.py").write_text("rotto")
    (target / "model_router" / "obsoleto.py").write_text("vecchio")
    _installed(tmp_path)
    for name, data in contents.items():
        assert (target / name).read_bytes() == data, name
    assert (target / "hook.py").read_bytes() == (ROOT / "src" / "hook.py").read_bytes()
    assert not (target / "model_router" / "obsoleto.py").exists()
    assert not list(target.glob(".install-*"))


def test_uninstall_removes_code_and_keeps_data(tmp_path):
    target = _installed(tmp_path)
    contents = _user_files(target)
    result = _run(tmp_path, "--uninstall")
    assert result.returncode == 0, result.stderr
    for name in ("hook.py", "reconcile.py", "model_router"):
        assert not (target / name).exists()
    for name, data in contents.items():
        assert (target / name).read_bytes() == data, name


def test_uninstall_on_missing_target(tmp_path):
    result = _run(tmp_path, "--uninstall")
    assert result.returncode == 0, result.stderr
    assert not _default_target(tmp_path).exists()


def _printed_command(stdout):
    block = stdout[stdout.index("{") : stdout.rindex("}") + 1]
    return json.loads(block)["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]


def test_printed_command_carries_custom_home(tmp_path):
    home, other = tmp_path / "home", tmp_path / "vuota"
    home.mkdir()
    other.mkdir()
    custom = tmp_path / "con spazio"
    installed = _run(home, mr_home=custom)
    assert installed.returncode == 0, installed.stderr
    command = _printed_command(installed.stdout)
    hook = shlex.quote(str(custom / "hook.py"))
    assert command == (
        f"[ ! -f {hook} ] || "
        f"MODEL_ROUTER_HOME={shlex.quote(str(custom))} python3 {hook}"
    )
    request = {"session_id": "s1", "cwd": "/x/proj/", "prompt": PROMPT}
    result = subprocess.run(
        ["bash", "-c", command],
        input=json.dumps(request),
        env=_env(other),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    lines = (custom / "logs" / "router.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["action"] != "silent_no_exclusions"
    assert not list(other.iterdir())


def test_printed_command_is_harmless_after_uninstall(tmp_path):
    installed = _run(tmp_path)
    assert installed.returncode == 0, installed.stderr
    command = _printed_command(installed.stdout)
    log = _default_target(tmp_path) / "logs" / "router.jsonl"
    request = json.dumps({"session_id": "s1", "cwd": "/x/proj/", "prompt": PROMPT})

    def hook():
        return subprocess.run(
            ["sh", "-c", command],
            input=request,
            env=_env(tmp_path),
            capture_output=True,
            text=True,
        )

    result = hook()
    assert result.returncode == 0, result.stderr
    assert len(log.read_text().splitlines()) == 1
    assert _run(tmp_path, "--uninstall").returncode == 0
    result = hook()
    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert len(log.read_text().splitlines()) == 1


def _foreign(tmp_path, name):
    """Cartella senza marcatore con un solo elemento estraneo."""
    target = _default_target(tmp_path)
    target.mkdir(parents=True)
    path = target / name
    if name == "model_router":
        path.mkdir()
        path = path / "mio.py"
    path.write_text("mio")
    return target, path


FOREIGN = ["hook.py", "reconcile.py", "model_router"]


@pytest.mark.parametrize("name", FOREIGN)
@pytest.mark.parametrize("args", [(), ("--uninstall",)])
def test_refuses_foreign_folder_without_marker(tmp_path, name, args):
    target, path = _foreign(tmp_path, name)
    result = _run(tmp_path, *args)
    assert result.returncode == 1
    assert "--force" in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    assert path.read_text() == "mio"
    assert [p.name for p in target.iterdir()] == [name]


@pytest.mark.parametrize("name", FOREIGN)
def test_force_takes_over_foreign_folder(tmp_path, name):
    target, path = _foreign(tmp_path, name)
    result = _run(tmp_path, "--force")
    assert result.returncode == 0, result.stderr
    assert not path.exists() or path.read_text() != "mio"
    assert (target / ".model-router-install").is_file()
    assert (target / "hook.py").read_bytes() == (ROOT / "src" / "hook.py").read_bytes()
    _installed(tmp_path)
    result = _run(tmp_path, "--uninstall")
    assert result.returncode == 0, result.stderr
    assert not (target / ".model-router-install").exists()


@pytest.mark.parametrize("name", FOREIGN)
def test_force_uninstall_on_foreign_folder(tmp_path, name):
    target, _ = _foreign(tmp_path, name)
    result = _run(tmp_path, "--uninstall", "--force")
    assert result.returncode == 0, result.stderr
    assert not (target / name).exists()


def test_model_router_home_wins_over_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    custom = tmp_path / "altrove"
    result = _run(home, mr_home=custom)
    assert result.returncode == 0, result.stderr
    assert (custom / "hook.py").is_file()
    assert not _default_target(home).exists()


def test_output_shows_block_and_settings_is_untouched(tmp_path):
    result = _run(tmp_path)
    target = _default_target(tmp_path)
    assert "UserPromptSubmit" in result.stdout
    hook = shlex.quote(str(target / "hook.py"))
    assert _printed_command(result.stdout) == f"[ ! -f {hook} ] || python3 {hook}"
    assert "MODEL_ROUTER_HOME=" not in result.stdout
    assert "observe" in result.stdout
    assert not list(tmp_path.rglob("settings.json"))


def test_errors_exit_one_with_one_line(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    for result in (_run(tmp_path, mr_home=blocker), _run(tmp_path, "--boh")):
        assert result.returncode == 1
        assert len(result.stderr.strip().splitlines()) == 1


def test_source_folder_is_never_a_target():
    # Chiama solo il controllo: se si rompesse, un run vero cancellerebbe src/.
    spec = importlib.util.spec_from_file_location("install", INSTALL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(ValueError):
        module._check_target(str(ROOT / "src"))


def test_readme_install_block(tmp_path):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Install\n", 1)[1].split("\n## ", 1)[0]
    block = re.search(r"^```sh\n(.*?)^```$", section, re.M | re.S).group(1)
    assert "git clone" not in block
    assert "cd " not in block
    result = subprocess.run(
        ["bash", "-eu", "-c", block],
        cwd=str(ROOT),
        env=_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (_default_target(tmp_path) / "hook.py").is_file()


def test_messages_are_in_english(tmp_path):
    target = _default_target(tmp_path)
    installed = _run(tmp_path)
    assert installed.stdout.startswith(f"Installed in {target}\n")
    assert "it only logs and suggests nothing." in installed.stdout
    removed = _run(tmp_path, "--uninstall")
    assert removed.stdout.startswith(f"Code removed from {target}\n")
    assert _run(tmp_path, "--boh").stderr.startswith("error: ")
