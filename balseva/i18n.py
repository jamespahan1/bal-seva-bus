"""Languages: English (default), Hindi and Bangla, with Flask-Babel gettext catalogs.

The language is chosen per request: the signed-in user's saved choice, else the `lang` cookie (set from
the login page before signing in), else English. Translations live in balseva/translations/<lang>/
LC_MESSAGES/messages.po and are compiled by scripts/i18n.sh. Python code uses `_` (immediate) and
`_l` (lazy, for module-level labels) from this module; templates use `_()` / `ngettext()` from Jinja.

Numbers stay in Western digits and Indian grouping (₹1,00,000) in every language; dates use the month
and weekday names below instead of the platform locale, so the server's locale settings never matter.
WhatsApp templates stay in English: Meta approves each template per language.
"""
from __future__ import annotations

from datetime import date, datetime

from flask import current_app, has_app_context, has_request_context, request
from flask_babel import Babel, force_locale, get_locale  # noqa: F401  (force_locale re-exported)
from flask_babel import gettext as _babel_gettext
from flask_babel import lazy_gettext as _l  # noqa: F401
from flask_babel import ngettext as _babel_ngettext

LANGUAGES = {"en": "English", "hi": "हिन्दी", "bn": "বাংলা"}
DEFAULT = "en"
COOKIE = "lang"
COOKIE_MAX_AGE = 400 * 24 * 3600

babel = Babel()


def _(text: str, **variables) -> str:
    """gettext that also works outside an app context (CLI, worker): falls back to the English text."""
    if not has_app_context():
        return text % variables if variables else text
    return _babel_gettext(text, **variables)


def N_(text: str) -> str:
    """Marks a string for extraction without translating it (translated later with _())."""
    return text


def ngettext(singular: str, plural: str, num: int, **variables) -> str:
    if not has_app_context():
        variables.setdefault("num", num)
        return (singular if num == 1 else plural) % variables
    return _babel_ngettext(singular, plural, num, **variables)


def valid(code) -> str | None:
    code = (code or "").strip().lower()[:5]
    return code if code in LANGUAGES else None


def select_locale() -> str:
    if not has_request_context():
        return DEFAULT
    from flask_login import current_user
    try:
        if current_user and current_user.is_authenticated and valid(getattr(current_user, "language", None)):
            return current_user.language
    except Exception:  # noqa: BLE001 - never let language selection break a request
        pass
    return valid(request.cookies.get(COOKIE)) or DEFAULT


def current() -> str:
    """Active language code ('en' | 'hi' | 'bn')."""
    if not has_app_context():
        return DEFAULT
    try:
        return valid(str(get_locale())) or DEFAULT
    except Exception:  # noqa: BLE001
        return DEFAULT


# --- status words shown in badges and tables --------------------------------------------------------------
STATUS_LABELS = {
    "active": _l("Active"), "paid": _l("Paid"), "pending": _l("Pending"), "approved": _l("Approved"),
    "rejected": _l("Rejected"), "reversed": _l("Reversed"), "draft": _l("Draft"), "void": _l("Void"),
    "due": _l("Due"), "partial": _l("Partial"), "upcoming": _l("Upcoming"), "paused": _l("Paused"),
    "left": _l("Left"), "not billed": _l("Not billed"), "no fee set": _l("No fee set"),
    "queued": _l("Queued"), "sending": _l("Sending"), "sent": _l("Sent"), "delivered": _l("Delivered"),
    "read": _l("Read"), "failed": _l("Failed"), "skipped": _l("Skipped"), "received": _l("Received"),
    "running": _l("Running"), "done": _l("Done"), "expired": _l("Expired"), "cancelled": _l("Cancelled"),
    "inactive": _l("Inactive"), "open": _l("Open"), "closed": _l("Closed"), "current": _l("Current"),
    "held": _l("Held"), "settled": _l("Settled"), "ok": _l("OK"), "error": _l("Error"),
    "no phone": _l("no phone"), "opted out": _l("opted out"), "nothing due": _l("nothing due"),
    "counter": _l("Counter"), "driver": _l("Driver"), "legacy": _l("Old app"), "admin": _l("Office"), "fuel": _l("Fuel"),
    "service": _l("Service"),
    "matched": _l("Matched"), "unmatched": _l("Unmatched"), "confirmed": _l("Confirmed"),
}


TRIP_LABELS = {"Pickup - Drop": _l("Pickup and drop"), "Pickup Only": _l("Pickup only"), "Drop Only": _l("Drop only")}


def trip_label(trip_type) -> str:
    label = TRIP_LABELS.get(trip_type)
    return str(label) if label is not None else (trip_type or "")


def status_label(status) -> str:
    s = str(status or "")
    label = STATUS_LABELS.get(s.lower())
    return str(label) if label is not None else s.replace("_", " ").capitalize()


# --- dates -------------------------------------------------------------------------------------------
MONTHS = {
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "bn": ["জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন", "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর",
           "ডিসেম্বর"],
}
MONTHS_SHORT = {
    "hi": ["जन", "फ़र", "मार्च", "अप्रैल", "मई", "जून", "जुला", "अग", "सित", "अक्टू", "नव", "दिस"],
    "bn": ["জানু", "ফেব্রু", "মার্চ", "এপ্রি", "মে", "জুন", "জুলাই", "আগ", "সেপ্টে", "অক্টো", "নভে", "ডিসে"],
}
WEEKDAYS = {  # Monday first, as date.weekday()
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "bn": ["সোমবার", "মঙ্গলবার", "বুধবার", "বৃহস্পতিবার", "শুক্রবার", "শনিবার", "রবিবার"],
}


