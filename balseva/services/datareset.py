"""Settings > Data reset (superadmin only): clear transactions, students or drivers, or reset the whole app,
and undo any of them by restoring the backup taken just before.

Every action:
1. checks the owner's password and a typed English phrase (the blueprint does this, rate-limited);
2. takes a full backup (database + uploads, the same archive as the nightly `flask backup`), labelled
   `pre-<action>`, with a small `.json` note beside it (who, when, what, counts) and asks the server to send an
   encrypted copy to Google Drive (deploy/offsite-request.path picks up BACKUP_DIR/offsite-request);
   if the backup fails nothing is deleted;
3. deletes in foreign-key order inside ONE database transaction, together with its audit-log entry; then removes the
   bytes of uploaded photos whose rows went (they are inside the backup).

The order below follows the models: children before parents, the ledger (journal lines, then entries) with the
payments, expenses and transfers it posts, self-references (expense corrections) cut first. Nothing is cached in
the database except `charges_synced_through`, which is cleared so monthly dues are worked out again.

Notes and listings of these backups live next to the archives, not in the database, so they survive a restore
(which replaces the database, audit log included).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from flask import current_app
from sqlalchemy import delete, func, or_, select, update

from ..extensions import db
from ..models import (AcademicSession, Account, AiAction, AiAudit, AppSetting, AuditLog, Bus, Conductor,
                      CreditSettlement, Driver, Expense, ExpenseCategory, FeeAdjustment, FeeCharge, FeeSlab, FuelEntry,
                      Job, JournalEntry, JournalLine, LoginAttempt, Notification, NotificationRead, OdometerReading, OpeningBalance, Payment,
                      PaymentAllocation, PaymentMode, PaymentReversal, PaymentSubmission, PushSubscription,
                      ReceiptCounter, Reconciliation, Route, ServiceEntry, ServiceEntryFile, Stop, StopFee, StoredFile,
                      Student, StudentEnrolment, StudentFeeRate, StudentPause, Transfer, User, VehicleDocument,
                      VehicleDocumentFile, WhatsAppMessage, WhatsAppTemplate, utcnow)
from .storage import DOCUMENT_KINDS

ACTIONS = ("transactions", "students", "drivers", "everything")
# Typed by the owner to confirm. Always English, whatever the page language, so it reads the same everywhere.
PHRASES = {"transactions": "DELETE TRANSACTIONS", "students": "DELETE STUDENTS", "drivers": "DELETE DRIVERS",
           "everything": "RESET EVERYTHING", "restore": "RESTORE BACKUP"}
LABELS = {"transactions": "pre-clear-transactions", "students": "pre-clear-students", "drivers": "pre-clear-drivers",
          "everything": "pre-reset-everything", "restore": "pre-restore"}
OFFSITE_REQUEST = "offsite-request"
ATTEMPTS_KEY = "data_reset_attempts"
MAX_ATTEMPTS = 5            # per login ...
ATTEMPT_WINDOW = timedelta(minutes=15)  # ... in this window (wrong or right password alike)
KEEP_SETTINGS_DROPPED = ("charges_synced_through",)


class ResetError(Exception):
    """Refused or failed; the message is for the owner (already translated)."""


# ---------------------------------------------------------------- counting

def _n(stmt) -> int:
    return int(db.session.scalar(stmt) or 0)


def _count(model, *where) -> int:
    q = select(func.count()).select_from(model)
    return _n(q.where(*where) if where else q)


def driver_user_ids() -> list[int]:
    return list(db.session.scalars(select(User.id).where(User.role == "driver")))


def counts(action: str, actor: User | None = None) -> dict:
    """What the action would delete: {key: n} in display order (only keys the page explains)."""
    c = {}
    if action == "transactions":
        c["payments"] = _count(Payment)
        c["charges"] = _count(FeeCharge)
        c["adjustments"] = _count(FeeAdjustment)
        c["submissions"] = _count(PaymentSubmission)
        c["expenses"] = _count(Expense)
        c["fuel"] = _count(FuelEntry)
        c["odometer"] = _count(OdometerReading)
        c["service"] = _count(ServiceEntry)
        c["transfers"] = _count(Transfer)
        c["ledger"] = _count(JournalLine)
        c["openings"] = _count(OpeningBalance) + _count(Reconciliation)
        c["receipt_messages"] = _count(WhatsAppMessage, WhatsAppMessage.payment_id.is_not(None))
        c["photos"] = _count(StoredFile, StoredFile.kind.not_in(DOCUMENT_KINDS))
    elif action == "students":
        c["students"] = _count(Student)
        c["payments"] = _count(Payment)
        c["charges"] = _count(FeeCharge)
        c["submissions"] = _count(PaymentSubmission)
        c["ledger"] = _count(JournalLine, JournalLine.entry_id.in_(
            select(JournalEntry.id).where(JournalEntry.payment_id.is_not(None))))
        c["messages"] = _count(WhatsAppMessage, or_(WhatsAppMessage.student_id.is_not(None),
                                                    WhatsAppMessage.payment_id.is_not(None)))
    elif action == "drivers":
        c["drivers"] = _count(Driver)
        c["driver_logins"] = _count(User, User.role == "driver")
    elif action == "everything":
        keep = actor.id if actor else -1
        c["students"] = _count(Student)
        c["payments"] = _count(Payment)
        c["charges"] = _count(FeeCharge)
        c["ledger"] = _count(JournalLine)
        c["expenses"] = _count(Expense)
        c["fuel"] = _count(FuelEntry)
        c["odometer"] = _count(OdometerReading)
        c["service"] = _count(ServiceEntry)
        c["documents"] = _count(VehicleDocument)
        c["buses"] = _count(Bus)
        c["routes"] = _count(Route)
        c["drivers"] = _count(Driver)
        c["conductors"] = _count(Conductor)
        c["sessions"] = _count(AcademicSession)
        c["logins"] = _count(User, User.id != keep)
        c["messages"] = _count(WhatsAppMessage)
        c["audit"] = _count(AuditLog)
    return c


def driver_blockers() -> dict:
    """Records that still name a driver or a driver login. Clear drivers is refused while any exist: deleting a
    driver must never silently delete or orphan money records (fuel bills, collections, expenses) or the odometer
    history. Clear transactions first, which removes them, then clear drivers."""
    ids = driver_user_ids() or [-1]
    return {k: v for k, v in {
        "fuel": _count(FuelEntry, or_(FuelEntry.driver_id.is_not(None), FuelEntry.submitted_by_id.in_(ids),
                                      FuelEntry.reviewed_by_id.in_(ids))),
        "odometer": _count(OdometerReading, or_(OdometerReading.driver_id.is_not(None),
                                                OdometerReading.submitted_by_id.in_(ids),
                                                OdometerReading.corrected_by_id.in_(ids),
                                                OdometerReading.added_by_id.in_(ids))),
        "expenses": _count(Expense, or_(Expense.driver_id.is_not(None), Expense.submitted_by_id.in_(ids))),
        "submissions": _count(PaymentSubmission, PaymentSubmission.driver_user_id.in_(ids)),
        "payments": _count(Payment, or_(Payment.received_by_user_id.in_(ids), Payment.created_by_id.in_(ids))),
    }.items() if v}


# ---------------------------------------------------------------- deleting (no commit here)

def _del(model, *where) -> int:
    stmt = delete(model)
    if where:
        stmt = stmt.where(*where)
    return db.session.execute(stmt.execution_options(synchronize_session=False)).rowcount or 0


def _orphan_jobs():
    """Queued jobs pointing at messages or phone subscriptions that no longer exist."""
    msg_ids = set(db.session.scalars(select(WhatsAppMessage.id)))
    sub_ids = set(db.session.scalars(select(PushSubscription.id)))
    gone = []
    for job in db.session.execute(select(Job.id, Job.kind, Job.payload).where(Job.status.in_(("queued", "running")))):
        try:
            p = json.loads(job.payload or "{}")
        except ValueError:
            continue
        if (job.kind == "whatsapp.send" and p.get("message_id") not in msg_ids) or \
                (job.kind == "push.send" and p.get("subscription_id") not in sub_ids):
            gone.append(job.id)
    return _del(Job, Job.id.in_(gone)) if gone else 0


def _clear_notifications(*where) -> int:
    """Notification-centre entries about records that are being deleted (all of them when no condition)."""
    ids = select(Notification.id)
    if where:
        ids = ids.where(*where)
    _del(NotificationRead, NotificationRead.notification_id.in_(ids))
    return _del(Notification, *where)


def _file_keys(where=None) -> list[str]:
    q = select(StoredFile.storage_key)
    return list(db.session.scalars(q.where(where) if where is not None else q))


def _clear_payments(student_ids=None) -> dict:
    """Payments and everything hanging off them; all of them (every payment belongs to a student)."""
    c = {}
    c["notifications"] = _clear_notifications(Notification.category == "fees")
    pay = select(Payment.id)
    c["receipt_messages"] = _del(WhatsAppMessage, WhatsAppMessage.payment_id.in_(pay))
    c["settlements"] = _del(CreditSettlement)
    c["reversals"] = _del(PaymentReversal)
    c["allocations"] = _del(PaymentAllocation)
    c["adjustments"] = _del(FeeAdjustment)
    c["submissions"] = _del(PaymentSubmission)
    entries = select(JournalEntry.id).where(JournalEntry.payment_id.is_not(None))
    c["ledger"] = _del(JournalLine, JournalLine.entry_id.in_(entries))
    c["ledger_entries"] = _del(JournalEntry, JournalEntry.payment_id.is_not(None))
    c["payments"] = _del(Payment)
    c["charges"] = _del(FeeCharge)
    return c


def _clear_transactions(restart_receipts: bool) -> tuple[dict, list[str]]:
    c = _clear_payments()
    # The rest of the ledger: expenses, fuel bills and transfers.
    c["ledger"] += _del(JournalLine)
    c["ledger_entries"] += _del(JournalEntry)
    db.session.execute(update(Expense).values(corrects_expense_id=None, service_entry_id=None)
                       .execution_options(synchronize_session=False))
    # Vehicle documents are not transactions and stay; only their link to a (deleted) renewal expense goes.
    db.session.execute(update(VehicleDocument).values(expense_id=None).execution_options(synchronize_session=False))
    c["expenses"] = _del(Expense)
    _del(ServiceEntryFile)
    c["service"] = _del(ServiceEntry)
    c["fuel"] = _del(FuelEntry)
    c["odometer"] = _del(OdometerReading)
    c["notifications"] += _clear_notifications(Notification.kind.in_(
        ("odometer_added", "odometer_edited", "odometer_deleted", "fuel_submitted", "expense_submitted")))
    c["transfers"] = _del(Transfer)
    c["openings"] = _del(OpeningBalance) + _del(Reconciliation)
    # Every stored file except vehicle documents is a fuel bill, odometer photo, expense or service bill.
    not_docs = StoredFile.kind.not_in(DOCUMENT_KINDS)
    keys = _file_keys(not_docs)
    c["photos"] = _del(StoredFile, not_docs)
    if restart_receipts:
        c["receipt_counters"] = _del(ReceiptCounter)
    _del(AppSetting, AppSetting.key.in_(KEEP_SETTINGS_DROPPED))  # dues are worked out again on the next page
    c["jobs"] = _orphan_jobs()
    return c, keys


def _clear_students() -> dict:
    c = _clear_payments()
    c["messages"] = _del(WhatsAppMessage, WhatsAppMessage.student_id.is_not(None))
    c["pauses"] = _del(StudentPause)
    c["enrolments"] = _del(StudentEnrolment)
    c["fee_rates"] = _del(StudentFeeRate)
    c["students"] = _del(Student)
    c["jobs"] = _orphan_jobs()
    return c


def _user_fk_columns():
    """Every column in the schema that points at users.id: [(table, column)]."""
    out = []
    for table in db.metadata.sorted_tables:
        for col in table.columns:
            if any(fk.column.table.name == "users" for fk in col.foreign_keys):
                out.append((table, col))
    return out


def _forget_users(ids: list[int]) -> int:
    """Remove references to these logins before deleting them: optional links become empty (the audit-log entry
    of the reset keeps their names); phone subscriptions go."""
    if not ids:
        return 0
    n = _del(PushSubscription, PushSubscription.user_id.in_(ids))
    _del(NotificationRead, NotificationRead.user_id.in_(ids))
    _del(AppSetting, AppSetting.key.in_([f"notify:{i}" for i in ids] + [f"notify_bundled:{i}" for i in ids]))
    for table, col in _user_fk_columns():
        if table.name in ("users", "push_subscriptions", "notification_reads"):
            continue
        if not col.nullable:  # payment_submissions.driver_user_id: guarded by driver_blockers / cleared before
            continue
        db.session.execute(update(table).where(col.in_(ids)).values({col.name: None}))
    return n


def _clear_drivers(actor: User) -> dict:
    if blockers := driver_blockers():
        raise ResetError(str(blockers))
    ids = [i for i in driver_user_ids() if i != actor.id]
    _forget_users(ids)
    db.session.execute(update(User).where(User.driver_id.is_not(None), User.role != "driver")
                       .values(driver_id=None).execution_options(synchronize_session=False))
    db.session.execute(update(Bus).values(driver_id=None).execution_options(synchronize_session=False))
    c = {"driver_logins": _del(User, User.id.in_(ids)) if ids else 0, "drivers": _del(Driver)}
    c["jobs"] = _orphan_jobs()
    return c


def _reset_everything(actor: User) -> tuple[dict, list[str]]:
    c, keys = _clear_transactions(restart_receipts=True)
    for k, v in _clear_students().items():
        c[k] = c.get(k, 0) + v
    c["messages"] = c.get("messages", 0) + _del(WhatsAppMessage)
    c["jobs"] = c.get("jobs", 0) + _del(Job)
    c["notifications"] = c.get("notifications", 0) + _clear_notifications()
    _del(AiAction)
    _del(AiAudit)
    _del(LoginAttempt)
    c["audit"] = _del(AuditLog)
    others = list(db.session.scalars(select(User.id).where(User.id != actor.id)))
    _forget_users(others)
    db.session.execute(update(User).values(driver_id=None).execution_options(synchronize_session=False))
    db.session.execute(update(Bus).values(driver_id=None, conductor_id=None)
                       .execution_options(synchronize_session=False))
    keys += _file_keys(StoredFile.kind.in_(DOCUMENT_KINDS))
    _del(VehicleDocumentFile)
    db.session.execute(update(VehicleDocument).values(superseded_by_id=None).execution_options(synchronize_session=False))
    c["documents"] = _del(VehicleDocument)
    _del(StoredFile)
    c["stop_fees"] = _del(StopFee)
    db.session.execute(update(Route).values(bus_id=None).execution_options(synchronize_session=False))
    c["stops"] = _del(Stop)
    c["routes"] = _del(Route)
    c["buses"] = _del(Bus)
    c["drivers"] = _del(Driver)
    c["conductors"] = _del(Conductor)
    c["fee_slabs"] = _del(FeeSlab)
    c["sessions"] = _del(AcademicSession)
    c["logins"] = _del(User, User.id.in_(others)) if others else 0
    # Reference lists back to the built-in ones (custom payment modes, categories and accounts go).
    _del(PaymentMode)
    _del(ExpenseCategory)
    _del(Account)
    db.session.execute(update(WhatsAppTemplate).values(updated_by_id=None)
                       .execution_options(synchronize_session=False))
    db.session.expire_all()
    from . import expenses, ledger
    from .fees import session_start_year_for, today
    ledger.ensure_accounts()
    ledger.ensure_modes()
    expenses.ensure_categories()
    # Every page works out its figures for the current academic session, so a new empty one is made at once
    # (this year's: June to April), as the owner would do first on a fresh install.
    db.session.add(AcademicSession.build(session_start_year_for(today()), is_current=True))
    return c, keys


def perform(action: str, actor: User, restart_receipts: bool = False) -> tuple[dict, list[str]]:
    """Run one action in the current transaction (caller commits or rolls back). Returns (counts, file keys to
    remove from storage after the commit)."""
    keys: list[str] = []
    if action == "transactions":
        c, keys = _clear_transactions(restart_receipts)
    elif action == "students":
        c = _clear_students()
    elif action == "drivers":
        c = _clear_drivers(actor)
    elif action == "everything":
        c, keys = _reset_everything(actor)
    else:
        raise ValueError(action)
    db.session.flush()
    db.session.expire_all()
    return {k: v for k, v in c.items() if v}, keys


def remove_files(keys: list[str]) -> int:
    """After the commit: delete uploaded photo bytes whose rows are gone (best effort; they are in the backup)."""
    from .storage import area_for, get_storage
    n = 0
    for key in keys:
        try:
            path = get_storage(area_for(key.split("/", 1)[0]))._path(key)
            if path.exists():
                path.unlink()
                n += 1
        except (OSError, ValueError, AttributeError):
            continue
    return n


# ---------------------------------------------------------------- backups

def backup_dir() -> Path:
    return Path(current_app.config["BACKUP_DIR"])


def take_backup(action: str, actor: User, counts_before: dict, of: str | None = None) -> str:
    """Full backup before a destructive step. Raises ResetError (nothing deleted) if it cannot be written."""
    from ..i18n import _
    from .backup import create_backup
    cfg = current_app.config
    db.session.rollback()  # end our own read transaction before the dump
    try:
        path = create_backup(cfg["SQLALCHEMY_DATABASE_URI"], cfg["UPLOAD_DIR"], cfg["BACKUP_DIR"], LABELS[action])
        note = {"kind": "restore" if action == "restore" else "reset", "action": action,
                "at": utcnow().isoformat(timespec="seconds"), "by": actor.username, "by_name": actor.name,
                "counts": counts_before, "of": of}
        tmp = path.with_name(path.name + ".json.tmp")
        tmp.write_text(json.dumps(note, indent=2))
        os.replace(tmp, path.with_name(path.name + ".json"))
    except Exception as exc:  # noqa: BLE001 - any failure means: do not delete
        current_app.logger.exception("data reset: backup failed")
        raise ResetError(_('The backup could not be made, so nothing was deleted (%(error)s).',
                           error=str(exc)[:200])) from exc
    request_offsite(path.name)
    return path.name


def request_offsite(name: str) -> bool:
    """Ask the server for an encrypted Google Drive copy of this archive now (deploy/offsite-request.path watches
    this file and runs deploy/offsite.sh with the name). Harmless where off-site copies are not set up."""
    try:
        tmp = backup_dir() / (OFFSITE_REQUEST + ".tmp")
        tmp.write_text(name + "\n")
        os.replace(tmp, backup_dir() / OFFSITE_REQUEST)
        return True
    except OSError:
        current_app.logger.warning("data reset: could not request the off-site copy of %s", name)
        return False


def list_backups() -> list[dict]:
    """Backups taken before a reset or a restore, newest first, with their notes."""
    from .offsite import uploaded_files
    sent = uploaded_files()
    out = []
    folder = backup_dir()
    if not folder.is_dir():
        return out
    for note_path in folder.glob("balseva-backup-*.tar.gz.json"):
        archive = note_path.with_name(note_path.name[:-5])
        if not archive.exists():
            continue
        try:
            note = json.loads(note_path.read_text())
        except (OSError, ValueError):
            continue
        out.append({"name": archive.name, "size": archive.stat().st_size, "action": note.get("action"),
                    "kind": note.get("kind"), "at": datetime.fromisoformat(note["at"]) if note.get("at") else None,
                    "by": note.get("by_name") or note.get("by"), "counts": note.get("counts") or {},
                    "of": note.get("of"), "offsite": (archive.name + ".age") in sent})
    out.sort(key=lambda r: r["name"], reverse=True)
    return out


def backup_path(name: str) -> Path:
    """The archive for a listed name; refuses anything that is not one of ours."""
    if name not in {b["name"] for b in list_backups()}:
        raise ResetError("unknown backup")
    return backup_dir() / name


def restore(name: str, actor: User) -> tuple[str, dict]:
    """Restore a listed backup over the current database and uploads, after a safety backup of the current state.
    Returns (safety backup name, restore result). The caller's session is gone afterwards."""
    from ..i18n import _
    from .backup import restore_backup
    path = backup_path(name)
    safety = take_backup("restore", actor, counts_now(), of=name)
    cfg = current_app.config
    db.session.remove()
    db.engine.dispose()
    try:
        result = restore_backup(str(path), cfg["SQLALCHEMY_DATABASE_URI"], cfg["UPLOAD_DIR"])
    except Exception as exc:  # noqa: BLE001
        current_app.logger.exception("data reset: restore failed")
        raise ResetError(_('The restore failed (%(error)s). The database was left as it was; the backup of it '
                           'is %(name)s.', error=str(exc)[:200], name=safety)) from exc
    return safety, result


