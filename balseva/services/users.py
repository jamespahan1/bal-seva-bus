"""Deleting a login (item 19).

The rule:
* Nobody deletes their own login, and the last active superadmin cannot be deleted.
* A login that no record points at (no payments, approvals, audit entries, readings, expenses, AI questions...)
  is removed for real.
* A login that records point at is turned into a tombstone, so history never breaks: the row stays (every foreign
  key still resolves, receipts and reports still show the name, marked "(deleted)"), but it can never sign in
  again (no role, inactive, unusable password, signed out of every session, push subscriptions removed), the driver
  record is unlinked (the driver itself stays under Drivers & buses), and the username is freed for reuse
  (it becomes "deleted~<id>"; the old one is kept in deleted_username). It is hidden from the users list (unless
  "Show deleted" is on) and from every picker, which all list active logins only.

"References" are found from the schema itself: every column with a foreign key to users.id, so a table added later
is covered without changing this file. Push subscriptions are login state, not history: they are always removed.
"""
from __future__ import annotations

from sqlalchemy import delete, func, select

from ..extensions import db
from ..i18n import N_, _
from ..models import PushSubscription, User, utcnow
from . import audit

# Login state: removed with the login, never kept. A notification about what the person did is kept with the
# rest of the history (notifications.actor_user_id); which notifications they had read is not.
NOT_HISTORY = {("push_subscriptions", "user_id"), ("notification_reads", "user_id")}


# What the confirm page calls each kind of record (anything else is "Other records").
KINDS = {
    "payments": N_("Payments and receipts"), "payment_reversals": N_("Payments and receipts"),
    "payment_submissions": N_("Driver collections and approvals"),
    "audit_log": N_("Audit log entries"), "ai_audit": N_("AI assistant questions"), "ai_actions": N_("AI assistant questions"),
    "fuel_entries": N_("Fuel entries"), "odometer_readings": N_("Odometer readings"),
    "expenses": N_("Expenses"), "service_entries": N_("Expenses"),
    "stored_files": N_("Uploaded photos and files"),
    "notifications": N_("Notifications"),
}
OTHER = N_("Other records")


def kinds(refs: dict[str, int]) -> list[tuple[str, int]]:
    """[(label, rows)] for the confirm page, largest first."""
    out: dict[str, int] = {}
    for key, n in refs.items():
        label = _(KINDS.get(key.split(".")[0], OTHER))
        out[label] = out.get(label, 0) + n
    return sorted(out.items(), key=lambda kv: -kv[1])


class DeleteRefused(Exception):
    pass


def references(user: User) -> dict[str, int]:
    """{"table.column": rows} for every row in the database that points at this login (history only)."""
    found = {}
    for table in db.metadata.sorted_tables:
        for col in table.columns:
            if (table.name, col.name) in NOT_HISTORY:
                continue
            if any(fk.column.table.name == "users" and fk.column.name == "id" for fk in col.foreign_keys):
                where = col == user.id
                if table.name == "users":
                    where = where & (table.c.id != user.id)
                n = db.session.scalar(select(func.count()).select_from(table).where(where))
                if n:
                    found[f"{table.name}.{col.name}"] = n
    return found


def check(user: User, actor: User):
    """Raise DeleteRefused (with a message for the owner) when this login may not be deleted."""
    if user.deleted_at is not None:
        raise DeleteRefused(_("This login has already been deleted."))
    if user.id == actor.id:
        raise DeleteRefused(_("You cannot delete your own login."))
    if user.role == "superadmin" and user.active:
        others = db.session.scalar(select(func.count(User.id)).where(
            User.role == "superadmin", User.active.is_(True), User.deleted_at.is_(None), User.id != user.id))
        if not others:
            raise DeleteRefused(_("This is the last active Super Admin, so it cannot be deleted."))


def delete_user(user: User, actor: User) -> str:
    """Delete the login. Returns "removed" (row deleted) or "kept" (tombstone kept for history).
    The caller commits."""
    check(user, actor)
    refs = references(user)
    before = audit.snapshot(user)
    username, uid = user.username, user.id
    subs = db.session.execute(delete(PushSubscription).where(PushSubscription.user_id == uid)).rowcount
    from ..models import AppSetting, NotificationRead
    db.session.execute(delete(NotificationRead).where(NotificationRead.user_id == uid))
    db.session.execute(delete(AppSetting).where(AppSetting.key.in_((f"notify:{uid}", f"notify_bundled:{uid}"))))
    if not refs:
        db.session.delete(user)
        db.session.flush()
        audit.record("delete", None, f"User {username} deleted (no records pointed at it)", actor=actor,
                     entity_type="users", entity_id=uid, before=before, after={"removed": True, "push_subscriptions": subs})
        return "removed"
    user.deleted_username = username
    user.username = f"deleted~{uid}"
    user.deleted_at = utcnow()
    user.deleted_by_id = actor.id
    user.active = False
    user.role = None
    user.driver_id = None
    user.password_hash = "!deleted"  # not an argon2 hash: verify_password always fails
    user.must_change_password = False
    user.failed_login_count = 0
    user.locked_until = None
    user.phone = None
    user.email = None
    db.session.flush()
    audit.record("delete", None, f"User {username} deleted; login removed, kept for history", actor=actor,
                 entity_type="users", entity_id=uid, before=before,
                 after={"kept_for_history": refs, "username_now": user.username, "push_subscriptions": subs})
    return "kept"


def announce_driver_login(user) -> None:
    """Owner notification when a driver signs in (Notifications > Drivers), with their bus(es)."""
    from ..models import Bus
    from . import notifications
    buses = db.session.scalars(select(Bus).where(Bus.driver_id == user.driver_id, Bus.active.is_(True))
                               .order_by(Bus.name)).all() if user.driver_id else []
    notifications.emit("driver_login", {"driver": user.name, "bus": ", ".join(b.name for b in buses)},
                       "/masters/drivers", actor=user, bus_id=buses[0].id if len(buses) == 1 else None)
