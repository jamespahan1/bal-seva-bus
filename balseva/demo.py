"""Synthetic demo data (invented names and numbers) for local trials and screenshots."""
import random
from datetime import date, timedelta

from .extensions import db
from .models import Bus, Conductor, Driver, FeeSlab, Route, Stop, Student, User
from .money import D
from .security import hash_password
from .services.fees import current_month, sync_student, today
from .services.payments import record_payment, submit_collection
from .services.sessions import create_session

FIRST = ["Aarav", "Diya", "Ishaan", "Meera", "Kabir", "Anaya", "Vihaan", "Saanvi", "Reyansh", "Myra", "Arjun",
         "Kiara", "Atharv", "Ira", "Shaurya", "Navya", "Dhruv", "Avni", "Rudra", "Pari", "Om", "Tara", "Yash", "Riya"]
LAST = ["Demo", "Sample", "Test", "Example"]


def seed(start_year=None):
    rnd = random.Random(42)
    t = today()
    start_year = start_year or (t.year if t.month >= 6 else t.year - 1)
    sess = create_session(start_year, make_current=True)
    db.session.add_all([
        FeeSlab(min_km=D(0), max_km=D(3), monthly_fee=D(900), effective_from=sess.start_date),
        FeeSlab(min_km=D(3), max_km=D(6), monthly_fee=D(1300), effective_from=sess.start_date),
        FeeSlab(min_km=D(6), max_km=D(10), monthly_fee=D(1700), effective_from=sess.start_date),
        FeeSlab(min_km=D(10), max_km=None, monthly_fee=D(2200), effective_from=sess.start_date),
    ])
    drivers = [Driver(name=f"Driver {n} Demo", phone=f"98{rnd.randint(10000000, 99999999)}",
                      license_no=f"MH14-DEMO-{n}", license_expiry=t + timedelta(days=200 * n)) for n in (1, 2, 3)]
    conductors = [Conductor(name=f"Conductor {n} Demo", phone=f"97{rnd.randint(10000000, 99999999)}") for n in (1, 2)]
    db.session.add_all(drivers + conductors)
    db.session.flush()
    buses = []
    for i, name in enumerate(["Bus 1", "Bus 2", "Bus 3"]):
        bus = Bus(name=name, registration_no=f"MH14DM{1001 + i}", capacity=32 + 8 * i, driver_id=drivers[i].id,
                  conductor_id=conductors[i % 2].id, insurance_no=f"INS-DEMO-{i}",
                  insurance_expiry=t + timedelta(days=[20, 140, 300][i]), permit_no=f"PRM-DEMO-{i}",
                  permit_expiry=t + timedelta(days=[90, -3, 250][i]), fitness_no=f"FIT-DEMO-{i}",
                  fitness_expiry=t + timedelta(days=[180, 60, 400][i]), puc_no=f"PUC-DEMO-{i}",
                  puc_expiry=t + timedelta(days=[12, 75, 95][i]))
        buses.append(bus)
    db.session.add_all(buses)
    db.session.flush()
    stops_by_bus = []
    for i, bus in enumerate(buses):
        route = Route(name=f"Route {chr(65 + i)}", bus_id=bus.id)
        db.session.add(route)
        db.session.flush()
        stops = [Stop(route_id=route.id, name=f"Stop {chr(65 + i)}{n}", sequence=n,
                      distance_km=D(1.5 + n * 2.1 + i)) for n in range(1, 6)]
        db.session.add_all(stops)
        stops_by_bus.append((route, stops))
    db.session.flush()
    students = []
    for n in range(36):
        bus = buses[n % 3]
        route, stops = stops_by_bus[n % 3]
        stop = stops[rnd.randrange(len(stops))]
        s = Student(name=f"{FIRST[n % len(FIRST)]} {LAST[n % len(LAST)]} {n + 1}", bus_id=bus.id, route_id=route.id,
                    pickup_stop_id=stop.id, drop_stop_id=stop.id, status="active",
                    class_name=str(rnd.randint(1, 10)) if n % 4 else None, division=rnd.choice("ABC") if n % 4 else None,
                    parent_name=f"Parent {n + 1} Demo" if n % 3 else None,
                    parent_phone=f"9{rnd.randint(100000000, 999999999)}" if n % 3 else None,
                    admission_no=f"DEMO{1000 + n}" if n % 4 else None)
        db.session.add(s)
        students.append(s)
    db.session.flush()
    from .models import StudentEnrolment
    for s in students:
        db.session.add(StudentEnrolment(student=s, session=sess, bus_id=s.bus_id, route_id=s.route_id,
                                        join_month=sess.start_date, status="active"))
    db.session.flush()
    admin = User(username="demo-admin", name="Demo Admin", role="admin", password_hash=hash_password("Demo-pass-2026"))
    drv = User(username="demo-driver", name="Driver 1 Demo", role="driver", driver_id=drivers[0].id,
               password_hash=hash_password("Demo-pass-2026"))
    db.session.add_all([admin, drv])
    db.session.flush()
    for s in students:
        sync_student(s)
    months_elapsed = len([m for m in sess.months if m <= current_month()])
    for i, s in enumerate(students):
        paid_months = max(0, months_elapsed - (i % 4))
        for k in range(paid_months):
            pay_day = min(t, sess.months[k] + timedelta(days=rnd.randint(2, 20)))
            amount = {0: 900, 1: 1300, 2: 1700, 3: 2200}.get(i % 4, 1300)
            mode = rnd.choice(["cash", "upi", "upi", "bank_transfer"])
            record_payment(s, amount, mode, paid_on=pay_day,
                           reference=f"UTR-DEMO-{i}-{k}" if mode in ("bank_transfer", "upi") else None,
                           actor=admin, confirm_duplicate=True)
    for s in students[:6:3]:
        submit_collection(drv, s, 1300, "cash", paid_on=t)
    return sess
