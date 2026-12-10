from flask_login import current_user

from .models import mode_label
from .money import inr
from .permissions import ROLE_LABELS, can


def register_filters(app):
    from markupsafe import Markup

    def inr_screen(value, symbol=True, paise=False):
        """On-screen money: ₹ with Indian grouping (PDFs keep 'Rs' because their fonts lack ₹)."""
        text = inr(value, symbol=False, paise=paise)
        if not symbol:
            return text
        return ("−₹" + text[1:]) if text.startswith("-") else "₹" + text

    def money_big(value):
        """Large KPI figure with a smaller currency mark (Porcelain .stat .value .cur)."""
        text = inr(value, symbol=False)
        neg = text.startswith("-")
        return Markup(('−' if neg else '') + '<span class="cur">₹</span>' + (text[1:] if neg else text))

    app.jinja_env.filters["inr"] = inr_screen
    app.jinja_env.filters["money"] = money_big

    def initials(name):
        """Up to two initials from the alphabetic words of a name ('Aarav Demo 1' -> 'AD')."""
        words = [w for w in str(name or "").split() if w[:1].isalpha()]
        return "".join(w[0] for w in words[:2]).upper() or "?"
    app.jinja_env.filters["initials"] = initials

    def device_name(ua):
        """'iPhone · Safari', 'Android · Chrome', 'Mac · Firefox' from a browser's User-Agent."""
        ua = ua or ""
        os_ = next((name for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                           ("Windows", "Windows"), ("Macintosh", "Mac"), ("Linux", "Linux"))
                    if key in ua), None)
        br = next((name for key, name in (("EdgA", "Edge"), ("Edg/", "Edge"), ("SamsungBrowser", "Samsung Internet"),
                                          ("Firefox", "Firefox"), ("FxiOS", "Firefox"), ("CriOS", "Chrome"),
                                          ("Chrome", "Chrome"), ("Safari", "Safari")) if key in ua), None)
        return " · ".join(x for x in (os_, br) if x) or "Browser"
    app.jinja_env.filters["device_name"] = device_name

    def ist(utc_naive):
        """A stored (naive UTC) time as India time."""
        from .services.offsite import india_time
        return india_time(utc_naive)
    app.jinja_env.filters["ist"] = ist
    app.jinja_env.filters["mode"] = mode_label
    def qty(v):
        if v is None or v == "":
            return ""
        from decimal import Decimal
        t = format(Decimal(str(v)).normalize(), "f")
        return t
    app.jinja_env.filters["qty"] = qty

    def km(v):
        """An odometer figure with Indian digit grouping: 39513 -> '39,513', 139513.5 -> '1,39,513.5'."""
        if v is None or v == "":
            return ""
        from decimal import Decimal
        d = Decimal(str(v)).normalize()
        neg, d = d < 0, abs(d)
        whole, _, frac = format(d, "f").partition(".")
        if len(whole) > 3:
            head, tail = whole[:-3], whole[-3:]
            parts = []
            while len(head) > 2:
                parts.insert(0, head[-2:])
                head = head[:-2]
            whole = ",".join(([head] if head else []) + parts + [tail])
        return ("-" if neg else "") + whole + ("." + frac[:1] if frac and frac.strip("0") else "")
    app.jinja_env.filters["km"] = km

    # Versioned static URLs: the service worker caches static files cache-first, so every deploy
    # must change the URL. The version is the newest modification time of the app's own assets.
    import os
    static_root = app.static_folder
    newest = 0
    for sub in ("css", "js", "icons", "vendor", "fonts"):
        for root, _, files in os.walk(os.path.join(static_root, sub)):
            for f in files:
                newest = max(newest, int(os.path.getmtime(os.path.join(root, f))))
    app.config["ASSET_VERSION"] = str(newest)

    @app.template_global()
    def asset(filename):
        from flask import url_for
        return url_for("static", filename=filename, v=app.config["ASSET_VERSION"])
    import json as _json
    app.jinja_env.filters["fromjson"] = lambda s: _json.loads(s) if s else {}

    @app.template_global()
    def nav_menu(counts, flags):
        """The grouped sidebar menu for this user and page (balseva/nav.py)."""
        from flask import request
        from . import nav
        return nav.build(current_user, request.endpoint, request.view_args, lambda perm: can(current_user, perm), counts, flags)

    @app.context_processor
    def inject():
        from .services.fees import current_session, today
        pending = fuel_pending = expense_pending = held_count = 0
        bell = None  # the top-bar bell: staff who turned notifications on (the owner by default)
        slabs_on = False
        if current_user.is_authenticated and current_user.role not in (None, "driver"):
            from sqlalchemy import func, select
            from .extensions import db
            from .models import PaymentSubmission
            from .models import Expense, FuelEntry
            pending = db.session.scalar(select(func.count(PaymentSubmission.id)).where(
                PaymentSubmission.status == "pending"))
            fuel_pending = db.session.scalar(select(func.count(FuelEntry.id)).where(FuelEntry.status == "pending"))
            expense_pending = db.session.scalar(select(func.count(Expense.id)).where(Expense.status == "pending"))
            from .models import Payment
            from .services.fees import slabs_enabled
            from sqlalchemy.orm import selectinload
            held_count = len({(p.student_id, p.session_id) for p in db.session.scalars(select(Payment).where(
                Payment.credit_hold.is_(True), Payment.status == "active").options(
                selectinload(Payment.allocations), selectinload(Payment.settlements))) if p.unallocated > 0})
            slabs_on = slabs_enabled()
            from .services import notifications as notify
            if notify.prefs(current_user)["on"]:
                bell = {"unread": notify.unread_count(current_user), "latest": notify.latest_id(current_user)}
        from datetime import datetime as _dt
        return {"now_local": _dt.now(), "can": lambda perm: can(current_user, perm), "ROLE_LABELS": ROLE_LABELS, "pending_count": pending, "fuel_pending": fuel_pending,
                "expense_pending": expense_pending, "held_count": held_count, "slabs_on": slabs_on, "bell": bell,
                "school_name": app.config["SCHOOL_NAME"], "today": today(),
                **_session_ctx()}

    def _session_ctx():
        """The session switcher: the session being viewed (default: current) and the list to switch between."""
        from .services.fees import current_session
        if not current_user.is_authenticated or current_user.role in (None, "driver"):
            return {"active_session": current_session() if current_user.is_authenticated else None,
                    "current_session_row": None, "session_list": []}
        from .services.sessions import all_sessions, viewed_session
        rows = all_sessions()
        return {"active_session": viewed_session(), "current_session_row": next((r for r in rows if r.is_current), None),
                "session_list": rows}
