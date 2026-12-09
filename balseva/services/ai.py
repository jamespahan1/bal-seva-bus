"""AI assistant: Claude with read-only tools over the real database (pattern from the TGG ERP).

- The model never sees or writes SQL. It can only call the tools below, which use the same service
  layer and permission checks as the screens. The tool set depends on the user's role and is
  enforced again on the server when a tool is executed.
- Answers must come from tool results: every money figure in the answer is checked against the
  numbers the tools returned; if any figure cannot be found, the answer is withheld and only the
  data is shown.
- Write actions are only PROPOSED (AiAction). They run when an authorised user clicks the card,
  which posts to the normal permission-checked endpoint.
- Every question, tool call (name, args, row count), answer and confirmed action is logged in ai_audit.
- API key from ANTHROPIC_API_KEY only; model from AI_MODEL (default claude-sonnet-5-5).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from flask import current_app
from sqlalchemy import or_, select

from ..extensions import db
from ..i18n import _
from ..i18n import current as i18n_current
from ..models import (AiAction, AiAudit, Bus, Expense, ExpenseCategory, FuelEntry, Payment,
                      PaymentSubmission, Student, utcnow)
from ..money import D, ZERO
from ..months import month_start, parse_month
from ..permissions import can
from . import audit
from .fees import ledger as fee_ledger
from .fees import balances_for, student_balance, today

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_ROUNDS = 6
MAX_ROWS = 60

SYSTEM = """You are the assistant inside Bal Seva, a school bus fees and accounts system in India.
Answer ONLY from the results of the tools provided. Never estimate, guess or calculate new money figures:
quote amounts exactly as a tool returned them (tools return totals), written as "Rs" followed by the number.
If the tools cannot answer, reply "I don't have that data." Keep answers short and plain (a few sentences
or a short list). Dues are always "as of today"; never call future months due.
When the user asks you to DO something (send reminders, approve or reject a submission), do not claim it
is done: call propose_action, then tell the user to confirm on the card shown below the answer."""
# Kept out of SYSTEM so the cached prefix (tools + SYSTEM) is the same for every user, day and language.
CONTEXT = "Today is {today}. The user is a {role}.{language}"


def _session_note(user) -> str:
    """Which session the office is looking at (top-bar switcher): tools default to its dates."""
    if user.role == "driver":
        return ""
    sess = _viewed()
    if sess is None:
        return ""
    state = {"current": "the current session", "upcoming": "an upcoming session (not started)",
             "past": "a past, closed session"}[sess.state]
    return (f" The user is viewing session {sess.label}, {state} (June {sess.start_year} to May {sess.start_year + 1};"
            f" fees June to April). When no dates are given, answer for this session.")

# US$ per million tokens: input, output, cache read, cache write (5-minute TTL = 1.25x input).
PRICES = {"claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50), "claude-sonnet-5": (2.00, 10.00, 0.20, 2.50),
          "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00), "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125)}


def cost_usd(model, input_tokens, output_tokens, cache_read, cache_write) -> float:
    p = PRICES.get(model or "", PRICES[DEFAULT_MODEL])
    return ((input_tokens or 0) * p[0] + (output_tokens or 0) * p[1] + (cache_read or 0) * p[2]
            + (cache_write or 0) * p[3]) / 1_000_000
LANGUAGE_NOTE = {"hi": "\nReply in simple everyday Hindi (Devanagari script), as spoken in a Pune transport office. Keep "
                       "names, receipt numbers, bus numbers and amounts exactly as the tools return them, with Western "
                       "digits (Rs 1,00,000). Common English words such as bus, UPI, receipt and km may stay in English.",
                 "bn": "\nReply in simple everyday Bangla (Bengali script). Keep names, receipt numbers, bus numbers and "
                       "amounts exactly as the tools return them, with Western digits (Rs 1,00,000). Common English words "
                       "such as bus, UPI, receipt and km may stay in English."}


class NotConfigured(RuntimeError):
    pass


# ---------------------------------------------------------------- helpers

def _m(v) -> str:
    return f"{D(v):.2f}"


def _date(v, default):
    try:
        return date.fromisoformat(str(v)[:10]) if v else default
    except ValueError:
        return default


def _bus(value):
    if not value:
        return None
    q = select(Bus).where(or_(Bus.name.ilike(str(value)), Bus.registration_no.ilike(str(value))))
    if str(value).isdigit():
        q = select(Bus).where(or_(Bus.id == int(value), Bus.name.ilike(f"%{value}")))
    return db.session.scalars(q).first()


def _viewed():
    """The session picked in the top bar (default: current). Tools answer for it when no dates are given."""
    from .sessions import viewed_session
    return viewed_session()


def _session_start():
    sess = _viewed()
    if sess is not None:
        return sess.start_date
    t = today()
    return date(t.year if t.month >= 6 else t.year - 1, 6, 1)


def _session_end():
    sess = _viewed()
    return min(today(), sess.end_date) if sess is not None else today()


def _table(title, columns, rows, summary=None):
    return {"title": title, "columns": columns, "rows": rows[:MAX_ROWS], "row_count": len(rows),
            "truncated": len(rows) > MAX_ROWS, "summary": summary or {}}


# ---------------------------------------------------------------- staff tools

def t_collections(user, start_date=None, end_date=None, bus=None, mode=None):
    start, end = _date(start_date, _session_start()), _date(end_date, _session_end())
    q = select(Payment).join(Student).where(Payment.status == "active", Payment.paid_on >= start, Payment.paid_on <= end)
    b = _bus(bus)
    if bus and b is None:
        return {"error": f"No bus called {bus}"}
    if b:
        q = q.where(Student.bus_id == b.id)
    if mode:
        q = q.where(Payment.mode == mode)
    by = {}
    for p in db.session.scalars(q):
        key = (p.mode_label, p.student.bus.name if p.student.bus else "-")
        cnt, tot = by.get(key, (0, ZERO))
        by[key] = (cnt + 1, tot + p.amount)
    rows = [[m, bname, c, _m(t)] for (m, bname), (c, t) in sorted(by.items())]
    total = sum((t for _, t in by.values()), ZERO)
    by_mode = {}
    for (m, _), (_, t) in by.items():
        by_mode[m] = by_mode.get(m, ZERO) + t
    return _table(f"Collections {start} to {end}" + (f", {b.name}" if b else ""), ["Mode", "Bus", "Receipts", "Amount"],
                  rows, {"total": _m(total), "by_mode": {k: _m(v) for k, v in by_mode.items()},
                         "receipts": sum(c for c, _ in by.values())})


def t_expenses(user, start_date=None, end_date=None, category=None, bus=None):
    start, end = _date(start_date, _session_start()), _date(end_date, _session_end())
    q = select(Expense).where(Expense.status == "approved", Expense.expense_date >= start, Expense.expense_date <= end)
    if category:
        q = q.join(ExpenseCategory).where(ExpenseCategory.name.ilike(f"%{category}%"))
    b = _bus(bus)
    if bus and b is None:
        return {"error": f"No bus called {bus}"}
    if b:
        q = q.where(Expense.bus_id == b.id)
    by = {}
    for e in db.session.scalars(q):
        key = (e.category.name, e.bus.name if e.bus else "General", e.expense_date.strftime("%Y-%m"))
        by[key] = by.get(key, ZERO) + e.amount
    rows = [[c, bn, m, _m(v)] for (c, bn, m), v in sorted(by.items(), key=lambda x: (x[0][2], x[0][0]))]
    by_cat = {}
    for (c, _, _), v in by.items():
        by_cat[c] = by_cat.get(c, ZERO) + v
    return _table(f"Approved expenses {start} to {end}", ["Category", "Bus", "Month", "Amount"], rows,
                  {"total": _m(sum(by.values(), ZERO)), "by_category": {k: _m(v) for k, v in by_cat.items()}})


def t_unpaid_students(user, bus=None):
    sess = _viewed()
    if sess is not None and not sess.is_current:
        return _unpaid_in_session(sess, bus)
    q = select(Student).where(Student.status == "active")
    b = _bus(bus)
    if bus and b is None:
        return {"error": f"No bus called {bus}"}
    if b:
        q = q.where(Student.bus_id == b.id)
    rows = []
    total = ZERO
    for s in db.session.scalars(q.order_by(Student.name)):
        bal = student_balance(s)
        if bal.net_due > 0:
            months = [r.label for r in fee_ledger(s) if r.status in ("due", "partial")]
            rows.append([s.name, s.bus.name if s.bus else "-", s.class_division, s.parent_phone or "no phone",
                         _m(bal.net_due), ", ".join(months)])
            total += bal.net_due
    rows.sort(key=lambda r: -Decimal(r[4]))
    return _table(f"Students with fees due as of {today():%d %b %Y}" + (f", {b.name}" if b else ""),
                  ["Student", "Bus", "Class", "Parent phone", "Due today", "Months"], rows,
                  {"students": len(rows), "total_due": _m(total)})


def _unpaid_in_session(sess, bus=None):
    """A past or upcoming session (picked in the top bar): what was left unpaid in it and what was brought
    forward to the next session."""
    from ..models import StudentEnrolment
    from .fees import balances_for
    q = select(Student).join(StudentEnrolment, (StudentEnrolment.student_id == Student.id)
                             & (StudentEnrolment.session_id == sess.id))
    b = _bus(bus)
    if bus and b is None:
        return {"error": f"No bus called {bus}"}
    if b:
        q = q.where(StudentEnrolment.bus_id == b.id)
    students = db.session.scalars(q.order_by(Student.name)).all()
    bals = balances_for(students, session=sess)
    rows, unpaid, carried = [], ZERO, ZERO
    for s in students:
        bal = bals[s.id]
        if bal.net_due > 0 or bal.carried > 0:
            rows.append([s.name, s.bus.name if s.bus else "-", _m(bal.net_due), _m(bal.carried)])
            unpaid += bal.net_due
            carried += bal.carried
    return _table(f"Session {sess.label}: unpaid and brought forward" + (f", {b.name}" if b else ""),
                  ["Student", "Bus", "Unpaid", "Brought forward to next session"], rows,
                  {"session": sess.label, "students": len(rows), "total_unpaid": _m(unpaid),
                   "total_brought_forward": _m(carried)})


def t_student_history(user, name):
    students = db.session.scalars(select(Student).where(Student.name.ilike(f"%{name}%")).limit(5)).all()
    if not students:
        return {"error": f"No student matching {name}"}
    if len(students) > 1:
        return _table("Several students match; ask which one", ["Student", "Bus"],
                      [[s.name, s.bus.name if s.bus else "-"] for s in students])
    s = students[0]
    pays = db.session.scalars(select(Payment).where(Payment.student_id == s.id).order_by(Payment.paid_on)).all()
    bal = student_balance(s)
    rows = [[p.receipt_no, p.paid_on.isoformat(), p.mode_label, _m(p.amount), p.status] for p in pays]
    return _table(f"Payments of {s.name}", ["Receipt", "Date", "Mode", "Amount", "Status"], rows,
                  {"student": s.name, "total_paid": _m(sum((p.amount for p in pays if p.status == "active"), ZERO)),
                   "due_today": _m(bal.net_due), "upcoming": _m(bal.upcoming)})


def t_mileage(user, bus=None, start_date=None, end_date=None):
    from .fuel import bus_mileage
    start, end = _date(start_date, _session_start()), _date(end_date, today())
    buses = [_bus(bus)] if bus else db.session.scalars(select(Bus).where(Bus.active.is_(True))).all()
    if bus and buses[0] is None:
        return {"error": f"No bus called {bus}"}
    rows = []
    for b in buses:
        r = bus_mileage(b, start, end)
        t = r.totals
        rows.append([b.name, str(t["kmpl"] or "-"), f"{t['litres']:.2f}", _m(t["spend"]), len(r.rows)])
    return _table(f"Mileage (full tank to full tank) {start} to {end}", ["Bus", "km per litre", "Litres", "Fuel spend",
                                                                          "Fills"], rows)


def t_fuel_spend_ranking(user, start_date=None, end_date=None):
    start, end = _date(start_date, _session_start()), _date(end_date, today())
    rows = []
    for b in db.session.scalars(select(Bus)):
        es = db.session.scalars(select(FuelEntry).where(FuelEntry.bus_id == b.id, FuelEntry.status == "approved",
                                                        FuelEntry.fill_date >= start, FuelEntry.fill_date <= end)).all()
        spend = sum((e.amount or ZERO for e in es), ZERO)
        litres = sum((e.litres or ZERO for e in es), Decimal(0))
        rows.append([b.name, _m(spend), f"{litres:.2f}", len(es)])
    rows.sort(key=lambda r: -Decimal(r[1]))
    return _table(f"Fuel spend by bus {start} to {end} (highest first)", ["Bus", "Fuel spend", "Litres", "Fills"], rows,
                  {"total": _m(sum((Decimal(r[1]) for r in rows), ZERO))})


def t_income_vs_expenditure(user, month=None):
    from .accounts import summary
    m = parse_month(month) or month_start(today())
    end = date(m.year + (m.month == 12), m.month % 12 + 1, 1) - timedelta(days=1)
    s = summary(m, end)
    receivable = sum((b.net_due for b in balances_for(db.session.scalars(select(Student)).all()).values()), ZERO)
    return _table(f"Income vs expenditure {m:%B %Y}", ["Income received", "Expenses", "Net surplus / (deficit)"],
                  [[_m(s["income"]), _m(s["expenses"]), _m(s["net"])]],
                  {"income": _m(s["income"]), "expenses": _m(s["expenses"]), "net": _m(s["net"]),
                   "receivables_not_income": _m(receivable)})


def t_pending_submissions(user):
    rows = []
    for s in db.session.scalars(select(PaymentSubmission).where(PaymentSubmission.status == "pending")):
        rows.append(["fee", s.id, s.student.name, s.driver_user.name, _m(s.amount), s.paid_on.isoformat()])
    for f in db.session.scalars(select(FuelEntry).where(FuelEntry.status == "pending")):
        rows.append(["fuel", f.id, f.bus.name, f.submitted_by.name if f.submitted_by else "-", _m(f.amount or 0),
                     f.fill_date.isoformat() if f.fill_date else "-"])
    for e in db.session.scalars(select(Expense).where(Expense.status == "pending")):
        rows.append(["bill", e.id, e.category.name, e.submitted_by.name if e.submitted_by else "-", _m(e.amount),
                     e.expense_date.isoformat()])
    return _table("Pending approvals", ["Type", "Id", "Student / bus / category", "Submitted by", "Amount", "Date"], rows,
                  {"count": len(rows)})


def t_held_credit_cases(user):
    from .heldcredit import cases
    cs = cases()
    rows = [[c.student.name, c.session.label, len(c.held_payments), _m(c.held), len(c.likely_duplicates)] for c in cs]
    return _table("Held credit cases", ["Student", "Session", "Payments", "Held", "Likely duplicates"], rows,
                  {"total_held": _m(sum((c.held for c in cs), ZERO)), "cases": len(cs)})


def t_propose_action(user, kind, submission_id=None, bus=None, template="fee_reminder", amount=None, reason=None):
    """Creates a PROPOSAL only. Never executes anything."""
    if not can(user, "ai.act"):
        return {"error": "Your role cannot request actions"}
    params, summary = {}, ""
    if kind in ("approve_submission", "reject_submission"):
        sub = db.session.get(PaymentSubmission, int(submission_id or 0))
        if sub is None or sub.status != "pending":
            return {"error": f"No pending fee submission #{submission_id}"}
        params = {"submission_id": sub.id, "amount": _m(amount or sub.amount), "reason": reason or ""}
        verb = "Approve" if kind == "approve_submission" else "Reject"
        summary = f"{verb} fee submission #{sub.id}: {sub.student.name}, Rs {params['amount']} by {sub.mode_label}"
    elif kind == "send_reminders":
        b = _bus(bus) if bus else None
        if bus and b is None:
            return {"error": f"No bus called {bus}"}
        params = {"bus_id": b.id if b else None, "template": template if template in ("fee_reminder", "outstanding") else "fee_reminder"}
        n = t_unpaid_students(user, bus)["row_count"]
        summary = "Send WhatsApp fee reminders to parents with dues" + (f" on {b.name}" if b else " on all buses") + f" ({n} students)"
    else:
        return {"error": "Unknown action"}
    return {"proposed": {"kind": kind, "params": params, "summary": summary}}


# ---------------------------------------------------------------- driver tools (scoped to their buses)

def t_my_students(user, due_only=False):
    from .scope import driver_students_query
    rows = []
    for s in db.session.scalars(driver_students_query(user).where(Student.status == "active").order_by(Student.name)):
        bal = student_balance(s)
        if due_only and bal.net_due <= 0:
            continue
        rows.append([s.name, s.pickup_stop.name if s.pickup_stop else "-", s.parent_phone or "no phone", _m(bal.net_due)])
    return _table("Students on my bus", ["Student", "Stop", "Parent phone", "Fees due today"], rows,
                  {"students": len(rows), "total_due": _m(sum((Decimal(r[3]) for r in rows), ZERO))})


def t_my_submissions(user):
    rows = []
    for s in db.session.scalars(select(PaymentSubmission).where(PaymentSubmission.driver_user_id == user.id)
                                .order_by(PaymentSubmission.created_at.desc()).limit(30)):
        rows.append(["fee", s.student.name, _m(s.amount), s.status, s.reject_reason or (s.payment.receipt_no if s.payment else "")])
    for f in db.session.scalars(select(FuelEntry).where(FuelEntry.submitted_by_id == user.id, FuelEntry.status != "draft")
                                .order_by(FuelEntry.created_at.desc()).limit(15)):
        rows.append(["fuel", f.bus.name, _m(f.amount or 0), f.status, f.reject_reason or ""])
    return _table("My submissions", ["Type", "For", "Amount", "Status", "Receipt / reason"], rows)


_DATE = {"type": "string", "description": "YYYY-MM-DD (optional)"}
_BUS = {"type": "string", "description": "Bus name, e.g. 'Bus 1' (optional)"}

TOOLS = {
    "collections": (t_collections, "staff", "Fees received (active receipts) by mode and bus in a date range, with totals.",
                    {"start_date": _DATE, "end_date": _DATE, "bus": _BUS,
                     "mode": {"type": "string", "description": "cash, upi, bank_transfer, cheque (optional)"}}),
    "expenses": (t_expenses, "staff", "Approved expenses by category, bus and month in a date range, with totals.",
                 {"start_date": _DATE, "end_date": _DATE, "bus": _BUS,
                  "category": {"type": "string", "description": "e.g. Diesel, Tyres (optional)"}}),
    "unpaid_students": (t_unpaid_students, "staff", "Students with fees due as of today (never future months), optionally for one bus.",
                        {"bus": _BUS}),
    "student_history": (t_student_history, "staff", "One student's payments, total paid and dues as of today.",
                        {"name": {"type": "string", "description": "Student name or part of it"}}),
    "mileage": (t_mileage, "staff", "Fuel mileage (km per litre, full tank to full tank) and fuel spend per bus.",
                {"bus": _BUS, "start_date": _DATE, "end_date": _DATE}),
    "fuel_spend_ranking": (t_fuel_spend_ranking, "staff", "Buses ranked by fuel spend in a date range.",
                           {"start_date": _DATE, "end_date": _DATE}),
    "income_vs_expenditure": (t_income_vs_expenditure, "staff", "Income received, expenses and net surplus for a month; receivables separately.",
                              {"month": {"type": "string", "description": "YYYY-MM (optional, default this month)"}}),
    "pending_submissions": (t_pending_submissions, "staff", "Driver fee, fuel and bill submissions waiting for approval.", {}),
    "held_credit_cases": (t_held_credit_cases, "staff", "Held credit (over-payments) cases waiting for the owner's decision.", {}),
    "propose_action": (t_propose_action, "act", "Propose (not perform) an action for an admin to confirm: approve_submission or "
                       "reject_submission (needs submission_id), or send_reminders (optional bus).",
                       {"kind": {"type": "string", "enum": ["approve_submission", "reject_submission", "send_reminders"]},
                        "submission_id": {"type": "integer"}, "bus": _BUS,
                        "template": {"type": "string", "enum": ["fee_reminder", "outstanding"]},
                        "amount": {"type": "number"}, "reason": {"type": "string"}}),
    "my_students": (t_my_students, "driver", "Students on the driver's own bus with fees due today.",
                    {"due_only": {"type": "boolean", "description": "Only students who owe money"}}),
    "my_pending_fees": (lambda user: t_my_students(user, True), "driver", "Students on my bus who owe fees as of today.", {}),
    "my_submissions": (t_my_submissions, "driver", "Status of my fee and fuel submissions.", {}),
}


def allowed_tools(user) -> list[str]:
    if user.role == "driver":
        return [n for n, t in TOOLS.items() if t[1] == "driver"] if can(user, "ai.driver") else []
    if not can(user, "ai.use"):
        return []
    names = [n for n, t in TOOLS.items() if t[1] == "staff"]
    if can(user, "ai.act"):
        names.append("propose_action")
    return names


def tool_specs(user):
    return [{"name": n, "description": TOOLS[n][2],
             "input_schema": {"type": "object", "properties": TOOLS[n][3]}} for n in allowed_tools(user)]


def execute(user, name, args) -> dict:
    """Server-side gate: a tool outside the user's role set is refused, whatever the model asked for."""
    if name not in allowed_tools(user):
        return {"error": f"Tool {name} is not available to you"}
    fn = TOOLS[name][0]
    try:
        return fn(user, **{k: v for k, v in (args or {}).items() if k in TOOLS[name][3]})
    except Exception as exc:  # noqa: BLE001 - reported to the model as a tool error
        db.session.rollback()
        return {"error": f"{exc.__class__.__name__}: {exc}"}


