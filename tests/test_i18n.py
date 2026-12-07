"""Hindi / Bangla: catalogs complete, templates fully marked, language choice, localized PDFs and exports."""
import io
import re
import sys
from pathlib import Path

import pytest
from babel.messages.extract import extract_from_dir
from babel.messages.mofile import read_mo
from babel.messages.pofile import read_po

from tests.conftest import login

ROOT = Path(__file__).resolve().parent.parent
TR = ROOT / "balseva" / "translations"
PLACEHOLDER = re.compile(r"%\(\w+\)s|%%|</?(?:strong|em|code|b)>")


def _po(lang):
    with open(TR / lang / "LC_MESSAGES" / "messages.po", "rb") as f:
        return read_po(f)


def _extracted():
    """Every msgid in the code and templates right now (what `scripts/i18n.sh extract` would produce)."""
    method_map = [("balseva/**.py", "python"), ("balseva/templates/**.html", "jinja2")]
    keywords = {"_": None, "_l": None, "N_": None, "gettext": None, "ngettext": (1, 2), "lazy_gettext": None}
    ids = set()
    for _fn, _ln, msg, _c, _ctx in extract_from_dir(str(ROOT), method_map, keywords=keywords):
        ids.add(msg if isinstance(msg, str) else tuple(msg))
    ids.discard("")
    return ids


def test_templates_have_no_unmarked_text():
    sys.path.insert(0, str(ROOT / "scripts"))
    from i18n_templates import all_problems
    found = all_problems()
    assert found == {}, "Unmarked visible text (wrap it in _()): " + repr(found)


@pytest.mark.parametrize("lang", ["hi", "bn"])
def test_catalog_complete_not_fuzzy_and_compiled(lang):
    cat = _po(lang)
    have = {}
    for m in cat:
        if m.id:
            have[tuple(m.id) if isinstance(m.id, (list, tuple)) else m.id] = m
    missing = sorted(str(k) for k in _extracted() if k not in have)
    assert not missing, f"{lang}: strings not in the catalog (run scripts/i18n.sh update): {missing[:10]}"
    bad = []
    for key, m in have.items():
        strings = m.string if isinstance(m.string, (list, tuple)) else (m.string,)
        if "fuzzy" in m.flags or not all(s.strip() for s in strings):
            bad.append(key)
            continue
        sources = key if isinstance(key, tuple) else (key,)
        for src, dst in zip(sources, strings):
            if sorted(PLACEHOLDER.findall(src)) != sorted(PLACEHOLDER.findall(dst)):
                bad.append(key)
    assert not bad, f"{lang}: missing, fuzzy or broken-placeholder translations: {bad[:10]}"
    with open(TR / lang / "LC_MESSAGES" / "messages.mo", "rb") as f:
        mo = read_mo(f)
    def norm(v):
        return tuple(v) if isinstance(v, (list, tuple)) else (v,)
    mo_map = {(m.id[0] if isinstance(m.id, (list, tuple)) else m.id): norm(m.string) for m in mo if m.id}
    stale = [k for k, m in have.items() if mo_map.get(k[0] if isinstance(k, tuple) else k) != norm(m.string)]
    assert not stale, f"{lang}: messages.mo is out of date (run scripts/i18n.sh compile): {stale[:5]}"


def test_review_csv_matches_catalogs():
    import csv
    with open(ROOT / "docs" / "translations-review.csv", newline="", encoding="utf-8-sig") as f:
        rows = {(r["english"], r["english_plural"]): r for r in csv.DictReader(f)}
    for lang, col in (("hi", "hindi"), ("bn", "bangla")):
        for m in _po(lang):
            if not m.id:
                continue
            key = (m.id[0], m.id[1]) if isinstance(m.id, (list, tuple)) else (m.id, "")
            assert key in rows, f"{key} missing from docs/translations-review.csv (run scripts/i18n.sh csv)"
            want = m.string[0] if isinstance(m.string, (list, tuple)) else m.string
            assert rows[key][col] == want, f"CSV out of date for {key} (run scripts/i18n.sh csv)"


def test_english_default_and_cookie_before_login(client, world):
    page = client.get("/login").get_data(as_text=True)
    assert '<html lang="en">' in page and "Sign in" in page and "हिन्दी" in page and "বাংলা" in page
    r = client.post("/language", data={"lang": "hi", "next": "/login"})
    assert r.status_code == 302 and "lang=hi" in r.headers.get("Set-Cookie", "")
    page = client.get("/login").get_data(as_text=True)
    assert '<html lang="hi">' in page and "लॉग इन करें" in page
    client.post("/language", data={"lang": "xx", "next": "/login"})  # unknown -> English
    assert '<html lang="en">' in client.get("/login").get_data(as_text=True)


