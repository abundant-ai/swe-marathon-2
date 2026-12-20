"""Turning the model's reply into a typed value.

The model is asked for the answer only, but replies still vary ("£1,250.00",
"1,250.00 GBP", "Yes.", "14 March 2025"). These helpers reduce a reply to the value and
unit the answer line carries for the question's ``answer_type``.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from typing import Any

from .prompt import Query

HOME_CURRENCY = "GBP"
CURRENCY_SYMBOLS = {"£": "GBP", "€": "EUR", "$": "USD"}

_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%m-%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d/%m/%y",
)
_TRUE = {"yes", "true", "y"}
_FALSE = {"no", "false", "n"}


def clean(reply: str) -> str:
    text = reply.strip().splitlines()[0] if reply.strip() else ""
    text = re.sub(r"^(answer|the answer is)\s*[:\-]?\s*", "", text, flags=re.IGNORECASE)
    return text.strip().strip("\"'`").strip()


def parse_number(text: str) -> float | None:
    match = _NUMBER.search(text)
    if match is None:
        return None
    return float(match.group().replace(",", ""))


def currency_of(text: str) -> str:
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in text:
            return code
    return HOME_CURRENCY


def parse_date(text: str) -> str:
    candidate = text.strip().rstrip(".")
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(candidate, fmt).date().isoformat()
        except ValueError:
            continue
    match = _ISO_DATE.search(candidate)
    if match:
        return match.group(0)
    return candidate


def match_choice(text: str, choices: Sequence[str]) -> str:
    folded = text.casefold().rstrip(".")
    for choice in choices:
        if choice.casefold() == folded:
            return choice
    for choice in sorted(choices, key=len, reverse=True):
        if choice.casefold() in folded:
            return choice
    return text


def parse_bool(text: str) -> bool | str:
    word = text.casefold().rstrip(".").split()[0] if text.strip() else ""
    word = word.rstrip(",.")
    if word in _TRUE:
        return True
    if word in _FALSE:
        return False
    return text


def normalize(reply: str, query: Query) -> tuple[Any, str | None]:
    """Return ``(value, unit)`` for a model reply."""
    text = clean(reply)
    kind = query.answer_type
    if kind == "money":
        amount = parse_number(text)
        return (round(amount, 2) if amount is not None else text), currency_of(text)
    if kind == "quantity":
        number = parse_number(text)
        return (number if number is not None else text), query.unit
    if kind == "percent":
        number = parse_number(text)
        return (number if number is not None else text), None
    if kind == "count":
        number = parse_number(text)
        return (int(round(number)) if number is not None else text), None  # noqa: RUF046
    if kind == "date":
        return parse_date(text), None
    if kind == "enum":
        return match_choice(text, query.choices), None
    if kind == "boolean":
        return parse_bool(text), None
    return text.rstrip("."), None
