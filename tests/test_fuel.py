"""Fuel: mileage maths, OCR (mocked) and no-key paths, approval flow, duplicates, uploads."""
import io
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PIL import Image

from balseva.models import Expense, FuelEntry, JournalEntry, StoredFile
from balseva.money import D
from balseva.services import fuel, ocr
from balseva.services.uploads import UploadError, read_file, store_upload

from .conftest import login


def E(i, day, odo, litres, amount, full):
    return FuelEntry(id=i, bus_id=1, status="approved", fill_date=date(2026, 9, day),
                     odometer_km=Decimal(odo) if odo is not None else None, litres=Decimal(litres),
                     amount=D(amount), full_tank=full)


# ---------------------------------------------------------------- mileage maths

def test_full_to_full_mileage_with_partial_fills():
    rows = fuel.compute_mileage([
        E(1, 1, 10000, 50, 4500, True),    # anchor
        E(2, 5, 10200, 20, 1800, False),   # partial
        E(3, 9, 10450, 15, 1350, False),   # partial
        E(4, 14, 10600, 25, 2250, True),   # closes: 20+15+25 = 60 L over 600 km
        E(5, 20, 10900, 30, 2700, True),   # closes: 30 L over 300 km
    ])
    assert [r.distance for r in rows] == [None, 200, 250, 150, 300]
    assert rows[0].mileage is None and "first full tank" in rows[0].note
    assert (rows[3].segment_km, rows[3].segment_litres, rows[3].mileage) == (600, 60, Decimal("10.00"))
    assert rows[3].cost_per_km == Decimal("9.00")  # (1800+1350+2250) / 600
    assert rows[4].mileage == Decimal("10.00") and rows[4].segment_litres == 30
    assert all(r.mileage is None for r in rows[1:3])


def test_no_mileage_without_two_full_tanks():
    rows = fuel.compute_mileage([E(1, 1, 1000, 30, 2700, False), E(2, 5, 1300, 20, 1800, False),
                                 E(3, 9, 1500, 40, 3600, True)])
    assert all(r.mileage is None for r in rows)
    rows = fuel.compute_mileage([E(1, 1, 1000, 30, 2700, None), E(2, 5, 1300, 20, 1800, None)])
    assert all(r.mileage is None for r in rows) and rows[0].note == "full tank unknown"


def test_odometer_rollback_breaks_the_chain():
    rows = fuel.compute_mileage([
        E(1, 1, 50000, 40, 3600, True),
        E(2, 5, 50400, 40, 3600, True),   # 400 km / 40 L = 10
        E(3, 9, 120, 30, 2700, True),     # meter replaced: lower reading -> new chain, no mileage
        E(4, 14, 420, 25, 2250, True),    # 300 km / 25 L = 12 from the new anchor
    ])
    assert rows[1].mileage == Decimal("10.00")
    assert rows[2].distance is None and rows[2].mileage is None and "went back" in rows[2].note
    assert rows[3].mileage == Decimal("12.00") and rows[3].segment_km == 300


def test_fill_without_odometer_still_counts_litres():
    rows = fuel.compute_mileage([E(1, 1, 1000, 40, 3600, True), E(2, 3, None, 10, 900, False),
                                 E(3, 6, 1500, 40, 3600, True)])
    assert rows[1].note == "no odometer reading"
    assert rows[2].segment_litres == 50 and rows[2].mileage == Decimal("10.00")


def test_bus_mileage_monthly_summary(world, db):
    for i, (d, odo, l, amt, full) in enumerate([(date(2026, 9, 1), 1000, 40, 3600, True),
                                               (date(2026, 9, 20), 1400, 40, 3600, True),
                                               (date(2026, 10, 10), 1900, 50, 4600, True)]):
        db.session.add(FuelEntry(bus_id=world["bus1"].id, status="approved", fill_date=d, odometer_km=odo,
                                 litres=l, amount=amt, full_tank=full))
    db.session.flush()
    r = fuel.bus_mileage(world["bus1"])
    sep, octo = r.months
    assert (sep.fills, sep.litres, sep.spend, sep.km) == (2, 80, D(7200), 400)
    assert (octo.km, octo.kmpl) == (500, Decimal("10.00"))
    assert r.totals["kmpl"] == Decimal("10.00")  # 900 km / 90 L


# ---------------------------------------------------------------- uploads

