"""Vehicle document hub (item 17) and Service & maintenance instead of Conductors (item 18). Synthetic data only."""
import io
from datetime import date, timedelta
from decimal import Decimal

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from balseva.models import (Bus, Conductor, Expense, JournalEntry, OdometerReading, ServiceEntry, StoredFile,
                            VehicleDocument)
from balseva.services import documents, maintenance
from balseva.services import expenses as exp

from .conftest import login

TODAY = date(2026, 11, 15)  # conftest FIXED_TODAY


def _jpeg(color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), color).save(buf, "JPEG")
    return buf.getvalue()


def _fs(data=None, name="page.jpg"):
    return FileStorage(io.BytesIO(data or _jpeg()), filename=name)


PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def _doc(world, doc_type="insurance", expiry="2027-06-30", number="POL-1", files=(), **kw):
    form = {"doc_type": doc_type, "number": number, "expiry_date": expiry, **kw}
    return documents.create(world["bus1"], form, list(files), world["users"]["admin"])


# ---------------------------------------------------------------- documents: versioning

def test_renewal_keeps_previous_version_with_its_files(world, db, app):
    admin = world["users"]["admin"]
    old = _doc(world, files=[_fs(), _fs(PDF, "policy.pdf")])
    assert len(old.files) == 2 and {f.file.content_type for f in old.files} == {"image/jpeg", "application/pdf"}
    new = documents.renew(old, {"number": "POL-2", "issue_date": "2026-11-01", "expiry_date": "2027-11-01"},
                          [_fs()], admin)
    db.session.commit()
    assert new.is_current and not old.is_current and old.superseded_by_id == new.id
    assert documents.current_of(world["bus1"].id, "insurance").id == new.id
    assert [d.id for d in documents.history(new)] == [old.id]
    # A third version: history newest first.
    third = documents.renew(new, {"number": "POL-3", "expiry_date": "2028-11-01"}, [], admin)
    assert [d.id for d in documents.history(third)] == [new.id, old.id]
    assert documents.latest_version(old).id == third.id
    # Deleting a mistaken renewal brings the previous version back.
    back = documents.delete(third, admin)
    assert back.id == new.id and new.is_current and new.superseded_by_id is None
    assert [d.id for d in documents.history(new)] == [old.id]


def test_previous_version_viewable_and_downloadable(world, db, client):
    admin = world["users"]["admin"]
    old = _doc(world, files=[_fs(PDF, "old.pdf")])
    new = documents.renew(old, {"number": "POL-2", "expiry_date": "2027-11-01"}, [], admin)
    db.session.commit()
    login(client, "office")
    page = client.get(f"/documents/{new.id}").get_data(as_text=True)
    assert "POL-1" in page and f"/documents/{old.id}" in page  # listed as a previous version
    r = client.get(f"/documents/{old.id}")
    assert r.status_code == 200 and "Previous version" in r.get_data(as_text=True)
    dl = client.get(f"/documents/file/{old.files[0].id}?download=1")
    assert dl.status_code == 200 and dl.data.startswith(b"%PDF") and "attachment" in dl.headers["Content-Disposition"]


def test_one_current_document_per_type_and_validation(world, db):
    _doc(world)
    with pytest.raises(documents.DocumentError):
        _doc(world)  # renew instead
    with pytest.raises(documents.DocumentError):
        _doc(world, doc_type="permit", expiry="")  # expiry required except RC / other
    rc = _doc(world, doc_type="rc", expiry="", number="MH14AA0001")
    assert rc.expiry_date is None and documents.status(rc) == "valid"
    with pytest.raises(documents.DocumentError):
        _doc(world, doc_type="other", expiry="")  # needs a name
    a = _doc(world, doc_type="other", expiry="", custom_name="Speed governor")
    b = _doc(world, doc_type="other", expiry="", custom_name="Fire extinguisher")
    assert a.type_label == "Speed governor" and b.id != a.id


