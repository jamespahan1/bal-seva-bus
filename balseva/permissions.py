"""Role -> permission map. The single place to change who may do what.

Enforced on the server by @require() on every view, plus a blanket before_request
guard that confines drivers to the driver portal (see app factory)."""
from .i18n import _l
from functools import wraps

from flask import abort
from flask_login import current_user, login_required


_STAFF_READ = {"masters.view", "students.view", "fees.view", "payments.view", "reports.view",
               "reports.export", "dashboard.view", "audit.view", "accounts.view", "expenses.view", "fuel.view",
               "files.view", "service.view"}

PERMISSIONS = {
    "superadmin": {"*"},
    "admin": _STAFF_READ | {"masters.edit", "students.edit", "fees.edit", "payments.collect",
                            "payments.reverse", "approvals.manage", "bulk.edit", "sessions.manage",
                            "fuel.approve", "expenses.manage", "accounts.edit",
                            "payments.correct", "whatsapp.send", "ai.use", "ai.act",
                            # Vehicle documents (RC, insurance, permit...): owner and office admins only, not the
                            # accountant and never drivers. Service & maintenance: admins edit (it posts expenses).
                            "documents.view", "documents.edit", "service.edit"},
    # Read-mostly: sees everything, exports reports, may record counter collections.
    # Cannot edit masters/fees, approve driver submissions or reverse payments.
    "accountant": _STAFF_READ | {"payments.collect", "ai.use"},
    "driver": {"driver.portal", "ai.driver"},
}

ROLE_LABELS = {"superadmin": _l("Super Admin"), "admin": _l("Admin"), "accountant": _l("Accountant"), "driver": _l("Driver")}


def can(user, perm: str) -> bool:
    if not user or not getattr(user, "is_authenticated", False) or not user.role:
        return False
    granted = PERMISSIONS.get(user.role, set())
    if "*" in granted:
        return perm != "driver.portal"
    return perm in granted


def require(*perms):
    """View decorator: login + every listed permission."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not all(can(current_user, p) for p in perms):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator
