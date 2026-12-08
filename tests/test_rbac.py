"""Server-side isolation: a driver sees only their own bus, never admin or financial pages."""
from datetime import date, timedelta

from balseva.models import LoginAttempt, User, utcnow
from balseva.services.payments import record_payment, submit_collection

from .conftest import PASSWORD, login, make_user


def _all_staff_get_urls(app, ids):
    urls = []
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.endpoint.startswith(("static", "auth.", "driver.", "driver_ops.", "push.", "pwa.", "whatsapp_hook.", "ai.page", "prefs.")) \
                or rule.endpoint in ("index", "health"):
            continue
        values = {}
        for arg in rule.arguments:
            values[arg] = {"kind": "buses", "fmt": "xlsx"}.get(arg, ids)
        urls.append(rule.build(values, append_unknown=False)[1])
    return urls


def test_driver_gets_403_on_every_staff_page(app, world, db, client):
    p = record_payment(world["b"], 1500, "cash", paid_on=date(2026, 11, 1))
    db.session.commit()
    login(client, "driver1")
    urls = _all_staff_get_urls(app, p.payment.id)
    assert len(urls) >= 20
    for url in urls:
        r = client.get(url)
        assert r.status_code in (403, 302), url
        if r.status_code == 302:  # only the dashboard redirects, to the driver portal
            assert r.headers["Location"].endswith("/driver/"), url
    for url in ["/payments/1/receipt.pdf", "/reports/collection.xlsx", "/bulk/export.xlsx", "/admin/audit",
                "/students/", "/payments/", f"/students/{world['b'].id}"]:
        assert client.get(url).status_code == 403, url


def test_driver_sees_only_their_bus(world, db, client):
    record_payment(world["b"], 100, "cash", paid_on=date(2026, 11, 1))
    db.session.commit()
    login(client, "driver1")
    page = client.get("/driver/students").get_data(as_text=True)
    assert "Asha Synthetic" in page and "9876500001" in page
    assert "Bilal Synthetic" not in page and "9876500002" not in page
    home = client.get("/driver/").get_data(as_text=True)
    assert "Bilal" not in home
    assert client.get(f"/driver/collect?student_id={world['b'].id}").status_code == 403
    collect = client.get("/driver/collect").get_data(as_text=True)
    assert "Bilal" not in collect and "Asha" in collect
    login(client, "driver2")
    page = client.get("/driver/students").get_data(as_text=True)
    assert "Bilal Synthetic" in page and "Asha Synthetic" not in page


def test_driver_submissions_are_private(world, db, client):
    submit_collection(world["users"]["driver2"], world["b"], 700, "cash", notes="driver two note")
    db.session.commit()
    login(client, "driver1")
    assert "driver two note" not in client.get("/driver/submissions").get_data(as_text=True)
    assert "Bilal" not in client.get("/driver/submissions").get_data(as_text=True)


def test_driver_without_assignment_sees_nothing(world, db, client):
    make_user("loner", "driver")
    db.session.commit()
    login(client, "loner")
    page = client.get("/driver/students").get_data(as_text=True)
    assert "Asha" not in page and "Bilal" not in page


def test_staff_roles(world, db, client):
    login(client, "accounts")
    assert client.get("/dashboard").status_code == 200
    assert client.get("/reports/collection.xlsx").status_code == 200
    assert client.get("/masters/buses/new").status_code == 403
    assert client.get("/admin/users").status_code == 403
    assert client.get("/driver/").status_code == 403
    p = record_payment(world["a"], 100, "cash", paid_on=date(2026, 11, 1)).payment
    db.session.commit()
    assert client.post(f"/payments/{p.id}/reverse", data={"reason": "test it"}).status_code == 403
    login(client, "office")
    assert client.get("/masters/buses/new").status_code == 200
    assert client.get("/admin/users").status_code == 403
    login(client, "root")
    assert client.get("/admin/users").status_code == 200


def test_anonymous_is_sent_to_login(world, client):
    r = client.get("/dashboard")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    r = client.get("/driver/students")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_account_lockout_and_ip_throttle(app, world, db, client):
    for _ in range(app.config["MAX_LOGIN_ATTEMPTS"]):
        client.post("/login", data={"username": "office", "password": "wrong"})
    r = login(client, "office")  # correct password, but locked
    assert r.status_code == 423
    user = db.session.scalar(db.select(User).where(User.username == "office"))
    db.session.refresh(user)
    assert user.locked_until > utcnow()
    user.locked_until = utcnow() - timedelta(seconds=1)
    db.session.commit()
    assert login(client, "office").status_code == 302
    client.post("/logout")
    for i in range(app.config["IP_RATE_LIMIT"]):
        db.session.add(LoginAttempt(username=f"x{i}", ip_address="127.0.0.1", success=False))
    db.session.commit()
    assert login(client, "root").status_code == 429


def test_unassigned_role_cannot_log_in_and_forced_change(world, db, client):
    make_user("imported", None, must_change_password=True)
    db.session.commit()
    assert login(client, "imported").status_code == 403
    u = make_user("newbie", "admin", must_change_password=True)
    db.session.commit()
    r = login(client, "newbie")
    assert r.headers["Location"].endswith("/change-password")
    assert client.get("/dashboard").headers["Location"].endswith("/change-password")
    r = client.post("/change-password", data={"current_password": PASSWORD, "new_password": "Brand-new-2026",
                                              "confirm_password": "Brand-new-2026"})
    assert r.status_code == 302
    assert client.get("/dashboard").status_code == 200


def test_open_redirect_is_blocked(world, client):
    r = client.post("/login?next=https://evil.example/x", data={"username": "office", "password": PASSWORD})
    assert r.headers["Location"].endswith("/dashboard")


def test_create_admin_cli_can_force_password_change(app, db):
    from balseva.models import User
    res = app.test_cli_runner().invoke(args=["create-admin", "--username", "boss", "--name", "Boss",
                                             "--must-change-password"], env={"BALSEVA_ADMIN_PASSWORD": "Strong-pass-2026"})
    assert res.exit_code == 0, res.output
    user = db.session.scalar(db.select(User).where(User.username == "boss"))
    assert user.role == "superadmin" and user.must_change_password
