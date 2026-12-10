"""Synthetic demo data (invented names and numbers) for local trials and screenshots."""
import random
from datetime import date, timedelta

from .extensions import db
from .models import Bus, Driver, VehicleDocument, FeeSlab, Route, Stop, Student, User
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
    db.session.add_all(drivers)
    db.session.flush()
    buses = []
    for i, name in enumerate(["Bus 1", "Bus 2", "Bus 3"]):
        bus = Bus(name=name, registration_no=f"MH14DM{1001 + i}", capacity=32 + 8 * i, driver_id=drivers[i].id)
        buses.append(bus)
    db.session.add_all(buses)
    db.session.flush()
    # Vehicle documents (the hub): current versions, plus one earlier insurance kept as a previous version.
    for i, bus in enumerate(buses):
        for doc_type, prefix, days in (("rc", f"MH14DM{1001 + i}", None), ("insurance", "INS", [20, 140, 300][i]),
                                       ("permit", "PRM", [90, -3, 250][i]), ("fitness", "FIT", [180, 60, 400][i]),
                                       ("puc", "PUC", [12, 75, 95][i]), ("road_tax", "TAX", [200, 230, 260][i])):
            db.session.add(VehicleDocument(bus_id=bus.id, doc_type=doc_type, is_current=True, source="office",
                                           number=prefix if doc_type == "rc" else f"{prefix}-DEMO-{i}",
                                           issue_date=t - timedelta(days=365 - (days or 0)) if days else date(2019, 4, 2),
                                           expiry_date=t + timedelta(days=days) if days is not None else None))
    db.session.flush()
    old = VehicleDocument(bus_id=buses[0].id, doc_type="insurance", is_current=False, source="office",
                          number="INS-DEMO-OLD", issue_date=t - timedelta(days=710), expiry_date=t - timedelta(days=345))
    db.session.add(old)
    db.session.flush()
    old.superseded_by_id = db.session.scalar(db.select(VehicleDocument.id).where(
        VehicleDocument.bus_id == buses[0].id, VehicleDocument.doc_type == "insurance", VehicleDocument.is_current.is_(True)))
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
    from .models import StopFee
    for route, stops in stops_by_bus:
        for st in stops:
            db.session.add(StopFee(stop_id=st.id, monthly_fee=D(900 + 100 * st.sequence), effective_from=sess.start_date))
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
            from .services.fees import rate_for
            amount = rate_for(s, sess.months[k]).net
            mode = rnd.choice(["cash", "upi", "upi", "bank_transfer"])
            record_payment(s, amount, mode, paid_on=pay_day,
                           reference=f"UTR-DEMO-{i}-{k}" if mode in ("bank_transfer", "upi") else None,
                           actor=admin, confirm_duplicate=True)
    for s in students[:6:3]:
        submit_collection(drv, s, 1300, "cash", paid_on=t)
    return sess


# ---------------------------------------------------------------- Milestone 2 demo data (synthetic)

def _photo(lines, size=(900, 1200), bg=(236, 233, 224), fg=(30, 30, 30)):
    import io
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=44)
    except TypeError:
        font = ImageFont.load_default()
    y = 60
    for line in lines:
        d.text((60, y), line, fill=fg, font=font)
        y += 70
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    buf.seek(0)
    return buf


