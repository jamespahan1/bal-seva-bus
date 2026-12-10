"""Flask CLI commands: create-admin, seed-defaults, import-legacy, generate-charges, backup, restore, seed-demo."""
import sys
from datetime import date

import click
from flask import current_app
from sqlalchemy import func, select

from .extensions import db
from .models import User
from .security import hash_password, password_problem


def register_cli(app):
    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.option("--name", prompt="Full name")
    @click.option("--role", type=click.Choice(["superadmin", "admin"]), default="superadmin", show_default=True)
    @click.option("--must-change-password", is_flag=True, help="Force a new password at the first login.")
    @click.password_option(prompt="Password (min 10 chars, letters and digits)", envvar="BALSEVA_ADMIN_PASSWORD")
    def create_admin(username, name, role, must_change_password, password):
        """Create an administrator login (there is no default admin password)."""
        if problem := password_problem(password):
            raise click.ClickException(problem)
        if db.session.scalar(select(User).where(func.lower(User.username) == username.lower())):
            raise click.ClickException(f"User {username} already exists")
        user = User(username=username.strip(), name=name.strip(), role=role, password_hash=hash_password(password),
                    must_change_password=must_change_password)
        db.session.add(user)
        from .services import audit
        db.session.flush()
        audit.record("create", user, f"{role} {username} created from the command line", actor=user)
        db.session.commit()
        click.echo(f"Created {role} '{username}'.")

    @app.cli.command("import-legacy")
    @click.argument("csv_path", type=click.Path(exists=True, dir_okay=False))
    @click.option("--dry-run", is_flag=True, help="Import and verify, then roll back.")
    @click.option("--session", "only_session", default=None,
                  help="Import only this session's rows (e.g. 2025-2026). A session older than the current one is "
                       "loaded closed and linked to the next session's opening balances (no double counting).")
    def import_legacy_cmd(csv_path, dry_run, only_session):
        """Import the old app's transfer CSV and verify it against the old formulas."""
        from .legacy.importer import VerificationFailed, import_legacy
        try:
            run, rep = import_legacy(csv_path, commit=not dry_run, only_session=only_session)
        except VerificationFailed as exc:
            rep = exc.args[0]
            click.echo(rep.text())
            click.echo("\nVERIFICATION FAILED - nothing was saved:", err=True)
            for f in rep.failures:
                click.echo(f"  - {f}", err=True)
            sys.exit(2)
        if dry_run:
            db.session.rollback()
        click.echo("Created this run: " + (", ".join(f"{k}={v}" for k, v in sorted(run.created.items())) or "nothing (already imported)"))
        click.echo(rep.text())
        click.echo("\nVERIFICATION PASSED" + (" (dry run, rolled back)" if dry_run else ""))

    @app.cli.command("generate-charges")
    @click.option("--as-of", default=None, help="YYYY-MM-DD (default today)")
    def generate_charges(as_of):
        """Materialise monthly charges up to a month and auto-apply credit (safe to run daily)."""
        from .services.fees import sync_all
        n = sync_all(date.fromisoformat(as_of) if as_of else None)
        db.session.commit()
        click.echo(f"Synced charges for {n} students.")

    @app.cli.command("backup")
    @click.option("--label", default=None)
    def backup_cmd(label):
        """Write database + uploads to BACKUP_DIR/balseva-backup-<timestamp>.tar.gz."""
        from .services.backup import create_backup
        try:
            path = create_backup(current_app.config["SQLALCHEMY_DATABASE_URI"], current_app.config["UPLOAD_DIR"],
                                 current_app.config["BACKUP_DIR"], label)
        except Exception as exc:
            from .services import notifications
            db.session.rollback()
            notifications.emit("backup_failed", {"detail": (str(exc) or exc.__class__.__name__)[:200]},
                               "/admin/backups")
            db.session.commit()
            raise
        click.echo(f"Backup written: {path}")

    @app.cli.command("restore")
    @click.argument("archive", type=click.Path(exists=True, dir_okay=False))
    @click.option("--yes", is_flag=True, help="Confirm overwriting the current database and uploads.")
    def restore_cmd(archive, yes):
        """Restore database + uploads from a backup archive (takes a safety backup first)."""
        from .services.backup import create_backup, restore_backup
        if not yes:
            raise click.ClickException("This replaces the current database and uploads. Re-run with --yes.")
        cfg = current_app.config
        db.session.remove()
        db.engine.dispose()
        safety = create_backup(cfg["SQLALCHEMY_DATABASE_URI"], cfg["UPLOAD_DIR"], cfg["BACKUP_DIR"], "pre-restore")
        click.echo(f"Safety backup of the current state: {safety}")
        result = restore_backup(archive, cfg["SQLALCHEMY_DATABASE_URI"], cfg["UPLOAD_DIR"])
        click.echo(f"Restored backup from {result['manifest']['created_at']} (uploads restored: {result['uploads']}).")

    @app.cli.command("offsite-record")
    @click.option("--ok/--failed", "ok", required=True, help="Did the off-site copy succeed?")
    @click.option("--file", "file_", default=None, help="Name of the uploaded file.")
    @click.option("--detail", default=None, help="Short reason when it failed.")
    def offsite_record_cmd(ok, file_, detail):
        """Record one off-site backup run (called by deploy/offsite.sh) for Settings > Backups."""
        from .services import offsite
        offsite.record(ok, file_, detail)
        click.echo(f"Off-site backup recorded: {'OK' if ok else 'failed'}")

    @app.cli.command("offsite-expired")
    def offsite_expired_cmd():
        """Read Drive file names on stdin; print the ones the retention rule says to delete."""
        from .services import offsite
        for name in offsite.expired(line.strip() for line in sys.stdin if line.strip()):
            click.echo(name)

    @app.cli.command("run-worker")
    @click.option("--once", is_flag=True, help="Process due jobs once and exit (for cron).")
    def run_worker(once):
        """Send queued WhatsApp messages and push notifications (retries with backoff)."""
        from .services import jobs
        if once:
            click.echo(jobs.run_once(100))
            return
        click.echo("Worker running. Ctrl+C to stop.")
        jobs.work_forever()

    @app.cli.command("daily-summary")
    @click.option("--date", "day", default=None, help="YYYY-MM-DD (default today)")
    @click.option("--print", "print_", is_flag=True, help="Print the message instead of sending it.")
    @click.option("--sender", default=None, help="push or whatsapp (default: the method chosen in Settings).")
    def daily_summary_cmd(day, print_, sender):
        """The owner's daily summary: collections, approvals, outstanding, and fuel and mileage per bus.
        The worker sends it by itself at the time set in Settings; this sends (or prints) one now."""
        from .services import daily_summary
        from .services.fees import today
        d = date.fromisoformat(day) if day else today()
        if print_:
            click.echo(daily_summary.text_for(d))
            return
        try:
            daily_summary.send(d, sender)
        except LookupError as exc:
            raise click.ClickException(str(exc))
        db.session.commit()
        click.echo("Queued; the worker sends it within a few seconds.")

    @app.cli.command("seed-defaults")
    def seed_defaults_cmd():
        """Create the built-in accounts, payment modes, expense categories and message templates.
        Run at container start (after `flask db upgrade`) so concurrent first requests never race to insert them."""
        from .services.reference import seed_defaults
        seed_defaults()
        click.echo("Reference data present.")

    @app.cli.command("vapid-keys")
    def vapid_keys():
        """Generate a VAPID key pair for Web Push; put them in .env."""
        from .services.push import generate_keys
        pub, priv = generate_keys()
        click.echo(f"VAPID_PUBLIC_KEY={pub}\nVAPID_PRIVATE_KEY={priv}\nVAPID_SUBJECT=mailto:you@example.com")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Load SYNTHETIC demo data (fake names) for trying the app. Never use with real data."""
        from .demo import seed, seed_m2
        seed()
        db.session.flush()
        seed_m2()
        from .demo import seed_odometer
        seed_odometer()
        db.session.commit()
        click.echo("Demo data loaded. Logins: demo-admin / demo-driver (password: Demo-pass-2026).")
