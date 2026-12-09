"""Owner's daily summary (item 10): totals, per-bus fuel and mileage, the CLI and Settings > Daily summary."""
import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from balseva.models import AuditLog, FuelEntry, PaymentSubmission, WhatsAppMessage
from balseva.money import D
from balseva.services import daily_summary as ds, jobs, whatsapp as wa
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


def test_message_is_short_english_and_has_no_names(day_world):
    p = ds.params(ds.build(DAY))
    assert p[0] == "Sun, 15 Nov 2026"
    assert p[1] == "Rs 1,51,700 from 3 receipts (Cash Rs 1,200, UPI Rs 1,50,000, Bank Rs 500)"
    assert p[3] == "1 fee, 1 fuel, 0 bill"
    assert p[4] == ("Bus A: Rs 1,700 (2), fuel 20.5 L Rs 1,845.50, km no reading, 7.00 km/l | "
                    "Bus B: Rs 1,50,000 (1), fuel 10 L Rs 900 (1 to approve), km no reading, km/l no reading")
    assert all("\n" not in v and "\t" not in v and "    " not in v for v in p)  # Meta's rules for variables
    text = ds.text_for(DAY)
    assert text.startswith("Bal Seva daily summary for Sun, 15 Nov 2026") and text.endswith("- Bal Seva Transport")
    assert "Synthetic" not in text and "Driver" not in text


def test_quiet_day(world):
    p = ds.params(ds.build(date(2026, 11, 1)))
    assert p[1].startswith("Rs 0 from 0 receipts") and p[3] == "nothing" and "no fuel" in p[4]


def test_cli_prints(day_world, app):
    res = app.test_cli_runner().invoke(args=["daily-summary", "--date", "2026-11-15", "--print"])
    assert res.exit_code == 0 and "Rs 1,51,700" in res.output
    res = app.test_cli_runner().invoke(args=["daily-summary", "--date", "2026-11-15", "--sender", "nope"])
    assert res.exit_code != 0 and "No sender" in res.output


def test_pluggable_sender(day_world, db):
    sent = []

    class Fake:
        def send(self, summary, cfg):
            sent.append((cfg["time"], ds.render(summary)))
    ds.register_sender("fake", Fake)
    ds.send(DAY, "fake")
    assert sent[0][0] == "20:00" and sent[0][1].startswith("Bal Seva daily summary")
    with pytest.raises(LookupError):
        ds.send(DAY, "nope")


@pytest.fixture
def vapid(monkeypatch):
    from balseva.services import push
    pub, priv = push.generate_keys()
    monkeypatch.setenv("VAPID_PUBLIC_KEY", pub)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", priv)
    sent = []
    push.set_sender(lambda sub, data, k: sent.append((sub.endpoint, json.loads(data))))
    yield sent
    push.set_sender(None)


def test_push_notification_at_the_set_time(day_world, db, vapid):
    from balseva.services import push
    root, driver = day_world["users"]["superadmin"], day_world["users"]["driver1"]
    ds.save_settings(True, "", "20:00", "push", [root.id, driver.id])
    assert ds.settings()["user_ids"] == [root.id]  # drivers never get the owner's summary
    db.session.commit()
    at = lambda h, m, d=15: datetime(2026, 11, d, h, m, tzinfo=ds.IST)  # noqa: E731
    assert ds.tick(at(20, 0)) == "failed" and "turned on notifications" in ds.last_run()["detail"]
    push.subscribe(root, {"endpoint": "https://push.example.invalid/owner", "keys": {"p256dh": "k", "auth": "a"}})
    db.session.commit()
    assert ds.tick(at(19, 0, 16)) is None
    assert ds.tick(at(20, 30, 16)) == "sent" and ds.tick(at(23, 0, 16)) is None
    jobs.run_once(10)
    assert len(vapid) == 1
    data = vapid[0][1]
    assert data["title"] == "Daily summary" and data["url"] == "/reports/daily-summary?date=2026-11-16"
    assert data["body"].splitlines()[0] == "Mon 16 Nov: collected Rs 0 (0)"
    assert "Bus A: Rs 0, km no reading" in data["body"] and "Synthetic" not in data["body"]


def test_push_body_lines(day_world):
    body = ds.push_body(ds.build(DAY))
    assert body.splitlines() == ["Sun 15 Nov: collected Rs 1,51,700 (3)", "Outstanding " + ds.params(ds.build(DAY))[2],
                                 "To approve: 1 fee, 1 fuel, 0 bill", "Bus A: Rs 1,700, km no reading",
                                 "Bus B: Rs 1,50,000, km no reading"]