def counts_now() -> dict:
    """Row counts of the main tables (kept with each backup note; the restore test compares them)."""
    return {"students": _count(Student), "payments": _count(Payment), "charges": _count(FeeCharge),
            "ledger": _count(JournalLine), "expenses": _count(Expense), "fuel": _count(FuelEntry),
            "odometer": _count(OdometerReading), "buses": _count(Bus), "drivers": _count(Driver),
            "logins": _count(User)}


def table_counts() -> dict:
    """Rows in every table (tests: a restore brings back identical counts)."""
    return {t.name: _n(select(func.count()).select_from(t)) for t in db.metadata.sorted_tables}


# ---------------------------------------------------------------- rate limit

def _attempts() -> dict:
    row = db.session.get(AppSetting, ATTEMPTS_KEY)
    try:
        return json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}


def too_many_attempts(user: User, now: datetime | None = None) -> bool:
    now = now or utcnow()
    recent = [t for t in _attempts().get(str(user.id), []) if now - datetime.fromisoformat(t) < ATTEMPT_WINDOW]
    return len(recent) >= MAX_ATTEMPTS


def note_attempt(user: User, now: datetime | None = None):
    """Count one try (committed by the caller straight away, before any work)."""
    now = now or utcnow()
    data = _attempts()
    mine = [t for t in data.get(str(user.id), []) if now - datetime.fromisoformat(t) < ATTEMPT_WINDOW]
    data[str(user.id)] = mine + [now.isoformat(timespec="seconds")]
    row = db.session.get(AppSetting, ATTEMPTS_KEY) or AppSetting(key=ATTEMPTS_KEY)
    row.value = json.dumps(data)
    db.session.add(row)
