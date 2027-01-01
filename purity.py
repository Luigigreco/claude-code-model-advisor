"""Scanner di purezza: cerca i termini di .purity-terms, chiavi ed email.

Uso:
    python3 -I purity.py [--extra FILE] DIR
    git log -p --all --format= | python3 -I purity.py [--extra FILE] --patch -

Exit 1 se trova qualcosa, 0 se pulito. Una riga per rilievo: file:riga: termine.
Il testo trovato non viene mai stampato, solo il termine che ha fatto scattare.
Termini extra locali: file indicato da --extra o dalla variabile PURITY_EXTRA.
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SELF = os.path.basename(os.path.abspath(__file__))
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".venv"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
GIT_URL = "git@github.com"


def load_terms(path, regex_ok=True):
    """Legge un file di termini: lista di (etichetta, regex compilata)."""
    out = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            if line.startswith("~") and regex_ok:
                out.append((line[1:], re.compile(line[1:])))
            else:
                out.append((line, re.compile(re.escape(line), re.I)))
    return out


def scan_text(label, text, rules, first_line=1):
    hits = []
    for n, line in enumerate(text.splitlines(), first_line):
        for name, rx in rules:
            if rx.search(line):
                hits.append("%s:%d: %s" % (label, n, name))
        if EMAIL.search(line.replace(GIT_URL, "")):
            hits.append("%s:%d: email" % (label, n))
    return hits


def excluded_rel(rel):
    parts = rel.replace(os.sep, "/").split("/")
    if parts[-1] in (".purity-terms", SELF):
        return True
    return parts[:2] == ["tests", "fixtures"]


def scan_dir(root, rules):
    hits = []
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        for f in sorted(fn):
            if f == ".git":
                continue
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, root)
            if excluded_rel(rel):
                continue
            hits += scan_text(rel, rel, rules)
            try:
                with open(p, encoding="utf-8") as fh:
                    text = fh.read()
            except (OSError, UnicodeDecodeError):
                continue
            hits += scan_text(rel, text, rules)
    return hits


def scan_patch(stream, rules):
    """Scansiona il solo contenuto delle patch di `git log -p`."""
    hits = []
    cur, skip, n = "patch", False, 0
    for line in stream:
        line = line.rstrip("\n")
        if line.startswith("diff --git "):
            cur = line.split(" b/", 1)[-1]
            skip = excluded_rel(cur)
            n = 0
            if not skip:
                hits += scan_text(cur, cur, rules, 0)
            continue
        if skip:
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) - 1 if m else n
            continue
        if line[:1] not in ("+", "-", " ") or line.startswith(("+++", "---")):
            continue
        n += 1
        hits += scan_text(cur, line[1:], rules, n)
    return hits


def main(argv):
    extra = os.environ.get("PURITY_EXTRA")
    patch = False
    args = []
    it = iter(argv)
    for a in it:
        if a == "--extra":
            extra = next(it, None)
        elif a == "--patch":
            patch = True
        else:
            args.append(a)
    if len(args) != 1:
        sys.stderr.write("uso: purity.py [--extra FILE] [--patch] DIR|-\n")
        return 2
    rules = load_terms(os.path.join(HERE, ".purity-terms"))
    if extra:
        rules += load_terms(extra, regex_ok=False)
    if patch or args[0] == "-":
        hits = scan_patch(sys.stdin, rules)
    else:
        hits = scan_dir(args[0], rules)
    if hits:
        print("\n".join(hits))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
