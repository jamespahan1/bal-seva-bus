"""PDF fee receipt (reportlab), adapted from the TGG ERP receipts.py.

A4 portrait, parent copy on top and office copy below a cut line. The logo is read from
<UPLOAD_DIR>/branding/logo.png when present; otherwise a placeholder slot is drawn."""
from __future__ import annotations

import os
from io import BytesIO

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from ..models import Payment
from .. import i18n
from ..i18n import _
from .payments import payment_breakdown
from .pdftext import PdfText

# Porcelain Light palette (light paper, navy text, blue accent)
NAVY = colors.HexColor("#0d1b33")      # text
BLUE = colors.HexColor("#0a64e6")      # accent
BLUE_SOFT = colors.HexColor("#e7f0fd")  # header band / highlight
GREY = colors.HexColor("#525e74")      # labels (AA on white)
LINE = colors.HexColor("#d5dce7")
PAPER = colors.HexColor("#f4f7fb")
GREEN = colors.HexColor("#0b6e3e")


def logo_path() -> str | None:
    path = os.path.join(current_app.config["UPLOAD_DIR"], "branding", "logo.png")
    return path if os.path.exists(path) else None


def receipt_pdf(payment: Payment, lang: str | None = None) -> BytesIO:
    """The receipt in the given language (default: the signed-in user's). WhatsApp sends use English."""
    lang = lang or i18n.current()
    with i18n.force_locale(lang):
        return _receipt_pdf(payment, PdfText(lang))