def test_document_files_live_in_their_own_folder(world, db, app):
    doc = _doc(world, files=[_fs()])
    sf = doc.files[0].file
    assert sf.kind == "vehicle_doc"
    import os
    up = app.config["UPLOAD_DIR"]
    assert os.path.exists(os.path.join(up, "documents", sf.storage_key))
    assert not os.path.exists(os.path.join(up, "files", sf.storage_key))
    # Photos are compressed like other uploads (re-encoded JPEG, metadata dropped).
    big = io.BytesIO()
    Image.new("RGB", (3000, 2000), (10, 120, 200)).save(big, "PNG")
    doc2 = _doc(world, doc_type="permit", files=[_fs(big.getvalue(), "big.png")])
    f = doc2.files[0].file
    assert f.content_type == "image/jpeg" and max(f.width, f.height) == 2000


def test_backup_and_restore_carry_document_files(world, db, app, tmp_path):
    from balseva.services.backup import create_backup, restore_backup
    doc = _doc(world, files=[_fs()])
    db.session.commit()
    import os
    import shutil
    key = doc.files[0].file.storage_key
    path = os.path.join(app.config["UPLOAD_DIR"], "documents", key)
    original = open(path, "rb").read()
    archive = create_backup(app.config["SQLALCHEMY_DATABASE_URI"], app.config["UPLOAD_DIR"], str(tmp_path / "bk"))
    db.session.remove()
    shutil.rmtree(os.path.join(app.config["UPLOAD_DIR"], "documents"))
    restore_backup(str(archive), app.config["SQLALCHEMY_DATABASE_URI"], app.config["UPLOAD_DIR"])
    assert open(path, "rb").read() == original


# ---------------------------------------------------------------- documents: access

@pytest.mark.parametrize("user,code", [("driver1", 403), ("accounts", 403), ("office", 200), ("root", 200)])
def test_document_access_by_role(world, db, client, user, code):
    doc = _doc(world, files=[_fs()])
    db.session.commit()
    login(client, user)
    page = doc.files[0]
    for url in ("/documents/", f"/documents/bus/{world['bus1'].id}", f"/documents/{doc.id}",
                f"/documents/file/{page.id}", f"/files/{page.file_id}"):
        r = client.get(url)
        if user == "driver1":  # drivers are confined to the driver portal: refused or sent home, never served
            assert r.status_code in (302, 403), url
            assert b"\xff\xd8" not in r.data[:4]
        else:
            assert r.status_code == code, url


def test_driver_file_route_never_serves_documents(world, db, client):
    driver = world["users"]["driver1"]
    doc = documents.create(world["bus1"], {"doc_type": "puc", "expiry_date": "2027-01-01"}, [_fs()], driver)
    db.session.commit()
    assert doc.files[0].file.uploaded_by_id == driver.id
    login(client, "driver1")
    assert client.get(f"/driver/files/{doc.files[0].file_id}").status_code == 403


def test_logged_out_refused(world, db, client):
    doc = _doc(world, files=[_fs()])
    db.session.commit()
    client.post("/logout")
    for url in ("/documents/", f"/documents/{doc.id}", f"/documents/file/{doc.files[0].id}", f"/files/{doc.files[0].file_id}",
                "/service/"):
        r = client.get(url)
        assert r.status_code in (302, 401) and b"\xff\xd8" not in r.data[:4], url


def test_driver_menu_has_no_documents(world, client):
    login(client, "driver1")
    html = client.get("/driver/").get_data(as_text=True)
    assert "/documents" not in html and "/service" not in html


def test_accountant_cannot_edit_service_or_documents(world, db, client):
    login(client, "accounts")
    assert client.get("/service/").status_code == 200  # reads the log
    assert client.get("/service/new").status_code == 403
    assert client.post("/documents/new", data={"bus_id": world["bus1"].id}).status_code == 403


# ---------------------------------------------------------------- documents: status, dashboard, summary

