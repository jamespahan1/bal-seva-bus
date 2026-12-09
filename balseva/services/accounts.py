"""Accounts: opening balances, transfers, reconciliation, and the account reports.
Net operating surplus = recorded income - recorded expenses. Outstanding fees are
receivables, shown separately and never counted as income."""
from __future__ import annotations

from ..i18n import _, ldate, lmonth, status_label
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import mode_label
from ..models import (AcademicSession, Account, Bus, Expense, ExpenseCategory, JournalEntry, JournalLine, OpeningBalance, Payment,
                      Reconciliation, Student, Transfer, utcnow)
from ..money import D, ZERO

from . import audit, ledger
from .fees import balances_for, today


class AccountsError(ValueError):
    pass


def _writable(sess=None, when=None):
    from .sessions import SessionLocked, ensure_date_writable, ensure_writable
    try:
        ensure_writable(sess) if sess is not None else ensure_date_writable(when)
    except SessionLocked as exc:
        raise AccountsError(str(exc)) from exc


def set_opening(acc: Account, sess: AcademicSession, amount, actor):
    _writable(sess)
    ob = db.session.scalar(select(OpeningBalance).where(OpeningBalance.account_id == acc.id,
                                                        OpeningBalance.session_id == sess.id))
    before = {"amount": ob.amount} if ob else None
    if ob is None:
        ob = OpeningBalance(account_id=acc.id, session_id=sess.id, amount=D(amount))
        db.session.add(ob)
    ob.amount, ob.entered_by_id, ob.entered_at = D(amount), actor.id, utcnow()
    db.session.flush()
    audit.record("update" if before else "create", ob, f"Opening balance {acc.name} {sess.label} = {ob.amount}",
                 before=before, after={"amount": ob.amount}, actor=actor)
    return ob


def transfer_targets():
    ledger.ensure_accounts()
    return ledger.asset_accounts() + [ledger.account("owner")]


def make_transfer(actor, from_code, to_code, amount, when: date, reference=None, notes=None, bus_id=None) -> Transfer:
    amount = D(amount)
    if amount <= 0:
        raise AccountsError(_('Enter an amount greater than zero'))
    if from_code == to_code:
        raise AccountsError(_('Choose two different accounts'))
    if from_code not in ledger.ASSET_CODES:
        raise AccountsError(_('Money can only move out of Cash, Bank or UPI'))
    if when > today():
        raise AccountsError(_('Date cannot be in the future'))
    _writable(when=when)
    t = Transfer(transfer_date=when, from_account_id=ledger.account(from_code).id,
                 to_account_id=ledger.account(to_code).id, amount=amount, reference=(reference or "").strip() or None,
                 notes=notes, bus_id=bus_id, created_by_id=actor.id)
    db.session.add(t)
    db.session.flush()
    ledger.post_transfer(t)
    audit.record("create", t, f"Transfer {t.from_account.name} -> {t.to_account.name} {amount}", actor=actor)
    return t


def reverse_transfer(t: Transfer, actor, reason):
    if t.status != "active":
        raise AccountsError(_('Already reversed'))
    if not (reason or "").strip():
        raise AccountsError(_('A reason is required'))
    _writable(when=t.transfer_date)
    t.status, t.reversal_reason = "reversed", reason.strip()[:255]
    db.session.flush()
    ledger.post_transfer_reversal(t)
    audit.record("reverse", t, f"Transfer #{t.id} reversed: {reason}"[:255], actor=actor)


def reconcile(actor, acc: Account, sess: AcademicSession, as_of: date, counted, note=None) -> Reconciliation:
    _writable(when=as_of)
    system = ledger.balance(acc, sess, as_of)
    r = Reconciliation(account_id=acc.id, as_of=as_of, counted_amount=D(counted), system_balance=system,
                       difference=D(counted) - system, note=note, created_by_id=actor.id)
    db.session.add(r)
    db.session.flush()
    audit.record("create", r, f"Reconciliation {acc.name} {as_of}: counted {r.counted_amount}, system {system}, "
                 f"difference {r.difference}", actor=actor)
    return r


