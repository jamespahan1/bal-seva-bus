"""Expenses (approve/reverse/correct, bus documents), accounts derived from postings,
transfers, reconciliation, P&L excluding outstanding fees, reports, RBAC."""
import io
from datetime import date

import pytest
from PIL import Image

from balseva.models import AppSetting, Expense, JournalEntry, JournalLine
from balseva.money import D
from balseva.services import accounts as acc
from balseva.services import expenses as exp
from balseva.services import ledger
from balseva.services.fees import student_balance
from balseva.services.payments import record_payment, reverse_payment

from .conftest import login

NOV = date(2026, 11, 10)


def cat(name):
    return next(c for c in exp.categories() if c.name == name)


def admin_expense(world, amount, category="Maintenance", bus=None, paid_from="cash", **extra):
    form = {"expense_date": "2026-11-05", "amount": str(amount), "category_id": str(cat(category).id),
            "bus_id": str((bus or world["bus1"]).id), "paid_from": paid_from, **extra}
    return exp.create_by_admin(world["users"]["admin"], form)


def bal(code, world, as_of=date(2027, 5, 31)):  # session end: reversals are dated with the real clock
    return ledger.balance(ledger.account(code), world["session"], as_of)


def test_balances_are_derived_from_postings(world, db):
    a = world["a"]
    record_payment(a, 1200, "cash", paid_on=NOV)
    record_payment(a, 2400, "upi", reference="U1", paid_on=NOV)
    record_payment(a, 1000, "cheque", reference="000123", paid_on=NOV)
    # Owner decision: UPI lands in the director's personal account.
    assert (bal("cash", world), bal("director", world), bal("bank", world)) == (D(1200), D(2400), D(1000))
    admin_expense(world, 500)
    assert bal("cash", world) == D(700)
    acc.make_transfer(world["users"]["admin"], "cash", "bank", 600, NOV, "deposit slip 9")
    assert (bal("cash", world), bal("bank", world)) == (D(100), D(1600))
    acc.make_transfer(world["users"]["admin"], "director", "owner", 400, NOV, "drawings")
    assert bal("director", world) == D(2000)
    acc.make_transfer(world["users"]["admin"], "cash", "director", 50, NOV, "cash handed to director")
    assert (bal("cash", world), bal("director", world)) == (D(50), D(2050))
    assert ledger.journal_is_balanced()
    # Opening balance changes the starting point, never the postings.
    acc.set_opening(ledger.account("cash"), world["session"], 5000, world["users"]["admin"])
    assert bal("cash", world) == D(5050)
    # A reversed payment takes the money back out.
    p = db.session.scalar(db.select(JournalEntry).where(JournalEntry.kind == "fee")).payment
    reverse_payment(p, "bounced", world["users"]["admin"])
    assert bal("cash", world) == D(3850)
    kinds = sorted(k for (k,) in db.session.execute(db.select(JournalEntry.kind)))
    assert kinds.count("fee") == 3 and kinds.count("fee_reversal") == 1 and kinds.count("transfer") == 3


def test_mode_account_mapping_is_configurable(world, db):
    ledger.mode("upi").account_code = "bank"
    record_payment(world["a"], 1200, "upi", reference="U9", paid_on=NOV)
    assert bal("bank", world) == D(1200) and bal("director", world) == 0


def test_posting_is_idempotent(world, db):
    record_payment(world["a"], 1200, "cash", paid_on=NOV)
    admin_expense(world, 300)
    n = db.session.scalar(db.select(db.func.count(JournalEntry.id)))
    assert ledger.post_all_missing() == 0
    assert db.session.scalar(db.select(db.func.count(JournalEntry.id))) == n


