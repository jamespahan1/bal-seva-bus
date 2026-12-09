"""WhatsApp: bulk/individual sends (queued), template mapping, message history, Meta webhook."""
from ..i18n import _, status_label
import json
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from ..extensions import csrf, db
from ..models import Bus, Payment, Student, WhatsAppMessage, WhatsAppOptOut, WhatsAppTemplate
from ..permissions import can, require
from ..services import audit, whatsapp as wa
from ..services.fees import student_balance

bp = Blueprint("whatsapp", __name__, url_prefix="/whatsapp")
hook = Blueprint("whatsapp_hook", __name__)


def _students(args):
    stmt = select(Student).options(selectinload(Student.enrolments), selectinload(Student.fee_rates),
                                   selectinload(Student.bus))
    bus_id = args.get("bus", type=int)
    status = args.get("status", "active")
    if bus_id:
        stmt = stmt.where(Student.bus_id == bus_id)
    if status in ("active", "left"):
        stmt = stmt.where(Student.status == status)
    rows = db.session.scalars(stmt.order_by(Student.name)).all()
    out = []
    for s in rows:
        b = student_balance(s)
        if args.get("due") == "1" and b.net_due <= 0:
            continue
        out.append((s, b, wa.e164(s.parent_phone), wa.is_opted_out(wa.e164(s.parent_phone) or "")))
    return out


@bp.route("/send", methods=["GET", "POST"])
@require("payments.view")
def send():
    wa.ensure_templates()
    if request.method == "POST":
        if not can(current_user, "whatsapp.send"):
            abort(403)
        key = request.form.get("template", "fee_reminder")
        ids = [int(i) for i in request.form.getlist("student_id") if i.isdigit()]
        students = db.session.scalars(select(Student).where(Student.id.in_(ids or [-1]))).all()
        try:
            res = wa.queue(key, students, current_user, text=request.form.get("text"))
            _mark_ai_action(request.form.get("ai_action_id"), f"{len(res.queued)} queued, {len(res.skipped)} skipped")
            db.session.commit()
            return redirect(url_for("whatsapp.batch", batch=res.batch))
        except wa.NotConfigured as exc:
            db.session.rollback()
            flash(str(exc), "warning")
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("whatsapp.send", **request.args))
    key = request.args.get("template", "fee_reminder")
    rows = _students(request.args)
    sample = next((s for s, b, p, o in rows if p), None)
    preview = None
    if (sample is not None and key in wa.TEMPLATES and key not in ("payment_confirmation", "receipt")
            and not wa.TEMPLATES[key].get("owner")):
        preview = wa.render(key, wa.variables(key, sample, text=request.args.get("text") or "<your announcement>"))
    return render_template("whatsapp/send.html", rows=rows, key=key, sendable=sum(1 for r in rows if r[2] and not r[3]), preview=preview, templates=wa.TEMPLATES,
                           buses=db.session.scalars(select(Bus).order_by(Bus.name)).all(), args=request.args,
                           missing=wa.missing_config(), mapped={t.key: t for t in db.session.scalars(select(WhatsAppTemplate))})


@bp.route("/batch/<batch>")
@require("payments.view")
def batch(batch):
    msgs = db.session.scalars(select(WhatsAppMessage).where(WhatsAppMessage.batch == batch)
                              .order_by(WhatsAppMessage.status, WhatsAppMessage.id)).all()
    return render_template("whatsapp/batch.html", msgs=msgs, batch=batch)


@bp.route("/student/<int:student_id>", methods=["POST"])
@require("whatsapp.send")
def send_student(student_id):
    s = db.session.get(Student, student_id) or abort(404)
    key = request.form.get("template", "fee_reminder")
    try:
        res = wa.queue(key, [s], current_user, text=request.form.get("text"))
        db.session.commit()
        if res.skipped:
            flash(_('Not sent: %(reason)s.', reason=status_label(res.skipped[0][1])), "warning")
        else:
            flash(_('WhatsApp message queued.'), "success")
    except (wa.NotConfigured, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "warning")
    return redirect(request.form.get("next") or url_for("students.detail", student_id=s.id))


@bp.route("/payment/<int:payment_id>", methods=["POST"])
@require("whatsapp.send")
def send_payment(payment_id):
    p = db.session.get(Payment, payment_id) or abort(404)
    key = request.form.get("template", "receipt")
    if key not in ("receipt", "payment_confirmation"):
        abort(400)
    try:
        res = wa.queue(key, [p.student], current_user, payment=p)
        db.session.commit()
        flash(_('Not sent: %(reason)s.', reason=status_label(res.skipped[0][1])) if res.skipped else _("Receipt queued for WhatsApp."),
              "warning" if res.skipped else "success")
    except (wa.NotConfigured, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "warning")
    return redirect(url_for("payments.view", payment_id=p.id))