def test_expiry_status(world, db):
    d = _doc(world, expiry=(TODAY + timedelta(days=60)).isoformat())
    assert documents.status(d) == "valid"
    d.expiry_date = TODAY + timedelta(days=30)
    assert documents.status(d) == "expiring"
    d.expiry_date = TODAY
    assert documents.status(d) == "expiring"
    d.expiry_date = TODAY - timedelta(days=1)
    assert documents.status(d) == "expired"


def test_filters_dashboard_and_daily_summary_use_hub(world, db, client):
    _doc(world, doc_type="permit", expiry=(TODAY - timedelta(days=2)).isoformat(), number="PRM-X")
    _doc(world, doc_type="puc", expiry=(TODAY + timedelta(days=10)).isoformat(), number="PUC-X")
    _doc(world, doc_type="fitness", expiry=(TODAY + timedelta(days=200)).isoformat(), number="FIT-X")
    db.session.commit()
    login(client, "office")
    html = client.get("/documents/?status=expired").get_data(as_text=True)
    assert "PRM-X" in html and "PUC-X" not in html and "FIT-X" not in html
    html = client.get("/documents/?status=expiring").get_data(as_text=True)
    assert "PUC-X" in html and "PRM-X" not in html
    dash = client.get("/dashboard").get_data(as_text=True)
    assert "Permit / school bus permit · Bus A" in dash and "PUC · Bus A" in dash and "Fitness certificate · Bus A" not in dash
    from balseva.services import daily_summary as ds
    s = ds.build(TODAY)
    body = ds.push_body(s)
    assert "Bus A Permit / school bus permit expired" in body and "Bus A PUC expires" in body
    assert "Fitness" not in body
    assert "PRM-X" in client.get("/reports/daily-summary").get_data(as_text=True)


def test_migration_copies_bus_documents(tmp_path):
    """The migration moves the old insurance/permit/fitness/PUC columns into the hub (nothing lost)."""
    from flask_migrate import downgrade, upgrade
    from sqlalchemy import text

    from balseva import create_app
    from balseva.extensions import db as _db
    from tests.conftest import TEST_DATABASE_URL
    if TEST_DATABASE_URL:
        pytest.skip("runs on SQLite only (builds its own database)")
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'mig.db'}"})
    with app.app_context():
        upgrade(revision="a7d4e9c2b5f1")
        with _db.engine.begin() as c:
            c.execute(text("INSERT INTO buses (name, insurance_no, insurance_expiry, permit_no, puc_expiry, active, created_at)"
                           " VALUES ('Old 1', 'INS-9', '2027-02-01', ' ', '2026-12-31', 1, '2026-01-01')"))
            c.execute(text("INSERT INTO buses (name, active, created_at) VALUES ('Old 2', 1, '2026-01-01')"))
        upgrade()
        with _db.engine.connect() as c:
            rows = c.execute(text("SELECT doc_type, number, expiry_date, is_current, source FROM vehicle_documents "
                                  "ORDER BY doc_type")).all()
        assert [(r[0], r[1], str(r[2]), bool(r[3]), r[4]) for r in rows] == [
            ("insurance", "INS-9", "2027-02-01", True, "migrated"), ("puc", None, "2026-12-31", True, "migrated")]
        downgrade(revision="a7d4e9c2b5f1")
        _db.engine.dispose()


# ---------------------------------------------------------------- service & maintenance: expense sync

def _service(world, amount="4500", **kw):
    form = {"bus_id": str(world["bus1"].id), "service_date": "2026-11-10", "service_type": "regular",
            "garage": "Synthetic Garage", "work_done": "Oil and filters", "amount": amount, "paid_from": "cash",
            "odometer_km": "40000", **kw}
    return maintenance.create(form, [], world["users"]["admin"])


def _live(entry, db):
    return db.session.scalars(db.select(Expense).where(Expense.service_entry_id == entry.id,
                                                       Expense.status == "approved")).all()