def test_choice_saved_on_user_and_follows_login(client, world, db):
    client.set_cookie("lang", "bn")
    login(client, "office")
    assert world["users"]["admin"].language == "bn"  # picked up from the login-page cookie
    page = client.get("/dashboard").get_data(as_text=True)
    assert '<html lang="bn">' in page and "ড্যাশবোর্ড" in page and "₹" in page
    client.post("/language", data={"lang": "hi", "next": "/dashboard"})
    assert world["users"]["admin"].language == "hi"
    client.delete_cookie("lang")
    page = client.get("/dashboard").get_data(as_text=True)
    assert '<html lang="hi">' in page and "डैशबोर्ड" in page
    # JS catalog for charts / offline queue is in the page
    assert "window.I18N" in page and "\\u0935\\u0938\\u0942\\u0932" in page  # JSON-escaped "वसूल"


def test_driver_screens_switch_on_phone(client, world):
    login(client, "driver1")
    page = client.get("/driver/collect").get_data(as_text=True)
    assert "Record collection" in page and 'class="lang-switch"' in page  # switcher in the user menu
    client.post("/language", data={"lang": "bn", "next": "/driver/collect"})
    page = client.get("/driver/collect").get_data(as_text=True)
    assert "আদায় লিখুন" in page and "অনুমোদনের জন্য পাঠান" in page
    assert "Asha Synthetic" in page or "ছাত্রছাত্রী বেছে নিন" in page  # names never translated
    assert client.get("/driver/").status_code == 200


def test_flash_and_validation_messages_translated(client, world):
    client.set_cookie("lang", "hi")
    client.post("/login", data={"username": "office", "password": "wrong"})
    page = client.get("/login").get_data(as_text=True)
    assert "यूज़रनेम या पासवर्ड गलत है।" in page or "यूज़रनेम या पासवर्ड गलत है" in client.post(
        "/login", data={"username": "office", "password": "wrong"}).get_data(as_text=True)


@pytest.mark.parametrize("lang,word", [("en", "Receipt"), ("hi", "BalSevaDeva"), ("bn", "BalSevaBeng")])
def test_receipt_pdf_in_each_language(client, world, db, lang, word):
    from balseva.services.payments import record_payment
    res = record_payment(world["a"], 1200, "cash", actor=world["users"]["admin"])
    db.session.commit()
    login(client, "office")
    client.post("/language", data={"lang": lang})
    r = client.get(f"/payments/{res.payment.id}/receipt.pdf")
    assert r.status_code == 200 and r.data.startswith(b"%PDF")
    assert word.encode() in r.data  # the Hindi/Bangla font is embedded


def test_amount_in_words():
    from balseva.services.receipts import amount_words
    assert amount_words(1013800) == "Ten Lakh Thirteen Thousand Eight Hundred Rupees Only"
    assert amount_words(1013800, "hi") == "दस लाख तेरह हज़ार आठ सौ रुपये मात्र"
    assert amount_words(250, "bn") == "দুশো পঞ্চাশ টাকা মাত্র"
    assert amount_words(99, "hi") == "निन्यानवे रुपये मात्र"


def test_statement_pdf_and_excel_headers_translated(client, world):
    from openpyxl import load_workbook
    login(client, "office")
    client.post("/language", data={"lang": "bn"})
    r = client.get("/reports/collection.pdf")
    assert r.status_code == 200 and b"BalSevaBeng" in r.data
    ws = load_workbook(io.BytesIO(client.get("/reports/collection.xlsx").data)).active
    assert "ছাত্র/ছাত্রী" in [c.value for c in ws[3]]


def test_bulk_sheet_keeps_english_keys_and_round_trips_in_hindi(client, world, db):
    from openpyxl import load_workbook
    login(client, "office")
    client.post("/language", data={"lang": "hi"})
    data = client.get("/bulk/export.xlsx").data
    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    assert [c.value for c in ws[1]][:2] == ["Student ID", "Student name"]  # English keys, hidden row
    assert ws.row_dimensions[1].hidden and [c.value for c in ws[2]][:2] == ["छात्र ID", "छात्र का नाम"]
    ws.protection.sheet = False
    for row in ws.iter_rows(min_row=3):
        if row[1].value == "Asha Synthetic":
            row[6].value = "7"  # class
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = client.post("/bulk/import", data={"file": (buf, "students.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
    db.session.refresh(world["a"])
    assert world["a"].class_name == "7"


def test_offline_page_carries_all_languages(client):
    import json
    page = client.get("/offline").get_data(as_text=True)
    texts = json.loads(re.search(r"var T = (\{.*?\}), m =", page).group(1))
    assert texts["en"]["title"] == "You're offline" and texts["hi"]["title"] == "आप ऑफ़लाइन हैं"
    assert texts["bn"]["title"] == "আপনি অফলাইনে আছেন"


def test_manifest_localized(client):
    client.set_cookie("lang", "hi")
    assert client.get("/manifest.webmanifest").get_json()["name"] == "बाल सेवा बस"


def test_whatsapp_receipt_stays_english(app, world, db):
    from balseva.services.receipts import receipt_pdf
    from balseva.services.payments import record_payment
    res = record_payment(world["a"], 500, "cash", actor=world["users"]["admin"])
    pdf = receipt_pdf(res.payment, lang="en").getvalue()
    assert b"BalSevaDeva" not in pdf and b"BalSevaBeng" not in pdf