# ---------------------------------------------------------------- grounding

MONEY_RE = re.compile(r"(?:Rs\.?|₹|INR)\s*([0-9][0-9,]*(?:\.[0-9]+)?)", re.IGNORECASE)


def _numbers(obj, out):
    if isinstance(obj, dict):
        for v in obj.values():
            _numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _numbers(v, out)
    elif isinstance(obj, (int, float, Decimal)) and not isinstance(obj, bool):
        out.add(Decimal(str(obj)).quantize(Decimal("0.01")))
    elif isinstance(obj, str):
        for m in re.findall(r"-?[0-9][0-9,]*(?:\.[0-9]+)?", obj):
            try:
                out.add(Decimal(m.replace(",", "")).quantize(Decimal("0.01")))
            except InvalidOperation:
                pass
    return out


def ungrounded_figures(answer: str, results: list) -> list[str]:
    known = set()
    for r in results:
        _numbers(r, known)
    known |= {-k for k in known}
    bad = []
    for m in MONEY_RE.finditer(answer or ""):
        try:
            v = Decimal(m.group(1).replace(",", "")).quantize(Decimal("0.01"))
        except InvalidOperation:
            continue
        if v not in known:
            bad.append(m.group(0))
    return bad


# ---------------------------------------------------------------- client + loop

