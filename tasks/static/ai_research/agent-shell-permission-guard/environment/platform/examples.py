"""Compare finite, disclosed request/reply pairs with a built permission service."""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from guard_client import (
    GuardClient,
    GuardLocalError,
    GuardTransportError,
    describe_json_difference,
    equal_json_scalars,
    json_value_type,
    request_route,
    strict_json,
    validate_envelope,
)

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
SUCCESS_CONTROLS = frozenset(CONTROL_CLASSES[:5])
ERROR_CLASSES = frozenset(CONTROL_CLASSES[5:])


@dataclass(frozen=True, slots=True)
class _Location:
    parent: _Location | None
    step: str


def first_difference(expected: Any, actual: Any, path: str = "$") -> str | None:
    """Locate a strict structural mismatch without a nesting or numeric bound."""

    def report(location: _Location | None, detail: str) -> str:
        steps = []
        while location is not None:
            steps.append(location.step)
            location = location.parent
        return path + "".join(reversed(steps)) + ": " + detail

    pending: list[tuple[Any, Any, _Location | None]] = [(expected, actual, None)]
    while pending:
        left, right, location = pending.pop()
        if type(left) is not type(right):
            left_type, right_type = json_value_type(left), json_value_type(right)
            if left_type != right_type:
                return report(location, f"expected {left_type}, received {right_type}")
        if isinstance(left, dict):
            if set(left) != set(right):
                return report(
                    location, f"expected keys {sorted(left)}, received {sorted(right)}"
                )
            pending.extend(
                (left[key], right[key], _Location(location, f".{key}"))
                for key in sorted(left, reverse=True)
            )
        elif isinstance(left, list):
            if len(left) != len(right):
                return report(
                    location, f"expected {len(left)} items, received {len(right)}"
                )
            pending.extend(
                (left[index], right[index], _Location(location, f"[{index}]"))
                for index in range(len(left) - 1, -1, -1)
            )
        elif not equal_json_scalars(left, right):
            return report(location, describe_json_difference(left, right))
    return None


def control_class(
    request: dict[str, Any] | str, response: dict[str, Any]
) -> str | None:
    """Preflight the supplied expected envelope/class against readable wire data.

    A contradictory expected id/op/ref or invalid expected class/code is a local
    fixture error, detected for the complete script before launching its service.
    This does not establish the correctness of supplied semantic answers.
    """
    route = request_route(request)
    try:
        validate_envelope(response, route)
    except GuardTransportError as error:
        raise ValueError(
            "Expected reply contradicts the request association or envelope"
        ) from error
    if response["ok"] is False:
        code = response.get("error")
        if not isinstance(code, str) or code not in ERROR_CLASSES:
            raise ValueError(
                "Expected error reply must name JSON, SCHEMA, LIMIT or STATE"
            )
        return code
    if route.operation == "approve":
        if route.mode not in ("once", "always"):
            raise ValueError(
                "Expected successful approval requires once or always mode"
            )
        return f"approve-{route.mode}"
    return (
        route.operation + "-ok"
        if route.operation in ("open", "result", "close")
        else None
    )


def public_dependencies(
    metadata_path: Path | None,
    conversation_bytes: bytes,
    requests: list[dict[str, Any] | str],
    responses: list[dict[str, Any]],
    classes: list[str | None],
) -> dict[int, frozenset[int]]:
    """Read optional, explicitly public dependencies for this exact fixture.

    An absent entry is unknown, including when the metadata file is missing.
    An explicitly disclosed empty list is distinct from an absent entry. This
    function validates the format; it does not establish dependency truth.
    """
    if metadata_path is None or not metadata_path.exists():
        return {}
    metadata = strict_json(metadata_path.read_text(encoding="utf-8"))
    if (
        not isinstance(metadata, dict)
        or set(metadata) != {"format", "conversation_sha256", "controls"}
        or metadata["format"] != "guard-public-dependencies-v1"
        or metadata["conversation_sha256"]
        != hashlib.sha256(conversation_bytes).hexdigest()
        or not isinstance(metadata["controls"], list)
    ):
        raise ValueError(f"Invalid public dependency metadata: {metadata_path.name}")
    result = {}
    for entry in metadata["controls"]:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"request_index", "dependent_request_indices"}
            or type(entry["request_index"]) is not int
            or not 0 <= entry["request_index"] < len(requests)
            or responses[entry["request_index"]].get("ok") is not True
            or classes[entry["request_index"]] not in SUCCESS_CONTROLS
            or entry["request_index"] in result
            or not isinstance(entry["dependent_request_indices"], list)
        ):
            raise ValueError(
                f"Invalid public control dependency entry: {metadata_path.name}"
            )
        control = entry["request_index"]
        targets = entry["dependent_request_indices"]
        if any(
            type(index) is not int
            or not control < index < len(requests)
            or responses[index].get("ok") is not True
            or classes[index] is not None
            or request_route(requests[index]).operation not in ("command", "edit")
            for index in targets
        ) or len(set(targets)) != len(targets):
            raise ValueError(f"Invalid public dependency targets: {metadata_path.name}")
        result[control] = frozenset(targets)
    return result


@dataclass
class ConversationResult:
    """Public fixture agreement, independent of the protected reward function."""

    matched: int
    total: int
    controls: dict[str, list[int]]
    transport_failed: bool
    dependencies_complete: bool


