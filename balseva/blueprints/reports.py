from flask import Blueprint, current_app, render_template, request, send_file
from sqlalchemy import select

from ..extensions import db
from ..models import AcademicSession, Bus, Driver
from ..months import month_label, parse_month
from ..permissions import require

from ..services.reports import collection_statement, statement_pdf, statement_text, statement_xlsx

bp = Blueprint("reports", __name__, url_prefix="/reports")


def _params():
    from ..services.sessions import default_month, viewed_session
    sess = db.session.get(AcademicSession, request.args.get("session", type=int) or 0) or viewed_session()
    month = parse_month(request.args.get("month"))
    if month not in sess.months:  # this month while the session runs, April in May (no fee) or once it is over
        month = default_month(sess)
    return sess, month, request.args.get("bus", type=int), request.args.get("driver", type=int)


@bp.route("/collection")
@require("reports.view")
def collection():
    sess, month, bus_id, driver_id = _params()
    st = collection_statement(sess, month, bus_id, driver_id)
    return render_template("reports/collection.html", st=st, sess=sess, month=month, bus_id=bus_id,
                           wa_text=statement_text(st, current_app.config["SCHOOL_NAME"]),
                           driver_id=driver_id,
                           sessions=db.session.scalars(select(AcademicSession).order_by(AcademicSession.start_year.desc())).all(),
                           buses=db.session.scalars(select(Bus).order_by(Bus.name)).all(),
                           drivers=db.session.scalars(select(Driver).order_by(Driver.name)).all())


@bp.route("/collection.<fmt>")
@require("reports.export")
def collection_export(fmt):
    sess, month, bus_id, driver_id = _params()
    st = collection_statement(sess, month, bus_id, driver_id)
    name = f"collection-{month:%Y-%m}" + (f"-{st.bus.name}" if st.bus else "")
    if fmt == "xlsx":
        return send_file(statement_xlsx(st), as_attachment=True, download_name=name + ".xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if fmt == "txt":
        return statement_text(st, current_app.config["SCHOOL_NAME"]), 200, {"Content-Type": "text/plain; charset=utf-8"}
    if fmt == "pdf":
        return send_file(statement_pdf(st, current_app.config["SCHOOL_NAME"]), as_attachment=True,
                         download_name=name + ".pdf", mimetype="application/pdf")
    return ("Unknown format", 404)


@bp.route("/daily-summary")
@require("reports.view")
def daily_summary():
    """One day at a glance: what the owner's evening notification links to. Totals only, no children's names."""
    from datetime import date, timedelta

    from ..services import daily_summary as ds
    from ..services.fees import today
    try:
        day = date.fromisoformat(request.args.get("date") or "")
    except ValueError:
        day = today()
    day = min(day, today())
    return render_template("reports/daily_summary.html", s=ds.build(day), day=day,
                           prev=day - timedelta(days=1), next=day + timedelta(days=1) if day < today() else None)