# ---------------------------------------------------------------- reports

@dataclass
class Table:
    """Generic report table used by screens and by the PDF/Excel exporters."""
    title: str
    columns: list[str]
    rows: list[list] = field(default_factory=list)
    totals: list | None = None
    notes: list[str] = field(default_factory=list)
    numeric: set = field(default_factory=set)  # column indexes that are money


def _lines(kind_prefix, start, end):
    q = select(JournalEntry).where(JournalEntry.entry_date >= start, JournalEntry.entry_date <= end,
                                   JournalEntry.kind.like(f"{kind_prefix}%")).order_by(JournalEntry.entry_date,
                                                                                       JournalEntry.id)
    return db.session.scalars(q).all()


def _amount(entry: JournalEntry, code: str, acc_id: int | None = None) -> Decimal:
    """Net effect on an income/expense account: + for income credited / expense debited."""
    if acc_id is None:
        acc_id = ledger.account(code).id
    total = ZERO
    for l in entry.lines:
        if l.account_id == acc_id:
            total += (l.credit - l.debit) if code == "fee_income" else (l.debit - l.credit)
    return total


def income_register(start, end) -> Table:
    t = Table(_("Income register %(start)s - %(end)s", start=ldate(start), end=ldate(end)),
              [_("Date"), _("Receipt"), _("Student"), _("Bus"), _("Mode"), _("Account"), _("Amount")], numeric={6})
    total = ZERO
    for e in _lines("fee", start, end):
        if e.kind == "fee_mode_change":
            continue
        p = e.payment
        amt = _amount(e, "fee_income")
        asset = next((l.account.name for l in e.lines if l.account.kind == "asset"), "")
        suffix = {"fee_reversal": " (" + _("cancelled") + ")", "fee_refund": " (" + _("credit refund") + ")"}.get(e.kind, "")
        t.rows.append([e.entry_date, p.receipt_no + suffix,
                       p.student.name, e.bus.name if e.bus else "-", p.mode_label, asset, amt])
        total += amt
    t.totals = ["", "", "", "", "", _("Total"), total]
    return t


def expense_register(start, end, bus_id=None, category_id=None, include_pending=False) -> Table:
    t = Table(_("Expense register %(start)s - %(end)s", start=ldate(start), end=ldate(end)),
              [_("Date"), "#", _("Category"), _("Bus"), _("Vendor"), _("Description"), _("Paid from"), _("Status"),
               _("Amount")], numeric={8})
    q = select(Expense).where(Expense.expense_date >= start, Expense.expense_date <= end)
    statuses = ("approved", "reversed") + (("pending", "rejected") if include_pending else ())
    q = q.where(Expense.status.in_(statuses))
    if bus_id:
        q = q.where(Expense.bus_id == bus_id)
    if category_id:
        q = q.where(Expense.category_id == category_id)
    total = ZERO
    for e in db.session.scalars(q.order_by(Expense.expense_date, Expense.id)):
        counted = e.amount if e.status == "approved" else ZERO
        t.rows.append([e.expense_date, e.id, e.category.name, e.bus.name if e.bus else _("General"), e.vendor or "",
                       e.description or "", e.paid_from.name if e.paid_from else "-", status_label(e.status), e.amount])
        total += counted
    t.totals = ["", "", "", "", "", "", "", _("Approved total"), total]
    t.notes.append(_("Reversed expenses are listed for the record but not counted."))
    return t


def cash_flow_table(sess, start, end) -> Table:
    rows = ledger.cash_flow(sess, start, end)
    t = Table(_("Cash flow statement %(start)s - %(end)s", start=ldate(start), end=ldate(end)),
              [_("Account"), _("Opening"), _("Received"), _("Spent"), _("Closing")], numeric={1, 2, 3, 4})
    for r in rows:
        t.rows.append([r.account.name + ("" if r.opening_entered else " *"), r.opening, r.received, r.spent, r.closing])
    t.totals = [_("Total")] + [sum((getattr(r, k) for r in rows), ZERO) for k in ("opening", "received", "spent", "closing")]
    if any(not r.opening_entered for r in rows):
        t.notes.append(_("* Opening balance for %(session)s not entered yet - treated as Rs 0 until the owner enters it.",
                         session=sess.label))
    t.notes.append(_("Received/spent include transfers between accounts (e.g. cash deposited to bank)."))
    return t