def ldate(d, fmt: str = "%d %b %Y", lang: str | None = None) -> str:
    """strftime with month/weekday names in the active language (digits stay Western)."""
    if d is None or d == "":
        return "-"
    lang = lang or current()
    if lang in MONTHS:
        fmt = (fmt.replace("%B", MONTHS[lang][d.month - 1]).replace("%b", MONTHS_SHORT[lang][d.month - 1])
               .replace("%A", WEEKDAYS[lang][d.weekday()]))
    return d.strftime(fmt)


def lmonth(d: date | None, short: bool = False, lang: str | None = None) -> str:
    """'November 2026' / 'नवंबर 2026' / 'নভেম্বর 2026' (short: 'Nov 2026')."""
    if d is None:
        return "-"
    return ldate(d, "%b %Y" if short else "%B %Y", lang)


def month_name(m: int, lang: str | None = None) -> str:
    return ldate(date(2000, m, 1), "%B", lang)


# --- strings the browser needs (JS) ------------------------------------------------------------------
def js_catalog() -> dict:
    """Small JSON catalog for app.js / offline.js / pwa.js / charts (window.I18N)."""
    return {
        "saving": _("Saving…"),
        "dismiss": _("Dismiss"),
        "waiting_to_send": _("Waiting to send (%(n)s)", n="{n}"),
        "submission": _("Submission"),
        "push_unsupported": _("This browser cannot show notifications. On iPhone, first add the app to the "
                              "Home Screen (Share > Add to Home Screen)."),
        "push_not_setup": _("Notifications are not set up on the server yet."),
        "push_denied": _("Notifications were not allowed."),
        "push_on": _("Notifications are on for this device."),
        "push_failed": _("Could not turn on notifications."),
        "kb": _("KB"),
        "n_files": _("%(n)s files", n="{n}"),
        "pdf_bill": _("PDF bill"),
        "click_statement": _("Click for the monthly statement"),
        "collected": _("Collected"),
        "upcoming_expected": _("Upcoming (expected)"),
        "expenses": _("Expenses"),
        "outstanding": _("Outstanding"),
        "lakh_short": _("L"),
        "thousand_short": _("k"),
        "copied": _("Copied"),
    }


def init_app(app):
    app.config.setdefault("BABEL_DEFAULT_LOCALE", DEFAULT)
    app.config.setdefault("BABEL_TRANSLATION_DIRECTORIES", "translations")
    babel.init_app(app, locale_selector=select_locale)

    @app.before_request
    def _fresh_locale():
        # Flask-Babel caches the locale on `g`; an app context that outlives one request (tests, CLI) would
        # otherwise keep the previous request's language.
        from flask_babel import refresh
        refresh()

    app.jinja_env.globals.update(LANGUAGES=LANGUAGES, current_lang=current, js_catalog=js_catalog,
                                 month_name=month_name, status_label=status_label,
                                 trip_label=trip_label)
    app.jinja_env.filters["ldate"] = ldate
    # Names stored in the database (default accounts, expense categories, payment modes) are translated when
    # they are still the built-in English name; anything the office renamed is shown as typed.
    app.jinja_env.filters["tr"] = lambda v: _(v) if isinstance(v, str) and v else v
    app.jinja_env.filters["month"] = lambda d, short=False: lmonth(d, short)
    app.jinja_env.filters["d"] = lambda d: ldate(d, "%d %b %Y") if d else "-"
    app.jinja_env.filters["dt"] = lambda d: ldate(d, "%d %b %Y %H:%M") if d else "-"


def xlsx_header(ws, keys: list[str], labels: list) -> int:
    """Header for sheets that are filled in and uploaded again. Row 1 always holds the English column keys
    (the importer reads these); in Hindi/Bangla a second row shows the translated headers and row 1 is hidden.
    Returns the number of header rows written."""
    from openpyxl.styles import Font, PatternFill
    ws.append(list(keys))
    rows = 1
    if current() != DEFAULT:
        ws.append([str(x) for x in labels])
        ws.row_dimensions[1].hidden = True
        rows = 2
    for c in ws[rows]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0A64E6")
    return rows


def skip_translated_header(rows: list) -> list:
    """Data rows of an uploaded sheet: drops the key row and, if present, the translated header row."""
    body = rows[1:]
    if body and body[0] and body[0][0] is not None and not str(body[0][0]).strip().isdigit():
        body = body[1:]
    return body


def set_language_response(resp, code: str):
    resp.set_cookie(COOKIE, code, max_age=COOKIE_MAX_AGE, samesite="Lax", httponly=False,
                    secure=bool(current_app.config.get("SESSION_COOKIE_SECURE")))
    return resp


__all__ = ["_", "_l", "ngettext", "LANGUAGES", "force_locale", "ldate", "lmonth", "month_name", "current",
           "js_catalog", "datetime"]
