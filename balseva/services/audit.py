"""Audit log: every create/update/approve/reject/reverse goes through record()."""
import json
from datetime import date, datetime
from decimal import Decimal

from flask import has_request_context, request
from flask_login import current_user

from ..extensions import db
from ..models import AuditLog


def _default(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def snapshot(obj, fields=None) -> dict:
    """Column values of a model instance (or the listed fields)."""
    if obj is None:
        return None
    names = fields or [c.key for c in obj.__table__.columns if c.key not in ("password_hash",)]
    return {name: getattr(obj, name) for name in names}


def _actor_id(actor):
    if actor is not None:
        return actor.id
    if has_request_context() and getattr(current_user, "is_authenticated", False):
        return current_user.id
    return None


def record(action, entity, summary=None, before=None, after=None, actor=None, entity_type=None, entity_id=None):
    if after is None and entity is not None and action in ("create", "update", "approve", "reject", "reverse"):
        after = snapshot(entity)
    if before is not None and after is not None:
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        if action == "update" and not changed:
            return None
    entry = AuditLog(
        actor_user_id=_actor_id(actor),
        action=action,
        entity_type=entity_type or (entity.__tablename__ if entity is not None else "system"),
        entity_id=str(entity_id if entity_id is not None else getattr(entity, "id", "") or ""),
        summary=(summary or "")[:255],
        before=json.dumps(before, default=_default, sort_keys=True) if before is not None else None,
        after=json.dumps(after, default=_default, sort_keys=True) if after is not None else None,
        ip_address=(request.remote_addr if has_request_context() else None),
    )
    db.session.add(entry)
    return entry
