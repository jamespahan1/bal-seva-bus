"""Off-site backups: the server's balseva-offsite job (deploy/offsite.sh) encrypts each night's archive with age
and uploads it to Google Drive. The job reports each run here (`flask offsite-record`) so Settings > Backups can
show it, and asks which Drive copies to delete (`flask offsite-expired`, the retention rule below)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from ..extensions import db
from ..models import AppSetting, utcnow

KEY = "offsite_backup"
STALE_AFTER = timedelta(hours=36)
KEEP_DAILY = 30
KEEP_MONTHLY = 12
DRIVE_FOLDER = "BalSeva-Backups"
_NAME = re.compile(r"^balseva-backup-(\d{8})-(\d{6})(?:-([\w.-]+))?\.tar\.gz\.age$")
SENT_KEY = "offsite_sent"  # names of the last copies that reached Drive (Settings > Data reset shows them)
KEEP_SENT = 200


IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving


def _parse(ts):
    return datetime.fromisoformat(ts) if ts else None


def india_time(utc_naive: datetime | None) -> datetime | None:
    """A stored naive-UTC time as India time, for display."""
    return utc_naive.replace(tzinfo=timezone.utc).astimezone(IST) if utc_naive else None


def record(ok: bool, file: str | None = None, detail: str | None = None, at: datetime | None = None) -> dict:
    """Store the result of one off-site run (times are naive UTC, like the rest of the database)."""
    at = at or utcnow()
    row = db.session.get(AppSetting, KEY) or AppSetting(key=KEY)
    prev = json.loads(row.value) if row.value else {}
    data = {"at": at.isoformat(timespec="seconds"), "ok": bool(ok), "file": file, "detail": (detail or "")[:300] or None,
            "last_ok_at": prev.get("last_ok_at"), "last_ok_file": prev.get("last_ok_file")}
    if ok:
        data["last_ok_at"], data["last_ok_file"] = data["at"], file
    row.value = json.dumps(data)
    db.session.add(row)
    if ok and file:
        sent = db.session.get(AppSetting, SENT_KEY) or AppSetting(key=SENT_KEY)
        names = [n for n in (json.loads(sent.value) if sent.value else []) if n != file]
        sent.value = json.dumps((names + [file])[-KEEP_SENT:])
        db.session.add(sent)
    if not ok:
        from . import notifications
        notifications.emit("offsite_failed", {"detail": (detail or "")[:200], "file": file}, "/admin/backups")
    db.session.commit()
    return data


def uploaded_files() -> set[str]:
    """Names of recent copies that reached Google Drive."""
    row = db.session.get(AppSetting, SENT_KEY)
    try:
        return set(json.loads(row.value)) if row and row.value else set()
    except ValueError:
        return set()


def status(now: datetime | None = None) -> dict | None:
    """The last run, or None before the job has ever run (off-site copies not set up: no warning).
    `stale` is True when the last successful copy is older than 36 hours, or there has never been one."""
    row = db.session.get(AppSetting, KEY)
    if row is None or not row.value:
        return None
    data = json.loads(row.value)
    now = now or utcnow()
    last_ok = _parse(data.get("last_ok_at"))
    return {"at": _parse(data["at"]), "ok": data["ok"], "file": data.get("file"), "detail": data.get("detail"),
            "last_ok_at": last_ok, "last_ok_file": data.get("last_ok_file"),
            "stale": last_ok is None or now - last_ok > STALE_AFTER}


def expired(names, keep_daily: int = KEEP_DAILY, keep_monthly: int = KEEP_MONTHLY) -> list[str]:
    """Which Drive copies to delete: keep the newest copy of each of the last `keep_daily` days that have one,
    and the newest copy of each of the last `keep_monthly` months. Names that are not ours are never touched, and
    neither are the copies taken before a data reset or restore (label `pre-...`): they are the way to undo one."""
    ours = sorted({n for n in names if _NAME.match(n) and not (_NAME.match(n).group(3) or "").startswith("pre-")},
                  key=lambda n: (_NAME.match(n).group(1), _NAME.match(n).group(2), n), reverse=True)
    keep, days, months = set(), [], []
    for n in ours:  # newest first
        day = _NAME.match(n).group(1)
        if day not in days:
            days.append(day)
            if len(days) <= keep_daily:
                keep.add(n)
        if day[:6] not in months:
            months.append(day[:6])
            if len(months) <= keep_monthly:
                keep.add(n)
    return [n for n in ours if n not in keep]