def test_service_entry_creates_exactly_one_expense(world, db, client):
    entry = _service(world)
    db.session.commit()
    live = _live(entry, db)
    assert len(live) == 1
    e = live[0]
    assert e.amount == Decimal("4500") and e.category.name == "Maintenance" and e.source == "service"
    assert e.bus_id == world["bus1"].id and e.vendor == "Synthetic Garage" and e.expense_date == date(2026, 11, 10)
    assert db.session.scalar(db.select(db.func.count(JournalEntry.id)).where(JournalEntry.expense_id == e.id)) == 1
    login(client, "office")
    listing = client.get("/expenses/").get_data(as_text=True)
    assert listing.count(f"/expenses/{e.id}\"") == 1
    detail = client.get(f"/expenses/{e.id}").get_data(as_text=True)
    assert f"/service/{entry.id}" in detail  # link back
    assert f"/expenses/{e.id}" in client.get(f"/service/{entry.id}").get_data(as_text=True)


def test_service_entry_without_amount_has_no_expense(world, db):
    entry = _service(world, amount="")
    assert _live(entry, db) == [] and entry.amount is None


def test_edit_keeps_one_expense_in_sync(world, db):
    admin = world["users"]["admin"]
    entry = _service(world)
    first = _live(entry, db)[0]
    base = {"bus_id": str(world["bus1"].id), "service_date": "2026-11-10", "service_type": "regular",
            "garage": "Synthetic Garage", "paid_from": "cash", "odometer_km": "40000"}
    # Text only: the same expense is updated in place.
    maintenance.update(entry, {**base, "amount": "4500", "work_done": "Oil, filters, wipers"}, [], admin)
    assert [e.id for e in _live(entry, db)] == [first.id] and "wipers" in first.description
    # Amount: the old expense is reversed and one corrected expense posted.
    maintenance.update(entry, {**base, "amount": "5200", "work_done": "x"}, [], admin)
    live = _live(entry, db)
    assert len(live) == 1 and live[0].amount == Decimal("5200") and live[0].corrects_expense_id == first.id
    assert db.session.get(Expense, first.id).status == "reversed"
    # Bus moved: again exactly one, on the new bus.
    maintenance.update(entry, {**base, "bus_id": str(world["bus2"].id), "amount": "5200"}, [], admin)
    live = _live(entry, db)
    assert len(live) == 1 and live[0].bus_id == world["bus2"].id
    # Amount removed: no live expense.
    maintenance.update(entry, {**base, "amount": ""}, [], admin)
    assert _live(entry, db) == []
    # Totals: only one approved expense ever counted at a time.
    total = db.session.scalar(db.select(db.func.sum(Expense.amount)).where(Expense.service_entry_id == entry.id,
                                                                           Expense.status == "approved"))
    assert total is None


def test_delete_reverses_expense_and_hides_entry(world, db, client):
    entry = _service(world)
    e = _live(entry, db)[0]
    maintenance.delete(entry, world["users"]["admin"])
    db.session.commit()
    assert db.session.get(Expense, e.id).status == "reversed" and entry.deleted_at is not None
    login(client, "office")
    assert client.get(f"/service/{entry.id}").status_code == 404
    assert "Synthetic Garage" not in client.get("/service/?session=all").get_data(as_text=True)


def test_linked_expense_only_changes_from_service_entry(world, db):
    entry = _service(world)
    e = _live(entry, db)[0]
    with pytest.raises(exp.ExpenseError):
        exp.reverse(e, world["users"]["admin"], "no")
    with pytest.raises(exp.ExpenseError):
        exp.correct(e, world["users"]["admin"], {"amount": "1"}, "no")


