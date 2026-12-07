"""docs/translations-review.csv <-> balseva/translations/{hi,bn}/LC_MESSAGES/messages.po

    python scripts/translations_csv.py            # export: .po files -> CSV (for the owner to review)
    python scripts/translations_csv.py --import   # import: CSV -> .po files (after the owner edits the CSV)

Columns: english, english_plural, hindi, hindi_plural, bangla, bangla_plural, where.
Plural columns are filled only for strings with a singular/plural form ("1 student" / "5 students").
%(name)s placeholders, <strong>/<em> tags and names like UPI / WhatsApp must stay as they are.
After an import run scripts/i18n.sh compile (tests/test_i18n.py checks nothing is missing or fuzzy).
"""
import csv
import sys
from pathlib import Path

from babel.messages.pofile import read_po, write_po

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "docs" / "translations-review.csv"
PO = {lang: ROOT / "balseva" / "translations" / lang / "LC_MESSAGES" / "messages.po" for lang in ("hi", "bn")}
POT = ROOT / "balseva" / "translations" / "messages.pot"
HEAD = ["english", "english_plural", "hindi", "hindi_plural", "bangla", "bangla_plural", "where"]


def _load(path):
    with open(path, "rb") as f:
        return read_po(f)


def _where(msg):
    files = sorted({loc[0].replace("balseva/", "") for loc in msg.locations})
    return " ".join(files[:4]) + (" …" if len(files) > 4 else "")


def export():
    pot = _load(POT) if POT.exists() else None
    cats = {lang: _load(p) for lang, p in PO.items()}
    rows = []
    for msg in cats["hi"]:
        if not msg.id:
            continue
        key = msg.id
        plural = isinstance(key, (list, tuple))
        bn = cats["bn"].get(key)
        hi_s = msg.string if not plural else msg.string[0]
        hi_p = "" if not plural else msg.string[1]
        bn_s = (bn.string if not plural else bn.string[0]) if bn else ""
        bn_p = "" if not plural or not bn else bn.string[1]
        where = _where(pot.get(key)) if pot is not None and pot.get(key) is not None else ""
        rows.append([key[0] if plural else key, key[1] if plural else "", hi_s, hi_p, bn_s, bn_p, where])
    rows.sort(key=lambda r: r[0].lower())
    CSV.parent.mkdir(exist_ok=True)
    with open(CSV, "w", newline="", encoding="utf-8-sig") as f:  # BOM so Excel opens Devanagari/Bengali correctly
        w = csv.writer(f)
        w.writerow(HEAD)
        w.writerows(rows)
    print(f"wrote {CSV.relative_to(ROOT)} ({len(rows)} strings)")


def import_csv():
    with open(CSV, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for lang, col in (("hi", "hindi"), ("bn", "bangla")):
        cat = _load(PO[lang])
        n = 0
        for r in rows:
            key = (r["english"], r["english_plural"]) if r["english_plural"] else r["english"]
            msg = cat.get(key)
            if msg is None:
                continue
            new = (r[col], r[col + "_plural"]) if r["english_plural"] else r[col]
            if new != msg.string:
                msg.string = new
                n += 1
            if "fuzzy" in msg.flags and (all(new) if isinstance(new, tuple) else new):
                msg.flags.discard("fuzzy")
        with open(PO[lang], "wb") as f:
            write_po(f, cat, width=0, omit_header=False)
        print(f"{lang}: {n} strings updated")


if __name__ == "__main__":
    import_csv() if "--import" in sys.argv else export()
