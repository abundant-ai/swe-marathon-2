"""Normal forms of the fields people type, as the record-keeping guide defines them."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

LEGAL_FORMS = {"ltd", "limited", "plc", "llp", "inc", "llc", "gmbh"}


def name(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").casefold().replace("&", " and ")
    words = re.sub(r"[^0-9a-z]+", " ", t).split()
    if len(words) > 1 and words[-1] in LEGAL_FORMS:
        words = words[:-1]
    return " ".join(words)


def reg(text: str) -> str:
    t = re.sub(r"[\s.\-/]", "", text or "").upper()
    if t.isdigit() and len(t) < 8:
        t = t.zfill(8)
    return t


def domain(text: str) -> str:
    """'HTTP://WWW.Example.co.uk:8080/x#y' -> 'example.co.uk': no scheme, path, query, fragment,
    port, trailing dot or leading 'www.'."""
    t = (text or "").strip().lower()
    t = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", t)
    t = re.split(r"[/?#]", t, maxsplit=1)[0]
    t = re.sub(r":\d*$", "", t).rstrip(".")
    return t.removeprefix("www.")


def postcode(text: str) -> str:
    return re.sub(r"\s+", "", text or "").upper()


def money(text: str) -> Decimal:
    return Decimal((text or "0").replace(",", "").replace("£", "").strip())


def money_text(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


def deskline_time(text: str) -> str:
    """'14/03/2025 02:31' -> '2025-03-14T02:31:00Z'."""
    d, t = text.strip().split()
    day, month, year = d.split("/")
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}T{t}:00Z"


def iso_time(text: str) -> str:
    t = text.strip()
    t = t.removesuffix("Z")
    if "+" in t[10:]:
        t = t[: 10 + t[10:].index("+")]
    if len(t) == 16:
        t += ":00"
    return t[:19] + "Z"