def test_approved_driver_bill_becomes_service_entry_without_second_expense(world, db, client):
    driver, admin = world["users"]["driver1"], world["users"]["admin"]
    cat = next(c for c in exp.categories() if c.name == "Maintenance")
    bill = exp.submit_by_driver(driver, world["bus1"], {"expense_date": "2026-11-12", "amount": "1850",
                                                         "category_id": str(cat.id), "vendor": "Synthetic Auto",
                                                         "description": "Brake pads"}, None)
    from balseva.services import ledger
    bill.paid_from_account_id = ledger.account("cash").id
    exp.approve(bill, admin)
    db.session.commit()
    before = db.session.scalar(db.select(db.func.count(Expense.id)))
    login(client, "office")
    assert f"/service/new?expense={bill.id}" in client.get(f"/expenses/{bill.id}").get_data(as_text=True)
    r = client.post(f"/service/new?expense={bill.id}", data={
        "bus_id": world["bus1"].id, "service_date": "2026-11-12", "service_type": "brakes",
        "garage": "Synthetic Auto", "work_done": "Brake pads"})
    assert r.status_code == 302
    entry = db.session.scalars(db.select(ServiceEntry)).one()
    assert db.session.scalar(db.select(db.func.count(Expense.id))) == before
    assert db.session.get(Expense, bill.id).service_entry_id == entry.id and entry.amount == Decimal("1850")
    with pytest.raises(maintenance.ServiceError):
        maintenance.linkable_expense(bill.id)  # already linked


def test_service_form_round_trip(world, db, client):
    login(client, "office")
    r = client.post("/service/new", data={
        "bus_id": world["bus1"].id, "service_date": "2026-11-14", "service_type": "tyres", "garage": "Synthetic Tyres",
        "work_done": "Two rear tyres", "amount": "21000", "paid_from": "bank", "odometer_km": "41000",
        "next_due_date": "2027-05-01", "next_due_km": "51000",
        "files": [(io.BytesIO(_jpeg()), "bill.jpg"), (io.BytesIO(PDF), "bill.pdf")]},
        content_type="multipart/form-data")
    assert r.status_code == 302
    entry = db.session.scalars(db.select(ServiceEntry)).one()
    assert len(entry.files) == 2 and entry.files[0].file.kind == "service_bill"
    e = _live(entry, db)[0]
    assert e.bill_file_id == entry.files[0].file_id and e.paid_from.code == "bank"
    assert client.get("/service/").status_code == 200 and "Synthetic Tyres" in client.get("/service/").get_data(as_text=True)
    assert client.get(f"/service/{entry.id}/edit").status_code == 200


def test_service_validation(world, db):
    with pytest.raises(maintenance.ServiceError):
        _service(world, service_date="2026-12-01")  # future
    with pytest.raises(maintenance.ServiceError):
        _service(world, service_type="painting")
    with pytest.raises(maintenance.ServiceError):
        _service(world, next_due_km="39000")  # below odometer
    with pytest.raises(maintenance.ServiceError):
        _service(world, amount="100", paid_from="")


# ---------------------------------------------------------------- next service due

def _odo(db, bus, day, km, kind="end"):
    db.session.add(OdometerReading(bus_id=bus.id, day=day, kind=kind, km=Decimal(km)))
    db.session.flush()


def test_next_service_due_by_date_and_km(world, db):
    bus = world["bus1"]
    entry = _service(world, next_due_date=(TODAY + timedelta(days=30)).isoformat(), next_due_km="45000")
    d = maintenance.next_due(bus.id)
    assert d.km_now is None and d.km_left is None and d.days_left == 30 and d.state == "later"
    _odo(db, bus, TODAY - timedelta(days=1), "44400")
    d = maintenance.next_due(bus.id)
    assert d.km_now == Decimal("44400") and d.km_left == Decimal("600") and d.state == "later"
    _odo(db, bus, TODAY, "44520")  # 480 km to go: due soon
    assert maintenance.next_due(bus.id).state == "soon"
    _odo(db, bus, TODAY + timedelta(days=1), "45010")  # past the km
    assert maintenance.next_due(bus.id).state == "overdue"
    entry.next_due_km = None
    entry.next_due_date = TODAY + timedelta(days=7)
    assert maintenance.next_due(bus.id).state == "soon"
    entry.next_due_date = TODAY - timedelta(days=1)
    d = maintenance.next_due(bus.id)
    assert d.state == "overdue" and d.days_left == -1
    assert any("Bus A service due 1 days overdue" in line for line in maintenance.summary_lines())