def _income_expense_by(start, end, key):
    income, expense = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    q = select(JournalEntry).where(JournalEntry.entry_date >= start, JournalEntry.entry_date <= end,
                                   JournalEntry.kind.in_(("fee", "fee_reversal", "fee_refund", "expense", "expense_reversal"))) \
        .options(selectinload(JournalEntry.lines), selectinload(JournalEntry.bus))
    income_id, expense_id = ledger.account("fee_income").id, ledger.account("expenses").id
    for e in db.session.scalars(q):
        k = key(e)
        if e.kind.startswith("fee"):
            income[k] += _amount(e, "fee_income", income_id)
        else:
            expense[k] += _amount(e, "expenses", expense_id)
    return income, expense


def monthly_income_vs_expense(sess) -> Table:
    s0, s1 = ledger.session_range(sess)
    income, expense = _income_expense_by(s0, s1, lambda e: e.entry_date.replace(day=1))
    t = Table(_("Monthly income vs expenses %(session)s", session=sess.label),
              [_("Month"), _("Income"), _("Expenses"), _("Net surplus / (deficit)")], numeric={1, 2, 3})
    months = sess.months + [date(sess.start_year + 1, 5, 1)]
    for m in months:
        if m > today().replace(day=1) and not income.get(m) and not expense.get(m):
            continue
        t.rows.append([lmonth(m), income[m], expense[m], income[m] - expense[m]])
    ti, te = sum(income.values(), ZERO), sum(expense.values(), ZERO)
    t.totals = [_("Total"), ti, te, ti - te]
    t.notes.append(_("Income = fees actually received. Outstanding fees are receivables, not income."))
    return t


def bus_pnl(start, end) -> Table:
    general = _("General / unassigned")
    income, expense = _income_expense_by(start, end, lambda e: e.bus.name if e.bus else general)
    fuel = defaultdict(lambda: ZERO)
    fuel_cat = {c.id for c in db.session.scalars(select(ExpenseCategory)) if c.is_fuel}
    q = select(JournalLine).join(JournalEntry).where(JournalEntry.entry_date >= start, JournalEntry.entry_date <= end,
                                                     JournalLine.category_id.in_(fuel_cat or [-1]))
    for l in db.session.scalars(q):
        fuel[l.entry.bus.name if l.entry.bus else general] += l.debit - l.credit
    receivable = defaultdict(lambda: ZERO)
    students = db.session.scalars(select(Student).options(selectinload(Student.bus))).all()
    bal = balances_for(students)
    for s in students:
        receivable[s.bus.name if s.bus else general] += bal[s.id].net_due
    t = Table(_("Bus-wise profit and loss %(start)s - %(end)s", start=ldate(start), end=ldate(end)),
              [_("Bus"), _("Fee income"), _("Fuel"), _("Other expenses"), _("Total expenses"), _("Net surplus / (deficit)"),
               _("Receivable (not income)")], numeric={1, 2, 3, 4, 5, 6})
    names = sorted(set(income) | set(expense) | {b.name for b in db.session.scalars(select(Bus).where(Bus.active.is_(True)))},
                   key=lambda n: (n == general, n))
    for n in names:
        t.rows.append([n, income[n], fuel[n], expense[n] - fuel[n], expense[n], income[n] - expense[n], receivable[n]])
    t.totals = [_("Total")] + [sum((r[i] for r in t.rows), ZERO) for i in range(1, 7)]
    t.notes.append(_("Income counts fees received from each bus's students; expenses are those recorded against the bus. "
                     "Receivables (fees due as of today) are shown separately and are not income."))
    return t


