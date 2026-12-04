"""Money helpers. Amounts are floats in major units (euros, dollars)."""

from decimal import ROUND_HALF_UP, Decimal


def round_amount(amount):
    """Round to the cent, half a cent going up."""
    return float(
        Decimal(repr(float(amount))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    )


def to_minor(amount):
    return int(
        (Decimal(repr(float(amount))) * 100).quantize(
            Decimal(1), rounding=ROUND_HALF_UP
        )
    )


def from_minor(minor):
    return float(Decimal(int(minor)) / 100)