def test_latest_entry_with_a_due_counts_and_shows_on_dashboard(world, db, client):
    _service(world, service_date="2026-10-01", next_due_date="2026-11-17")
    _service(world, service_date="2026-11-05", service_type="tyres", amount="900")  # no next due: does not cancel it
    db.session.commit()
    d = maintenance.next_due(world["bus1"].id)
    assert d.entry.service_date == date(2026, 10, 1) and d.state == "soon"
    login(client, "office")
    assert "Service due" in client.get("/dashboard").get_data(as_text=True)
    from balseva.services import daily_summary as ds
    assert "Service: Bus A service due in 2 days" in ds.push_body(ds.build(TODAY))
    _service(world, service_date="2026-11-12", next_due_date="2027-05-12")  # a newer service resets it
    assert maintenance.next_due(world["bus1"].id).state == "later"
    assert maintenance.due_list() == []


# ---------------------------------------------------------------- conductors hidden, data kept

def test_conductors_hidden_but_kept(world, db, client):
    c = Conductor(name="Synthetic Conductor")
    db.session.add(c)
    db.session.flush()
    world["bus1"].conductor_id = c.id
    db.session.commit()
    login(client, "root")
    dash = client.get("/dashboard").get_data(as_text=True)
    assert "Conductors" not in dash and "/masters/conductors" not in dash
    assert client.get("/masters/conductors").status_code == 404
    form = client.get(f"/masters/buses/{world['bus1'].id}/edit").get_data(as_text=True)
    assert "conductor" not in form.lower()
    assert "conductor" not in client.get("/masters/buses").get_data(as_text=True).lower()
    assert "conductor" not in client.get("/masters/routes/new").get_data(as_text=True).lower()
    # Saving the bus form leaves the stored conductor untouched.
    r = client.post(f"/masters/buses/{world['bus1'].id}/edit", data={"name": "Bus A", "registration_no": "MH14AA0001",
                                                                      "driver_id": world["d1"].id})
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(Bus, world["bus1"].id).conductor_id == c.id
    assert db.session.scalar(db.select(db.func.count(Conductor.id))) == 1


def test_data_reset_keeps_documents_on_clear_transactions(world, db, app):
    from balseva.services import datareset
    doc = _doc(world, files=[_fs()])
    entry_id, doc_id = _service(world).id, doc.id
    db.session.commit()
    c, keys = datareset.perform("transactions", world["users"]["superadmin"])
    db.session.commit()
    assert c.get("service") == 1 and c.get("expenses", 0) >= 1
    assert db.session.get(VehicleDocument, doc_id) is not None
    assert db.session.scalar(db.select(db.func.count(StoredFile.id)).where(StoredFile.kind == "vehicle_doc")) == 1
    assert db.session.get(ServiceEntry, entry_id) is None
    c, keys = datareset.perform("everything", world["users"]["superadmin"])
    db.session.commit()
    assert c.get("documents") == 1 and any(k.startswith("vehicle_doc/") for k in keys)
    assert datareset.remove_files(keys) >= 1


def test_service_entry_in_closed_session_refused(world, db):
    from balseva.services.sessions import create_session
    old = create_session(2025)
    old.is_closed = True
    db.session.flush()
    with pytest.raises(maintenance.ServiceError):
        _service(world, service_date="2026-03-10")  # session 2025-26, closed
    entry = _service(world)  # current session: fine
    assert len(_live(entry, db)) == 1


def test_service_list_follows_viewed_session(world, db, client):
    _service(world, service_date="2026-11-10", garage="Garage Now")
    from balseva.services.sessions import create_session
    create_session(2025)
    _service(world, service_date="2026-03-10", garage="Garage Before")
    db.session.commit()
    login(client, "office")
    html = client.get("/service/").get_data(as_text=True)
    assert "Garage Now" in html and "Garage Before" not in html
    html = client.get("/service/?session=all").get_data(as_text=True)
    assert "Garage Now" in html and "Garage Before" in html
