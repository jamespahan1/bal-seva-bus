"""Tiny declarative form layer for master-data screens (keeps CRUD views and templates generic)."""
from __future__ import annotations

from ..i18n import _
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from ..money import D


class FormError(ValueError):
    pass


@dataclass
class Field:
    name: str
    label: str
    kind: str = "text"  # text | int | decimal | date | select | bool | textarea | tel
    required: bool = False
    choices: Callable[[], list[tuple]] | None = None  # for select: [(value, label)]
    help: str | None = None
    col: int = 6
    attrs: dict = field(default_factory=dict)

    def options(self):
        return self.choices() if self.choices else []


def parse_value(f: Field, raw):
    raw = (raw or "").strip() if f.kind != "bool" else raw
    if f.kind == "bool":
        return raw in ("on", "1", "true", "yes")
    if raw == "":
        if f.required:
            raise FormError(_('%(label)s is required', label=f.label))
        return None
    try:
        if f.kind == "int":
            value = int(raw)
            if value < 0:
                raise FormError(_('%(label)s cannot be negative', label=f.label))
            return value
        if f.kind == "decimal":
            value = D(raw)
            if value < 0:
                raise FormError(_('%(label)s cannot be negative', label=f.label))
            return value
        if f.kind == "date":
            return date.fromisoformat(raw)
        if f.kind == "select":
            valid = {str(v) for v, _ in f.options()}
            if raw not in valid:
                raise FormError(_('Choose a valid %(field)s', field=f.label.lower()))
            return int(raw) if raw.isdigit() else raw
        if f.kind == "tel":
            return normalise_phone(raw, f.label)
    except (ValueError, TypeError) as exc:
        if isinstance(exc, FormError):
            raise
        raise FormError(_('%(label)s: invalid value', label=f.label))
    return raw


def normalise_phone(raw: str, label="Phone") -> str | None:
    """Indian mobile numbers: keep 10 digits (strip +91 / 0 prefix). Raises on anything else."""
    if raw is None or str(raw).strip() == "":
        return None
    digits = "".join(ch for ch in str(raw) if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        raise FormError(_('%(label)s: enter a 10-digit mobile number', label=label))
    return digits


def parse_form(fields: list[Field], form) -> dict:
    values, errors = {}, []
    for f in fields:
        try:
            values[f.name] = parse_value(f, form.get(f.name))
        except FormError as exc:
            errors.append(str(exc))
    if errors:
        raise FormError("; ".join(errors))
    return values