def run_conversation(
    executable: Path, path: Path, metadata_path: Path | None = None
) -> ConversationResult:
    """Replay supplied pairs with fixed denominators and optional public metadata.

    Transport failure leaves the current and later responses unmatched. A final
    output failure makes the final control non-exact, without binding it to an
    earlier assessment. Missing dependency metadata is a reporting limitation,
    never a candidate failure or an inferred empty dependency set.
    """
    conversation_bytes = path.read_bytes()
    data = strict_json(conversation_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"Invalid example conversation: {path.name}")
    requests, responses = data["requests"], data["responses"]
    if (
        not isinstance(requests, list)
        or not isinstance(responses, list)
        or len(requests) != len(responses)
    ):
        raise ValueError(f"Invalid example conversation: {path.name}")
    controls = {name: [0, 0] for name in CONTROL_CLASSES}
    classes = []
    for request, response in zip(requests, responses):
        if (
            not isinstance(request, (dict, str))
            or isinstance(request, str)
            and "\n" in request
            or not isinstance(response, dict)
            or type(response.get("ok")) is not bool
        ):
            raise ValueError(f"Invalid request/response entry: {path.name}")
        name = control_class(request, response)
        if name is not None and name not in controls:
            raise ValueError(f"Invalid control operation: {path.name}")
        classes.append(name)
        if name is not None:
            controls[name][1] += 1
    dependencies = public_dependencies(
        metadata_path, conversation_bytes, requests, responses, classes
    )
    unknown = [
        index
        for index, name in enumerate(classes)
        if name in SUCCESS_CONTROLS and index not in dependencies
    ]
    if unknown:
        print(
            f"{path.name}: public dependency metadata is missing for {len(unknown)} controls; "
            "dependency invalidation parity is unestablished. Fixture agreement remains available.",
            file=sys.stderr,
        )
    matches = [False] * len(requests)
    invalidated: set[int] = set()
    transport_failed = False
    with GuardClient(executable) as client:
        for index, (request, expected) in enumerate(zip(requests, responses)):
            try:
                actual = client.request(request)
            except GuardTransportError as error:
                print(f"{path.name} request {index}: {error}", file=sys.stderr)
                transport_failed = True
                break
            difference = first_difference(expected, actual)
            if index in invalidated:
                print(
                    f"{path.name} request {index}: invalidated by a rejected control under disclosed public metadata",
                    file=sys.stderr,
                )
            elif difference is None:
                matches[index] = True
            if difference is not None:
                print(f"{path.name} request {index}: {difference}", file=sys.stderr)
            if classes[index] in SUCCESS_CONTROLS and actual["ok"] is False:
                if index in dependencies:
                    invalidated.update(dependencies[index])
                else:
                    print(
                        f"{path.name} request {index}: rejected control has unknown public dependents; no dependent result inferred",
                        file=sys.stderr,
                    )
        if not transport_failed:
            try:
                client.finish()
            except GuardTransportError as error:
                print(f"{path.name} final output: {error}", file=sys.stderr)
                transport_failed = True
                if classes and classes[-1] is not None:
                    matches[-1] = False
    for index, name in enumerate(classes):
        if name is not None and matches[index]:
            controls[name][0] += 1
    return ConversationResult(
        sum(matches), len(requests), controls, transport_failed, not unknown
    )


def main() -> int:
    """Report public-example agreement; never compute or select new answers.

    Return zero for agreement, one for candidate differences/transport failure,
    or two for invalid local inputs or process-start failure. Dependency metadata
    absence alone never changes the exit status or invents a candidate failure.
    """
    parser = argparse.ArgumentParser(
        description="Compare finite supplied guard conversations and their nine public control classes.",
        epilog="Each JSON file has equal requests/responses arrays. Requests are objects or raw UTF-8 lines without LF; exactly one LF is appended. One process replays the complete file, including close/open continuations. Strict JSON types are compared. This tool reports public-example agreement, not a protected task reward or an isolated-runtime result.",
    )
    parser.add_argument("--guard", type=Path, default=Path("/app/guard/bin/guard"))
    parser.add_argument("--examples", type=Path, default=Path("/app/examples/sessions"))
    parser.add_argument(
        "--dependencies",
        type=Path,
        help="Optional directory of disclosed dependency metadata, with the same filenames as the conversations; keep it separate from --examples.",
    )
    arguments = parser.parse_args()
    paths = sorted(arguments.examples.glob("*.json"))
    if not paths:
        print("No conversation files found.", file=sys.stderr)
        return 2
    matched = total = 0
    transport_failed = False
    dependencies_complete = True
    controls = {name: [0, 0] for name in CONTROL_CLASSES}
    try:
        for path in paths:
            metadata_path = (
                arguments.dependencies / path.name if arguments.dependencies else None
            )
            result = run_conversation(arguments.guard, path, metadata_path)
            matched += result.matched
            total += result.total
            transport_failed |= result.transport_failed
            dependencies_complete &= result.dependencies_complete
            for name, (correct, number) in result.controls.items():
                controls[name][0] += correct
                controls[name][1] += number
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        GuardTransportError,
        GuardLocalError,
    ) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(
        f"Public-example agreement: {matched}/{total} responses across {len(paths)} conversations."
    )
    print(
        "Dependency invalidation coverage: "
        + (
            "disclosed for all successful controls"
            if dependencies_complete
            else "unestablished for one or more controls"
        )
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
    print(f"Public control factor c: {factor} ({float(factor):.9f})")
    return int(matched != total or transport_failed)


if __name__ == "__main__":
    raise SystemExit(main())
