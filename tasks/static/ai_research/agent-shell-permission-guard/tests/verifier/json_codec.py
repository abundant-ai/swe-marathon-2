"""Exact JSON values and request association for the protected stream reader."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

JSON_WHITESPACE = re.compile(r"[ \t\n\r]*")
RAW_SURROGATE = re.compile(r"[\ud800-\udfff]")


def reject_constant(value: str) -> None:
    """Reject NaN/Infinity, which are not JSON values."""
    raise ValueError(f"Non-JSON number: {value}")


@dataclass(frozen=True)
class _JsonInteger:
    """Retain a large integer as exact JSON digits."""

    token: str


@dataclass(frozen=True)
class _JsonDecimal:
    """Retain a fractional or exponent token without a host numeric conversion."""

    token: str


def parse_integer(token: str) -> int | _JsonInteger:
    # Keep ordinary protocol and metadata integers convenient for callers.
    # The representation switch never rejects a token.
    return int(token) if len(token) <= 32 else _JsonInteger(token)


def shift_exponent(exponent: str, offset: int) -> str:
    """Add a coefficient-length offset without converting an arbitrary exponent."""
    negative = exponent.startswith("-")
    digits = exponent.lstrip("+-").lstrip("0") or "0"
    width = len(str(abs(offset))) + 1
    if len(digits) <= width:
        signed = int(digits) * (-1 if negative else 1)
        return str(signed + offset)

    # The exponent magnitude exceeds the offset. Only the last width digits
    # need host arithmetic; the preceding decimal prefix can carry or borrow.
    prefix, suffix = digits[:-width], digits[-width:]
    correction = -offset if negative else offset
    carry, tail = divmod(int(suffix) + correction, 10**width)
    if carry:
        old_fill, new_fill = ("9", "0") if carry > 0 else ("0", "9")
        stem = prefix.rstrip(old_fill)
        fill = new_fill * (len(prefix) - len(stem))
        prefix = stem[:-1] + str(int(stem[-1]) + carry) + fill if stem else "1" + fill
    magnitude = (prefix + str(tail).zfill(width)).lstrip("0")
    return "-" + magnitude if negative else magnitude


def decimal_parts(token: str) -> tuple[str, str, int]:
    """Extract a signed coefficient, raw exponent and fractional scale offset."""
    significand, _, exponent = token.lower().partition("e")
    integer, _, fraction = significand.partition(".")
    coefficient = (integer.removeprefix("-") + fraction).lstrip("0")
    if not coefficient:
        return "0", "0", 0
    digits = coefficient.rstrip("0")
    offset = len(coefficient) - len(digits) - len(fraction)
    signed_digits = "-" + digits if integer.startswith("-") else digits
    return signed_digits, exponent, offset


def decimal_key(token: str) -> tuple[str, str]:
    """Compare exact decimals by signed coefficient and adjusted exponent."""
    coefficient, exponent, offset = decimal_parts(token)
    return coefficient, shift_exponent(exponent, offset)


def scientific_json(token: str) -> str:
    """Render a decimal exactly in normalized scientific notation."""
    coefficient, exponent, offset = decimal_parts(token)
    digits = coefficient.removeprefix("-")
    mantissa = digits[0] + ("." + digits[1:] if len(digits) > 1 else "")
    signed_mantissa = "-" + mantissa if coefficient.startswith("-") else mantissa
    return signed_mantissa + "e" + shift_exponent(exponent, offset + len(digits) - 1)


def scalar_json(value: Any, *, canonical_numbers: bool = False) -> str:
    """Write exact parsed numbers and the existing JSON spellings of other scalars."""
    if isinstance(value, _JsonDecimal):
        return scientific_json(value.token) if canonical_numbers else value.token
    if isinstance(value, _JsonInteger):
        return value.token
    if isinstance(value, int) and not isinstance(value, bool):
        integer = int(value)
        if integer.bit_length() <= 100:
            return str(integer)
        # An exact Decimal constructed from int does not use the host's
        # int-to-decimal-string digit allowance or a rounding context.
        return format(Decimal(integer), "f")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def container_parts(
    value: dict[Any, Any] | list[Any] | tuple[Any, ...],
) -> Iterator[tuple[bool, Any]]:
    """Yield ready wire text and deferred child values in their original order."""
    if isinstance(value, dict):
        yield True, "{"
        for index, (key, item) in enumerate(value.items()):
            if index:
                yield True, ","
            if not isinstance(key, str):
                if key is not None and not isinstance(key, (int, float)):
                    raise TypeError("JSON object key must be a string or a scalar")
                key = scalar_json(key)
            yield True, scalar_json(key)
            yield True, ":"
            yield False, item
        yield True, "}"
    else:
        yield True, "["
        for index, item in enumerate(value):
            if index:
                yield True, ","
            yield False, item
        yield True, "]"


def compact_json_parts(value: Any, *, canonical_numbers: bool = False) -> Iterator[str]:
    """Emit compact JSON iteratively, keeping each stack frame at one container."""
    pending = [(iter(((False, value),)), None)]
    active = set()
    while pending:
        parts, container_id = pending[-1]
        part = next(parts, None)
        if part is None:
            pending.pop()
            if container_id is not None:
                active.remove(container_id)
            continue
        encoded, child = part
        if encoded:
            yield child
        elif isinstance(child, (dict, list, tuple)):
            child_id = id(child)
            if child_id in active:
                raise ValueError("Circular reference in JSON request")
            active.add(child_id)
            pending.append((container_parts(child), child_id))
        else:
            yield scalar_json(child, canonical_numbers=canonical_numbers)


def json_value_type(value: Any) -> str:
    """Describe JSON number classes independently of their Python storage."""
    value_type = type(value)
    if value_type in (int, _JsonInteger):
        return "integer"
    if value_type in (float, _JsonDecimal):
        return "fractional/exponent number"
    return value_type.__name__


def equal_json_scalars(left: Any, right: Any) -> bool:
    """Compare scalars of the same JSON type without binary float rounding."""
    if isinstance(left, _JsonDecimal) or isinstance(right, _JsonDecimal):
        # A programmatic Python float already has a binary value. Its shortest
        # round-trip spelling is the same value the object request API emits.
        try:
            left_token, right_token = scalar_json(left), scalar_json(right)
            return left_token == right_token or decimal_key(left_token) == decimal_key(
                right_token
            )
        except ValueError:  # An invalid programmatic NaN/Infinity cannot agree.
            return False
    if isinstance(left, _JsonInteger) or isinstance(right, _JsonInteger):
        return scalar_json(left) == scalar_json(right)
    return left == right


class _Pairs(list[tuple[str, Any]]):
    """Preserve object keys only for request routing, including duplicate ids."""


def _decode_json(text: str, *, preserve_pairs: bool) -> Any:
    """Parse complete JSON iteratively for strict decoding or request routing.

    Used by strict_json and request_route. Container traversal uses an explicit
    stack; the standard decoder handles only scalar tokens and string keys.

    Args:
        text: A complete JSON value, with optional JSON whitespace around it.
        preserve_pairs: Retain every object member in _Pairs when true. False
            builds dictionaries and rejects duplicate decoded keys at any depth.

    Returns:
        A new JSON tree with exact number tokens and the selected object shape.

    Raises:
        ValueError: Syntax, a non-JSON numeric literal, or a forbidden duplicate
            key is invalid. Host resource errors propagate to the caller.
    """
    decoder = json.JSONDecoder(
        parse_constant=reject_constant,
        parse_int=parse_integer,
        parse_float=_JsonDecimal,
    )

    def skip(position: int) -> int:
        """Return the first non-whitespace offset at or after position."""
        return JSON_WHITESPACE.match(text, position).end()

    def read_value(position: int) -> tuple[Any, int]:
        """Return a scalar or empty container and its following text offset."""
        opening = text[position : position + 1]
        if opening == "{":
            return _Pairs() if preserve_pairs else {}, position + 1
        if opening == "[":
            return [], position + 1
        return decoder.raw_decode(text, position)

    root, position = read_value(skip(0))
    stack = [(root, True)] if isinstance(root, (dict, list)) else []
    while stack:
        container, first = stack[-1]
        position = skip(position)
        token = text[position : position + 1]
        is_object = isinstance(container, (dict, _Pairs))
        end = "}" if is_object else "]"
        if token == end:
            stack.pop()
            position += 1
            continue
        if not first:
            if token != ",":
                raise json.JSONDecodeError(
                    "Expected a comma or container end", text, position
                )
            position = skip(position + 1)
        stack[-1] = (container, False)
        if is_object:
            if text[position : position + 1] != '"':
                raise json.JSONDecodeError(
                    "Expected a quoted property name", text, position
                )
            key, position = decoder.raw_decode(text, position)
            if isinstance(container, dict) and key in container:
                raise ValueError("Duplicate JSON key")
            position = skip(position)
            if text[position : position + 1] != ":":
                raise json.JSONDecodeError("Expected a colon", text, position)
            child, position = read_value(skip(position + 1))
            if isinstance(container, _Pairs):
                container.append((key, child))
            else:
                container[key] = child
        else:
            child, position = read_value(position)
            container.append(child)
        if isinstance(child, (dict, list)):
            stack.append((child, True))
    position = skip(position)
    if position != len(text):
        raise json.JSONDecodeError("Extra data", text, position)
    return root


def strict_json(text: str) -> Any:
    """Decode complete JSON with exact numbers and no duplicate object keys.

    Used for response lines and supplied conversation/metadata files. The
    parser has no additional depth or numeric limit. Invalid JSON or duplicate
    decoded keys at any depth raise ValueError; resource errors propagate.
    """
    return _decode_json(text, preserve_pairs=False)


@dataclass(frozen=True)
class ReplyRoute:
    """Association fields read from the request, never from candidate output."""

    identifier: str | None
    operation: str | None
    reference: Any = None
    mode: Any = None


def request_route(value: dict[str, Any] | str | None) -> ReplyRoute:
    """Read association fields without interpreting schemas, state or answers.

    Used after the caller's raw-byte guard. Raw text is parsed completely with
    duplicate members preserved. A duplicate routing key makes only that key
    ambiguous. Malformed syntax has no readable root fields; escaped surrogates
    outside the id do not hide a unique readable root id.

    Args:
        value: A structured request, complete decoded wire line, or no object.

    Returns:
        The unique root id/op/ref/mode. An id is readable only when nonempty,
        NUL-free, valid Unicode and at most 80 UTF-8 bytes.

    Raises:
        MemoryError, RecursionError: Host resources cannot establish routing.
            Callers must treat this as infrastructure failure, not bad output.
    """
    if isinstance(value, str):
        if RAW_SURROGATE.search(value) is not None:
            return ReplyRoute(None, None)
        try:
            parsed = _decode_json(value, preserve_pairs=True)
        except ValueError:
            return ReplyRoute(None, None)
        pairs = parsed if isinstance(parsed, _Pairs) else []
    else:
        pairs = list(value.items()) if value is not None else []

    def unique(name: str) -> Any:
        """Return the sole decoded root member, or None for absent/duplicate keys."""
        values = [item for key, item in pairs if key == name]
        return values[0] if len(values) == 1 else None

    identifier = unique("id")
    if not isinstance(identifier, str) or not identifier or "\0" in identifier:
        identifier = None
    if identifier is not None:
        try:
            if len(identifier.encode("utf-8")) > 80:
                identifier = None
        except UnicodeEncodeError:
            identifier = None
    operation = unique("op")
    return ReplyRoute(
        identifier,
        operation if isinstance(operation, str) else None,
        unique("ref"),
        unique("mode"),
    )


def canonical_size(value: Any) -> int:
    """Count public compact UTF-8 bytes, including exact scientific numbers.

    Called for response-size validation, never for frozen manifest hashes.
    Containers are traversed iteratively; exponent magnitude does not cause
    value-sized output. Invalid strings, cycles or non-JSON scalars raise.
    """
    total = 0
    for part in compact_json_parts(value, canonical_numbers=True):
        # Parsed decimals already have this spelling. Native floats occur only
        # in trusted programmatic/legacy carriers; their emitted decimal token
        # receives the same byte convention without changing integrity bytes.
        if part[:1] in "-0123456789" and any(mark in part for mark in ".eE"):
            part = scientific_json(part)
        total += len(part.encode("utf-8"))
    return total


def object_comparisons(
    left: dict[str, Any], right: dict[str, Any]
) -> Iterator[tuple[Any, Any]]:
    """Yield corresponding object values with references bound to this frame.

    exact_value calls this only after checking identical string-key sets. The
    generator retains each parent while nested comparisons use their own frame.
    """
    for key, value in left.items():
        yield value, right[key]


def exact_value(left: Any, right: Any) -> bool:
    """Compare complete JSON trees with exact values and separate number kinds.

    Called by semantic scoring after candidate parsing and by correspondence
    checks on trusted wire data. Dictionary order is immaterial; array order
    and membership are exact. Programmatic floats denote the decimal token
    their JSON encoder emits. No integer conversion, exponent expansion or
    recursive container equality is used. Cycles and non-JSON values disagree.
    """
    pending = [(iter(((left, right),)), None, None)]
    active_left: set[int] = set()
    active_right: set[int] = set()
    while pending:
        children, left_id, right_id = pending[-1]
        pair = next(children, None)
        if pair is None:
            pending.pop()
            if left_id is not None:
                active_left.remove(left_id)
                active_right.remove(right_id)
            continue
        first, second = pair
        first_kind, second_kind = json_value_type(first), json_value_type(second)
        # Programmatic tuples have always encoded as JSON arrays. Parsed JSON
        # arrays are lists, and either carrier has the same ordered semantics.
        if first_kind == "tuple":
            first_kind = "list"
        if second_kind == "tuple":
            second_kind = "list"
        if first_kind != second_kind:
            return False
        if first_kind in ("dict", "list"):
            if len(first) != len(second):
                return False
            if first_kind == "dict":
                if (
                    any(type(key) is not str for key in first)
                    or any(type(key) is not str for key in second)
                    or first.keys() != second.keys()
                ):
                    return False
                pairs = object_comparisons(first, second)
            else:
                pairs = iter(zip(first, second))
            first_id, second_id = id(first), id(second)
            if first_id in active_left or second_id in active_right:
                return False
            active_left.add(first_id)
            active_right.add(second_id)
            pending.append((pairs, first_id, second_id))
        elif first_kind == "fractional/exponent number":
            try:
                if decimal_key(scalar_json(first)) != decimal_key(scalar_json(second)):
                    return False
            except (TypeError, ValueError):
                return False
        elif first_kind in ("integer", "str", "bool", "NoneType"):
            if not equal_json_scalars(first, second):
                return False
        else:
            return False
    return True
