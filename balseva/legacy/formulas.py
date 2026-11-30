"""The OLD app's fee formulas, ported 1:1 from the live client code (app.js), used only to
verify an import. Do not "fix" anything here: these reproduce the old behaviour, bugs included.

  getChargeableMonths      L:1378-1387  (left -> [])
  getStudentMonthlyFee     L:991-996    (route fee fallback is not in the export -> 0)
  getPaymentSettledAmount  L:1166-1168  (amount + max(0, discount))
  getRemainingPreviousBalance L:1422-1424
  getCurrentSessionDue     L:1426-1428  (whole session, future months included)
  computeCarryForward      L:7550-7560
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from ..money import D

MONTHS = ["June", "July", "August", "September", "October", "November", "December", "January", "February",
          "March", "April"]
PREVIOUS_BALANCE = "Previous Balance"
ZERO = Decimal("0.00")


def num(value) -> Decimal:
    try:
        return D(value)
    except ValueError:
        return ZERO


def is_true(value) -> bool:  # transferBoolean, L:6429
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "active", "left"}


def normalize_paused(value) -> list[str]:  # L:125-135
    out = []
    for item in str(value or "").replace(";", ",").replace("|", ",").split(","):
        match = next((m for m in MONTHS if m.lower() == item.strip().lower()), None)
        if match and match not in out:
            out.append(match)
    return out


def joining_month(row) -> str:
    v = (row.get("JoiningMonth") or "").strip()
    return v if v in MONTHS else MONTHS[0]


def billing_end_month(row) -> str:
    v = (row.get("BillingEndMonth") or "").strip()
    return v if v in MONTHS else ""


def student_key(row) -> str:  # L:618-620
    return f"{row.get('Name', '')}|{row.get('Bus', '')}|{row.get('Stop', '')}"


def chargeable_months(row) -> list[str]:  # L:1378-1387
    if is_true(row.get("Left")):
        return []
    start = MONTHS.index(joining_month(row))
    end_month = billing_end_month(row)
    paused = set(normalize_paused(row.get("PausedMonths")))
    if not end_month:
        return [m for m in MONTHS[start:] if m not in paused]
    end = MONTHS.index(end_month)
    if end < start:
        return []
    return [m for m in MONTHS[start:end + 1] if m not in paused]


def monthly_fee(row) -> Decimal:
    return num(row.get("MonthlyFee"))


def settled(p) -> Decimal:
    disc = num(p.get("Discount"))
    return num(p.get("Amount")) + (disc if disc > 0 else ZERO)


class OldSession:
    """Old-formula figures for one session's students, from the export rows."""

    def __init__(self, students: list[dict], payments: list[dict]):
        self.students = {student_key(s): s for s in students}
        self.payments = defaultdict(list)
        names = defaultdict(list)
        for s in students:
            names[s["Name"].strip()].append(s)
        for p in payments:
            key = (p.get("StudentKey") or "").strip()
            if not key:  # resolvePaymentStudentKey fallback: unique exact name
                match = names.get((p.get("Name") or "").strip(), [])
                key = student_key(match[0]) if len(match) == 1 else ""
            if key:
                self.payments[key].append(p)

    def month_settled(self, key, month) -> Decimal:
        return sum((settled(p) for p in self.payments[key] if p.get("ChargeMonth") == month), ZERO)

    def total_paid(self, key) -> Decimal:
        return sum((num(p.get("Amount")) for p in self.payments[key]), ZERO)

    def total_discount(self, key) -> Decimal:
        return sum((max(ZERO, num(p.get("Discount"))) for p in self.payments[key]), ZERO)

    def previous_remaining(self, key) -> Decimal:
        row = self.students[key]
        return max(ZERO, num(row.get("OpeningBalance")) - self.month_settled(key, PREVIOUS_BALANCE))

    def current_due(self, key) -> Decimal:
        row = self.students[key]
        fee = monthly_fee(row)
        return sum((max(ZERO, fee - self.month_settled(key, m)) for m in chargeable_months(row)), ZERO)

    def carry_forward(self, key) -> Decimal:  # L:7550-7560
        return self.previous_remaining(key) + self.current_due(key)

    def over_settled(self, key) -> Decimal:
        """Money the old formula silently ignores: settlement above the fee / opening balance."""
        row = self.students[key]
        fee = monthly_fee(row)
        months = {p.get("ChargeMonth") for p in self.payments[key]}
        extra = ZERO
        for m in months:
            limit = num(row.get("OpeningBalance")) if m == PREVIOUS_BALANCE else fee
            extra += max(ZERO, self.month_settled(key, m) - limit)
        return extra