_client_factory = None


def set_client_factory(factory):
    """Tests inject a fake Anthropic client; no real API calls."""
    global _client_factory
    _client_factory = factory


def configured() -> bool:
    return bool(_client_factory or os.environ.get("ANTHROPIC_API_KEY"))


def _client():
    if _client_factory:
        return _client_factory()
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise NotConfigured("not set up")
    import anthropic
    return anthropic.Anthropic(api_key=key, timeout=60.0, max_retries=2)


def _add_usage(total: dict, u) -> None:
    total["calls"] += 1
    if u is None:
        return
    total["input"] += getattr(u, "input_tokens", 0) or 0
    total["output"] += getattr(u, "output_tokens", 0) or 0
    total["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
    total["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0


def month_usage(start: date, end: date) -> dict:
    """Questions asked and estimated API cost (US$) between two dates, from ai_audit."""
    rows = db.session.execute(select(AiAudit.model, AiAudit.input_tokens, AiAudit.output_tokens,
                                     AiAudit.cache_read_tokens, AiAudit.cache_write_tokens)
                              .where(AiAudit.created_at >= start, AiAudit.created_at < end + timedelta(days=1),
                                     AiAudit.status != "not_configured")).all()
    return {"questions": len(rows), "usd": sum(cost_usd(*r) for r in rows),
            "tokens": sum((r[1] or 0) + (r[2] or 0) + (r[3] or 0) + (r[4] or 0) for r in rows)}


@dataclass
class Result:
    answer: str
    status: str
    tables: list = field(default_factory=list)
    actions: list = field(default_factory=list)
    audit: AiAudit | None = None


def ask(user, question: str) -> Result:
    question = (question or "").strip()[:2000]
    model = current_app.config.get("AI_MODEL", DEFAULT_MODEL)
    entry = AiAudit(user_id=user.id, role=user.role, question=question, model=model)
    db.session.add(entry)
    if not allowed_tools(user):
        entry.status, entry.answer = "error", _("Not available for this role")
        db.session.flush()
        return Result(entry.answer, "error", audit=entry)
    if not configured():
        entry.status = "not_configured"
        entry.answer = "The assistant is not set up yet (no ANTHROPIC_API_KEY on the server)."
        db.session.flush()
        return Result(entry.answer, "not_configured", audit=entry)
    import anthropic
    client = _client()
    messages = [{"role": "user", "content": question}]
    calls, results, tables, proposals = [], [], [], []
    text, status = "", "ok"
    # Prompt caching: tools + SYSTEM are identical across questions (breakpoint on SYSTEM); the dated
    # context follows it, and the top-level breakpoint caches the growing conversation between rounds.
    system = [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}},
              {"type": "text", "text": CONTEXT.format(today=today().strftime("%d %B %Y"), role=user.role,
                                                      language=LANGUAGE_NOTE.get(i18n_current(), ""))
               + _session_note(user)}]
    tools = tool_specs(user)
    usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "calls": 0}
    try:
        for _round in range(MAX_ROUNDS):
            resp = client.beta.messages.create(
                model=model, max_tokens=4096, system=system, tools=tools, messages=messages,
                cache_control={"type": "ephemeral"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
            _add_usage(usage, getattr(resp, "usage", None))
            if resp.stop_reason == "refusal":
                text, status = "I can't help with that request.", "error"
                break
            messages.append({"role": "assistant", "content": resp.content})  # passed back unchanged
            uses = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
                break
            tool_results = []
            for b in uses:
                out = execute(user, b.name, b.input or {})
                rows = out.get("row_count", len(out.get("rows", []))) if isinstance(out, dict) else 0
                calls.append({"name": b.name, "args": b.input or {}, "rows": rows, "error": out.get("error")})
                if "proposed" in out:
                    proposals.append(out["proposed"])
                elif "rows" in out:
                    tables.append({"tool": b.name, **out})
                results.append(out)
                tool_results.append({"type": "tool_result", "tool_use_id": b.id,
                                     "content": json.dumps(out, default=str), "is_error": "error" in out})
            messages.append({"role": "user", "content": tool_results})
        else:
            text, status = _("That needed too many steps; please ask something more specific."), "error"
    except anthropic.APIConnectionError:
        text, status = _("Could not reach the AI service. Try again in a moment."), "error"
    except anthropic.RateLimitError:
        text, status = _("The AI service is busy. Try again in a minute."), "error"
    except anthropic.APIStatusError as exc:
        text, status = _("The AI service returned an error (%(code)s).", code=exc.status_code), "error"
    if status == "ok":
        bad = ungrounded_figures(text, results)
        if bad:
            entry.ungrounded = json.dumps(bad)
            status = "ungrounded"
            text = _("I couldn't match every amount in my answer to the data, so I'm not showing it. "
                     "The data I looked up is below.") if tables else _("I don't have that data.")
        elif not text:
            text = _("I don't have that data.")
    entry.tool_calls = json.dumps(calls, default=str)
    entry.answer, entry.status = text, status
    entry.api_calls, entry.input_tokens, entry.output_tokens = usage["calls"], usage["input"], usage["output"]
    entry.cache_read_tokens, entry.cache_write_tokens = usage["cache_read"], usage["cache_write"]
    db.session.flush()
    actions = []
    if status in ("ok", "ungrounded"):
        for p in proposals:
            a = AiAction(audit_id=entry.id, kind=p["kind"], params=json.dumps(p["params"]), summary=p["summary"][:255])
            db.session.add(a)
            actions.append(a)
        db.session.flush()
    return Result(text, status, tables, actions, entry)


def mark_confirmed(action_id: int, user, result: str):
    a = db.session.get(AiAction, action_id)
    if a is None or a.status != "proposed":
        return
    a.status, a.confirmed_by_id, a.confirmed_at, a.result = "confirmed", user.id, utcnow(), (result or "")[:255]
    audit.record("approve", a, f"AI-proposed action confirmed: {a.summary}"[:255], actor=user,
                 after={"kind": a.kind, "result": a.result})
