"""Deleting a login (item 19): erase when nothing points at it, otherwise keep a tombstone for history."""
from sqlalchemy import func, select

from balseva.models import AuditLog, Payment, PaymentSubmission, PushSubscription, User
from balseva.services.payments import approve_submission, submit_collection

from .conftest import PASSWORD, login, make_user


def _delete(client, user, password=PASSWORD):
    return client.post(f"/admin/users/{user.id}/delete", data={"password": password})


def test_delete_without_history_removes_the_row(client, world, db):
    temp = make_user("zz-temp", "accountant")
    db.session.add(PushSubscription(user_id=temp.id, endpoint="https://push.example/1", p256dh="k", auth="a"))
    db.session.commit()
    uid = temp.id
    login(client, "root")
    page = client.get(f"/admin/users/{uid}/delete")
    assert page.status_code == 200 and b"Delete zz-temp?" in page.data and b"erased completely" in page.data
    r = _delete(client, temp)
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(User, uid) is None
    assert db.session.scalar(select(func.count(PushSubscription.id))) == 0
    entry = db.session.scalar(select(AuditLog).where(AuditLog.action == "delete", AuditLog.entity_type == "users"))
    assert entry.entity_id == str(uid) and "zz-temp" in entry.summary and entry.actor_user_id == world["users"]["superadmin"].id
    # The username is free again.
    client.post("/admin/users/new", data={"username": "zz-temp", "name": "New", "role": "accountant",
                                          "password": "Another-pass-2026", "active": "on"})
    assert db.session.scalar(select(User).where(User.username == "zz-temp")) is not None


def test_delete_with_history_keeps_records_blocks_login_frees_username(app, client, world, db):
    drv = world["users"]["driver1"]
    sub = submit_collection(drv, world["a"], 500, "cash")
    payment = approve_submission(sub, world["users"]["admin"])
    db.session.add(PushSubscription(user_id=drv.id, endpoint="https://push.example/2", p256dh="k", auth="a"))
    db.session.commit()
    uid, pid, sid, d1 = drv.id, payment.id, sub.id, world["d1"].id
    n_audit = db.session.scalar(select(func.count(AuditLog.id)))

    # The driver is signed in on a phone.
    phone = app.test_client()
    login(phone, "driver1")
    assert phone.get("/driver/").status_code == 200

    login(client, "root")
    page = client.get(f"/admin/users/{uid}/delete")
    assert b"Records point at this login" in page.data and b"Driver One" in page.data
    # Wrong password: nothing changes.
    _delete(client, drv, password="nope")
    db.session.expire_all()
    assert db.session.get(User, uid).deleted_at is None
    _delete(client, drv)
    db.session.expire_all()

    u = db.session.get(User, uid)
    assert u is not None and u.deleted_at is not None and u.deleted_username == "driver1"
    assert u.username == f"deleted~{uid}" and not u.active and u.role is None and u.driver_id is None
    assert u.name == "Driver1 (deleted)" and u.full_name == "Driver1"
    assert db.session.scalar(select(func.count(PushSubscription.id))) == 0
    # History is untouched and still names them.
    assert db.session.get(PaymentSubmission, sid).driver_user_id == uid
    assert db.session.get(Payment, pid).received_by_user_id == uid
    assert db.session.get(PaymentSubmission, sid).driver_user.name == "Driver1 (deleted)"
    assert db.session.scalar(select(func.count(AuditLog.id))) > n_audit
    # The driver record stays.
    from balseva.models import Driver
    assert db.session.get(Driver, d1) is not None
    # Signed out everywhere, and cannot sign in again. (The test app context keeps flask-login's cached user in g.)
    from flask import g
    g.pop("_login_user", None)
    assert phone.get("/driver/").status_code == 302
    r = login(phone, "driver1")
    assert r.status_code == 401
    # Hidden from the list unless "Show deleted"; the audit log shows the old username, marked.
    login(client, "root")
    listing = client.get("/admin/users").data
    assert b"office" in listing and b"<strong>driver1</strong>" not in listing and b"Show deleted (1)" in listing
    shown = client.get("/admin/users?deleted=1").data
    assert b"<strong>driver1</strong>" in shown and b"Deleted" in shown
    assert b"driver1 (deleted)" in client.get("/admin/audit").data
    # The deleted login's page is gone, and it cannot be deleted twice.
    assert client.get(f"/admin/users/{uid}").status_code == 404
    assert client.get(f"/admin/users/{uid}/delete").status_code == 404
    # Username is free: a new driver1 can be created and sign in.
    client.post("/admin/users/new", data={"username": "driver1", "name": "New Driver", "role": "driver",
                                          "driver_id": d1, "password": "Another-pass-2026", "active": "on"})
    new = db.session.scalar(select(User).where(User.username == "driver1"))
    assert new is not None and new.id != uid
    assert login(app.test_client(), "driver1", "Another-pass-2026").status_code == 302


def test_cannot_delete_self_or_last_superadmin(client, world, db):
    from balseva.services.users import DeleteRefused, check, delete_user
    root = world["users"]["superadmin"]
    login(client, "root")
    page = client.get(f"/admin/users/{root.id}/delete")
    assert b"cannot delete your own login" in page.data and b'name="password"' not in page.data
    _delete(client, root)
    db.session.expire_all()
    assert db.session.get(User, root.id).deleted_at is None

    # Two active superadmins: either may delete the other.
    owner2 = make_user("owner2", "superadmin")
    db.session.commit()
    check(root, owner2)
    # root is the last ACTIVE superadmin (owner2 deactivated): refused, even for a stale owner2 session.
    owner2.active = False
    db.session.commit()
    for fn in (check, delete_user):
        try:
            fn(root, owner2)
            raise AssertionError("the last active superadmin was deletable")
        except DeleteRefused as exc:
            assert "last active Super Admin" in str(exc)
    # An inactive superadmin is not the last active one: root may delete it.
    assert delete_user(owner2, root) == "removed"
    db.session.commit()


def test_non_owners_refused(client, world, db):
    target = world["users"]["accountant"]
    for name in ("office", "accounts", "driver2"):
        login(client, name)
        assert client.get(f"/admin/users/{target.id}/delete").status_code == 403
        assert _delete(client, target).status_code == 403
    db.session.expire_all()
    assert db.session.get(User, target.id).deleted_at is None
