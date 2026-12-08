"""Off-site (Google Drive) backups: retention rule, run records, Settings > Backups and the dashboard warning."""
from datetime import date, datetime, timedelta

from balseva.services import offsite
from tests.conftest import login


def _name(d: date, hms="210230"):
    return f"balseva-backup-{d:%Y%m%d}-{hms}.tar.gz.age"


def test_retention_keeps_30_daily_and_12_monthly():
    start = date(2025, 1, 1)
    names = [_name(start + timedelta(days=i)) for i in range(700)]  # nightly for ~23 months
    gone = set(offsite.expired(names + ["notes.txt", "balseva-backup-20250101-000000.tar.gz"]))
    kept = sorted(set(names) - gone)
    newest = start + timedelta(days=699)
    daily = [_name(newest - timedelta(days=i)) for i in range(30)]
    assert set(daily) <= set(kept)
    months = sorted({n[15:21] for n in names})[-12:]  # YYYYMM of the last 12 months
    monthly = {max(n for n in names if n[15:21] == ym) for ym in months}  # newest copy of each
    assert set(kept) == set(daily) | monthly and len(kept) == 40  # Nov and Dec copies are also daily ones
    assert "notes.txt" not in gone and "balseva-backup-20250101-000000.tar.gz" not in gone  # never touch others


def test_retention_keeps_newest_of_a_day_and_short_histories():
    d = date(2026, 12, 8)
    two = [_name(d, "070000"), _name(d, "210000"), _name(d, "120000-manual")]
    assert offsite.expired(two) == [_name(d, "120000-manual"), _name(d, "070000")]
    assert offsite.expired([_name(d)]) == []
    assert offsite.expired([]) == []


def test_record_and_status(app, db):
    assert offsite.status() is None  # not set up: no warning
    t0 = datetime(2026, 12, 8, 21, 5)
    offsite.record(True, "a.tar.gz.age", at=t0)
    s = offsite.status(now=t0 + timedelta(hours=35))
    assert s["ok"] and not s["stale"] and s["last_ok_file"] == "a.tar.gz.age"
    offsite.record(False, "b.tar.gz.age", "upload failed", at=t0 + timedelta(days=1))
    s = offsite.status(now=t0 + timedelta(hours=37))
    assert not s["ok"] and s["stale"] and s["last_ok_at"] == t0 and s["detail"] == "upload failed"


def test_cli_record_and_expired(app, db):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["offsite-record", "--failed", "--detail", "no network"]).exit_code == 0
    assert offsite.status()["stale"]  # never succeeded
    res = runner.invoke(args=["offsite-record", "--ok", "--file", "x.tar.gz.age"])
    assert res.exit_code == 0 and not offsite.status()["stale"]
    d = date(2026, 12, 8)
    res = runner.invoke(args=["offsite-expired"], input=f"{_name(d, '070000')}\n{_name(d)}\n\n")
    assert res.output.split() == [_name(d, "070000")]


def test_backups_page_and_dashboard_warning(world, client, app, db):
    login(client, "root")
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "none yet" in page and 'id="offsite-warning"' not in client.get("/dashboard").get_data(as_text=True)
    offsite.record(True, "balseva-backup-20261208-210230.tar.gz.age", at=datetime.utcnow())
    page = client.get("/admin/backups").get_data(as_text=True)
    assert 'id="offsite-status"' in page and "b-paid" in page
    assert 'id="offsite-warning"' not in client.get("/dashboard").get_data(as_text=True)
    offsite.record(False, detail="Drive upload failed", at=datetime.utcnow())
    offsite.record(False, at=datetime.utcnow())
    import json
    from balseva.models import AppSetting
    row = db.session.get(AppSetting, offsite.KEY)
    data = json.loads(row.value)
    data["last_ok_at"] = (datetime.utcnow() - timedelta(hours=40)).isoformat(timespec="seconds")
    row.value = json.dumps(data)
    db.session.commit()
    assert 'id="offsite-warning"' in client.get("/dashboard").get_data(as_text=True)
    assert "b-due" in client.get("/admin/backups").get_data(as_text=True)
    login(client, "driver1")
    assert client.get("/admin/backups").status_code in (302, 403)