def seed_m2():
    """Fuel history, expenses, a transfer, stop fees and one fuel submission awaiting review."""
    import json
    from datetime import date as _date
    from .models import Bus, FuelEntry, Route, User
    from .services import accounts as acc, expenses as exp, fuel, ledger, stopfees
    from .services.uploads import store_upload
    t = today()
    admin = db.session.scalar(db.select(User).where(User.username == "demo-admin"))
    drv = db.session.scalar(db.select(User).where(User.username == "demo-driver"))
    buses = db.session.scalars(db.select(Bus).order_by(Bus.name)).all()
    rnd = random.Random(7)
    sess_start = _date(t.year if t.month >= 6 else t.year - 1, 6, 1)
    # Fuel: a fill roughly every 9 days per bus since June, full tank every other fill
    for bi, bus in enumerate(buses):
        odo = 41000 + 9000 * bi
        day = sess_start
        n = 0
        while day < t - timedelta(days=4):
            km = rnd.randint(230, 330)
            odo += km
            full = n % 2 == 0
            litres = round(km / rnd.uniform(5.6, 6.6) * (1 if full else 0.6), 2)
            rate = 90.5 + (n % 5) * 0.3
            e = FuelEntry(bus_id=bus.id, driver_id=bus.driver_id, status="approved", fill_date=day,
                          pump_name=["Demo Fuels Wakad", "Sample Petro Hinjewadi"][n % 2], bill_no=f"D{bi}{n:03d}",
                          fuel_type="Diesel", litres=litres, rate=rate, amount=D(round(litres * rate, 2)),
                          odometer_km=odo, full_tank=full, submitted_by_id=drv.id if bi == 0 else None,
                          reviewed_by_id=admin.id)
            db.session.add(e)
            db.session.flush()
            exp.create_fuel_expense(e, admin, ledger.account("cash"))
            day += timedelta(days=rnd.randint(8, 11))
            n += 1
    # Other expenses
    cats = {c.name: c for c in exp.categories()}
    for i, (name, amt, bus) in enumerate([("Servicing", 6400, 0), ("Tyres", 18500, 1), ("Batteries", 7200, 2),
                                          ("Engine repairs", 12800, 1), ("Maintenance", 2300, 0),
                                          ("Insurance", 38500, 2), ("Miscellaneous", 900, None)]):
        d = sess_start + timedelta(days=20 + 23 * i)
        if d > t:
            d = t
        exp.create_by_admin(admin, {"expense_date": d.isoformat(), "amount": str(amt), "category_id": str(cats[name].id),
                                    "bus_id": str(buses[bus].id) if bus is not None else "", "vendor": "Demo Garage",
                                    "description": f"{name} (demo)", "paid_from": "bank" if amt > 10000 else "cash",
                                    "document_no": "POL-DEMO-1" if name == "Insurance" else "",
                                    "document_expiry": (t + timedelta(days=330)).isoformat() if name == "Insurance" else ""})
    acc.make_transfer(admin, "cash", "bank", 60000, t - timedelta(days=12), "Deposit slip DEMO-17")
    acc.make_transfer(admin, "upi", "bank", 40000, t - timedelta(days=6), "UPI settlement DEMO")
    # One pending driver submission and one draft awaiting the driver's review
    bus = buses[0]
    last = db.session.scalars(db.select(FuelEntry).where(FuelEntry.bus_id == bus.id).order_by(FuelEntry.fill_date.desc())).first()
    bill = store_upload(_photo(["DEMO FUELS WAKAD", "TAX INVOICE  No. B-4471", f"Date: {t:%d/%m/%Y}", "Product: DIESEL",
                                "Rate: 92.40 /L", "Volume: 43.20 L", "AMOUNT: Rs 3991.68", "Thank you"]), "fuel_bill", user=drv)
    odo_img = store_upload(_photo([f"ODO  {int(last.odometer_km) + 286:06d} km", "TRIP 286.0"], size=(1200, 700),
                                  bg=(18, 20, 24), fg=(120, 240, 160)), "odometer", user=drv)
    ocr_fields = {"pump_name": {"value": "Demo Fuels Wakad", "confidence": 0.94}, "bill_no": {"value": "B-4471", "confidence": 0.91},
                  "date": {"value": t.isoformat(), "confidence": 0.88}, "fuel_type": {"value": "Diesel", "confidence": 0.97},
                  "litres": {"value": "43.20", "confidence": 0.93}, "rate": {"value": "92.40", "confidence": 0.9},
                  "amount": {"value": "3991.68", "confidence": 0.95},
                  "odometer_km": {"value": str(int(last.odometer_km) + 286), "confidence": 0.71}}
    for status in ("pending", "draft"):
        e = FuelEntry(bus_id=bus.id, driver_id=bus.driver_id, submitted_by_id=drv.id, status=status, fill_date=t,
                      pump_name="Demo Fuels Wakad", bill_no="B-4471" if status == "pending" else "B-4472",
                      fuel_type="Diesel", litres=43.2, rate=92.4, amount=D("3991.68"),
                      odometer_km=int(last.odometer_km) + 286, full_tank=True if status == "pending" else None,
                      bill_file_id=bill.id, odometer_file_id=odo_img.id, ocr_provider="claude",
                      ocr_json=json.dumps(ocr_fields))
        db.session.add(e)
    db.session.flush()
    exp.submit_by_driver(drv, bus, {"expense_date": t.isoformat(), "amount": "1850", "vendor": "Demo Auto Works",
                                    "category_id": str(cats["Maintenance"].id), "description": "Brake pads"}, None)
    # Service & maintenance log: each entry with an amount posts its own expense.
    from .services import maintenance
    for bi, (days_ago, kind, amt, work, due_days) in enumerate([(40, "regular", 6800, "Engine oil, oil and air filters", 50),
                                                                 (25, "tyres", 21000, "Two rear tyres replaced", None),
                                                                 (70, "regular", 7200, "Full service, coolant top-up", 5)]):
        odo_now = maintenance.current_km(buses[bi].id)[0] or D(40000)
        maintenance.create({"bus_id": str(buses[bi].id), "service_date": (t - timedelta(days=days_ago)).isoformat(),
                            "service_type": kind, "garage": "Demo Motors Wakad", "work_done": work, "amount": str(amt),
                            "paid_from": "bank" if amt > 10000 else "cash",
                            "odometer_km": str(int(odo_now) - 900),
                            "next_due_date": (t + timedelta(days=due_days)).isoformat() if due_days else "",
                            "next_due_km": str(int(odo_now) + (350 if bi == 0 else 4100)) if due_days else ""}, [], admin)


