"""Vehicle document hub (item 17): RC, insurance, permit, fitness, PUC, road tax and "other" documents per bus.

* Each document is a VehicleDocument row with its pages (photos or PDFs) in the separate documents storage area
  (services/storage.py: UPLOAD_DIR/documents/), served only through blueprints/documents.py to documents.view.
* Renewing keeps history: the new version becomes current, the old one stays with is_current False and
  superseded_by_id pointing at its successor. Deleting the current version (a mistaken renewal) brings the previous
  version back.
* Status: expired (expiry before today), expiring (within 30 days), valid (later, or no expiry date).
* The dashboard, the expiry alerts and the owner's daily summary read the current versions from here; the old
  insurance/permit/fitness/PUC columns on buses were copied in by migration b3c6d2e8f4a9 and are no longer used.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..i18n import _
from ..models import DOC_TYPES, Bus, VehicleDocument, VehicleDocumentFile, utcnow
from . import audit
from .fees import today
from .uploads import UploadError, store_upload

EXPIRING_DAYS = 30
MAX_PAGES = 20
STANDARD_TYPES = ("rc", "insurance", "permit", "fitness", "puc", "road_tax")
NO_EXPIRY_TYPES = ("rc", "other")  # expiry is optional for these
ICONS = {"rc": "bi-card-heading", "insurance": "bi-shield-check", "permit": "bi-file-earmark-text",
         "fitness": "bi-clipboard-check", "puc": "bi-cloud-haze2", "road_tax": "bi-receipt", "other": "bi-file-earmark"}
STATUSES = ("valid", "expiring", "expired")


class DocumentError(ValueError):
    pass


def status(doc: VehicleDocument, on: date | None = None) -> str:
    on = on or today()
    if doc.expiry_date is None:
        return "valid"
    if doc.expiry_date < on:
        return "expired"
    if doc.expiry_date <= on + timedelta(days=EXPIRING_DAYS):
        return "expiring"
    return "valid"


def days_left(doc: VehicleDocument) -> int | None:
    return None if doc.expiry_date is None else (doc.expiry_date - today()).days


def current(bus_ids=None, active_buses_only=True) -> list[VehicleDocument]:
    q = (select(VehicleDocument).join(Bus).where(VehicleDocument.is_current.is_(True), VehicleDocument.deleted_at.is_(None))
         .options(selectinload(VehicleDocument.files), selectinload(VehicleDocument.bus))
         .order_by(Bus.name, VehicleDocument.doc_type, VehicleDocument.custom_name))
    if active_buses_only:
        q = q.where(Bus.active.is_(True))
    if bus_ids is not None:
        q = q.where(VehicleDocument.bus_id.in_(list(bus_ids) or [-1]))
    docs = db.session.scalars(q).all()
    order = {t: i for i, t in enumerate(DOC_TYPES)}
    return sorted(docs, key=lambda d: (d.bus.name.lower(), order.get(d.doc_type, 99), (d.custom_name or "").lower()))


def current_of(bus_id: int, doc_type: str, custom_name: str | None = None) -> VehicleDocument | None:
    q = select(VehicleDocument).where(VehicleDocument.bus_id == bus_id, VehicleDocument.doc_type == doc_type,
                                      VehicleDocument.is_current.is_(True), VehicleDocument.deleted_at.is_(None))
    if doc_type == "other":
        q = q.where(db.func.lower(VehicleDocument.custom_name) == (custom_name or "").strip().lower())
    return db.session.scalars(q.order_by(VehicleDocument.id.desc())).first()


def by_bus(bus_ids=None) -> dict[int, dict[str, VehicleDocument]]:
    """{bus_id: {doc_type: current document}} for the standard types (bus list columns)."""
    out: dict[int, dict[str, VehicleDocument]] = {}
    for d in current(bus_ids, active_buses_only=False):
        if d.doc_type != "other":
            out.setdefault(d.bus_id, {}).setdefault(d.doc_type, d)
    return out


def history(doc: VehicleDocument) -> list[VehicleDocument]:
    """The previous versions of a document, newest first."""
    out, cur, seen = [], doc, {doc.id}
    while True:
        prev = db.session.scalars(select(VehicleDocument).where(VehicleDocument.superseded_by_id == cur.id,
                                                                VehicleDocument.deleted_at.is_(None))
                                  .order_by(VehicleDocument.id.desc())).first()
        if prev is None or prev.id in seen:
            return out
        out.append(prev)
        seen.add(prev.id)
        cur = prev


def latest_version(doc: VehicleDocument) -> VehicleDocument:
    cur, seen = doc, set()
    while cur.superseded_by_id and cur.id not in seen:
        seen.add(cur.id)
        nxt = db.session.get(VehicleDocument, cur.superseded_by_id)
        if nxt is None:
            break
        cur = nxt
    return cur


def expiring(within_days: int = EXPIRING_DAYS) -> list[VehicleDocument]:
    """Current documents of active buses that are expired or expire within the given days, soonest first."""
    limit = today() + timedelta(days=within_days)
    return sorted((d for d in current() if d.expiry_date and d.expiry_date <= limit), key=lambda d: d.expiry_date)


def counts(docs) -> dict[str, int]:
    c = {s: 0 for s in STATUSES}
    for d in docs:
        c[status(d)] += 1
    return c


# ---------------------------------------------------------------- changes

def _date(value, label):
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise DocumentError(_("Check the %(field)s", field=label))


def _fill(doc: VehicleDocument, form, renewing=False):
    if not renewing:
        doc_type = (form.get("doc_type") or doc.doc_type or "").strip()
        if doc_type not in DOC_TYPES:
            raise DocumentError(_("Choose the document type"))
        doc.doc_type = doc_type
        doc.custom_name = ((form.get("custom_name") or "").strip()[:80] or None) if doc_type == "other" else None
        if doc_type == "other" and not doc.custom_name:
            raise DocumentError(_("Enter the name of the document"))
    doc.number = (form.get("number") or "").strip()[:60] or None
    doc.issue_date = _date(form.get("issue_date"), _("issue date"))
    doc.expiry_date = _date(form.get("expiry_date"), _("expiry date"))
    doc.notes = (form.get("notes") or "").strip() or None
    if doc.expiry_date is None and doc.doc_type not in NO_EXPIRY_TYPES:
        raise DocumentError(_("Enter the expiry date"))
    if doc.issue_date and doc.expiry_date and doc.expiry_date < doc.issue_date:
        raise DocumentError(_("The expiry date is before the issue date"))
    if doc.issue_date and doc.issue_date > today():
        raise DocumentError(_("The issue date cannot be in the future"))


def _add_files(doc: VehicleDocument, uploads, actor):
    uploads = [u for u in (uploads or []) if u and getattr(u, "filename", None)]
    if len(doc.files) + len(uploads) > MAX_PAGES:
        raise DocumentError(_("At most %(num)s pages per document", num=MAX_PAGES))
    pos = max((f.position for f in doc.files), default=0)
    for up in uploads:
        try:
            sf = store_upload(up, "vehicle_doc", allow_pdf=True, user=actor)
        except UploadError as exc:
            raise DocumentError(f"{up.filename}: {exc}")
        pos += 1
        doc.files.append(VehicleDocumentFile(file_id=sf.id, position=pos))


def _snap(doc):
    out = audit.snapshot(doc, ["doc_type", "custom_name", "number", "issue_date", "expiry_date", "notes"])
    out["pages"] = [f.file_id for f in doc.files]
    return out


def create(bus: Bus, form, uploads, actor) -> VehicleDocument:
    doc = VehicleDocument(bus_id=bus.id, created_by_id=actor.id, updated_by_id=actor.id, source="office", is_current=True)
    _fill(doc, form)
    if current_of(bus.id, doc.doc_type, doc.custom_name) is not None:
        raise DocumentError(_("This bus already has this document. Open it and choose Renew to add the new one."))
    db.session.add(doc)
    _add_files(doc, uploads, actor)
    db.session.flush()
    audit.record("create", doc, f"Bus {bus.name}: document {doc.doc_type} #{doc.id} added", actor=actor)
    return doc


def edit(doc: VehicleDocument, form, uploads, actor, remove_file_ids=()) -> VehicleDocument:
    """Correct this version (a typo, a missing page). A renewal is renew(), which keeps the old version."""
    if doc.deleted_at is not None:
        raise DocumentError(_("This document was deleted"))
    before = _snap(doc)
    old_type, old_name = doc.doc_type, doc.custom_name
    _fill(doc, form, renewing=not doc.is_current)
    if doc.is_current and (doc.doc_type, (doc.custom_name or "").lower()) != (old_type, (old_name or "").lower()):
        other = current_of(doc.bus_id, doc.doc_type, doc.custom_name)
        if other is not None and other.id != doc.id:
            raise DocumentError(_("This bus already has this document. Open it and choose Renew to add the new one."))
    remove = {int(i) for i in remove_file_ids if str(i).isdigit()}
    removed = [f.file_id for f in doc.files if f.id in remove]
    doc.files = [f for f in doc.files if f.id not in remove]
    _add_files(doc, uploads, actor)
    doc.updated_by_id = actor.id
    db.session.flush()
    audit.record("update", doc, f"Bus {doc.bus.name}: document {doc.doc_type} #{doc.id} edited"
                 + (f", pages removed (files {removed})" if removed else ""), before=before, after=_snap(doc), actor=actor)
    return doc


def renew(doc: VehicleDocument, form, uploads, actor, source="office", expense_id=None) -> VehicleDocument:
    """Add the renewed document as the new current version; the old one is kept as a previous version."""
    if not doc.is_current or doc.deleted_at is not None:
        raise DocumentError(_("Only the current version can be renewed"))
    new = VehicleDocument(bus_id=doc.bus_id, doc_type=doc.doc_type, custom_name=doc.custom_name, is_current=True,
                          source=source, expense_id=expense_id, created_by_id=actor.id if actor else None,
                          updated_by_id=actor.id if actor else None)
    _fill(new, form, renewing=True)
    db.session.add(new)
    _add_files(new, uploads, actor)
    db.session.flush()
    doc.is_current = False
    doc.superseded_by_id = new.id
    db.session.flush()
    audit.record("update", new, f"Bus {doc.bus.name}: document {doc.doc_type} renewed, #{doc.id} -> #{new.id}",
                 before=_snap(doc), after=_snap(new), actor=actor)
    return new


def delete(doc: VehicleDocument, actor) -> VehicleDocument | None:
    """Delete a version entered by mistake. Deleting the current version brings back the previous one (returned).
    The row and its files are kept (deleted_at) so the audit log can point at them."""
    if doc.deleted_at is not None:
        raise DocumentError(_("This document was deleted"))
    prev = history(doc)[0] if doc.is_current else None
    doc.deleted_at = utcnow()
    if doc.is_current:
        doc.is_current = False
        if prev is not None:
            prev.is_current = True
            prev.superseded_by_id = None
    else:  # a previous version: the chain skips it (older -> doc -> newer becomes older -> newer)
        for older in db.session.scalars(select(VehicleDocument).where(VehicleDocument.superseded_by_id == doc.id)):
            older.superseded_by_id = doc.superseded_by_id
    db.session.flush()
    audit.record("delete", doc, f"Bus {doc.bus.name}: document {doc.doc_type} #{doc.id} deleted"
                 + (f", #{prev.id} is current again" if prev else ""), before=_snap(doc), actor=actor)
    return prev


def from_expense(e, actor) -> VehicleDocument | None:
    """An approved insurance / permit / fitness / PUC expense with a new expiry date renews that bus document
    (replaces the old update of the bus columns). Nothing changes when the hub already has that expiry."""
    field = e.category.document_field if e.category else None
    if not field or field not in DOC_TYPES or not e.bus_id or not e.document_expiry:
        return None
    cur = current_of(e.bus_id, field)
    form = {"number": e.document_no or (cur.number if cur else ""), "expiry_date": e.document_expiry.isoformat(),
            "issue_date": "", "notes": _("From expense #%(id)s", id=e.id)}
    if cur is not None:
        if cur.expiry_date == e.document_expiry and (not e.document_no or e.document_no == cur.number):
            return cur
        return renew(cur, form, [], actor, source="expense", expense_id=e.id)
    bus = db.session.get(Bus, e.bus_id)
    doc = VehicleDocument(bus_id=e.bus_id, doc_type=field, is_current=True, source="expense", expense_id=e.id,
                          created_by_id=actor.id if actor else None, updated_by_id=actor.id if actor else None)
    _fill(doc, form, renewing=True)
    db.session.add(doc)
    db.session.flush()
    audit.record("create", doc, f"Bus {bus.name}: document {field} #{doc.id} from expense #{e.id}", actor=actor)
    return doc


@dataclass
class Alert:
    doc: VehicleDocument
    state: str  # expired | expiring

    @property
    def days(self) -> int:
        return (self.doc.expiry_date - today()).days


def alerts(within_days: int = EXPIRING_DAYS) -> list[Alert]:
    return [Alert(d, status(d)) for d in expiring(within_days)]


def summary_lines(within_days: int = EXPIRING_DAYS) -> list[str]:
    """Short English lines for the owner's daily summary notification."""
    from ..models import DOC_TYPE_LABELS
    out = []
    for a in alerts(within_days):
        d = a.doc
        name = d.custom_name if d.doc_type == "other" and d.custom_name else str(DOC_TYPE_LABELS[d.doc_type])
        when = f"expired {d.expiry_date:%d %b}" if a.state == "expired" else f"expires {d.expiry_date:%d %b}"
        out.append(f"{d.bus.name} {name} {when}")
    return out
