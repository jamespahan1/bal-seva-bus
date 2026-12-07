import os
import tarfile

from balseva.models import Student
from balseva.services.backup import create_backup, restore_backup


def test_backup_and_restore_round_trip(app, world, db):
    cfg = app.config
    sid = world["a"].id
    os.makedirs(os.path.join(cfg["UPLOAD_DIR"], "branding"), exist_ok=True)
    with open(os.path.join(cfg["UPLOAD_DIR"], "branding", "logo.png"), "wb") as fh:
        fh.write(b"fake-png")
    db.session.commit()
    path = create_backup(cfg["SQLALCHEMY_DATABASE_URI"], cfg["UPLOAD_DIR"], cfg["BACKUP_DIR"])
    with tarfile.open(path) as tar:
        names = tar.getnames()
    db_file = "database.pgdump" if db.engine.dialect.name == "postgresql" else "database.sqlite3"
    assert db_file in names and "manifest.json" in names and "uploads/branding/logo.png" in names
    # Damage the live data, then restore.
    db.session.get(Student, sid).name = "Changed"
    db.session.commit()
    os.remove(os.path.join(cfg["UPLOAD_DIR"], "branding", "logo.png"))
    db.session.remove()
    db.engine.dispose()
    result = restore_backup(str(path), cfg["SQLALCHEMY_DATABASE_URI"], cfg["UPLOAD_DIR"])
    assert result["uploads"]
    assert db.session.get(Student, sid).name == "Asha Synthetic"
    assert os.path.exists(os.path.join(cfg["UPLOAD_DIR"], "branding", "logo.png"))


def test_cli_backup_and_restore_requires_yes(app, world, db):
    db.session.commit()
    runner = app.test_cli_runner()
    res = runner.invoke(args=["backup"])
    assert res.exit_code == 0 and "Backup written" in res.output
    archive = res.output.strip().split(": ", 1)[1]
    res = runner.invoke(args=["restore", archive])
    assert res.exit_code != 0 and "--yes" in res.output
    res = runner.invoke(args=["restore", archive, "--yes"])
    assert res.exit_code == 0 and "Safety backup" in res.output
