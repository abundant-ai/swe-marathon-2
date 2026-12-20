"""Compares one output stream, or one output file, with the recorded one."""
from __future__ import annotations

import re
from decimal import Decimal

from .normalise import normalise

# A number with a fraction or an exponent: compared within one unit of its last printed digit, or
# within REL of its value when PROJ prints more digits than a double carries (17 significant
# digits from -f %.10f on a 7e6 m coordinate), printed with the same number of decimals and in
# the same notation. 1e-12 of an Earth coordinate is under 0.02 mm; the gold differs by up to
# 3e-12 between amd64 and arm64, an implementation with a real error by far more.
REL = Decimal("1e-12")
# The C API driver prints every double with 15 significant digits, including values PROJ itself
# gets by numerical differentiation (proj_factors) or long iterations (geodesic distances), whose
# last digits are rounding noise (1e-11 between the gold on amd64 and arm64). Its records are
# compared within 1e-9 of the value: under 1 cm on an Earth coordinate, finer than cs2cs prints.
REL_FAMILY = {"c-api-coordinates": Decimal("1e-9"), "c-api-objects": Decimal("1e-9"),
              "c-api-database": Decimal("1e-9")}


def rel_for(family: str) -> Decimal:
    return REL_FAMILY.get(family, REL)
DECIMAL = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+(?=[eE][-+]?\d))(?:[eE][-+]?\d+)?")


def _tolerance(token: str, rel: Decimal = REL) -> Decimal:
    """One unit of the last printed digit or REL of the value, whichever is larger, exactly
    (decimal arithmetic: binary floating point misses a one-unit difference on large values such
    as 4227805.4914 and 4227805.4913)."""
    d = Decimal(token)
    return max(Decimal(1).scaleb(d.as_tuple().exponent), abs(d) * rel)


def _shape(token: str) -> tuple[int, bool]:
    """(decimals printed, exponent notation)."""
    mantissa, e, _ = token.lower().partition("e")
    return (len(mantissa.partition(".")[2]), bool(e))


# Numbers printed with this many significant digits or more come from shortest or %.15g-style
# printing of a double, which drops trailing zeros: 38.974296754265 and 38.9742967542651 differ
# by 1e-13, not in format. Between two such numbers the count of decimals may differ.
LONG = 13


def _significant(token: str) -> int:
    digits = token.lower().partition("e")[0].lstrip("+-").replace(".", "")
    return len(digits.lstrip("0"))


def _same_shape(a: str, b: str) -> bool:
    (da, ea), (db, eb) = _shape(a), _shape(b)
    return ea == eb and (da == db or min(_significant(a), _significant(b)) >= LONG)


def _numbers_match(expected: str, got: str, rel: Decimal = REL) -> bool:
    """Lines equal except for decimal numbers within one unit of the expected last digit.
    Integers (codes, counts, degrees of a DMS angle) must match exactly."""
    te, tg = DECIMAL.split(expected), DECIMAL.split(got)
    ne, ng = DECIMAL.findall(expected), DECIMAL.findall(got)
    return te == tg and len(ne) == len(ng) and all(
        _same_shape(a, b) and abs(Decimal(a) - Decimal(b)) <= _tolerance(a, rel) for a, b in zip(ne, ng))


def compare_text(expected: str, got: str, rel: Decimal = REL) -> str | None:
    """None if the texts match line by line, else the first difference."""
    e, g = expected.splitlines(), got.splitlines()
    for i, (a, b) in enumerate(zip(e, g), 1):
        if a != b and not _numbers_match(a, b, rel):
            return f"line {i}: expected {a[:120]!r}, got {b[:120]!r}"
    if len(e) != len(g):
        return f"{len(e)} lines expected, got {len(g)}"
    return None


def compare_stream(expected: str, got: str, exp_root: str, got_root: str,
                   exp_home: str | None = None, got_home: str | None = None, rel: Decimal = REL) -> str | None:
    return compare_text(normalise(expected, exp_root, exp_home), normalise(got, got_root, got_home), rel)


def compare_file(expected: bytes, got: bytes, exp_root: str, got_root: str,
                 exp_home: str | None = None, got_home: str | None = None, rel: Decimal = REL) -> str | None:
    """None if the written file matches the recorded content, compared as text."""
    if expected == got:
        return None
    try:
        et = expected.decode("utf-8")
    except UnicodeDecodeError:
        return "content differs"
    return compare_stream(et, got.decode("utf-8", "replace"), exp_root, got_root, exp_home, got_home, rel)
