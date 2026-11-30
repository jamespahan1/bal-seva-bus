"""Legacy importer on a SYNTHETIC transfer file (fake names), mirroring the old export format."""
import csv
from datetime import date

import pytest
from argon2 import PasswordHasher

from balseva.extensions import db as _db
from balseva.legacy import formulas as old
from balseva.legacy.importer import VerificationFailed, import_legacy, verify
from balseva.models import (AcademicSession, FeeCharge, Payment, Student, StudentEnrolment, User)
from balseva.money import D
from balseva.security import verify_password
from balseva.services.fees import student_balance, sync_all

COLUMNS = ["RecordType", "Session", "CurrentSession", "Id", "ParentId", "Name", "Class", "CardNumber", "Bus", "Stop",
           "TripType", "JoiningMonth", "PausedMonths", "BillingEndMonth", "DriverName", "DriverPhone",
           "AssignedBuses", "MonthlyFee", "Left", "OpeningBalance", "PaymentKey", "StudentKey", "ChargeMonth",
           "Amount", "Discount", "Mode", "PaymentNote", "Date", "CollectedByUserId", "CollectedByName", "OwnerName",
           "DeletedAt", "DeletedByUserId", "DeletedByName", "DeleteReason", "FollowUpStatus", "PromiseDate",
           "RecordedByUserId", "RecordedByName", "CreatedAt", "Phone", "Note", "Vehicle", "Title", "ExpenseDate",
           "OdometerReading", "Liters", "OriginalFile", "StoredFile", "ExpiryDate", "UploadedAt", "UserId",
           "DisplayName", "PasswordHash", "Active"]
S25, S26 = "2025-2026", "2026-2027"
LEGACY_HASH = PasswordHasher().hash("legacy-pass-123")


def student(session, sid, name, bus, stop, fee, join="June", end="", paused="", left=False, ob=0):
    return dict(RecordType="STUDENT", Session=session, Id=sid, Name=name, Bus=bus, Stop=stop, TripType="Pickup - Drop",
                JoiningMonth=join, BillingEndMonth=end, PausedMonths=paused, MonthlyFee=str(fee),
                Left="TRUE" if left else "FALSE", OpeningBalance=str(ob))


_keys = iter(range(1, 10_000))


def pay(session, name, bus, stop, month, amount, date_, discount=0, mode="Cash", note="", deleted=False):
    row = dict(RecordType="DELETED_PAYMENT" if deleted else "PAYMENT", Session=session, Name=name,
               PaymentKey=f"payment-{next(_keys)}", StudentKey=f"{name}|{bus}|{stop}", ChargeMonth=month,
               Amount=str(amount), Discount=str(discount), Mode=mode, PaymentNote=note, Date=date_,
               CollectedByUserId="olduser", CollectedByName="Old Office")
    if deleted:
        row.update(DeletedAt="2026-10-01T10:00:00", DeletedByName="Old Office", DeleteReason="entered twice")
    return row


