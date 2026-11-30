from flask_login import current_user

from .models import PAYMENT_MODES
from .money import inr
from .months import month_label
from .permissions import ROLE_LABELS, can


def register_filters(app):
    app.jinja_env.filters["inr"] = inr
    app.jinja_env.filters["month"] = month_label
    app.jinja_env.filters["mode"] = lambda m: PAYMENT_MODES.get(m, m)
    app.jinja_env.filters["d"] = lambda d: d.strftime("%d %b %Y") if d else "-"
    app.jinja_env.filters["dt"] = lambda d: d.strftime("%d %b %Y %H:%M") if d else "-"

    @app.context_processor
    def inject():
        from .services.fees import current_session, today
        pending = fuel_pending = expense_pending = 0
        if current_user.is_authenticated and current_user.role not in (None, "driver"):
            from sqlalchemy import func, select
            from .extensions import db
            from .models import PaymentSubmission
            from .models import Expense, FuelEntry
            pending = db.session.scalar(select(func.count(PaymentSubmission.id)).where(
                PaymentSubmission.status == "pending"))
            fuel_pending = db.session.scalar(select(func.count(FuelEntry.id)).where(FuelEntry.status == "pending"))
            expense_pending = db.session.scalar(select(func.count(Expense.id)).where(Expense.status == "pending"))
        return {"can": lambda perm: can(current_user, perm), "ROLE_LABELS": ROLE_LABELS, "pending_count": pending, "fuel_pending": fuel_pending,
                "expense_pending": expense_pending,
                "school_name": app.config["SCHOOL_NAME"], "today": today(),
                "active_session": current_session() if current_user.is_authenticated else None}