@bp.route("/")
@require("payments.view")
def history():
    q = select(WhatsAppMessage).order_by(WhatsAppMessage.id.desc())
    a = request.args
    if a.get("status"):
        q = q.where(WhatsAppMessage.status == a["status"])
    if a.get("template"):
        q = q.where(WhatsAppMessage.template_key == a["template"])
    if a.get("direction"):
        q = q.where(WhatsAppMessage.direction == a["direction"])
    if a.get("bus", type=int):
        q = q.join(Student, WhatsAppMessage.student_id == Student.id).where(Student.bus_id == a.get("bus", type=int))
    if a.get("q"):
        like = f"%{a['q']}%"
        q = q.outerjoin(Student, WhatsAppMessage.student_id == Student.id) if not a.get("bus") else q
        q = q.where(or_(Student.name.ilike(like), WhatsAppMessage.phone.ilike(like)))
    if a.get("from"):
        q = q.where(WhatsAppMessage.created_at >= date.fromisoformat(a["from"]))
    msgs = db.session.scalars(q.limit(500)).all()
    opt_outs = db.session.scalars(select(WhatsAppOptOut).where(WhatsAppOptOut.opted_out.is_(True))).all()
    counts = {}
    for m in msgs:
        counts[m.status] = counts.get(m.status, 0) + 1
    return render_template("whatsapp/history.html", msgs=msgs, args=a, templates=wa.TEMPLATES, counts=counts,
                           opt_outs=opt_outs, buses=db.session.scalars(select(Bus).order_by(Bus.name)).all(),
                           missing=wa.missing_config())


@bp.route("/templates", methods=["GET", "POST"])
@require("payments.view")
def templates():
    wa.ensure_templates()
    if request.method == "POST":
        if not can(current_user, "whatsapp.send"):
            abort(403)
        for key in wa.TEMPLATES:
            t = wa.template(key)
            before = audit.snapshot(t, ["meta_name", "language", "active"])
            t.meta_name = (request.form.get(f"name_{key}") or "").strip() or None
            t.language = (request.form.get(f"lang_{key}") or "en").strip()[:10]
            t.active = bool(request.form.get(f"active_{key}"))
            t.updated_by_id = current_user.id
            audit.record("update", t, f"WhatsApp template mapping {key}", before=before,
                         after=audit.snapshot(t, ["meta_name", "language", "active"]))
        db.session.commit()
        flash(_('Template mapping saved.'), "success")
        return redirect(url_for("whatsapp.templates"))
    sample = db.session.scalar(select(Student).where(Student.parent_phone.is_not(None)).limit(1))
    previews = {}
    for key, spec in wa.TEMPLATES.items():
        params = [f"[{v}]" for v in spec["vars"]]
        if sample is not None and key in ("fee_reminder", "outstanding", "announcement"):
            params = wa.variables(key, sample, text="Bus 2 will run 15 minutes late tomorrow.")
        if key == "daily_summary":
            from ..services import daily_summary
            from ..services.fees import today
            params = daily_summary.params(daily_summary.build(today()))
        previews[key] = wa.render(key, params)
    return render_template("whatsapp/templates.html", spec=wa.TEMPLATES, previews=previews,
                           mapped={k: wa.template(k) for k in wa.TEMPLATES}, missing=wa.missing_config())


def _mark_ai_action(action_id, result):
    if not action_id or not str(action_id).isdigit():
        return
    from ..services.ai import mark_confirmed
    mark_confirmed(int(action_id), current_user, result)


# ---------------------------------------------------------------- webhook (Meta calls this)

@hook.route("/webhooks/whatsapp", methods=["GET"])
def verify():
    cfg_token = wa.config() and wa.config()["WHATSAPP_VERIFY_TOKEN"]
    if (request.args.get("hub.mode") == "subscribe" and cfg_token
            and request.args.get("hub.verify_token") == cfg_token):
        return request.args.get("hub.challenge", ""), 200
    return "Forbidden", 403


@hook.route("/webhooks/whatsapp", methods=["POST"])
@csrf.exempt
def receive():
    raw = request.get_data()
    if not wa.verify_signature(raw, request.headers.get("X-Hub-Signature-256")):
        return "Invalid signature", 403
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return "Bad JSON", 400
    stats = wa.handle_webhook(data)
    db.session.commit()
    return stats, 200
