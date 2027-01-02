"""Money in integer minor units.

    total = Money.of("12.50", "EUR")          # from a major-unit amount
    fee = Money.from_minor(1250, "EUR")       # from minor units (cents)
    vat = total.times("0.21")                 # rounded half-even to the cent

Arithmetic that produces fractions of a minor unit rounds with Rounding.HALF_EVEN unless another
rule is passed. Money has no float conversion: use .major() for a Decimal.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from enum import Enum


class Rounding(str, Enum):
    HALF_EVEN = "HALF_EVEN"
    HALF_UP = "HALF_UP"
    DOWN = "DOWN"


_MODES = {
    Rounding.HALF_EVEN: ROUND_HALF_EVEN,
    Rounding.HALF_UP: ROUND_HALF_UP,
    Rounding.DOWN: ROUND_DOWN,
}


def _decimal(value) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(str(value))


class Money:
    __slots__ = ("currency", "minor")

    def __init__(self, minor: int, currency: str):
        if not isinstance(minor, int) or isinstance(minor, bool):
            raise TypeError("minor units must be an int")
        self.minor = minor
        self.currency = currency

    @classmethod
    def of(
        cls, amount, currency: str, *, rounding: Rounding = Rounding.HALF_EVEN
    ) -> Money:
        minor = (_decimal(amount) * 100).quantize(
            Decimal(1), rounding=_MODES[Rounding(rounding)]
        )
        return cls(int(minor), currency)

    @classmethod
    def from_minor(cls, minor: int, currency: str) -> Money:
        return cls(int(minor), currency)

    def times(self, factor, *, rounding: Rounding = Rounding.HALF_EVEN) -> Money:
        value = (Decimal(self.minor) * _decimal(factor)).quantize(
            Decimal(1), rounding=_MODES[Rounding(rounding)]
        )
        return Money(int(value), self.currency)

    def major(self) -> Decimal:
        return (Decimal(self.minor) / 100).quantize(Decimal("0.01"))

    def __add__(self, other: Money) -> Money:
        self._same(other)
        return Money(self.minor + other.minor, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._same(other)
        return Money(self.minor - other.minor, self.currency)

    def _same(self, other) -> None:
        if not isinstance(other, Money) or other.currency != self.currency:
            raise TypeError("money of different currencies")

    def __eq__(self, other) -> bool:
        return isinstance(other, Money) and (self.minor, self.currency) == (
            other.minor,
            other.currency,
        )

    def __hash__(self) -> int:
        return hash((self.minor, self.currency))

    def __lt__(self, other: Money) -> bool:
        self._same(other)
        return self.minor < other.minor

    def __repr__(self) -> str:
        return f"Money({self.major()} {self.currency})"

    def __wire__(self) -> dict:
        return {"minor": self.minor, "currency": self.currency}
