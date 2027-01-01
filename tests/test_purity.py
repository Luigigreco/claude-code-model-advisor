"""Test dello scanner di purezza.

I positivi sono costruiti a runtime da frammenti: il sorgente di questo file
non contiene nessun termine vietato e passa lo scanner come ogni altro file.
I termini semplici dei test sono inventati e stanno in un file extra temporaneo.
Ogni file creato per i test porta l'intestazione `# synthetic`.
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCANNER = ROOT / "purity.py"
HEADER = "# synthetic\n"


def j(*parts):
    return "".join(parts)


POSITIVES = {
    "path_users": j("path /Us", "ers/x"),
    "path_dropbox": j("cartella Drop", "box"),
    "email": j("contatto mario.rossi", "@", "example.com"),
    "email_con_url_git": j(
        "git clone git", "@github.com:o/r.git e mario.rossi", "@", "example.com"
    ),
    "ghp": j("token gh", "p_", "a" * 36),
    "sk": j("chiave s", "k-", "b" * 24),
    "akia": j("id AK", "IA", "A" * 16),
    "xox": j("slack xo", "xb-123456789012"),
    "begin": j("-----BEG", "IN PRIVATE KEY-----"),
    "sk_ant": j("chiave s", "k", "-ant-", "A1b2" * 10),
    "sk_proj": j("chiave s", "k", "-proj-", "A1_b-" * 8),
    "gho": j("token gh", "o_", "A1b2" * 9),
    "ghs": j("token gh", "s_", "A1b2" * 9),
    "aiza": j("chiave AI", "za", "A1b2_" * 7),
}


def run(*args, stdin=None):
    return subprocess.run(
        [sys.executable, "-I", str(SCANNER), *args],
        input=stdin,
        capture_output=True,
        text=True,
    )


def write(folder, text, name="a.txt"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(HEADER + text + "\n", encoding="utf-8")


@pytest.mark.parametrize("name", sorted(POSITIVES))
def test_positive_known_fails(tmp_path, name):
    write(tmp_path, POSITIVES[name])
    r = run(str(tmp_path))
    assert r.returncode == 1
    assert r.stdout.startswith("a.txt:2: ")


@pytest.mark.parametrize("name", ["ghp", "sk", "akia"])
def test_key_text_never_printed(tmp_path, name):
    write(tmp_path, POSITIVES[name])
    r = run(str(tmp_path))
    assert r.returncode == 1
    assert "a" * 16 not in r.stdout and "b" * 16 not in r.stdout


def test_clean_folder_passes(tmp_path):
    write(tmp_path, "hello world")
    r = run(str(tmp_path))
    assert (r.returncode, r.stdout) == (0, "")


def test_sk_inside_a_word_is_not_a_key(tmp_path):
    write(tmp_path, "il task-list-e-altre-parole-molto-lunghe resta")
    r = run(str(tmp_path))
    assert (r.returncode, r.stdout) == (0, "")


SK = j("s", "k-", "b" * 24)

KEY_FORMS = {
    "ghs_jwt": j(
        "token gh", "s_", "123456_", "A1b2" * 4, ".", "c_D-" * 4, ".", "e" * 16
    ),
    "sk_after_escaped_newline": j("a", "\\", "n", SK),
    "sk_after_upper_percent": j("key%", "3D", SK),
    "sk_after_lower_percent": j("key%", "3d", SK),
    "ghu": j("token gh", "u_", "A1b2" * 9),
    "ghr": j("token gh", "r_", "A1b2" * 9),
}


@pytest.mark.parametrize("name", sorted(KEY_FORMS))
def test_key_form_fails(tmp_path, name):
    write(tmp_path, KEY_FORMS[name])
    r = run(str(tmp_path))
    assert r.returncode == 1
    assert r.stdout.startswith("a.txt:2: ")


@pytest.mark.parametrize(
    "text",
    [
        "highs_and_lows_of_the_last_thirty_days_window_x",
        "weighs_the_request_against_the_threshold_value",
        "task-list-e-altre-parole-molto-lunghe",
        j("riga", "\\", "n", "task-list-e-altre-parole-molto-lunghe"),
    ],
)
def test_lookalike_words_are_not_keys(tmp_path, text):
    write(tmp_path, text)
    r = run(str(tmp_path))
    assert (r.returncode, r.stdout) == (0, "")


def test_git_at_github_is_not_email(tmp_path):
    write(tmp_path, "git clone git@github.com:owner/repo.git\nssh git@github.com")
    assert run(str(tmp_path)).returncode == 0


def test_fixtures_folder_files_are_clean():
    for f in (ROOT / "tests" / "fixtures").iterdir():
        assert f.read_text(encoding="utf-8").startswith(HEADER)
        assert run(str(f.parent)).returncode == 0


def test_excluded_paths_are_skipped(tmp_path):
    write(tmp_path / "tests" / "fixtures", POSITIVES["path_users"])
    write(tmp_path / ".git", POSITIVES["path_users"])
    assert run(str(tmp_path)).returncode == 0


def test_repo_passes_its_own_scanner():
    r = run(str(ROOT))
    assert (r.returncode, r.stdout) == (0, "")


def test_extra_file_via_env_and_argument(tmp_path):
    folder = tmp_path / "d"
    write(folder, "usa l'agente zzfoo qui")
    extra = tmp_path / "extra.txt"
    extra.write_text("zzfoo\n", encoding="utf-8")
    assert run(str(folder)).returncode == 0
    assert run("--extra", str(extra), str(folder)).returncode == 1
    r = subprocess.run(
        [sys.executable, "-I", str(SCANNER), str(folder)],
        env={"PURITY_EXTRA": str(extra)},
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1


def run_extra(tmp_path, terms, text):
    folder = tmp_path / "d"
    write(folder, text)
    extra = tmp_path / "extra.txt"
    extra.write_text(terms, encoding="utf-8")
    return run("--extra", str(extra), str(folder))


@pytest.mark.parametrize(
    "term, text",
    [("zzfoo", "usa ZZFoo qui"), ("QQBarCorp", "cliente qqbarcorp")],
)
def test_extra_term_is_case_insensitive(tmp_path, term, text):
    r = run_extra(tmp_path, term + "\n", text)
    assert (r.returncode, r.stdout) == (1, "a.txt:2: %s\n" % term)


@pytest.mark.parametrize("text", ["abc", "zzz", "a-c"])
def test_extra_file_has_no_regex(tmp_path, text):
    r = run_extra(tmp_path, "a.c\n~zz.*\n", text)
    assert (r.returncode, r.stdout) == (0, "")


@pytest.mark.parametrize("term", ["a.c", "~zz.*"])
def test_extra_regex_like_line_matches_literally(tmp_path, term):
    r = run_extra(tmp_path, term + "\n", "vale " + term + " qui")
    assert (r.returncode, r.stdout) == (1, "a.txt:2: %s\n" % term)


def test_extra_hit_never_prints_matched_text(tmp_path):
    r = run_extra(tmp_path, "zzfoo\n", "prima-ZZFOO-dopo")
    assert (r.returncode, r.stdout) == (1, "a.txt:2: zzfoo\n")


def patch(path, line):
    return "diff --git a/%s b/%s\n--- a/%s\n+++ b/%s\n@@ -0,0 +1 @@\n+%s\n" % (
        path,
        path,
        path,
        path,
        line,
    )


def test_patch_mode_flags_content_not_author_email():
    ok = patch("x.txt", "tutto bene")
    assert run("--patch", "-", stdin=ok).returncode == 0
    bad = patch("x.txt", POSITIVES["email"])
    assert run("--patch", "-", stdin=bad).returncode == 1
    author = "Author: Mario <" + POSITIVES["email"][9:] + ">\n"
    assert run("--patch", "-", stdin=author + ok).returncode == 0


def test_patch_mode_skips_excluded_files():
    skipped = patch(".purity-terms", POSITIVES["path_users"])
    assert run("--patch", "-", stdin=skipped).returncode == 0
    skipped = patch("tests/fixtures/f.txt", POSITIVES["path_users"])
    assert run("--patch", "-", stdin=skipped).returncode == 0
