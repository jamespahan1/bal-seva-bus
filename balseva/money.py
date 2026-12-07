"""Money helpers. All amounts are Decimal with 2 places; floats never touch money."""
from .i18n import _
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def D(value) -> Decimal:
    """Coerce to a 2-place Decimal. None/'' -> 0. Floats go via str to avoid binary noise."""
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value.quantize(CENT, rounding=ROUND_HALF_UP)
    if isinstance(value, float):
        value = repr(value)
    try:
        return Decimal(str(value).replace(",", "").strip()).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise ValueError(_('Not a valid amount: %(value)s', value=repr(value)))


def inr(value, symbol=True, paise=False) -> str:
    """Indian digit grouping: 1013800 -> 'Rs 10,13,800'."""
    amount = D(value)
    neg = amount < 0
    amount = abs(amount)
    whole, frac = f"{amount:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    text = whole + (f".{frac}" if paise or frac != "00" else "")
    return ("-" if neg else "") + ("Rs " if symbol else "") + text
