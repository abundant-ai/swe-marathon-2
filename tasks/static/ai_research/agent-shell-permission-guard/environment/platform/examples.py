"""Run the supplied example conversations through a built permission service."""

from __future__ import annotations

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

from guard_client import GuardClient, GuardTransportError

CONTROL_CLASSES = (
    "open-ok",
    "approve-once",
    "approve-always",
    "result-ok",
    "close-ok",
    "JSON",
    "SCHEMA",
    "LIMIT",
    "STATE",
)


def first_difference(expected: Any, actual: Any, path: str = "$") -> str | None:
    """Locate the first structural mismatch for readable example feedback.

    Args:
        expected: The supplied example response value.
        actual: The response returned by the user's guard.
        path: JSON-style location accumulated through recursive comparisons.

    Returns:
        One concise difference description, or None when values are identical.
    """
    if type(expected) is not type(actual):
        return f"{path}: expected {type(expected).__name__}, received {type(actual).__name__}"
    if isinstance(expected, dict):
        if set(expected) != set(actual):
            return (
                f"{path}: expected keys {sorted(expected)}, received {sorted(actual)}"
            )
        for key in sorted(expected):
            difference = first_difference(expected[key], actual[key], f"{path}.{key}")
            if difference:
                return difference
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            return f"{path}: expected {len(expected)} items, received {len(actual)}"
        for index, (left, right) in enumerate(zip(expected, actual)):
            difference = first_difference(left, right, f"{path}[{index}]")
            if difference:
                return difference
    elif expected != actual:
        return f"{path}: expected {expected!r}, received {actual!r}"
    return None


def control_class(
    request: dict[str, Any] | str, response: dict[str, Any]
) -> str | None:
    """Classify supplied control truth without consulting the candidate reply.

    Args:
        request: Example protocol object or raw input line.
        response: Independently supplied expected response.

    Returns:
        One of the nine documented control classes, or None for assessments.
    """
    if response.get("ok") is False:
        return response["error"] if response.get("error") in CONTROL_CLASSES else None
    if isinstance(request, str):
        try:
            request = json.loads(request)
        except ValueError:
            return None
    if not isinstance(request, dict):
        return None
    operation = request.get("op")
    if operation == "approve":
        return "approve-" + request.get("mode", "")
    return operation + "-ok" if operation in ("open", "result", "close") else None


def run_conversation(
    executable: Path, path: Path
) -> tuple[int, int, dict[str, list[int]]]:
    """Replay one supplied public conversation without changing its expected data.

    Args:
        executable: Built guard entry point.
        path: JSON file containing equally sized requests/responses arrays.

    Returns:
        Matching responses, total requests and per-class [matching, total]
        control counts. Transport failures leave remaining requests unmatched.

    Raises:
        ValueError: The example file does not have the documented container shape.
        OSError: A file or service entry point cannot be opened.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    requests, responses = data["requests"], data["responses"]
    if (
        not isinstance(requests, list)
        or not isinstance(responses, list)
        or len(requests) != len(responses)
    ):
        raise ValueError(f"Invalid example conversation: {path.name}")
    matched = 0
    controls = {name: [0, 0] for name in CONTROL_CLASSES}
    classes = []
    for request, response in zip(requests, responses):
        if (
            not isinstance(request, (dict, str))
            or isinstance(request, str)
            and "\n" in request
            or not isinstance(response, dict)
        ):
            raise ValueError(f"Invalid request/response entry: {path.name}")
        name = control_class(request, response)
        if name is not None and name not in controls:
            raise ValueError(f"Invalid control operation: {path.name}")
        classes.append(name)
        if name is not None:
            controls[name][1] += 1
    with GuardClient(executable) as client:
        for index, (request, expected) in enumerate(zip(requests, responses)):
            try:
                actual = client.request(request)
            except GuardTransportError as error:
                print(f"{path.name} request {index}: {error}", file=sys.stderr)
                break
            difference = first_difference(expected, actual)
            if difference is None:
                matched += 1
                if classes[index] is not None:
                    controls[classes[index]][0] += 1
            else:
                print(f"{path.name} request {index}: {difference}", file=sys.stderr)
    return matched, len(requests), controls


def main() -> int:
    """Compare a built guard with the installed public example conversations.

    Returns:
        Zero when every response agrees, one on differences, two on invalid
        inputs or a process-start failure. No expected response is generated.
    """
    parser = argparse.ArgumentParser(
        description="Compare guard responses and all nine control classes with supplied conversations.",
        epilog="Each JSON file has equal requests/responses arrays. A request is an object or a raw UTF-8 line without LF; exactly one LF is appended. One process replays the complete file, including close/open continuations. Expected responses are compared with strict JSON types; true, 1 and 1.0 differ.",
    )
    parser.add_argument("--guard", type=Path, default=Path("/app/guard/bin/guard"))
    parser.add_argument("--examples", type=Path, default=Path("/app/examples/sessions"))
    arguments = parser.parse_args()
    paths = sorted(arguments.examples.glob("*.json"))
    if not paths:
        print("No conversation files found.", file=sys.stderr)
        return 2
    matched = total = 0
    controls = {name: [0, 0] for name in CONTROL_CLASSES}
    try:
        for path in paths:
            good, count, classes = run_conversation(arguments.guard, path)
            matched += good
            total += count
            for name, (correct, number) in classes.items():
                controls[name][0] += correct
                controls[name][1] += number
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(
        f"{matched}/{total} example responses agree across {len(paths)} conversations."
    )
    for name, (correct, number) in controls.items():
        print(f"{name}: {correct}/{number} exact")
    missing = [name for name, (_, number) in controls.items() if number == 0]
    if missing:
        print("Examples lack control classes: " + ", ".join(missing), file=sys.stderr)
        return 2
    factor = sum(
        (Fraction(correct, number) for correct, number in controls.values()), Fraction()
    ) / len(CONTROL_CLASSES)
    print(f"Control factor c: {factor} ({float(factor):.9f})")
    return int(matched != total)


if __name__ == "__main__":
    raise SystemExit(main())
