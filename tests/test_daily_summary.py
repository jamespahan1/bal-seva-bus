"""Owner's daily summary (item 10): totals, per-bus fuel and mileage, the CLI and Settings > Daily summary."""
from datetime import date
from decimal import Decimal

import pytest

from balseva.models import AuditLog, FuelEntry, PaymentSubmission
from balseva.money import D
from balseva.services import daily_summary as ds
from balseva.services.payments import record_payment, reverse_payment
from tests.conftest import login

DAY = date(2026, 11, 15)


def _fill(db, bus, d, odo, litres, amount, full=True, status="approved"):
    db.session.add(FuelEntry(bus_id=bus.id, status=status, fill_date=d, odometer_km=Decimal(odo),
                             litres=Decimal(litres), amount=D(amount), full_tank=full))


@pytest.fixture
def day_world(world, db):
    a, b = world["a"], world["b"]
    record_payment(a, 1200, "cash", paid_on=DAY)
    record_payment(b, 150000, "upi", paid_on=DAY)
    record_payment(a, 500, "bank_transfer", paid_on=DAY, reference="NEFT1")
    gone = record_payment(b, 999, "cash", paid_on=DAY).payment
    reverse_payment(gone, "typed twice")
    record_payment(a, 700, "cash", paid_on=date(2026, 11, 14))  # another day
    _fill(db, world["bus1"], date(2026, 11, 1), 10000, 50, 4500)
    _fill(db, world["bus1"], date(2026, 11, 10), 10420, 60, 5400)  # 420 km / 60 L = 7.00
    _fill(db, world["bus1"], DAY, 10500, 20.5, 1845.5, full=False)
    _fill(db, world["bus2"], DAY, 300, 10, 900, status="pending")
    db.session.add(PaymentSubmission(driver_user_id=world["users"]["driver1"].id, student_id=a.id, amount=D(100),
                                     mode="cash", paid_on=DAY))
    db.session.commit()
    return world


def test_build_totals_and_buses(day_world):
    s = ds.build(DAY)
    assert s.total == D(151700) and s.receipts == 3
    assert s.by_mode == {"cash": D(1200), "upi": D(150000), "bank_transfer": D(500)}
    assert (s.pending_fees, s.pending_fuel, s.pending_bills) == (1, 1, 0)
    a, b = s.buses
    assert (a.name, a.collected, a.receipts, a.litres, a.fuel_cost, a.fills_pending) == \
        ("Bus A", D(1700), 2, Decimal("20.500"), D("1845.50"), 0)
    assert a.km is None and a.kmpl == Decimal("7.00") and a.kmpl_on == date(2026, 11, 10)
    assert (b.collected, b.litres, b.fills_pending, b.kmpl) == (D(150000), Decimal("10.000"), 1, None)


def test_render_is_short_english_and_has_no_names(day_world):
    text = ds.text_for(DAY)
    assert "Sun, 15 Nov 2026" in text
    assert "Collected: Rs 1,51,700 (3 receipts)" in text
    assert "Cash Rs 1,200 | UPI Rs 1,50,000 | Bank Rs 500" in text
    assert "To approve: 1 fee, 1 fuel, 0 bill" in text
    assert "Fuel 20.5 L, Rs 1,845.50" in text and "Fuel 10 L, Rs 900 (1 to approve)" in text
    assert "Mileage: 7.00 km/l (full tank 10 Nov)" in text and "Mileage: no reading" in text
    assert text.count("Km today: no reading") == 2
    assert "Synthetic" not in text and "Driver" not in text
    assert all(len(line) <= 60 for line in text.splitlines())


def test_quiet_day(world):
    text = ds.text_for(date(2026, 11, 1))
    assert "Collected: Rs 0 (0 receipts)" in text and "To approve: nothing" in text and "Fuel: none" in text


def test_cli_prints(day_world, app):
    res = app.test_cli_runner().invoke(args=["daily-summary", "--date", "2026-11-15", "--print"])
    assert res.exit_code == 0 and "Rs 1,51,700" in res.output
    res = app.test_cli_runner().invoke(args=["daily-summary", "--date", "2026-11-15", "--sender", "nope"])
    assert res.exit_code != 0 and "No sender" in res.output


def test_pluggable_sender(day_world, db):
    sent = []

    class Fake:
        def send(self, phone, text):
            sent.append((phone, text))
    ds.register_sender("fake", Fake)
    with pytest.raises(LookupError):
        ds.send(DAY, "fake")  # no number yet
    ds.save_settings(True, "98765 43210", "20:00")
    ds.send(DAY, "fake")
    assert sent[0][0] == "+919876543210" and sent[0][1].startswith("*Bal Seva daily summary*")


def test_settings_validation(app, db):
    assert ds.settings() == {"enabled": False, "phone": "", "time": "20:00"}
    with pytest.raises(ds.SettingsError):
        ds.save_settings(True, "", "20:00")
    with pytest.raises(ds.SettingsError):
        ds.save_settings(False, "12345", "20:00")
    with pytest.raises(ds.SettingsError):
        ds.save_settings(False, "", "8pm")
    assert ds.save_settings(False, "", "") == {"enabled": False, "phone": "", "time": "20:00"}


def test_settings_page(day_world, client, db):
    login(client, "office")
    assert client.get("/admin/daily-summary").status_code == 403  # owner-level setting
    login(client, "root")
    page = client.get("/admin/daily-summary").get_data(as_text=True)
    assert 'id="ds-preview"' in page and "Rs 1,51,700" in page and 'value="20:00"' in page
    r = client.post("/admin/daily-summary", data={"enabled": "on", "phone": "", "time": "20:00"})
    assert "Add the mobile number" in r.get_data(as_text=True) and not ds.settings()["enabled"]
    client.post("/admin/daily-summary", data={"enabled": "on", "phone": "9876543210", "time": "19:30"})
    assert ds.settings() == {"enabled": True, "phone": "+919876543210", "time": "19:30"}
    assert db.session.query(AuditLog).filter(AuditLog.entity_id == "daily_summary").count() == 1
    client.post("/lang", data={"lang": "hi"})
    page = client.get("/admin/daily-summary").get_data(as_text=True)
    assert "Rs 1,51,700" in page  # the message itself stays English