def yearly_summary() -> Table:
    all_modes = ledger.modes()
    t = Table(_("Yearly summary"), [_("Session"), _("Fee income"), _("Expenses"), _("Net surplus / (deficit)")]
              + [mode_label(m.code) for m in all_modes],
              numeric=set(range(1, 4 + len(all_modes))))
    for sess in db.session.scalars(select(AcademicSession).order_by(AcademicSession.start_year)):
        s0, s1 = ledger.session_range(sess)
        income, expense = _income_expense_by(s0, s1, lambda e: 0)
        by_mode = collections_by_mode(s0, s1)
        t.rows.append([sess.label, income[0], expense[0], income[0] - expense[0]]
                      + [by_mode.get(m.code, ZERO) for m in all_modes])
    t.totals = [_("Total")] + [sum((r[i] for r in t.rows), ZERO) for i in range(1, 4 + len(all_modes))]
    receivable = sum((b.net_due for b in balances_for(db.session.scalars(select(Student)).all()).values()), ZERO)
    t.notes.append(_("Receivables (fees outstanding as of %(date)s, not income): Rs %(amount)s", date=ldate(today()),
                     amount=receivable))
    return t


def collections_by_mode(start, end) -> dict:
    """Net fees received by payment mode (reversals deducted on their reversal date)."""
    out = defaultdict(lambda: ZERO)
    for e in _lines("fee", start, end):
        if e.kind == "fee_mode_change":
            continue
        out[e.payment.mode] += _amount(e, "fee_income")
    return dict(out)


def summary(start, end) -> dict:
    income, expense = _income_expense_by(start, end, lambda e: 0)
    return {"income": income[0], "expenses": expense[0], "net": income[0] - expense[0]}


# ---------------------------------------------------------------- export

def _cell(v):
    if isinstance(v, Decimal):
        return v
    if isinstance(v, date):
        return ldate(v)
    return "" if v is None else str(v)


def table_xlsx(t: Table):
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = _("Report")[:31]
    ws.append([t.title])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append(t.columns)
    for c in ws[3]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0A64E6")
    for row in t.rows + ([t.totals] if t.totals else []):
        ws.append([float(v) if isinstance(v, Decimal) else _cell(v) for v in row])
    if t.totals:
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)
    for row in ws.iter_rows(min_row=4):
        for i, c in enumerate(row):
            if i in t.numeric:
                c.number_format = "#,##,##0.00"
    for note in t.notes:
        ws.append([note])
    for i in range(len(t.columns)):
        ws.column_dimensions[chr(65 + i)].width = 18
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def table_pdf(t: Table, school_name: str):
    from io import BytesIO
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table as RLTable, TableStyle
    from ..money import inr
    from xml.sax.saxutils import escape
    from .pdftext import PdfText
    T = PdfText()
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm, title=t.title)
    st = getSampleStyleSheet()
    fmt = lambda i, v: inr(v, symbol=False, paise=True) if i in t.numeric and isinstance(v, Decimal) else _cell(v)  # noqa: E731
    data = [t.columns] + [[fmt(i, v) for i, v in enumerate(r)] for r in t.rows]
    if t.totals:
        data.append([fmt(i, v) for i, v in enumerate(t.totals)])
    tbl = RLTable(T.cells(data, st["Normal"], 8, numeric=t.numeric, header_color=colors.white,
                          bold_rows={0, len(data) - 1} if t.totals else {0}), repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0a64e6")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
             ("FONT", (0, 0), (-1, -1), T.regular, 8), ("FONT", (0, 0), (-1, 0), T.bold, 8),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7fb")]),
             ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d5dbe3"))]
    if t.totals:
        style.append(("FONT", (0, -1), (-1, -1), T.bold, 8))
    for i in t.numeric:
        style.append(("ALIGN", (i, 1), (i, -1), "RIGHT"))
    tbl.setStyle(TableStyle(style))
    story = [Paragraph(f"<b>{escape(school_name)}</b>", T.style(st["Title"])),
             Paragraph(escape(t.title), T.style(st["Heading3"])), Spacer(1, 4), tbl,
             Spacer(1, 6)] + [Paragraph(escape(n), T.style(st["Normal"])) for n in t.notes]
    doc.build(story)
    buf.seek(0)
    return buf