def test_driver_expense_flow_and_reversal(world, db, client):
    login(client, "driver1")
    buf = io.BytesIO()
    Image.new("RGB", (300, 300)).save(buf, "PNG")
    buf.seek(0)
    r = client.post("/driver/expenses/new", data={"bus_id": str(world["bus1"].id), "category_id": str(cat("Tyres").id),
                                                  "amount": "8000", "expense_date": "2026-11-08", "vendor": "Tyre shop",
                                                  "bill_photo": (buf, "bill.png")}, content_type="multipart/form-data")
    assert r.status_code == 302
    e = db.session.scalar(db.select(Expense))
    assert e.status == "pending" and e.source == "driver" and e.bill_file_id and e.paid_from_account_id is None
    assert bal("cash", world) == 0  # nothing posted while pending
    login(client, "office")
    client.post(f"/expenses/{e.id}", data={"action": "approve", "expense_date": "2026-11-08", "amount": "7800",
                                           "category_id": str(cat("Tyres").id), "bus_id": str(world["bus1"].id),
                                           "paid_from": "cash"})
    db.session.expire_all()
    e = db.session.get(Expense, e.id)
    assert e.status == "approved" and e.amount == D(7800) and bal("cash", world) == D(-7800)
    client.post(f"/expenses/{e.id}", data={"action": "reverse", "reason": ""})
    db.session.expire_all()
    assert db.session.get(Expense, e.id).status == "approved"
    client.post(f"/expenses/{e.id}", data={"action": "reverse", "reason": "Entered twice"})
    db.session.expire_all()
    e = db.session.get(Expense, e.id)
    assert e.status == "reversed" and e.reversal_reason == "Entered twice" and bal("cash", world) == 0
    assert db.session.scalar(db.select(db.func.count(Expense.id))) == 1  # never deleted


def test_reject_and_correct(world, db):
    admin = world["users"]["admin"]
    e = admin_expense(world, 1000, "Servicing")
    new = exp.correct(e, admin, {"amount": "1100"}, "wrong amount")
    assert e.status == "reversed" and new.status == "approved" and new.corrects_expense_id == e.id
    assert new.amount == D(1100) and bal("cash", world) == D(-1100)
    pending = Expense(expense_date=NOV, category_id=cat("Batteries").id, amount=D(500), status="pending")
    db.session.add(pending)
    db.session.flush()
    with pytest.raises(exp.ExpenseError):
        exp.reject(pending, admin, "")
    exp.reject(pending, admin, "No bill")
    assert pending.status == "rejected"
    with pytest.raises(exp.ExpenseError):
        exp.reverse(pending, admin, "x")


def test_insurance_expense_renews_hub_document(world, db):
    from balseva.services import documents
    admin_expense(world, 25000, "Insurance", document_no="POL-100", document_expiry="2026-12-01")
    first = documents.current_of(world["bus1"].id, "insurance")
    assert first.expiry_date == date(2026, 12, 1) and first.number == "POL-100" and first.source == "expense"
    e = admin_expense(world, 25000, "Insurance", document_no="POL-123", document_expiry="2027-11-01")
    doc = documents.current_of(world["bus1"].id, "insurance")
    assert doc.expiry_date == date(2027, 11, 1) and doc.number == "POL-123" and doc.expense_id == e.id
    assert [p.id for p in documents.history(doc)] == [first.id]  # the old one is a previous version
    from balseva.models import AuditLog
    assert db.session.scalar(db.select(AuditLog).where(AuditLog.entity_type == "vehicle_documents",
                                                       AuditLog.summary.like("%insurance renewed%")))


def test_net_surplus_excludes_outstanding_fees(world, db):
    a, b = world["a"], world["b"]
    record_payment(a, 1200, "cash", paid_on=NOV)  # a still owes 6000, b owes 9000
    admin_expense(world, 2000, "Diesel/Petrol", bus=world["bus2"])
    admin_expense(world, 300, "Maintenance")
    s = acc.summary(date(2026, 6, 1), date(2026, 11, 30))
    assert (s["income"], s["expenses"], s["net"]) == (D(1200), D(2300), D(-1100))
    assert student_balance(a).net_due + student_balance(b).net_due == D(6000 + 9000)
    pnl = acc.bus_pnl(date(2026, 6, 1), date(2026, 11, 30))
    rows = {r[0]: r for r in pnl.rows}
    assert rows["Bus A"][1:6] == [D(1200), D(0), D(300), D(300), D(900)]
    assert rows["Bus B"][1:6] == [D(0), D(2000), D(0), D(2000), D(-2000)]
    assert rows["Bus A"][6] == D(6000) and rows["Bus B"][6] == D(9000)  # receivables shown, not income
    assert pnl.totals[5] == D(-1100)
    monthly = acc.monthly_income_vs_expense(world["session"])
    assert monthly.totals == ["Total", D(1200), D(2300), D(-1100)]


