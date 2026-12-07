"""Bus-wise monthly collection statement + PDF/Excel export."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from io import BytesIO

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import AcademicSession, Bus, FeeCharge, Payment, Student, StudentEnrolment
from ..money import ZERO, inr
from ..i18n import _, lmonth, ngettext, status_label
from ..models import mode_label
from xml.sax.saxutils import escape
from .fees import chargeable_months, current_month, rate_for


@dataclass
class StatementRow:
    student: Student
    bus: Bus | None
    fee: Decimal
    paid: Decimal
    discount: Decimal
    pending: Decimal
    status: str
    previous_balance: Decimal = ZERO


@dataclass
class Statement:
    session: AcademicSession
    month: date
    bus: Bus | None
    rows: list[StatementRow] = field(default_factory=list)
    collected_in_month: Decimal = ZERO  # money actually received during the calendar month
    collected_by_mode: dict = field(default_factory=dict)

    @property
    def totals(self):
        return {k: sum((getattr(r, k) for r in self.rows), ZERO) for k in ("fee", "paid", "discount", "pending",
                                                                            "previous_balance")}


def collection_statement(session: AcademicSession, month: date, bus_id: int | None = None,
                         driver_id: int | None = None) -> Statement:
    bus = db.session.get(Bus, bus_id) if bus_id else None
    stmt = select(StudentEnrolment).where(StudentEnrolment.session_id == session.id).options(
        selectinload(StudentEnrolment.student).selectinload(Student.fee_rates),
        selectinload(StudentEnrolment.pauses), selectinload(StudentEnrolment.bus))
    bus_ids = None
    if bus_id:
        bus_ids = [bus_id]
    elif driver_id:
        bus_ids = list(db.session.scalars(select(Bus.id).where(Bus.driver_id == driver_id))) or [-1]
    if bus_ids is not None:
        stmt = stmt.where(StudentEnrolment.bus_id.in_(bus_ids))
    out = Statement(session=session, month=month, bus=bus)
    is_future = month > current_month()
    enrolments = db.session.scalars(stmt).all()
    by_student = {e.student_id: [] for e in enrolments}  # every charge of these students, in one query
    if by_student:
        for c in db.session.scalars(select(FeeCharge).where(FeeCharge.student_id.in_(list(by_student))).options(
                selectinload(FeeCharge.allocations), selectinload(FeeCharge.adjustments))):
            by_student[c.student_id].append(c)
    for enr in enrolments:
        student = enr.student
        charges = by_student[student.id]
        charge = next((c for c in charges if c.enrolment_id == enr.id and c.kind == "monthly"
                       and c.period == month and not c.void), None)
        opening = sum((c.outstanding for c in charges if c.enrolment_id == enr.id and c.kind == "opening"), ZERO)
        billable = month in chargeable_months(enr)
        if charge is not None:
            paid = sum((a.amount for a in charge.allocations if a.released_at is None), ZERO)
            disc = sum((a.amount for a in charge.adjustments if a.reversed_at is None and a.kind != "carry_forward"), ZERO)
            pending = charge.outstanding
            fee = charge.amount
            if pending <= 0:
                status = "paid"
            elif is_future:
                status = "upcoming"  # never "due" for a month that has not arrived
            else:
                status = "partial" if paid + disc > 0 else "due"
        elif billable:
            rate = rate_for(student, month)
            fee = rate.net if rate else ZERO
            paid = disc = ZERO
            pending = fee
            status = "upcoming" if is_future else ("no fee set" if rate is None else "due")
        else:
            if enr.status == "left" and opening <= 0:
                continue
            fee = paid = disc = pending = ZERO
            status = "paused" if month in enr.paused_months else ("left" if enr.status == "left" else "not billed")
        out.rows.append(StatementRow(student, enr.bus, fee, paid, disc, pending, status, opening))
    out.rows.sort(key=lambda r: ((r.bus.name if r.bus else "~"), r.student.name))

    nxt = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    pq = (select(Payment.mode, func.count(Payment.id), func.sum(Payment.amount)).join(Student)
          .where(Payment.status == "active", Payment.paid_on >= month, Payment.paid_on < nxt))
    if bus_ids is not None:
        pq = pq.where(Student.bus_id.in_(bus_ids))
    for mode, count, total in db.session.execute(pq.group_by(Payment.mode)):
        out.collected_by_mode[mode] = (count, Decimal(str(total or 0)).quantize(Decimal("0.01")))
        out.collected_in_month += out.collected_by_mode[mode][1]
    return out


def head():
    return ["#", _("Student"), _("Class"), _("Parent phone"), _("Bus"), _("Monthly fee"), _("Paid"), _("Discount"),
            _("Pending"), _("Status"), _("Prev. balance")]


def _row_values(i, r: StatementRow):
    return [i, r.student.name, r.student.class_division, r.student.parent_phone or "",
            r.bus.name if r.bus else "", r.fee, r.paid, r.discount, r.pending, status_label(r.status), r.previous_balance]


def _title(st: Statement) -> str:
    return _("Collection statement: %(month)s (%(session)s) - %(bus)s", month=lmonth(st.month), session=st.session.label,
             bus=st.bus.label if st.bus else _("all buses"))


def statement_xlsx(st: Statement) -> BytesIO:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = lmonth(st.month, short=True)[:31]
    ws.append([_title(st)])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append(head())
    for cell in ws[3]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0A64E6")
    for i, r in enumerate(st.rows, 1):
        ws.append(_row_values(i, r))
    t = st.totals
    ws.append(["", _("Total"), "", "", "", t["fee"], t["paid"], t["discount"], t["pending"], "", t["previous_balance"]])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for row in ws.iter_rows(min_row=4, min_col=6, max_col=11):
        for cell in row:
            if isinstance(cell.value, Decimal):
                cell.value = float(cell.value)
                cell.number_format = "#,##,##0"
                cell.alignment = Alignment(horizontal="right")
    ws.append([])
    ws.append(["", _("Received during %(month)s", month=lmonth(st.month)), "", "", "", float(st.collected_in_month)])
    for col, width in zip("ABCDEFGHIJK", (5, 28, 9, 14, 12, 12, 12, 10, 12, 11, 13)):
        ws.column_dimensions[col].width = width
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def statement_pdf(st: Statement, school_name: str) -> BytesIO:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet
    from .pdftext import PdfText

    T = PdfText()
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm, title=_("Collection statement"))
    styles = getSampleStyleSheet()
    money = lambda v: inr(v, symbol=False)  # noqa: E731
    story = [Paragraph(f"<b>{escape(school_name)}</b>", T.style(styles["Title"])),
             Paragraph(escape(_title(st)), T.style(styles["Heading3"])), Spacer(1, 4)]
    data = [head()]
    for i, r in enumerate(st.rows, 1):
        vals = _row_values(i, r)
        data.append([str(v) if not isinstance(v, Decimal) else money(v) for v in vals])
    t = st.totals
    data.append(["", _("Total"), "", "", "", money(t["fee"]), money(t["paid"]), money(t["discount"]),
                 money(t["pending"]), "", money(t["previous_balance"])])
    table = Table(T.cells(data, styles["Normal"], 8, numeric={5, 6, 7, 8, 10}, bold_rows={0, len(data) - 1},
                          header_color=colors.white),
                  repeatRows=1, colWidths=[8 * mm, 62 * mm, 16 * mm, 26 * mm, 22 * mm, 22 * mm, 22 * mm,
                                           20 * mm, 22 * mm, 20 * mm, 22 * mm])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0a64e6")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONT", (0, 0), (-1, -1), T.regular, 8),
        ("FONT", (0, 0), (-1, 0), T.bold, 8),
        ("FONT", (0, -1), (-1, -1), T.bold, 8),
        ("ALIGN", (5, 1), (8, -1), "RIGHT"), ("ALIGN", (10, 1), (10, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#f4f7fb")]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d5dbe3")),
    ]))
    by_mode = ", ".join(f"{escape(mode_label(m))}: {T.money(v[1])} ({v[0]})" for m, v in sorted(st.collected_by_mode.items()))
    story += [table, Spacer(1, 6),
              Paragraph(escape(_("Received during %(month)s:", month=lmonth(st.month)))
                        + f" <b>{T.money(st.collected_in_month)}</b> " + by_mode, T.style(styles["Normal"]))]
    doc.build(story)
    buf.seek(0)
    return buf


def statement_text(st: Statement, school_name: str) -> str:
    """Plain-text summary per bus for pasting into WhatsApp by hand (no names of children in groups).
    Written in the office user's language; it is not a Meta template."""
    lines = [f"*{school_name}*", _("Bus fee collection: %(month)s (%(session)s)", month=lmonth(st.month),
                                   session=st.session.label), ""]
    buses = {}
    for r in st.rows:
        key = r.bus.name if r.bus else _("No bus")
        b = buses.setdefault(key, {"students": 0, "fee": ZERO, "settled": ZERO, "pending": ZERO, "pending_n": 0})
        b["students"] += 1
        b["fee"] += r.fee
        b["settled"] += r.paid + r.discount
        b["pending"] += r.pending
        b["pending_n"] += 1 if r.pending > 0 and r.status != "upcoming" else 0
    for name, b in sorted(buses.items()):
        lines.append(f"*{name}*: " + ngettext("%(num)s student", "%(num)s students", b["students"]))
        lines.append("  " + _("Billed %(billed)s | Paid %(paid)s | Pending %(pending)s (%(n)s students)",
                              billed=inr(b["fee"]), paid=inr(b["settled"]), pending=inr(b["pending"]), n=b["pending_n"]))
    t = st.totals
    lines += ["", _("*Total*: billed %(billed)s, paid %(paid)s, pending %(pending)s", billed=inr(t["fee"]),
                    paid=inr(t["paid"] + t["discount"]), pending=inr(t["pending"])),
              _("Received during %(month)s: %(amount)s", month=lmonth(st.month), amount=inr(st.collected_in_month))]
    return "\n".join(lines)