def build_rows(neha_ob=3200):
    M = old.MONTHS
    rows = [dict(RecordType="CURRENT_SESSION", CurrentSession=S26),
            dict(RecordType="BUS", Session=S25, Name="Bus X", DriverName="Drv Fake", DriverPhone="9811111111"),
            dict(RecordType="BUS", Session=S25, Name="Bus Y", DriverName="Drv Two"),
            dict(RecordType="BUS", Session=S26, Name="Bus X", DriverName="Drv Fake", DriverPhone="9811111111"),
            dict(RecordType="STOP", Session=S25, Name="Stop P"), dict(RecordType="STOP", Session=S25, Name="Stop Q"),
            dict(RecordType="STOP", Session=S26, Name="Stop P"), dict(RecordType="STOP", Session=S26, Name="Stop Q"),
            dict(RecordType="USER", UserId="olduser", DisplayName="Old Office", PasswordHash=LEGACY_HASH, Active="TRUE"),
            dict(RecordType="DIESEL", Vehicle="Bus X", ExpenseDate="2026-04-01", Amount="1500", Liters="15")]
    # 2025-26
    rows += [student(S25, "s1", "Kiran Fake", "Bus X", "Stop P", 1000),
             student(S25, "s2", "Neha Fake", "Bus X", "Stop Q", 800),
             student(S25, "s3", "Om Fake", "Bus Y", "Stop P", 900, end="January", paused="October"),
             student(S25, "s4", "Pia Fake", "Bus Y", "Stop Q", 700, left=True)]
    for i, m in enumerate(M):  # Kiran pays everything, one month 100 too much
        rows.append(pay(S25, "Kiran Fake", "Bus X", "Stop P", m, 1100 if m == "July" else 1000,
                        f"2025-{6 + i:02d}-05" if i < 7 else f"2026-{i - 6:02d}-05", mode="UPI" if i % 2 else "Cash"))
    for i, m in enumerate(M[:7]):  # Neha pays June..December -> owes 4 x 800
        rows.append(pay(S25, "Neha Fake", "Bus X", "Stop Q", m, 800, f"2025-{6 + i:02d}-07"))
    for i, m in enumerate(M[:4]):  # Om pays June..September; chargeable Jun..Jan minus Oct -> owes 3 x 900
        rows.append(pay(S25, "Om Fake", "Bus Y", "Stop P", m, 900, f"2025-{6 + i:02d}-09"))
    rows += [pay(S25, "Pia Fake", "Bus Y", "Stop Q", "June", 700, "2025-06-10"),
             pay(S25, "Pia Fake", "Bus Y", "Stop Q", "July", 700, "2025-07-10")]
    # 2026-27 (Om is missing although he owes 2,700; Pia left with nothing owed)
    rows += [student(S26, "s1", "Kiran Fake", "Bus X", "Stop P", 1100),
             student(S26, "s2", "Neha Fake", "Bus X", "Stop Q", 900, ob=neha_ob),
             student(S26, "s5", "Ravi Fake", "Bus X", "Stop P", 1200, join="August"),
             student(S26, "s6", "Sara Fake", "Bus X", "Stop Q", 1000, left=True)]
    rows += [pay(S26, "Kiran Fake", "Bus X", "Stop P", m, 1100, f"2026-{6 + i:02d}-03") for i, m in enumerate(M[:3])]
    rows += [pay(S26, "Neha Fake", "Bus X", "Stop Q", "Previous Balance", 2000, "2026-06-04", discount=200),
             pay(S26, "Neha Fake", "Bus X", "Stop Q", "June", 900, "2026-06-04", mode="UPI"),
             pay(S26, "Neha Fake", "Bus X", "Stop Q", "December", 900, "2026-10-04", mode="UPI"),  # paid ahead
             pay(S26, "Ravi Fake", "Bus X", "Stop P", "August", 1100, "2026-08-02", discount=100, mode="Other",
                 note="cheque 000111"),
             pay(S26, "Sara Fake", "Bus X", "Stop Q", "June", 1000, "2026-06-06"),
             pay(S26, "Sara Fake", "Bus X", "Stop Q", "July", 1000, "2026-07-06"),
             pay(S26, "Kiran Fake", "Bus X", "Stop P", "September", 1100, "2026-09-03", deleted=True),
             pay(S26, "Ghost Fake", "Bus Y", "Stop P", "June", 500, "2026-06-20", deleted=True)]
    return rows


def write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in COLUMNS})
    return path


@pytest.fixture
def export(tmp_path):
    return write_csv(tmp_path / "bal_seva_transfer_test.csv", build_rows())


def count(model):
    return _db.session.scalar(_db.select(_db.func.count(model.id)))


