from io import BytesIO

from openpyxl import load_workbook

from balseva.models import AuditLog, Student

from .conftest import login


def test_grid_row_save_validates(world, db, client):
    a = world["a"]
    login(client, "office")
    r = client.post(f"/bulk/row/{a.id}", data={"parent_phone": "12345", "parent_name": "P", "class_name": "4",
                                               "division": "a", "admission_no": "A1"})
    assert r.status_code == 422 and "10-digit" in r.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Student, a.id).parent_phone == "9876500001"
    r = client.post(f"/bulk/row/{a.id}", data={"parent_phone": "+91 98765 43210", "parent_name": "Parent A",
                                               "class_name": "4", "division": "a", "admission_no": "A1"})
    assert r.status_code == 200
    db.session.expire_all()
    s = db.session.get(Student, a.id)
    assert (s.parent_phone, s.division, s.admission_no) == ("9876543210", "A", "A1")
    log = db.session.scalar(db.select(AuditLog).where(AuditLog.summary.like("Bulk details%")))
    assert "9876500001" in log.before and "9876543210" in log.after
    # Admission numbers stay unique.
    r = client.post(f"/bulk/row/{world['b'].id}", data={"admission_no": "a1"})
    assert r.status_code == 422


def _download(client, bus_id=None):
    r = client.get("/bulk/export.xlsx" + (f"?bus={bus_id}" if bus_id else ""))
    assert r.status_code == 200
    return load_workbook(BytesIO(r.data))


def _upload(client, wb):
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return client.post("/bulk/import", data={"file": (buf, "filled.xlsx")}, content_type="multipart/form-data")


def test_excel_round_trip_all_or_nothing(world, db, client):
    login(client, "office")
    wb = _download(client)
    ws = wb.active
    assert [c.value for c in ws[1]][:2] == ["Student ID", "Student name"]
    ws.protection.sheet = False
    rows = {r[0].value: r for r in ws.iter_rows(min_row=2)}
    rows[world["a"].id][4].value = "Parent One"
    rows[world["a"].id][6].value = "7"
    rows[world["b"].id][5].value = "not-a-phone"
    r = _upload(client, wb)
    assert r.status_code == 422 and "Nothing was saved" in r.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Student, world["a"].id).parent_name is None
    rows[world["b"].id][5].value = 9123456789  # numbers typed as numbers in Excel are fine
    r = _upload(client, wb)
    assert r.status_code == 302
    db.session.expire_all()
    a, b = db.session.get(Student, world["a"].id), db.session.get(Student, world["b"].id)
    assert a.parent_name == "Parent One" and a.class_name == "7" and b.parent_phone == "9123456789"


def test_upload_rejects_unknown_ids_and_wrong_file(world, db, client):
    login(client, "office")
    wb = _download(client)
    ws = wb.active
    ws.protection.sheet = False
    ws.append([99999, "Nobody", "", "", "X", "9123456789", "", "", ""])
    assert _upload(client, wb).status_code == 422
    r = client.post("/bulk/import", data={"file": (BytesIO(b"junk"), "x.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
