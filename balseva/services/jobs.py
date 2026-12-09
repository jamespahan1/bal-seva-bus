"""Small DB-backed job queue. `flask run-worker` polls it; enqueuing inside the same transaction
as the business change (outbox pattern) means a job exists only if the change committed."""
from __future__ import annotations

import json
import time
import traceback
from datetime import timedelta

from flask import current_app
from sqlalchemy import select

from ..extensions import db
from ..models import Job, utcnow

HANDLERS = {}


class RetryLater(Exception):
    """Raise from a handler to retry with backoff (e.g. rate limited)."""


class PermanentFailure(Exception):
    """Raise from a handler to fail at once without retrying."""


def handler(kind):
    def deco(fn):
        HANDLERS[kind] = fn
        return fn
    return deco


def enqueue(kind: str, payload: dict, delay_seconds: int = 0, max_attempts: int = 5) -> Job:
    job = Job(kind=kind, payload=json.dumps(payload, default=str), max_attempts=max_attempts,
              run_after=utcnow() + timedelta(seconds=delay_seconds))
    db.session.add(job)
    db.session.flush()
    return job


def _claim(limit: int):
    q = select(Job).where(Job.status == "queued", Job.run_after <= utcnow()).order_by(Job.id).limit(limit)
    if db.session.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)  # several workers can run safely
    jobs = db.session.scalars(q).all()
    for j in jobs:
        j.status = "running"
    db.session.commit()
    return jobs


def run_once(limit: int = 20) -> dict:
    _register()
    from .daily_summary import tick
    tick()  # the owner's daily summary, once a day at the set time (queues a whatsapp.send job)
    from . import notifications
    notifications.tick()  # vehicle alerts and the 90-day clean-up, once a day
    stats = {"done": 0, "retry": 0, "failed": 0}
    for job in _claim(limit):
        fn = HANDLERS.get(job.kind)
        attempts = job.attempts + 1
        job.attempts = attempts
        try:
            if fn is None:
                raise PermanentFailure(f"No handler for {job.kind}")
            fn(json.loads(job.payload or "{}"))
            job.status, job.finished_at, job.last_error = "done", utcnow(), None
            stats["done"] += 1
        except PermanentFailure as exc:
            db.session.rollback()
            job = db.session.get(Job, job.id)
            job.attempts = attempts
            job.status, job.finished_at, job.last_error = "failed", utcnow(), str(exc)[:2000]
            _on_failed(job)
            stats["failed"] += 1
        except Exception as exc:  # noqa: BLE001 - any error is retried with backoff
            db.session.rollback()
            job = db.session.get(Job, job.id)
            job.attempts = attempts
            job.last_error = (str(exc) or exc.__class__.__name__)[:2000]
            if current_app.debug:
                job.last_error += "\n" + traceback.format_exc()[-1500:]
            if job.attempts >= job.max_attempts:
                job.status, job.finished_at = "failed", utcnow()
                _on_failed(job)
                stats["failed"] += 1
            else:
                job.status = "queued"
                job.run_after = utcnow() + timedelta(seconds=min(3600, 30 * 2 ** (job.attempts - 1)))
                stats["retry"] += 1
        db.session.commit()
    return stats


def _on_failed(job: Job):
    hook = HANDLERS.get(job.kind + ":failed")
    if hook:
        hook(json.loads(job.payload or "{}"), job.last_error)


def work_forever(interval: float = 2.0):  # pragma: no cover - loop
    while True:
        stats = run_once()
        if not any(stats.values()):
            time.sleep(interval)


def _register():
    # import modules that define handlers
    from . import notifications, push, whatsapp  # noqa: F401
