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
from ..money import inr
from .payments import payment_breakdown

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


def _money(v):
    return inr(v, symbol=True, paise=False)


def receipt_pdf(payment: Payment) -> BytesIO:
    cfg = current_app.config
    student = payment.student
    info = payment_breakdown(payment)
    months = ", ".join(info["months"]) or "-"
    if info["advance"] > 0:
        months = (months + " + " if info["months"] else "") + f"advance credit {_money(info['advance'])}"
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Receipt {payment.receipt_no}")
    width, height = A4
    margin = 12 * mm
    copy_h = (height - 2 * margin - 10 * mm) / 2
    logo = logo_path()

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
        c.setFont("Helvetica-Bold", 15)
        c.drawString(lx + ls + 5 * mm, top - 11 * mm, cfg["SCHOOL_NAME"])
        c.setFont("Helvetica", 8)
        c.setFillColor(GREY)
        addr = cfg["SCHOOL_ADDRESS"] + (f"  |  Ph: {cfg['SCHOOL_PHONE']}" if cfg.get("SCHOOL_PHONE") else "")
        c.drawString(lx + ls + 5 * mm, top - 16.5 * mm, addr)
        c.setFillColor(BLUE)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(lx + ls + 5 * mm, top - 21.5 * mm, "TRANSPORT FEE RECEIPT")
        c.setFillColor(GREY)
        c.setFont("Helvetica-Bold", 7)
        c.drawRightString(x1 - 5 * mm, top - 8 * mm, label)
        c.setFont("Helvetica", 7.5)
        c.drawRightString(x1 - 5 * mm, top - 14 * mm, "Receipt No.")
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 12)
        c.drawRightString(x1 - 5 * mm, top - 20 * mm, payment.receipt_no)

        # details grid
        rows = [
            ("Student", student.name), ("Class / Division", student.class_division),
            ("Parent", student.parent_name or "-"), ("Admission No", student.admission_no or "-"),
            ("Bus", (student.bus.label if student.bus else "-")), ("Payment Date", payment.paid_on.strftime("%d/%m/%Y")),
            ("Session", payment.session.label), ("Mode", payment.mode_label + (f"  (Ref: {payment.reference})" if payment.reference else "")),
        ]
        gy = top - 34 * mm
        col_w = (x1 - x0 - 10 * mm) / 2
        for i, (k, v) in enumerate(rows):
            cx = x0 + 5 * mm + (i % 2) * col_w
            cy = gy - (i // 2) * 9 * mm
            c.setFillColor(GREY)
            c.setFont("Helvetica", 6.8)
            c.drawString(cx, cy + 3.2 * mm, k.upper())
            c.setFillColor(NAVY)
            c.setFont("Helvetica-Bold", 9.5)
            c.drawString(cx, cy - 0.5 * mm, str(v)[:60])

        # fee months
        fy = gy - 4 * 9 * mm - 2 * mm
        c.setFillColor(PAPER)
        c.rect(x0 + 5 * mm, fy - 9 * mm, x1 - x0 - 10 * mm, 11 * mm, stroke=0, fill=1)
        c.setFillColor(GREY)
        c.setFont("Helvetica", 6.8)
        c.drawString(x0 + 8 * mm, fy - 0.5 * mm, "FEE MONTH(S) SETTLED")
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(x0 + 8 * mm, fy - 6 * mm, months[:110])

        # amounts box
        by = fy - 14 * mm
        bw = 80 * mm
        bx = x1 - 5 * mm - bw
        unknown = "-"  # legacy payments: the old app kept no balance snapshot
        lines = [("Previous balance", _money(max(0, payment.balance_before)) if payment.balance_before is not None
                  else unknown, False),
                 ("Amount paid", _money(payment.amount), True)]
        if payment.discount:
            lines.append(("Discount", _money(payment.discount), False))
        lines.append(("Remaining balance", _money(max(0, payment.balance_after)) if payment.balance_after is not None
                      else unknown, False))
        if payment.balance_after is not None and payment.balance_after < 0:
            lines.append(("Advance credit", _money(-payment.balance_after), False))
        for i, (k, v, hl) in enumerate(lines):
            ry = by - i * 6.5 * mm
            if hl:
                c.setFillColor(BLUE_SOFT)
                c.rect(bx, ry - 2 * mm, bw, 6.5 * mm, stroke=0, fill=1)
            c.setFillColor(NAVY)
            c.setFont("Helvetica-Bold" if hl else "Helvetica", 9 if not hl else 10)
            c.drawString(bx + 3 * mm, ry, k)
            c.drawRightString(bx + bw - 3 * mm, ry, v)
        c.setStrokeColor(LINE)
        c.rect(bx, by - (len(lines) - 1) * 6.5 * mm - 2 * mm, bw, len(lines) * 6.5 * mm, stroke=1, fill=0)

        c.setFillColor(GREY)
        c.setFont("Helvetica", 7.5)
        collected = payment.collected_by_name or (payment.created_by.name if payment.created_by else "-")
        c.drawString(x0 + 5 * mm, by, f"Collected by: {collected}")
        c.drawString(x0 + 5 * mm, by - 5 * mm, f"Amount in words: {amount_words(payment.amount)}")

        # footer
        fy2 = y0 + 9 * mm
        c.setStrokeColor(NAVY)
        c.line(x1 - 60 * mm, fy2 + 4 * mm, x1 - 5 * mm, fy2 + 4 * mm)
        c.setFont("Helvetica", 8)
        c.setFillColor(NAVY)
        c.drawRightString(x1 - 5 * mm, fy2, "Authorised Signature")
        c.setFont("Helvetica-Oblique", 6.5)
        c.setFillColor(GREY)
        c.drawString(x0 + 5 * mm, fy2, "Computer-generated receipt. Please keep it for your records.")

        if payment.status != "active":
            c.saveState()
            c.setFillColor(colors.Color(0.85, 0.1, 0.1, alpha=0.25))
            c.setFont("Helvetica-Bold", 54)
            c.translate((x0 + x1) / 2, y0 + copy_h / 2)
            c.rotate(20)
            c.drawCentredString(0, 0, "CANCELLED")
            c.restoreState()

    draw(height - margin - copy_h, "PARENT COPY")
    cut = margin + copy_h + 5 * mm
    c.setDash(3, 3)
    c.setStrokeColor(GREY)
    c.line(margin, cut, width - margin, cut)
    c.setDash()
    draw(margin, "OFFICE COPY")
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


def amount_words(amount) -> str:
    """Indian system: 1013800 -> 'Ten Lakh Thirteen Thousand Eight Hundred Rupees Only'."""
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
