"""The sidebar menu: a few main sections, each opening its sub-menu in place (base.html renders it and
restores each section as the user left it; app.js opens and closes sections independently and runs the collapsed-rail
flyout). One structure serves the desktop sidebar, the collapsed rail and the phone drawer.

Each item: key, label, endpoint (+ url kwargs), the endpoints it stays highlighted on, an optional permission and
an optional count. tests/test_nav.py checks every page reachable from the old menu is still here.
"""
from dataclasses import dataclass, field

from flask import url_for

from .i18n import _l


@dataclass
class Item:
    key: str
    label: object
    endpoint: str
    kwargs: dict = field(default_factory=dict)
    match: tuple = ()          # endpoint prefixes that highlight this item ("students." or "payments.index")
    match_args: dict = field(default_factory=dict)  # view_args that must also match (e.g. kind=buses)
    perm: str | None = None
    flag: str | None = None    # context flag that must be true (slabs_on)
    count: str | None = None   # key into the counts dict


@dataclass
class Section:
    key: str
    label: object
    icon: str
    items: list
    endpoint: str | None = None  # a single-link section (Dashboard)
    match: tuple = ()


def _m(*eps):
    return tuple(eps)


ADMIN = [
    Section("dashboard", _l("Dashboard"), "bi-grid-1x2", [], endpoint="dashboard.index", match=_m("dashboard.index")),
    Section("notifications", _l("Notifications"), "bi-bell", [], endpoint="notifications.index",
            match=_m("notifications.index")),
    Section("students", _l("Students & routes"), "bi-people", [
        Item("students", _l("Students"), "students.index", match=_m("students.")),
        Item("bulk", _l("Bulk details entry"), "bulk.index", match=_m("bulk."), perm="bulk.edit"),
        Item("routes", _l("Routes & stops"), "masters.master_list", {"kind": "routes"},
             match=_m("masters.master_list", "masters.master_edit", "masters.route_stops"), match_args={"kind": "routes"}),
        Item("stop_fees", _l("Stop fees"), "feeadmin.stop_fees", match=_m("feeadmin.stop_fees", "feeadmin.differs")),
        Item("fee_slabs", _l("Fee slabs (km)"), "masters.fee_slabs", match=_m("masters.fee_slabs"), flag="slabs_on"),
    ]),
    Section("fees", _l("Fees & payments"), "bi-cash-coin", [
        Item("collect", _l("Collect fee"), "payments.collect", match=_m("payments.collect"), perm="payments.collect"),
        Item("approvals", _l("Approvals"), "approvals.index", match=_m("approvals."), count="pending"),
        Item("payments", _l("Payments"), "payments.index", match=_m("payments.index", "payments.view")),
        Item("needs_mode", _l("Payments needing a mode"), "payments.needs_mode", match=_m("payments.needs_mode")),
        Item("held", _l("Held credit review"), "feeadmin.held_credit", match=_m("feeadmin.held"), count="held"),
    ]),
    Section("accounts", _l("Accounts & expenses"), "bi-bank", [
        Item("balances", _l("Balances & transfers"), "accounts.index",
             match=_m("accounts.index", "accounts.opening", "accounts.reconcile", "accounts.transfer")),
        Item("expenses", _l("Expenses"), "expenses.index", match=_m("expenses."), count="expense"),
        Item("modes", _l("Payment modes"), "accounts.modes", match=_m("accounts.modes")),
    ]),
    Section("fleet", _l("Drivers & buses"), "bi-bus-front", [
        Item("buses", _l("Buses"), "masters.master_list", {"kind": "buses"},
             match=_m("masters.master_list", "masters.master_edit"), match_args={"kind": "buses"}),
        Item("drivers", _l("Drivers"), "masters.master_list", {"kind": "drivers"},
             match=_m("masters.master_list", "masters.master_edit"), match_args={"kind": "drivers"}),
        # Conductors were removed from the menu (item 18); their records are kept, hidden (masters.py).
        Item("documents", _l("Documents"), "documents.index", match=_m("documents."), perm="documents.view"),
        Item("service", _l("Service & maintenance"), "maintenance.index", match=_m("maintenance."), perm="service.view"),
        Item("fuel", _l("Fuel"), "fuel.index", match=_m("fuel.index", "fuel.detail"), count="fuel"),
        Item("odometer", _l("Odometer readings"), "fuel.odometer", match=_m("fuel.odometer")),
    ]),
    Section("messages", _l("Messages"), "bi-chat-dots", [
        Item("wa_send", _l("Send WhatsApp"), "whatsapp.send", match=_m("whatsapp.send", "whatsapp.batch")),
        Item("wa_history", _l("Message history"), "whatsapp.history", match=_m("whatsapp.history", "whatsapp.templates")),
        Item("assistant", _l("Assistant"), "ai.page", match=_m("ai.page"), perm="ai.use"),
    ]),
    Section("reports", _l("Reports"), "bi-bar-chart-line", [
        Item("daily", _l("Daily summary"), "reports.daily_summary", match=_m("reports.daily_summary")),
        Item("collection", _l("Collection statement"), "reports.collection", match=_m("reports.collection")),
        Item("r_income", _l("Income register"), "accounts.report", {"name": "income"}, match=_m("accounts.report"), match_args={"name": "income"}),
        Item("r_expenses", _l("Expense register"), "accounts.report", {"name": "expenses"}, match=_m("accounts.report"), match_args={"name": "expenses"}),
        Item("r_cashflow", _l("Cash flow"), "accounts.report", {"name": "cashflow"}, match=_m("accounts.report"), match_args={"name": "cashflow"}),
        Item("r_monthly", _l("Income vs expenses"), "accounts.report", {"name": "monthly"}, match=_m("accounts.report"), match_args={"name": "monthly"}),
        Item("r_buspnl", _l("Bus-wise P&L"), "accounts.report", {"name": "buspnl"}, match=_m("accounts.report"), match_args={"name": "buspnl"}),
        Item("r_yearly", _l("Yearly summary"), "accounts.report", {"name": "yearly"}, match=_m("accounts.report"), match_args={"name": "yearly"}),
        Item("r_modes", _l("By payment mode"), "accounts.report", {"name": "modes"}, match=_m("accounts.report"), match_args={"name": "modes"}),
        Item("mileage", _l("Mileage"), "fuel.mileage", match=_m("fuel.mileage")),
    ]),
    Section("settings", _l("Settings"), "bi-gear", [
        Item("appearance", _l("Appearance"), "prefs.appearance", match=_m("prefs.appearance")),
        Item("notify_settings", _l("Notifications"), "notifications.settings", match=_m("notifications.settings")),
        Item("sessions", _l("Sessions"), "sessions.index", match=_m("sessions.index", "sessions.new")),
        Item("users", _l("Users & roles"), "admin.users", match=_m("admin.user"), perm="users.manage"),
        Item("audit", _l("Audit log"), "admin.audit_log", match=_m("admin.audit_log"), perm="audit.view"),
        Item("backups", _l("Backups"), "admin.backups", match=_m("admin.backups"), perm="audit.view"),
        Item("daily_summary", _l("Daily summary"), "admin.daily_summary", match=_m("admin.daily_summary"), perm="users.manage"),
        Item("data_reset", _l("Data reset"), "admin.data_reset", match=_m("admin.data_reset"), perm="data.reset"),
        Item("ai_audit", _l("AI audit"), "ai.audit_log", match=_m("ai.audit_log"), perm="audit.view"),
        Item("password", _l("Change password"), "auth.change_password", match=_m("auth.change_password")),
    ]),
]

