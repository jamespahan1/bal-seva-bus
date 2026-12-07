"""Test fixtures. Synthetic data only; nothing here comes from the real export."""
import os
from datetime import date

import pytest

from balseva import create_app
from balseva.extensions import db as _db
from balseva.models import (Bus, Driver, FeeSlab, Route, Stop, Student, StudentEnrolment, StudentFeeRate, User)
from balseva.money import D
from balseva.security import hash_password
from balseva.services.sessions import create_session

PASSWORD = "Test-pass-2026"
TODAY = "2026-11-15"  # November of session 2026-2027


# Set TEST_DATABASE_URL (e.g. postgresql+psycopg://user:pw@host/db) to run the suite against PostgreSQL.
# The schema is dropped and recreated around every test, so point it at a throwaway database.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture
def app(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test",
        "SQLALCHEMY_DATABASE_URI": TEST_DATABASE_URL or f"sqlite:///{tmp_path / 'test.db'}",
        "WTF_CSRF_ENABLED": False,
        "FIXED_TODAY": TODAY,
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "BACKUP_DIR": str(tmp_path / "backups"),
    })
    with app.app_context():
        if TEST_DATABASE_URL:
            _db.drop_all()
        _db.create_all()
        from balseva.services.reference import seed_defaults
        seed_defaults()  # as `flask seed-defaults` does at container start
        yield app
        _db.session.remove()
        if TEST_DATABASE_URL:
            _db.drop_all()
            _db.engine.dispose()


@pytest.fixture
def db(app):
    return _db


def make_user(username, role, driver=None, password=PASSWORD, **kw):
    user = User(username=username, name=username.title(), role=role, password_hash=hash_password(password),
                driver_id=driver.id if driver else None, **kw)
    _db.session.add(user)
    _db.session.flush()
    return user


def make_student(name, bus, session, fee=None, distance=None, join=None, end=None, status="active", left=None,
                 route=None):
    s = Student(name=name, bus_id=bus.id if bus else None, route_id=route.id if route else None, status=status,
                distance_km=D(distance) if distance is not None else None)
    _db.session.add(s)
    _db.session.flush()
    enr = StudentEnrolment(student=s, session=session, bus_id=s.bus_id, join_month=join or session.start_date,
                           end_month=end, status=status, left_month=left)
    _db.session.add(enr)
    if fee is not None:
        rate = StudentFeeRate(student_id=s.id, effective_from=session.start_date, monthly_fee=D(fee))
        _db.session.add(rate)
        s.fee_rates.append(rate)
    _db.session.flush()
    return s


@pytest.fixture
def world(db):
    """Session 2026-27 (current), two buses with their own drivers, users for every role."""
    sess = create_session(2026, make_current=True)
    d1, d2 = Driver(name="Driver One"), Driver(name="Driver Two")
    db.session.add_all([d1, d2])
    db.session.flush()
    bus1 = Bus(name="Bus A", registration_no="MH14AA0001", driver_id=d1.id)
    bus2 = Bus(name="Bus B", registration_no="MH14BB0002", driver_id=d2.id)
    db.session.add_all([bus1, bus2])
    db.session.flush()
    route = Route(name="Route 1", bus_id=bus1.id)
    db.session.add(route)
    db.session.flush()
    db.session.add(Stop(route_id=route.id, name="Gate", sequence=1, distance_km=D(4)))
    db.session.add_all([FeeSlab(min_km=D(0), max_km=D(5), monthly_fee=D(1000), effective_from=sess.start_date),
                        FeeSlab(min_km=D(5), max_km=None, monthly_fee=D(1500), effective_from=sess.start_date)])
    users = {
        "superadmin": make_user("root", "superadmin"),
        "admin": make_user("office", "admin"),
        "accountant": make_user("accounts", "accountant"),
        "driver1": make_user("driver1", "driver", d1),
        "driver2": make_user("driver2", "driver", d2),
    }
    a = make_student("Asha Synthetic", bus1, sess, fee=1200)
    b = make_student("Bilal Synthetic", bus2, sess, fee=1500)
    a.parent_phone = "9876500001"
    b.parent_phone = "9876500002"
    from balseva.services.fees import sync_all
    sync_all()
    db.session.commit()
    return {"session": sess, "bus1": bus1, "bus2": bus2, "d1": d1, "d2": d2, "route": route, "users": users,
            "a": a, "b": b}


def login(client, username, password=PASSWORD):
    client.post("/logout")
    return client.post("/login", data={"username": username, "password": password})


@pytest.fixture
def client(app):
    return app.test_client()


def months(*specs):
    return [date(y, m, 1) for y, m in specs]