def test_import_and_verify(app, db, export):
    run, rep = import_legacy(str(export))
    assert rep.ok, rep.failures
    text = rep.text()
    assert "[FAIL]" not in text
    assert "VERIFICATION" not in text  # CLI adds the banner
    assert count(Payment) == 11 + 7 + 4 + 2 + 3 + 6 + 2
    assert db.session.scalar(db.select(db.func.count(Payment.id)).where(Payment.status == "reversed")) == 2
    s25, s26 = (db.session.scalar(db.select(AcademicSession).where(AcademicSession.label == lab)) for lab in (S25, S26))
    assert s25.is_closed and not s25.is_current and s26.is_current and not s26.is_closed

    kiran, neha, om, pia, sara = (db.session.scalar(db.select(Student).where(Student.legacy_id == i))
                                  for i in ("s1", "s2", "s3", "s4", "s6"))
    # Kiran: over-settled July 2025 by 100 -> kept as held credit, not auto-applied.
    bk = student_balance(kiran)
    assert bk.held_credit == D(100) and bk.credit == 0
    assert bk.due == D(1100 * 3)  # Sep, Oct, Nov 2026 unpaid (the Sep payment was deleted)
    # Neha: previous balance 3200 - (2000 + 200 discount) = 1000 left; December paid ahead.
    bn = student_balance(neha)
    assert bn.previous_balance == D(1000)
    assert bn.due == D(1000 + 900 * 5)  # PB + July..November
    assert bn.upcoming == D(900 * 4)  # Jan..Apr (December was paid ahead)
    # Om was not carried by the old app: carried now for old dues only.
    enr = db.session.scalar(db.select(StudentEnrolment).where(StudentEnrolment.student_id == om.id,
                                                              StudentEnrolment.session_id == s26.id))
    assert enr.status == "left" and enr.left_month is None
    assert student_balance(om).due == D(2700) and student_balance(om).upcoming == 0
    # Pia (left in 2025-26, owes nothing) is not created in 2026-27.
    assert len(pia.enrolments) == 1
    # Sara left in 2026-27: left month inferred from her last payment, nothing invented.
    sara_enr = sara.enrolments[0]
    assert sara_enr.left_month == date(2026, 7, 1) and sara_enr.left_month_inferred
    assert student_balance(sara).due == 0
    # Old 2025-26 charges are closed by carry-forward; nothing is double counted.
    assert student_balance(neha).due == bn.due
    # Legacy receipt numbers per session, in date order.
    first = db.session.scalar(db.select(Payment).where(Payment.receipt_no == "BSL/2025-26/0001"))
    assert first.paid_on == date(2025, 6, 5)
    nos = [p.receipt_no for p in db.session.scalars(db.select(Payment).where(Payment.session_id == s26.id)
                                                    .order_by(Payment.paid_on, Payment.id))]
    assert nos == sorted(nos)
    # 'Other' with a note keeps the note as the reference.
    ravi = db.session.scalar(db.select(Payment).where(Payment.reference == "cheque 000111"))
    assert ravi.mode == "other" and ravi.discount == D(100)
    # Users: hash kept, no role, forced password change.
    u = db.session.scalar(db.select(User).where(User.legacy_user_id == "olduser"))
    assert u.role is None and u.must_change_password and verify_password(u.password_hash, "legacy-pass-123")
    # Deleted payment for a student absent from the export -> placeholder student, reversed payment.
    ghost = db.session.scalar(db.select(Student).where(Student.legacy_id.like("orphan-%")))
    assert ghost.status == "left" and not ghost.enrolments
    # Diesel is reported but not imported in this milestone.
    assert "[OK] DIESEL -: expected 1, got 1" in text and "[OK] diesel amount" in text
    assert "3 owing" not in text and "1 owing Rs 2,700" in text


def test_import_is_idempotent(app, db, export):
    import_legacy(str(export))
    counts = [count(m) for m in (Payment, Student, StudentEnrolment, FeeCharge, User)]
    run, rep = import_legacy(str(export))
    assert rep.ok and not run.created
    assert [count(m) for m in (Payment, Student, StudentEnrolment, FeeCharge, User)] == counts
    sync_all()  # the regular charge job changes nothing after an import
    db.session.commit()
    assert verify(str(export)).ok
    assert [count(m) for m in (Payment, Student, StudentEnrolment, FeeCharge, User)] == counts


def test_new_rows_in_a_later_export_are_added(app, db, tmp_path):
    rows = build_rows()
    path = write_csv(tmp_path / "a.csv", rows)
    import_legacy(str(path))
    before = count(Payment)
    rows.append(pay(S26, "Ravi Fake", "Bus X", "Stop P", "September", 1200, "2026-09-02"))
    import_legacy(str(write_csv(tmp_path / "b.csv", rows)))
    assert count(Payment) == before + 1


def test_tampered_database_fails_verification(app, db, export):
    import_legacy(str(export))
    p = db.session.scalar(db.select(Payment).where(Payment.status == "active"))
    p.amount = p.amount + 1
    db.session.flush()
    rep = verify(str(export))
    assert not rep.ok
    assert any("amount" in f for f in rep.failures)


def test_inconsistent_export_fails_loudly_and_saves_nothing(app, db, tmp_path):
    path = write_csv(tmp_path / "bad.csv", build_rows(neha_ob=9999))  # not what the old formula carried
    with pytest.raises(VerificationFailed) as exc:
        import_legacy(str(path))
    assert exc.value.args[0].failures
    db.session.rollback()
    assert count(Payment) == 0 and count(Student) == 0


def test_cli_prints_report_and_exit_codes(app, db, tmp_path, export):
    runner = app.test_cli_runner()
    res = runner.invoke(args=["import-legacy", str(export)])
    assert res.exit_code == 0, res.output
    assert "VERIFICATION PASSED" in res.output and "Rs" in res.output
    bad = write_csv(tmp_path / "bad.csv", build_rows(neha_ob=9999))
    _db.drop_all()
    _db.create_all()
    res = runner.invoke(args=["import-legacy", str(bad)])
    assert res.exit_code == 2 and "VERIFICATION FAILED" in res.output