DRIVER = [
    Section("bus", _l("My bus"), "bi-bus-front", [
        Item("home", _l("Home"), "driver.home", match=_m("driver.home")),
        Item("d_students", _l("Students"), "driver.students", match=_m("driver.students")),
        Item("d_collect", _l("Record collection"), "driver.collect", match=_m("driver.collect")),
        Item("d_subs", _l("My fee submissions"), "driver.submissions", match=_m("driver.submissions")),
    ]),
    Section("running", _l("Bus running"), "bi-fuel-pump", [
        Item("d_odo", _l("Odometer reading"), "driver_ops.odometer_new", match=_m("driver_ops.odometer")),
        Item("d_fuel", _l("Fuel fills"), "driver_ops.fuel_list", match=_m("driver_ops.fuel")),
        Item("d_bills", _l("Maintenance bills"), "driver_ops.expense_list", match=_m("driver_ops.expense")),
        Item("d_ai", _l("Ask about my bus"), "ai.page", match=_m("ai.page")),
    ]),
    Section("settings", _l("Settings"), "bi-gear", [
        Item("appearance", _l("Appearance"), "prefs.appearance", match=_m("prefs.appearance")),
        Item("password", _l("Change password"), "auth.change_password", match=_m("auth.change_password")),
    ]),
]


def _matches(item, endpoint, view_args):
    if not any(endpoint.startswith(m) for m in item.match):
        return False
    return all((view_args or {}).get(k, v) == v for k, v in item.match_args.items())


def build(user, endpoint, view_args, can, counts, flags):
    """The menu for this user and page: [{key, label, icon, url, active, open, count, items: [...]}]."""
    sections = DRIVER if getattr(user, "role", None) == "driver" else ADMIN
    endpoint = endpoint or ""
    out = []
    for s in sections:
        if s.endpoint:
            active = endpoint in s.match
            out.append({"key": s.key, "label": s.label, "icon": s.icon, "url": url_for(s.endpoint), "active": active,
                        "open": False, "count": 0, "items": []})
            continue
        items = []
        for it in s.items:
            if it.perm and not can(it.perm):
                continue
            if it.flag and not flags.get(it.flag):
                continue
            items.append({"key": it.key, "label": it.label, "url": url_for(it.endpoint, **it.kwargs),
                          "active": _matches(it, endpoint, view_args), "count": counts.get(it.count, 0) if it.count else 0})
        if not items:
            continue
        # A page reached two ways (an edit form for a bus or a route) highlights only the first matching item.
        seen = False
        for it in items:
            if it["active"] and seen:
                it["active"] = False
            seen = seen or it["active"]
        out.append({"key": s.key, "label": s.label, "icon": s.icon, "url": None, "active": seen, "open": seen,
                    "count": sum(i["count"] for i in items), "items": items})
    return out