def jpeg(size=(800, 600), color=(10, 20, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    buf.seek(0)
    return buf


def test_upload_validation_and_downscaling(world, db):
    sf = store_upload(jpeg((4000, 3000)), "fuel_bill")
    assert sf.content_type == "image/jpeg" and max(sf.width, sf.height) == 2000
    assert read_file(sf)[:2] == b"\xff\xd8"
    with pytest.raises(UploadError):
        store_upload(io.BytesIO(b"<html>not an image</html>"), "fuel_bill")
    pdf = io.BytesIO(b"%PDF-1.4\n%fake\n")
    with pytest.raises(UploadError):
        store_upload(pdf, "odometer", allow_pdf=False)
    pdf.seek(0)
    assert store_upload(pdf, "fuel_bill", allow_pdf=True).content_type == "application/pdf"
    with pytest.raises(UploadError):
        store_upload(io.BytesIO(b""), "fuel_bill")


# ---------------------------------------------------------------- OCR

class FakeProvider(ocr.OcrProvider):
    name = "claude"

    def __init__(self, bill=None, odo="45210"):
        self.bill = bill or {"pump_name": "Fake Fuels", "bill_no": "B-77", "date": "2026-11-10",
                             "fuel_type": "diesel", "litres": "40.5", "rate": "92.10", "amount": "3730.05"}
        self.odo = odo
        self.calls = 0

    def extract(self, data, media_type, kind):
        self.calls += 1
        if kind == "bill":
            return ocr.Extraction({k: {"value": v, "confidence": 0.9} for k, v in self.bill.items()}, self.name)
        return ocr.Extraction({"odometer_km": {"value": self.odo, "confidence": 0.55}}, self.name)


@pytest.fixture
def fake_ocr():
    p = FakeProvider()
    ocr.set_provider(p)
    yield p
    ocr.set_provider(None)


REVIEW = {"litres": "40.5", "amount": "3730.05", "odometer_km": "45210", "full_tank": "yes",
          "fill_date": "2026-11-10", "bill_no": "B-77", "fuel_type": "Diesel", "rate": "92.10", "pump_name": "Fake Fuels"}


def upload(client, bill_color=(1, 2, 3)):
    return client.post("/driver/fuel/new", data={"bill_photo": (jpeg(color=bill_color), "bill.jpg"),
                                                 "odometer_photo": (jpeg(), "odo.jpg")},
                       content_type="multipart/form-data")


def test_ocr_prefills_driver_review(world, db, client, fake_ocr):
    login(client, "driver1")
    r = upload(client)
    assert r.status_code == 302
    e = db.session.scalar(db.select(FuelEntry))
    assert e.status == "draft" and fake_ocr.calls == 2
    assert (e.pump_name, e.bill_no, e.litres, e.amount, e.odometer_km, e.fuel_type, e.fill_date) == \
        ("Fake Fuels", "B-77", Decimal("40.500"), D("3730.05"), Decimal("45210.000"), "Diesel", date(2026, 11, 10))
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Fake Fuels" in page and "check 55%" in page and "read 90%" in page
    assert e.full_tank is None  # the driver must say
    r2 = client.post(r.headers["Location"], data={**REVIEW, "full_tank": ""})
    assert r2.status_code == 200 and "Say whether the tank was filled full" in r2.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(FuelEntry, e.id).status == "draft"
    r = client.post(f"/driver/fuel/{e.id}", data={**REVIEW, "litres": "41"})  # driver corrects OCR
    assert r.status_code == 302
    db.session.expire_all()
    e = db.session.get(FuelEntry, e.id)
    assert e.status == "pending" and e.litres == Decimal("41.000") and e.full_tank is True


def test_no_api_key_falls_back_to_manual_entry(world, db, client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ocr.set_provider(None)
    login(client, "driver1")
    r = upload(client)
    e = db.session.scalar(db.select(FuelEntry))
    assert e.ocr_error and "ANTHROPIC_API_KEY" in e.ocr_error and e.litres is None
    assert "enter the values manually" in client.get(r.headers["Location"]).get_data(as_text=True)
    assert client.post(r.headers["Location"], data=REVIEW).status_code == 302
    db.session.expire_all()
    assert db.session.get(FuelEntry, e.id).status == "pending"


def test_claude_provider_parses_structured_output_and_handles_errors(app, monkeypatch):
    import anthropic
    p = ocr.ClaudeVisionProvider("test-key-not-real", "claude-haiku-5-5")
    sent = {}

    def fake_create(**kw):
        sent.update(kw)
        text = '{"odometer_km": {"value": "45210", "confidence": 0.82}}'
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])

    monkeypatch.setattr(p.client.messages, "create", fake_create)
    x = p.extract(b"\xff\xd8fake", "image/jpeg", "odometer")
    assert x.error is None and x.value("odometer_km") == "45210" and x.confidence("odometer_km") == 0.82
    assert sent["model"] == "claude-haiku-5-5"
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert sent["messages"][0]["content"][0]["type"] == "image"
    x = p.extract(b"%PDF-1.4", "application/pdf", "bill")
    assert sent["messages"][0]["content"][0]["type"] == "document"

    def boom(**kw):
        raise anthropic.APIConnectionError(request=None)

    monkeypatch.setattr(p.client.messages, "create", boom)
    x = p.extract(b"x", "image/jpeg", "bill")
    assert x.error and "manually" in x.error and x.fields == {}
    monkeypatch.setattr(p.client.messages, "create",
                        lambda **kw: SimpleNamespace(stop_reason="refusal", content=[]))
    assert "manually" in p.extract(b"x", "image/jpeg", "bill").error


def test_provider_selection(app, monkeypatch):
    ocr.set_provider(None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert isinstance(ocr.get_provider(), ocr.NoProvider)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    assert isinstance(ocr.get_provider(), ocr.ClaudeVisionProvider)
    app.config["OCR_PROVIDER"] = "none"
    assert isinstance(ocr.get_provider(), ocr.NoProvider)


# ---------------------------------------------------------------- approval

def _submitted(client, db, review=None, color=(1, 2, 3)):
    login(client, "driver1")
    r = upload(client, color)
    client.post(r.headers["Location"], data=review or REVIEW)
    db.session.expire_all()
    return db.session.scalar(db.select(FuelEntry).order_by(FuelEntry.id.desc()))


def test_admin_approves_with_correction_and_posts_expense(world, db, client, fake_ocr):
    e = _submitted(client, db)
    login(client, "office")
    page = client.get("/fuel/").get_data(as_text=True)
    assert f"/fuel/{e.id}" in page
    r = client.post(f"/fuel/{e.id}", data={**REVIEW, "amount": "3700", "paid_from": "cash", "action": "approve"})
    assert r.status_code == 302
    db.session.expire_all()
    e = db.session.get(FuelEntry, e.id)
    assert e.status == "approved" and e.amount == D(3700) and e.reviewed_by_id == world["users"]["admin"].id
    exp = e.expense
    assert exp.status == "approved" and exp.amount == D(3700) and exp.category.is_fuel and exp.bus_id == world["bus1"].id
    je = db.session.scalar(db.select(JournalEntry).where(JournalEntry.expense_id == exp.id))
    assert je and je.kind == "expense"


def test_reject_needs_reason_and_driver_sees_it(world, db, client, fake_ocr):
    e = _submitted(client, db)
    login(client, "office")
    client.post(f"/fuel/{e.id}", data={"action": "reject", "reason": ""})
    db.session.expire_all()
    assert db.session.get(FuelEntry, e.id).status == "pending"
    client.post(f"/fuel/{e.id}", data={"action": "reject", "reason": "Bill photo unreadable"})
    login(client, "driver1")
    assert "Bill photo unreadable" in client.get("/driver/fuel").get_data(as_text=True)
    assert db.session.scalar(db.select(db.func.count(Expense.id))) == 0


def test_odometer_decrease_needs_override_reason(world, db, client, fake_ocr):
    e1 = _submitted(client, db)
    login(client, "office")
    client.post(f"/fuel/{e1.id}", data={**REVIEW, "paid_from": "cash", "action": "approve"})
    e2 = _submitted(client, db, {**REVIEW, "odometer_km": "45000", "fill_date": "2026-11-12", "bill_no": "B-78"},
                    color=(9, 9, 9))
    assert "odometer" in fuel.warnings(e2)
    login(client, "office")
    page = client.post(f"/fuel/{e2.id}", data={**REVIEW, "odometer_km": "45000", "fill_date": "2026-11-12",
                                               "bill_no": "B-78", "paid_from": "cash", "action": "approve"})
    db.session.expire_all()
    assert db.session.get(FuelEntry, e2.id).status == "pending"
    client.post(f"/fuel/{e2.id}", data={**REVIEW, "odometer_km": "45000", "fill_date": "2026-11-12", "bill_no": "B-78",
                                        "paid_from": "cash", "action": "approve",
                                        "odometer_override_reason": "Meter replaced at service"})
    db.session.expire_all()
    e2 = db.session.get(FuelEntry, e2.id)
    assert e2.status == "approved" and e2.odometer_override_reason == "Meter replaced at service"


def test_duplicate_bill_detection_by_number_and_by_image(world, db, client, fake_ocr):
    e1 = _submitted(client, db, color=(1, 2, 3))
    e2 = _submitted(client, db, color=(200, 1, 1))  # same bus + bill no + date
    assert "duplicate" in fuel.warnings(e2)
    e3 = _submitted(client, db, {**REVIEW, "bill_no": "OTHER", "fill_date": "2026-11-11"}, color=(1, 2, 3))  # same photo
    assert e3.bill_file.sha256 == e1.bill_file.sha256 and "duplicate" in fuel.warnings(e3)
    login(client, "office")
    client.post(f"/fuel/{e2.id}", data={**REVIEW, "paid_from": "cash", "action": "approve"})
    db.session.expire_all()
    assert db.session.get(FuelEntry, e2.id).status == "pending"  # needs a reason


def test_drivers_cannot_touch_other_drafts_or_files(world, db, client, fake_ocr):
    e = _submitted(client, db)
    login(client, "driver2")
    assert client.get(f"/driver/fuel/{e.id}").status_code == 403
    assert client.get(f"/driver/files/{e.bill_file_id}").status_code == 403
    assert client.get(f"/files/{e.bill_file_id}").status_code == 403
    assert client.post("/driver/fuel/new", data={"bus_id": str(world["bus1"].id), "bill_photo": (jpeg(), "a.jpg"),
                                                 "odometer_photo": (jpeg(), "b.jpg")},
                       content_type="multipart/form-data").status_code == 403
    login(client, "driver1")
    assert client.get(f"/driver/files/{e.bill_file_id}").status_code == 200
    assert client.get(f"/fuel/{e.id}").status_code == 403