def _receipt_pdf(payment: Payment, T: PdfText) -> BytesIO:
    cfg = current_app.config
    student = payment.student
    info = payment_breakdown(payment)
    months = ", ".join(info["months"]) or "-"
    if info["advance"] > 0:
        months = (months + " + " if info["months"] else "") + _("advance credit %(amount)s", amount=T.money(info["advance"]))
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(_("Receipt %(number)s", number=payment.receipt_no))
    width, height = A4
    margin = 12 * mm
    copy_h = (height - 2 * margin - 10 * mm) / 2
    logo = logo_path()
    R, B = T.regular, T.bold
    # Hindi/Bangla labels are not upper-cased and need a touch more size to read as well as the Latin caps.
    up = (lambda t: t.upper()) if not T.shaped else (lambda t: t)
    small = 6.8 if not T.shaped else 7.6

    def draw(y0, label):
        x0, x1 = margin, width - margin
        top = y0 + copy_h
        c.setStrokeColor(LINE)
        c.setLineWidth(0.8)
        c.roundRect(x0, y0, x1 - x0, copy_h, 4 * mm, stroke=1, fill=0)
        # header band: light blue wash with a blue accent rule underneath
        c.setFillColor(BLUE_SOFT)
        c.roundRect(x0, top - 26 * mm, x1 - x0, 26 * mm, 4 * mm, stroke=0, fill=1)
        c.rect(x0, top - 26 * mm, x1 - x0, 8 * mm, stroke=0, fill=1)
        c.setFillColor(BLUE)
        c.rect(x0, top - 26 * mm, x1 - x0, 0.9 * mm, stroke=0, fill=1)
        lx, ly, ls = x0 + 5 * mm, top - 22 * mm, 18 * mm
        if logo:
            c.drawImage(ImageReader(logo), lx, ly, ls, ls, preserveAspectRatio=True, mask="auto")
        else:
            c.setStrokeColor(colors.HexColor("#9fb4d6"))
            c.setDash(2, 2)
            c.rect(lx, ly, ls, ls, stroke=1, fill=0)
            c.setDash()
            c.setFillColor(GREY)
            c.setFont("Helvetica", 6)
            c.drawCentredString(lx + ls / 2, ly + ls / 2 - 2, "LOGO")
        c.setFillColor(NAVY)
        T.draw(c, lx + ls + 5 * mm, top - 11 * mm, cfg["SCHOOL_NAME"], B, 15)
        c.setFillColor(GREY)
        addr = cfg["SCHOOL_ADDRESS"] + (f"  |  {_('Ph')}: {cfg['SCHOOL_PHONE']}" if cfg.get("SCHOOL_PHONE") else "")
        T.draw(c, lx + ls + 5 * mm, top - 16.5 * mm, addr, R, 8)
        c.setFillColor(BLUE)
        T.draw(c, lx + ls + 5 * mm, top - 21.5 * mm, up(_("Transport fee receipt")), B, 8 if not T.shaped else 9)
        c.setFillColor(GREY)
        T.draw(c, x1 - 5 * mm, top - 8 * mm, label, B, 7 if not T.shaped else 8, align="right")
        T.draw(c, x1 - 5 * mm, top - 14 * mm, _("Receipt No."), R, 7.5, align="right")
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 12)
        c.drawRightString(x1 - 5 * mm, top - 20 * mm, payment.receipt_no)

        # details grid
        mode = payment.mode_label + (f"  ({_('Ref')}: {payment.reference})" if payment.reference else "")
        rows = [
            (_("Student"), student.name), (_("Class / Division"), student.class_division),
            (_("Parent"), student.parent_name or "-"), (_("Admission No"), student.admission_no or "-"),
            (_("Bus"), (student.bus.label if student.bus else "-")), (_("Payment Date"), payment.paid_on.strftime("%d/%m/%Y")),
            (_("Session"), payment.session.label), (_("Mode"), mode),
        ]
        gy = top - 34 * mm
        col_w = (x1 - x0 - 10 * mm) / 2
        for i, (k, v) in enumerate(rows):
            cx = x0 + 5 * mm + (i % 2) * col_w
            cy = gy - (i // 2) * 9 * mm
            c.setFillColor(GREY)
            T.draw(c, cx, cy + 3.2 * mm, up(k), R, small)
            c.setFillColor(NAVY)
            T.draw(c, cx, cy - 0.5 * mm, T.fit(v, B, 9.5, col_w - 4 * mm), B, 9.5)

        # fee months
        fy = gy - 4 * 9 * mm - 2 * mm
        c.setFillColor(PAPER)
        c.rect(x0 + 5 * mm, fy - 9 * mm, x1 - x0 - 10 * mm, 11 * mm, stroke=0, fill=1)
        c.setFillColor(GREY)
        T.draw(c, x0 + 8 * mm, fy - 0.5 * mm, up(_("Fee month(s) settled")), R, small)
        c.setFillColor(NAVY)
        T.draw(c, x0 + 8 * mm, fy - 6 * mm, T.fit(months, B, 9, x1 - x0 - 16 * mm), B, 9)

        # amounts box
        by = fy - 14 * mm
        bw = 80 * mm
        bx = x1 - 5 * mm - bw
        unknown = "-"  # legacy payments: the old app kept no balance snapshot
        lines = [(_("Previous balance"), T.money(max(0, payment.balance_before)) if payment.balance_before is not None
                  else unknown, False),
                 (_("Amount paid"), T.money(payment.amount), True)]
        if payment.discount:
            lines.append((_("Discount"), T.money(payment.discount), False))
        lines.append((_("Remaining balance"), T.money(max(0, payment.balance_after)) if payment.balance_after is not None
                      else unknown, False))
        if payment.balance_after is not None and payment.balance_after < 0:
            lines.append((_("Advance credit"), T.money(-payment.balance_after), False))
        for i, (k, v, hl) in enumerate(lines):
            ry = by - i * 6.5 * mm
            if hl:
                c.setFillColor(BLUE_SOFT)
                c.rect(bx, ry - 2 * mm, bw, 6.5 * mm, stroke=0, fill=1)
            c.setFillColor(NAVY)
            f, size = (B, 10) if hl else (R, 9)
            T.draw(c, bx + 3 * mm, ry, k, f, size)
            T.draw(c, bx + bw - 3 * mm, ry, v, f, size, align="right")
        c.setStrokeColor(LINE)
        c.rect(bx, by - (len(lines) - 1) * 6.5 * mm - 2 * mm, bw, len(lines) * 6.5 * mm, stroke=1, fill=0)

        c.setFillColor(GREY)
        collected = payment.collected_by_name or (payment.created_by.name if payment.created_by else "-")
        left_w = bx - x0 - 9 * mm
        T.draw(c, x0 + 5 * mm, by, T.fit(_("Collected by: %(name)s", name=collected), R, 7.5, left_w), R, 7.5)
        words = _("Amount in words: %(words)s", words=amount_words(payment.amount, T.lang))
        # long amounts in words wrap onto a second line rather than running under the amounts box
        first = T.fit(words, R, 7.5, left_w)
        T.draw(c, x0 + 5 * mm, by - 5 * mm, first, R, 7.5)
        if first.endswith("…"):
            rest = words[len(first) - 1:]
            T.draw(c, x0 + 5 * mm, by - 9.5 * mm, T.fit(rest, R, 7.5, left_w), R, 7.5)

        # footer
        fy2 = y0 + 9 * mm
        c.setStrokeColor(NAVY)
        c.line(x1 - 60 * mm, fy2 + 4 * mm, x1 - 5 * mm, fy2 + 4 * mm)
        c.setFillColor(NAVY)
        T.draw(c, x1 - 5 * mm, fy2, _("Authorised Signature"), R, 8, align="right")
        c.setFillColor(GREY)
        T.draw(c, x0 + 5 * mm, fy2, _("Computer-generated receipt. Please keep it for your records."), T.italic, 6.5)

        if payment.status != "active":
            c.saveState()
            c.setFillColor(colors.Color(0.85, 0.1, 0.1, alpha=0.25))
            c.translate((x0 + x1) / 2, y0 + copy_h / 2)
            c.rotate(20)
            T.draw(c, 0, 0, up(_("Cancelled")), B, 54, align="center")
            c.restoreState()

    draw(height - margin - copy_h, up(_("Parent copy")))
    cut = margin + copy_h + 5 * mm
    c.setDash(3, 3)
    c.setStrokeColor(GREY)
    c.line(margin, cut, width - margin, cut)
    c.setDash()
    draw(margin, up(_("Office copy")))
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def _three(n):
    return ((_ONES[n // 100] + " Hundred" + (" " if n % 100 else "")) if n >= 100 else "") + (_two(n % 100) if n % 100 else "")


_HI = ("शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस "
       "इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस "
       "सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास "
       "इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ "
       "अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी "
       "बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पंचानवे छियानवे "
       "सत्तानवे अट्ठानवे निन्यानवे").split()
_BN = ("শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চোদ্দো পনেরো ষোলো সতেরো আঠারো উনিশ কুড়ি "
       "একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আঠাশ উনত্রিশ তিরিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ "
       "সাঁইত্রিশ আটত্রিশ উনচল্লিশ চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ "
       "উনপঞ্চাশ পঞ্চাশ একান্ন বাহান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন উনষাট ষাট একষট্টি বাষট্টি তেষট্টি "
       "চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি উনসত্তর সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর "
       "সাতাত্তর আটাত্তর উনআশি আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি অষ্টাশি উননব্বই নব্বই একানব্বই "
       "বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই").split()
_BN_HUNDREDS = ["", "একশো", "দুশো", "তিনশো", "চারশো", "পাঁচশো", "ছশো", "সাতশো", "আটশো", "নশো"]
_INDIC = {  # words 0-99, hundreds, (crore, lakh, thousand), "rupees only"
    "hi": (_HI, lambda h: f"{_HI[h]} सौ", ("करोड़", "लाख", "हज़ार"), "रुपये मात्र"),
    "bn": (_BN, lambda h: _BN_HUNDREDS[h], ("কোটি", "লাখ", "হাজার"), "টাকা মাত্র"),
}


def _indic_words(n: int, lang: str) -> str:
    words, hundred, (crore, lakh, thousand), only = _INDIC[lang]
    if n == 0:
        return f"{words[0]} {only}"
    parts = []
    if n >= 10 ** 7:
        parts += [_indic_words(n // 10 ** 7, lang).rsplit(" ", 2)[0] if n // 10 ** 7 >= 100 else words[n // 10 ** 7], crore]
        n %= 10 ** 7
    for div, name in ((10 ** 5, lakh), (10 ** 3, thousand)):
        if n >= div:
            parts += [words[n // div], name]
            n %= div
    if n >= 100:
        parts.append(hundred(n // 100))
        n %= 100
    if n:
        parts.append(words[n])
    return " ".join(parts + [only])


def amount_words(amount, lang: str = "en") -> str:
    """Indian system: 1013800 -> 'Ten Lakh Thirteen Thousand Eight Hundred Rupees Only' (or in Hindi / Bangla)."""
    if lang in _INDIC:
        return _indic_words(int(amount), lang)
    n = int(amount)
    if n == 0:
        return "Zero Rupees Only"
    parts = []
    for div, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (10 ** 3, "Thousand")):
        if n >= div:
            parts.append(f"{_three(n // div) if div == 10 ** 7 else _two(n // div)} {name}")
            n %= div
    if n:
        parts.append(_three(n))
    return " ".join(parts) + " Rupees Only"
