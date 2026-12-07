"""Find (and optionally mark) visible English text in Jinja templates that is not wrapped in _().

    python scripts/i18n_templates.py            # list unmarked text (exit 1 if any)
    python scripts/i18n_templates.py --wrap     # first-pass auto-wrap of plain text nodes and attributes

The checker is also used by tests/test_i18n.py. Text inside <script>/<style>, Jinja expressions and
comments is ignored; a run of text mixed with {{ expressions }} counts as visible text.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "balseva" / "templates"
ATTRS = ("placeholder", "title", "aria-label", "alt", "data-confirm", "data-offline-label", "label")
LETTER = re.compile(r"[A-Za-z]{2,}")
# Opt-out marker for a line that intentionally shows untranslated text (brand names etc.).
NOI18N = "i18n: ignore"
# Text that is the same in every language (brand, units, codes) and need not be marked.
ALLOWED = {"Bal Seva", "UPI", "PDF", "Excel", "CSV", "km", "L", "PUC", "OK", "WhatsApp", "Rs", "ID", "BS", "Enter", "Tab"}


def tokenize(src: str):
    """Yield (kind, text, offset): kind in stmt|expr|comment|tag|text."""
    i, n = 0, len(src)
    buf_start = 0

    def flush(end):
        if end > buf_start:
            yield ("text", src[buf_start:end], buf_start)

    while i < n:
        two = src[i:i + 2]
        if two in ("{{", "{%", "{#"):
            yield from flush(i)
            close = {"{{": "}}", "{%": "%}", "{#": "#}"}[two]
            j = src.find(close, i + 2)
            j = n if j < 0 else j + 2
            yield ({"{{": "expr", "{%": "stmt", "{#": "comment"}[two], src[i:j], i)
            i = buf_start = j
            continue
        if src[i] == "<" and i + 1 < n and (src[i + 1].isalpha() or src[i + 1] in "/!"):
            yield from flush(i)
            j = i + 1
            quote = None
            while j < n and (quote or src[j] != ">"):
                if quote:
                    if src[j] == quote:
                        quote = None
                    elif src[j:j + 2] in ("{{", "{%"):
                        close = "}}" if src[j:j + 2] == "{{" else "%}"
                        k = src.find(close, j + 2)
                        j = n if k < 0 else k + 2
                        continue
                    j += 1
                    continue
                if src[j] in "\"'" and src[j - 1] == "=":
                    quote = src[j]
                    j += 1
                    continue
                if src[j:j + 2] in ("{{", "{%", "{#"):
                    close = {"{{": "}}", "{%": "%}", "{#": "#}"}[src[j:j + 2]]
                    k = src.find(close, j + 2)
                    j = n if k < 0 else k + 2
                    continue
                j += 1
            j = min(n, j + 1)
            yield ("tag", src[i:j], i)
            i = buf_start = j
            continue
        i += 1
    yield from flush(n)


def _visible(text: str) -> bool:
    t = re.sub(r"&[a-z]+;|&#\d+;", " ", text).strip(" \n\t·|:•–—-→←()[]/,.+×*%…")
    if not LETTER.search(t):
        return False
    return t not in ALLOWED


def runs(src: str):
    """Group tokens into runs of text+expr between tags/statements, skipping script/style bodies."""
    skip_until = None
    run = []
    for kind, text, off in tokenize(src):
        if skip_until:
            if kind == "tag" and text.lower().startswith(skip_until):
                skip_until = None
            continue
        if kind in ("text", "expr"):
            run.append((kind, text, off))
            continue
        if run:
            yield run
            run = []
        if kind == "tag":
            low = text.lower()
            if low.startswith("<script") and not low.startswith("<script type=\"speculationrules\"") or low.startswith("<style"):
                skip_until = "</script" if low.startswith("<script") else "</style"
            if low.startswith("<script type=\"speculationrules\""):
                skip_until = "</script"
    if run:
        yield run


ATTR_RE = re.compile(r'\s(' + "|".join(re.escape(a) for a in ATTRS) + r')="([^"]*)"')
JINJA_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)


def problems(path: Path) -> list[tuple[int, str]]:
    src = path.read_text(encoding="utf-8")
    out = []
    lines = src.splitlines()

    def line_of(off):
        return src.count("\n", 0, off) + 1

    def ignored(off):
        ln = line_of(off)
        return NOI18N in lines[ln - 1] if ln - 1 < len(lines) else False

    for run in runs(src):
        text = "".join(t for k, t, _ in run if k == "text")
        if _visible(text) and not ignored(run[0][2]):
            out.append((line_of(run[0][2]), " ".join("".join(t for _, t, _ in run).split())[:100]))
    for kind, text, off in tokenize(src):
        if kind == "tag":
            for m in ATTR_RE.finditer(text):
                if _visible(JINJA_RE.sub(" ", m.group(2))) and not ignored(off):
                    out.append((line_of(off), f'{m.group(1)}="{m.group(2)}"'))
    return sorted(out)


def all_problems():
    res = {}
    for p in sorted(ROOT.rglob("*.html")):
        pr = problems(p)
        if pr:
            res[str(p.relative_to(ROOT))] = pr
    return res


# ---- first-pass wrapper --------------------------------------------------------------------------------
def _q(s: str) -> str:
    return '"' + s.replace('"', '\\"') + '"' if "'" in s else "'" + s + "'"


def _name(expr: str, used: set) -> str:
    body = expr[2:-2].strip()
    base = body.split("|")[0].strip()
    m = re.fullmatch(r"[\w.]+", base)
    name = base.split(".")[-1] if m else "v"
    name = re.sub(r"\W", "_", name) or "v"
    if name in ("_", "v") or name[0].isdigit():
        name = "v"
    cand, k = name, 2
    while cand in used:
        cand, k = f"{name}{k}", k + 1
    used.add(cand)
    return cand


def wrap(src: str) -> str:
    edits = []  # (start, end, replacement)
    for run in runs(src):
        text = "".join(t for k, t, _ in run if k == "text")
        if not _visible(text):
            continue
        start = run[0][2]
        end = run[-1][2] + len(run[-1][1])
        whole = src[start:end]
        lead = len(whole) - len(whole.lstrip(" \n\t·"))
        trail = len(whole) - len(whole.rstrip(" \n\t·"))
        core = whole[lead:len(whole) - trail]
        exprs = [t for k, t, _ in run if k == "expr"]
        if not exprs:
            msg = " ".join(core.replace("&amp;", "&").split())
            if "%" in msg:
                msg = msg.replace("%", "%%")
            rep = "{{ _(" + _q(msg) + ") }}"
        else:
            used, kw, msg = set(), [], ""
            for kind, t, off in run:
                if kind == "expr":
                    nm = _name(t, used)
                    kw.append(f"{nm}={t[2:-2].strip()}")
                    msg += f"%({nm})s"
                else:
                    msg += t.replace("%", "%%")
            msg = " ".join(msg.replace("&amp;", "&").split()).strip(" ·")
            rep = "{{ _(" + _q(msg) + ", " + ", ".join(kw) + ") }}"
        edits.append((start + lead, end - trail, rep))
    for kind, text, off in tokenize(src):
        if kind == "tag":
            for m in ATTR_RE.finditer(text):
                if _visible(m.group(2)) and "{" not in m.group(2):
                    val = " ".join(m.group(2).replace("&amp;", "&").split())
                    edits.append((off + m.start(2), off + m.end(2), "{{ _(" + _q(val) + ") }}"))
    for s, e, r in sorted(edits, reverse=True):
        src = src[:s] + r + src[e:]
    return src


if __name__ == "__main__":
    if "--wrap" in sys.argv:
        files = [Path(a) for a in sys.argv[1:] if a.endswith(".html")] or sorted(ROOT.rglob("*.html"))
        for p in files:
            old = p.read_text(encoding="utf-8")
            new = wrap(old)
            if new != old:
                p.write_text(new, encoding="utf-8")
                print("wrapped", p)
        sys.exit(0)
    found = all_problems()
    for f, items in found.items():
        for ln, t in items:
            print(f"{f}:{ln}: {t}")
    print(sum(len(v) for v in found.values()), "unmarked")
    sys.exit(1 if found else 0)
