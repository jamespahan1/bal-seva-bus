"""Academic-session month arithmetic.

A session (also used as the financial year for receipts) runs June..April, as in
the old app (L:2 MONTHS). Months are represented as a date on the 1st.
"""
from datetime import date

SESSION_MONTH_NAMES = ["June", "July", "August", "September", "October", "November",
                       "December", "January", "February", "March", "April"]
CAL_MONTH_NUMBERS = [6, 7, 8, 9, 10, 11, 12, 1, 2, 3, 4]
SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def month_start(d: date) -> date:
    return date(d.year, d.month, 1)


def session_months(start_year: int) -> list[date]:
    return [date(start_year if m >= 6 else start_year + 1, m, 1) for m in CAL_MONTH_NUMBERS]


def month_for_name(start_year: int, name: str) -> date | None:
    name = (name or "").strip().lower()
    for idx, label in enumerate(SESSION_MONTH_NAMES):
        if label.lower() == name:
            return session_months(start_year)[idx]
    return None


def month_label(d: date | None, short=False) -> str:
    if d is None:
        return "-"
    return f"{SHORT[d.month - 1]} {d.year}" if short else d.strftime("%B %Y")


def session_start_year_for(d: date) -> int:
    """The session a calendar date belongs to. May belongs to the session that just ended."""
    return d.year if d.month >= 6 else d.year - 1


def session_label(start_year: int) -> str:
    return f"{start_year}-{start_year + 1}"


def session_short(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def parse_month(value: str) -> date | None:
    """'2026-07' or '2026-07-01' -> date(2026, 7, 1)."""
    if not value:
        return None
    parts = str(value).strip().split("-")
    try:
        return date(int(parts[0]), int(parts[1]), 1)
    except (ValueError, IndexError):
        return None