def _odo_photo(km):
    """An invented odometer close-up: green digits on a dark dial."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1200, 800), (22, 24, 28))
    d = ImageDraw.Draw(img)
    try:
        big, small = ImageFont.load_default(size=190), ImageFont.load_default(size=56)
    except TypeError:
        big = small = ImageFont.load_default()
    d.rounded_rectangle((110, 230, 1090, 520), radius=36, fill=(8, 10, 12), outline=(70, 74, 80), width=6)
    d.text((600, 375), f"{int(km):06d}", fill=(130, 240, 170), font=big, anchor="mm")
    d.text((600, 600), "km   ODO   DEMO", fill=(150, 156, 164), font=small, anchor="mm")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    buf.seek(0)
    return buf


def seed_odometer():
    """Daily odometer readings for the last three weeks (synthetic): complete days, a Sunday off, a day without an
    end reading, a bus that ran without a reading, a reading below the previous one, a driver's same-day fix, an
    office correction and readings without a photo."""
    from datetime import datetime, time as _time
    from .models import Bus, OdometerReading, User
    from .services.uploads import store_upload
    t = today()
    drv = db.session.scalar(db.select(User).where(User.username == "demo-driver"))
    admin = db.session.scalar(db.select(User).where(User.username == "demo-admin"))
    buses = db.session.scalars(db.select(Bus).order_by(Bus.name)).all()
    rnd = random.Random(11)

    def utc(day, hh, mm):
        return datetime.combine(day, _time(hh, mm)) - timedelta(hours=5, minutes=30)

    plans = [  # (first day back, starting km, special days)
        (21, 39100, {"no_end": {1}, "gap": {0: 46}, "nophoto": {0}, "edited": {7}, "corrected": {6}}),
        (16, 51200, {"no_end": {5}, "below": {3: 12}, "nophoto": {8}}),
        (6, 6100, {}),
    ]
    for bus, (back, km, sp) in zip(buses, plans):
        for ago in range(back, -1, -1):
            day = t - timedelta(days=ago)
            if day.weekday() == 6:  # Sunday: the buses do not run
                continue
            km += sp.get("gap", {}).get(ago, 0)
            km -= sp.get("below", {}).get(ago, 0)
            start = km
            run = rnd.randint(38, 74)
            kinds = [("start", start, 7, rnd.randint(2, 40))]
            if ago != 0 and ago not in sp.get("no_end", ()):
                km = start + run
                kinds.append(("end", km, 18, rnd.randint(5, 55)))
            for kind, value, hh, mm in kinds:
                photo = None
                if not (ago in sp.get("nophoto", ()) and kind == "start"):
                    photo = store_upload(_odo_photo(value), "odometer", user=drv)
                r = OdometerReading(bus_id=bus.id, day=day, kind=kind, km=D(value), driver_id=bus.driver_id,
                                    submitted_by_id=drv.id if bus is buses[0] else None,
                                    photo_file_id=photo.id if photo else None, created_at=utc(day, hh, mm))
                if ago in sp.get("edited", ()) and kind == "end":
                    r.driver_edited_at = utc(day, hh, mm + 4)
                if ago in sp.get("corrected", ()) and kind == "start":
                    r.corrected_by_id, r.correction_reason = admin.id, "Digit misread from the photo"
                db.session.add(r)
    db.session.flush()