def test_cash_flow_and_collections_by_mode(world, db):
    record_payment(world["a"], 1200, "cash", paid_on=date(2026, 10, 3))
    record_payment(world["a"], 1200, "upi", reference="u", paid_on=NOV)
    admin_expense(world, 200)
    acc.make_transfer(world["users"]["admin"], "cash", "bank", 500, NOV)
    t = acc.cash_flow_table(world["session"], date(2026, 11, 1), date(2026, 11, 30))
    rows = {r[0].rstrip(" *"): r for r in t.rows}
    assert rows["Cash"][1:] == [D(1200), D(0), D(700), D(500)]  # opening from October, spent = expense + deposit
    assert rows["Bank"][1:] == [D(0), D(500), D(0), D(500)]
    assert rows["Director account"][1:] == [D(0), D(1200), D(0), D(1200)]
    assert any("not entered" in n for n in t.notes)
    modes = acc.collections_by_mode(date(2026, 6, 1), date(2026, 11, 30))
    assert modes == {"cash": D(1200), "upi": D(1200)}


def test_reconciliation_records_difference(world, db, client):
    record_payment(world["a"], 1200, "cash", paid_on=NOV)
    db.session.commit()
    login(client, "office")
    client.post("/accounts/reconcile", data={"account": "cash", "as_of": "2026-11-15", "counted": "1150",
                                             "note": "counted in office"})
    from balseva.models import Reconciliation
    r = db.session.scalar(db.select(Reconciliation))
    assert (r.system_balance, r.counted_amount, r.difference) == (D(1200), D(1150), D(-50))
    assert bal("cash", world) == D(1200)  # recording a count never changes the books


def test_reports_render_and_export(world, db, client):
    record_payment(world["a"], 1200, "cash", paid_on=NOV)
    admin_expense(world, 300)
    db.session.commit()
    login(client, "accounts")
    for name in ("income", "expenses", "cashflow", "monthly", "buspnl", "yearly", "modes"):
        assert client.get(f"/accounts/reports/{name}").status_code == 200, name
        x = client.get(f"/accounts/reports/{name}.xlsx")
        assert x.status_code == 200 and x.data[:2] == b"PK", name
        p = client.get(f"/accounts/reports/{name}.pdf")
        assert p.status_code == 200 and p.data[:4] == b"%PDF", name
    assert client.get("/fuel/mileage.xlsx").data[:2] == b"PK"
    assert client.get("/fuel/mileage.pdf").data[:4] == b"%PDF"
    # Read-only for the accountant.
    assert client.post("/accounts/transfer", data={"from": "cash", "to": "bank", "amount": "1"}).status_code == 403
    assert client.post("/accounts/opening", data={"opening_cash": "1"}).status_code == 403
    assert client.get("/expenses/new").status_code == 403


def test_drivers_cannot_see_accounts_or_other_buses_expenses(world, db, client):
    admin_expense(world, 999, bus=world["bus2"], vendor="Secret garage")
    db.session.commit()
    login(client, "driver1")
    for url in ("/accounts/", "/accounts/reports/buspnl", "/accounts/reports/income.xlsx", "/expenses/",
                "/expenses/1", "/fuel/", "/fuel/mileage", "/files/1"):
        assert client.get(url).status_code == 403, url
    assert "Secret garage" not in client.get("/driver/expenses").get_data(as_text=True)
    r = client.post("/driver/expenses/new", data={"bus_id": str(world["bus2"].id), "category_id": str(cat("Tyres").id),
                                                  "amount": "1", "expense_date": "2026-11-08"})
    assert r.status_code == 403