def test_whatsapp_send_at_the_set_time_once_a_day(day_world, db, app, monkeypatch):
    from tests.test_whatsapp import CFG, FakeClient
    ds.save_settings(True, "9876543210", "20:00", "whatsapp")
    db.session.commit()
    at = lambda h, m, d=15: datetime(2026, 11, d, h, m, tzinfo=ds.IST)  # noqa: E731
    assert ds.tick(at(21, 0)) == "failed"  # WhatsApp not set up: recorded, not retried all evening
    assert "not set up" in ds.last_run()["detail"] and ds.tick(at(21, 5)) is None
    for k, v in CFG.items():
        monkeypatch.setenv(k, v)
    app.config["WHATSAPP_RATE_PER_SEC"] = 0
    fake = FakeClient()
    wa.set_client_factory(fake)
    try:
        assert ds.tick(at(19, 59, 16)) is None  # before the time
        assert ds.tick(at(20, 0, 16)) == "failed" and "Templates" in ds.last_run()["detail"]  # not mapped yet
        wa.template("daily_summary").meta_name = "bus_daily_summary"
        db.session.commit()
        assert ds.tick(at(20, 0, 17)) == "sent" and ds.tick(at(22, 0, 17)) is None
        jobs.run_once(10)
        assert len(fake.sent) == 1
        payload = fake.sent[0]
        assert payload["to"] == "919876543210" and payload["template"]["name"] == "bus_daily_summary"
        values = [p["text"] for p in payload["template"]["components"][0]["parameters"]]
        assert values[0] == "Tue, 17 Nov 2026" and len(values) == 5
        msg = db.session.query(WhatsAppMessage).one()
        assert msg.status == "sent" and msg.student_id is None and msg.template_key == "daily_summary"
    finally:
        wa.set_client_factory(None)


def test_owner_template_is_not_offered_to_parents(day_world, client, db):
    login(client, "root")
    page = client.get("/whatsapp/send").get_data(as_text=True)
    assert 'value="daily_summary"' not in page
    assert client.get("/whatsapp/send?template=daily_summary").status_code == 200
    with pytest.raises(ValueError):
        wa.queue("daily_summary", [day_world["a"]], day_world["users"]["superadmin"], require_config=False)
    assert "bus_daily_summary" in client.get("/whatsapp/templates").get_data(as_text=True)


def test_settings_validation(world, db):
    root = world["users"]["superadmin"]
    assert ds.settings() == {"enabled": False, "method": "push", "user_ids": [], "phone": "", "time": "20:00"}
    for args in ((True, "", "20:00", "push", []), (True, "", "20:00", "whatsapp", [root.id]),
                 (False, "12345", "20:00"), (False, "", "8pm")):
        with pytest.raises(ds.SettingsError):
            ds.save_settings(*args)
    assert ds.save_settings(False, "", "", "sms") == {"enabled": False, "method": "push", "user_ids": [], "phone": "",
                                                       "time": "20:00"}


def test_settings_page(day_world, client, db):
    root = day_world["users"]["superadmin"]
    login(client, "office")
    assert client.get("/admin/daily-summary").status_code == 403  # owner-level setting
    login(client, "root")
    page = client.get("/admin/daily-summary").get_data(as_text=True)
    assert 'id="ds-preview"' in page and "collected Rs 1,51,700 (3)" in page and 'value="20:00"' in page
    assert "push-enable" in page and "notifications not turned on yet" in page and "Not sent yet." in page
    assert 'name="user_id"' in page and "Driver1" not in page
    r = client.post("/admin/daily-summary", data={"enabled": "on", "method": "push", "time": "20:00"})
    assert "Choose who gets the notification" in r.get_data(as_text=True) and not ds.settings()["enabled"]
    client.post("/admin/daily-summary", data={"enabled": "on", "method": "push", "user_id": [str(root.id)],
                                              "time": "19:30"})
    assert ds.settings() == {"enabled": True, "method": "push", "user_ids": [root.id], "phone": "", "time": "19:30"}
    assert db.session.query(AuditLog).filter(AuditLog.entity_id == "daily_summary").count() == 1
    client.post("/admin/daily-summary", data={"enabled": "on", "method": "whatsapp", "phone": "9876543210",
                                              "time": "19:30"})
    page = client.get("/admin/daily-summary").get_data(as_text=True)
    assert "WhatsApp is not set up on the server yet" in page and "wa-bubble" in page
    client.post("/lang", data={"lang": "hi"})
    page = client.get("/admin/daily-summary").get_data(as_text=True)
    assert "Rs 1,51,700" in page  # the message itself stays English


def test_report_page(day_world, client):
    login(client, "accounts")  # read-only staff may look
    page = client.get("/reports/daily-summary?date=2026-11-15").get_data(as_text=True)
    assert "₹1,51,700" in page and "Bus A" in page and "Synthetic" not in page and "20.5" in page
    assert "no reading" in page and 'href="/reports/daily-summary?date=2026-11-14"' in page
    assert "date=2026-11-16" not in page  # no next day after today
    assert client.get("/reports/daily-summary?date=junk").status_code == 200
    login(client, "driver1")
    assert client.get("/reports/daily-summary").status_code in (302, 403)
