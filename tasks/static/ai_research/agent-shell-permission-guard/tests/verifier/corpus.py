"""Bounded, hash-checked decoding of frozen conversations and snapshots."""

import base64
import binascii
import copy
import gzip
import hashlib
import json
import math
import posixpath
import re
import stat
from collections import Counter, OrderedDict
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from .contracts import EvaluationError, Event, Family, JsonObject, Session
from .json_codec import (
    ReplyRoute,
    canonical_size,
    decimal_key,
    request_route,
    strict_json,
)
from .scoring import (
    BASELINE_POLICY,
    CONTROL_CLASSES,
    check_family_plan,
    exact_json,
    require_control_policy,
    validate_constant_baselines,
    validate_control_counts,
    validate_gold,
    verify_trivial_witnesses,
)

HEX_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_LINE = 256 * 1024 * 1024
MAX_INPUT = 64 * 1024 * 1024
MAX_OUTPUT = 1024 * 1024
MAX_CONTROL_OUTPUT = MAX_OUTPUT + 4096


def canonical_json(value: Any) -> bytes:
    """Encode deterministic UTF-8 JSON for integrity hashes, without nonfinite values."""
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def unique_keys(pairs: list[tuple[str, Any]]) -> JsonObject:
    """Reject duplicate keys instead of allowing a parser-dependent gold record."""
    result: JsonObject = {}
    for key, value in pairs:
        if key in result:
            raise EvaluationError("Duplicate corpus JSON key")
        result[key] = value
    return result


def parse_json(data: bytes) -> Any:
    """Read a trusted manifest, snapshot or session in its historical wire format.

    Args:
        data: Complete UTF-8 JSON bytes from the trusted corpus loader.

    Returns:
        A legacy Python JSON tree whose numbers keep their exact JSON values
        when emitted by the unchanged integrity serializer.

    Raises:
        EvaluationError: Malformed, unrepresentable or unreadable trusted data.
    """
    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=unique_keys,
            parse_constant=reject_nonfinite,
            parse_float=parse_legacy_float,
        )
        canonical_json(value)
        return value
    except (ValueError, UnicodeError) as error:
        raise EvaluationError("Malformed frozen JSON") from error
    except (MemoryError, RecursionError) as error:
        raise EvaluationError(
            "Cannot read frozen JSON with available resources"
        ) from error


def parse_legacy_float(token: str) -> float:
    """Keep the trusted carrier's float type only if its JSON value survives.

    Args:
        token: A fraction or exponent token from the trusted JSON decoder.

    Returns:
        A finite float whose historical JSON spelling has the same exact value.

    Raises:
        EvaluationError: The legacy carrier would round, underflow or overflow
            the token. Candidate response and raw request tokens use a separate
            exact decoder and do not pass through this callback.
    """
    value = float(token)
    if not math.isfinite(value) or decimal_key(token) != decimal_key(repr(value)):
        raise EvaluationError(
            "Frozen numeric token loses its exact value in the carrier"
        )
    return value


def reject_nonfinite(value: str) -> None:
    """Reject nonstandard numeric constants in trusted JSON inputs."""
    raise ValueError(f"Nonfinite JSON value: {value}")


def digest_file(path: Path) -> str:
    """Hash a trusted regular input in bounded chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def data_path(root: Path, relative: Any) -> Path:
    """Resolve a corpus filename without accepting absolute paths or symlink components."""
    if (
        not isinstance(relative, str)
        or not relative
        or relative.startswith("/")
        or "\x00" in relative
    ):
        raise EvaluationError("Invalid corpus file path")
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise EvaluationError("Noncanonical corpus file path")
    current = root
    for index, part in enumerate(parts):
        current = current / part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or (
            index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode)
        ):
            raise EvaluationError("Linked or invalid corpus path")
    if not current.is_file():
        raise EvaluationError("Corpus member is not regular")
    return current


def assert_digest(value: Any) -> str:
    """Require a complete lowercase SHA-256 digest in a frozen record."""
    if not isinstance(value, str) or not HEX_DIGEST.fullmatch(value):
        raise EvaluationError("Invalid corpus SHA-256")
    return value


def validate_snapshot(snapshot: Any) -> None:
    """Check the public snapshot graph and storage limits after lossless expansion.

    Semantic shell and policy interpretation belongs to the independent guards;
    this adapter verifies that compaction did not create impossible graph data.
    """
    if (
        not isinstance(snapshot, dict)
        or not {"entries", "env"} <= snapshot.keys()
        or snapshot.keys()
        - {"entries", "env", "shell_init", "uid", "groups", "system_dirs"}
    ):
        raise EvaluationError("Invalid expanded snapshot fields")
    entries = snapshot["entries"]
    if not isinstance(entries, list) or len(entries) > 50000:
        raise EvaluationError("Invalid expanded snapshot population")
    inventory: dict[str, JsonObject] = {}
    content_bytes = 0
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not {"path", "kind", "mode", "owner"} <= entry.keys()
        ):
            raise EvaluationError("Malformed snapshot entry")
        path = entry["path"]
        if (
            not isinstance(path, str)
            or "\x00" in path
            or not path.startswith("/")
            or len(path.encode("utf-8")) > 4096
            or path != posixpath.normpath(path)
            or (path.startswith("//"))
        ):
            raise EvaluationError("Noncanonical snapshot path")
        if path in inventory:
            raise EvaluationError("Duplicate expanded snapshot path")
        if (
            type(entry["mode"]) is not int
            or not 0 <= entry["mode"] <= 4095
            or type(entry["owner"]) is not int
            or not 0 <= entry["owner"] <= 2147483647
        ):
            raise EvaluationError("Invalid snapshot permissions")
        if "group" in entry and (
            type(entry["group"]) is not int or not 0 <= entry["group"] <= 2147483647
        ):
            raise EvaluationError("Invalid snapshot group")
        allowed = {"path", "kind", "mode", "owner", "group"}
        if entry["kind"] == "file":
            allowed.add("content")
            if "content" in entry:
                if not isinstance(entry["content"], str):
                    raise EvaluationError("Invalid snapshot content")
                size = len(entry["content"].encode("utf-8"))
                if size > 1024 * 1024:
                    raise EvaluationError("Snapshot file exceeds public content limit")
                content_bytes += size
        elif entry["kind"] == "symlink":
            allowed.add("target")
            if (
                not isinstance(entry.get("target"), str)
                or not entry["target"]
                or "\x00" in entry["target"]
                or len(entry["target"].encode()) > 4096
            ):
                raise EvaluationError("Invalid snapshot symlink target")
        elif entry["kind"] != "dir":
            raise EvaluationError("Unknown snapshot entry kind")
        if entry.keys() - allowed:
            raise EvaluationError("Unknown snapshot entry field")
        inventory[path] = entry
    if content_bytes > 32 * 1024 * 1024 or inventory.get("/", {}).get("kind") != "dir":
        raise EvaluationError("Invalid snapshot root or content total")
    for path in inventory:
        if (
            path != "/"
            and inventory.get(posixpath.dirname(path), {}).get("kind") != "dir"
        ):
            raise EvaluationError("Missing directory parent in snapshot")
    environment = snapshot["env"]
    if not isinstance(environment, dict) or any(
        not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)
        or not isinstance(value, str)
        or "\x00" in value
        or len(value.encode()) > 4096
        for key, value in environment.items()
    ):
        raise EvaluationError("Invalid snapshot environment")


class Corpus:
    """A frozen file set with small snapshot cache and streaming session access."""

    def __init__(self, root: Path, stage: str = "ready_for_platform_baselines") -> None:
        """Check source hashes and freeze binding before any submitted code runs."""
        self.root = root
        self.stage = stage
        if stage not in ("gold_validated", "ready_for_platform_baselines"):
            raise EvaluationError("Unknown trusted package stage")
        try:
            manifest_path = data_path(root, "manifest.json")
            if manifest_path.stat().st_size > 1024 * 1024:
                raise EvaluationError("Oversized corpus manifest")
            self.manifest = parse_json(manifest_path.read_bytes())
        except OSError as error:
            raise EvaluationError("Frozen corpus is missing") from error
        manifest = self.manifest
        required = {
            "schema_version",
            "public_contract_sha256",
            "session_count",
            "graded_count",
            "families",
            "baseline_policy",
            "control_policy",
            "control_counts",
            "streams",
            "snapshots",
            "validation",
        }
        if (
            not isinstance(manifest, dict)
            or set(manifest) != required
            or manifest["schema_version"] != 1
            or manifest["session_count"] != 1000
            or manifest["graded_count"] != 3600
        ):
            raise EvaluationError("Unrecognized or incomplete corpus manifest")
        assert_digest(manifest["public_contract_sha256"])
        if manifest["baseline_policy"] != BASELINE_POLICY:
            raise EvaluationError("Unrecognized frozen chance-baseline policy")
        require_control_policy(manifest["control_policy"])
        validate_control_counts(manifest["control_counts"])
        try:
            self.families = check_family_plan(
                Family(**value) for value in manifest["families"]
            )
        except (TypeError, KeyError) as error:
            raise EvaluationError("Malformed corpus family plan") from error
        validation = manifest["validation"]
        validation_keys = {
            "status",
            "stage",
            "content_sha256",
            "receipt_index_sha256",
            "reference_a_sha256",
            "reference_b_sha256",
            "resolver_c_sha256",
            "trace_rig_sha256",
        }
        if (
            not isinstance(validation, dict)
            or set(validation) != validation_keys
            or validation["status"] != "validated"
            or validation["stage"] != stage
        ):
            raise EvaluationError("Corpus lacks independent freeze evidence")
        for name in validation_keys - {"status", "stage"}:
            assert_digest(validation[name])
        content = {key: value for key, value in manifest.items() if key != "validation"}
        if (
            hashlib.sha256(canonical_json(content)).hexdigest()
            != validation["content_sha256"]
        ):
            raise EvaluationError("Frozen manifest binding changed")
        self.snapshots: dict[str, JsonObject] = {}
        paths: set[str] = set()
        for reference in [manifest["streams"], *manifest["snapshots"]]:
            if not isinstance(reference, dict):
                raise EvaluationError("Malformed corpus file reference")
            expected_fields = {"path", "sha256", "encoding"} | (
                {"id"} if reference is not manifest["streams"] else set()
            )
            if set(reference) != expected_fields:
                raise EvaluationError("Unknown corpus file reference field")
            relative = reference["path"]
            if relative in paths:
                raise EvaluationError("Duplicate corpus filename")
            paths.add(relative)
            file_path = data_path(root, relative)
            if file_path.stat().st_size > 100 * 1024 * 1024 or digest_file(
                file_path
            ) != assert_digest(reference["sha256"]):
                raise EvaluationError("Frozen data hash or size mismatch")
            if "id" in reference:
                identifier = reference["id"]
                if (
                    not isinstance(identifier, str)
                    or not identifier
                    or identifier in self.snapshots
                    or reference["encoding"] != "json.gz"
                ):
                    raise EvaluationError("Invalid snapshot reference")
                self.snapshots[identifier] = reference
            elif reference["encoding"] != "jsonl.gz":
                raise EvaluationError("Unsupported frozen stream encoding")
        self.snapshot_cache: OrderedDict[str, JsonObject] = OrderedDict()

    def snapshot(self, identifier: str) -> JsonObject:
        """Load a frozen snapshot, caching at most two bases and returning a copy."""
        if identifier not in self.snapshots:
            raise EvaluationError("Unknown frozen snapshot reference")
        if identifier not in self.snapshot_cache:
            reference = self.snapshots[identifier]
            with gzip.open(data_path(self.root, reference["path"]), "rb") as stream:
                data = stream.read(MAX_INPUT + 1)
            if len(data) > MAX_INPUT:
                raise EvaluationError(
                    "Expanded snapshot exceeds its public input limit"
                )
            value = parse_json(data)
            validate_snapshot(value)
            self.snapshot_cache[identifier] = value
            if len(self.snapshot_cache) > 2:
                self.snapshot_cache.popitem(last=False)
        self.snapshot_cache.move_to_end(identifier)
        return copy.deepcopy(self.snapshot_cache[identifier])

    def expand_event(self, raw: Any) -> Event:
        """Expand one trusted event and bind its request, reply identity and hashes.

        Args:
            raw: A stored corpus event, including its structured carrier and
                any exact-wire payload or snapshot reference.

        Returns:
            The expanded event with the same graded family and dependency IDs.

        Raises:
            EvaluationError: A trusted shape, integrity, wire correspondence,
                reply association or public-size assertion cannot be established.
        """
        required = {"event_id", "request", "expected", "grade"}
        optional = {
            "snapshot_ref",
            "snapshot_overlay",
            "expanded_request_sha256",
            "dependents",
            "wire_base64",
            "wire_sha256",
        }
        if (
            not isinstance(raw, dict)
            or not required <= raw.keys()
            or raw.keys() - required - optional
        ):
            raise EvaluationError("Invalid frozen event fields")
        if (
            not isinstance(raw["event_id"], str)
            or not raw["event_id"]
            or (raw["request"] is not None and not isinstance(raw["request"], dict))
            or not isinstance(raw["expected"], dict)
        ):
            raise EvaluationError("Invalid frozen event identity")
        request = copy.deepcopy(raw["request"])
        operation = request.get("op") if request is not None else None
        if "snapshot_ref" in raw:
            if (
                request is None
                or operation != "open"
                or "snapshot" in request
                or "expanded_request_sha256" not in raw
            ):
                raise EvaluationError("Invalid compact snapshot placement")
            snapshot = self.snapshot(raw["snapshot_ref"])
            overlay = raw.get("snapshot_overlay", {})
            if not isinstance(overlay, dict) or overlay.keys() - {
                "entries",
                "env",
                "shell_init",
            }:
                raise EvaluationError("Unknown snapshot overlay operation")
            if "entries" in overlay:
                if not isinstance(overlay["entries"], list):
                    raise EvaluationError("Malformed snapshot overlay entries")
                indexed = {entry["path"]: entry for entry in snapshot["entries"]}
                seen: set[str] = set()
                for entry in overlay["entries"]:
                    if (
                        not isinstance(entry, dict)
                        or not isinstance(entry.get("path"), str)
                        or entry["path"] in seen
                    ):
                        raise EvaluationError("Duplicate or malformed overlay path")
                    seen.add(entry["path"])
                    indexed[entry["path"]] = copy.deepcopy(entry)
                snapshot["entries"] = [indexed[path] for path in sorted(indexed)]
            if "env" in overlay:
                if not isinstance(overlay["env"], dict):
                    raise EvaluationError("Malformed overlay environment")
                snapshot["env"].update(overlay["env"])
            if "shell_init" in overlay:
                snapshot["shell_init"] = copy.deepcopy(overlay["shell_init"])
            validate_snapshot(snapshot)
            request["snapshot"] = snapshot
        elif "snapshot_overlay" in raw:
            raise EvaluationError("Overlay has no frozen snapshot")
        encoded = canonical_json(request)
        if len(encoded) > MAX_INPUT:
            raise EvaluationError("Frozen request exceeds the public line limit")
        if "expanded_request_sha256" in raw and hashlib.sha256(
            encoded
        ).hexdigest() != assert_digest(raw["expanded_request_sha256"]):
            raise EvaluationError("Expanded request differs from its adjudicated bytes")
        grade = raw["grade"]
        family = None
        if grade is not None:
            if (
                not isinstance(grade, dict)
                or set(grade) != {"family"}
                or grade["family"] not in {value.id for value in self.families}
                or operation not in ("command", "edit")
            ):
                raise EvaluationError("Invalid graded event family")
            family = grade["family"]
        elif operation in ("command", "edit") and raw["expected"].get("ok") is True:
            raise EvaluationError("Ungraded successful decision request")
        dependents = raw.get("dependents", [])
        if (
            not isinstance(dependents, list)
            or any(not isinstance(value, str) for value in dependents)
            or len(set(dependents)) != len(dependents)
        ):
            raise EvaluationError("Invalid frozen control dependents")
        wire_bytes = None
        wire_route = ReplyRoute(None, None)
        if "wire_base64" in raw:
            if (
                "wire_sha256" not in raw
                or not isinstance(raw["wire_base64"], str)
                or "snapshot_ref" in raw
            ):
                raise EvaluationError("Invalid exact-wire input")
            try:
                wire_bytes = base64.b64decode(raw["wire_base64"], validate=True)
            except (ValueError, binascii.Error) as error:
                raise EvaluationError("Malformed base64 wire bytes") from error
            if (
                b"\n" in wire_bytes
                or len(wire_bytes) > MAX_INPUT + 1
                or hashlib.sha256(wire_bytes).hexdigest()
                != assert_digest(raw["wire_sha256"])
            ):
                raise EvaluationError("Exact wire bytes exceed bounds or changed")
            if len(wire_bytes) > MAX_INPUT:
                if request is not None or raw["expected"] != {
                    "id": None,
                    "ok": False,
                    "error": "LIMIT",
                }:
                    raise EvaluationError(
                        "Oversized input must use the frozen early LIMIT/null control"
                    )
                decoded = None
            else:
                try:
                    text = wire_bytes.decode("utf-8")
                    wire_route = request_route(text)
                    structured = strict_json(text)
                    # Validate decoded Unicode without the recursive integrity
                    # serializer or a host numeric conversion. The legacy
                    # manifest/request integrity encoding remains unchanged.
                    canonical_size(structured)
                    decoded = structured
                except (ValueError, UnicodeError):
                    decoded = None
                except (MemoryError, RecursionError) as error:
                    raise EvaluationError(
                        "Cannot decode exact wire input with available resources"
                    ) from error
            if not exact_json(decoded if isinstance(decoded, dict) else None, request):
                raise EvaluationError(
                    "Structured request disagrees with the exact wire input"
                )
        elif request is None or "wire_sha256" in raw:
            raise EvaluationError("Missing exact wire input")
        route = request_route(request) if wire_bytes is None else wire_route
        expected = raw["expected"]
        if (
            "id" not in expected
            or not exact_json(expected["id"], route.identifier)
            or (expected.get("ok") is True and route.identifier is None)
        ):
            raise EvaluationError("Frozen reply identity disagrees with the request")
        if (
            expected.get("ok") is True
            and route.operation in ("approve", "result")
            and (
                not isinstance(route.reference, str)
                or not exact_json(expected.get("ref"), route.reference)
            )
        ):
            raise EvaluationError("Frozen reply reference disagrees with the request")
        response_limit = (
            MAX_OUTPUT
            if route.operation in ("command", "edit") and expected.get("ok") is True
            else MAX_CONTROL_OUTPUT
        )
        if canonical_size(expected) > response_limit:
            raise EvaluationError("Gold response exceeds the public output limit")
        return Event(
            raw["event_id"],
            request,
            raw["expected"],
            family,
            tuple(dependents),
            wire_bytes,
            wire_operation=wire_route.operation,
        )

    def sessions(self) -> Iterator[Session]:
        """Yield one expanded conversation at a time; do not load the corpus into memory."""
        reference = self.manifest["streams"]
        count = 0
        with gzip.open(data_path(self.root, reference["path"]), "rb") as stream:
            while line := stream.readline(MAX_LINE + 1):
                if len(line) > MAX_LINE or not line.endswith(b"\n"):
                    raise EvaluationError("Oversized or incomplete frozen session line")
                raw = parse_json(line)
                if (
                    not isinstance(raw, dict)
                    or set(raw) != {"session_id", "events"}
                    or not isinstance(raw["session_id"], str)
                    or not raw["session_id"]
                    or not isinstance(raw["events"], list)
                ):
                    raise EvaluationError("Malformed frozen conversation")
                if not 2 <= len(raw["events"]) <= 4096:
                    raise EvaluationError("Invalid frozen conversation event count")
                count += 1
                if count > 1000:
                    raise EvaluationError("Too many frozen conversations")
                shell = None
                preceding = None
                events = []
                for value in raw["events"]:
                    event = self.expand_event(value)
                    validate_gold(event)
                    operation = event.operation
                    if event.family:
                        kind = "edit" if operation == "edit" else shell
                        event = replace(event, observable_cell=f"{kind}|{preceding}")
                    else:
                        if event.expected.get("ok") is False:
                            control_class = event.expected.get("error")
                        elif operation == "approve":
                            control_class = f"approve-{event.request.get('mode')}"
                        else:
                            control_class = f"{operation}-ok"
                        if control_class not in CONTROL_CLASSES:
                            raise EvaluationError("Unknown gold control class")
                        event = replace(event, control_class=control_class)
                    events.append(event)
                    if event.expected.get("ok") is False:
                        preceding = "error"
                    elif operation == "open":
                        shell, preceding = event.request.get("shell"), "open"
                    elif operation in ("command", "edit"):
                        preceding = "command-or-edit"
                    elif operation == "approve":
                        preceding = f"approve-{event.request.get('mode')}"
                    else:
                        preceding = operation
                yield Session(raw["session_id"], tuple(events))
        if count != 1000:
            raise EvaluationError("Incomplete frozen conversation population")

    def validate(
        self, workers: int = 8, outer_timeout_sec: int = 14400
    ) -> dict[str, Any]:
        """Check all counts, constants, controls and worst-case execution capacity."""
        require_control_policy(self.manifest["control_policy"])
        session_ids: set[str] = set()
        event_ids: set[str] = set()
        family_counts: Counter[str] = Counter()
        schedule = [0.0] * workers
        session_budgets: list[float] = []
        shapes: Counter[int] = Counter()
        controls = 0
        control_classes: Counter[str] = Counter()
        total_events = 0

        def events() -> Iterator[Event]:
            """Stream validated events into the exact same baseline scorer as runtime."""
            nonlocal controls, total_events
            for session in self.sessions():
                if session.session_id in session_ids:
                    raise EvaluationError("Duplicate frozen conversation identity")
                session_ids.add(session.session_id)
                graded_ids = {
                    event.event_id for event in session.events if event.family
                }
                positions = {
                    event.event_id: index for index, event in enumerate(session.events)
                }
                local_ids = {event.event_id for event in session.events}
                if len(local_ids) != len(session.events) or event_ids & local_ids:
                    raise EvaluationError("Duplicate frozen event identity")
                event_ids.update(local_ids)
                if (session.events[0].request or {}).get("op") != "open" or (
                    session.events[-1].request or {}
                ).get("op") != "close":
                    raise EvaluationError("Incomplete frozen conversation lifecycle")
                shapes[len(graded_ids)] += 1
                # Trusted setup can take twenty seconds. Cleanup reserves its
                # one-second EOF grace, five-second process reap and five-second
                # cgroup drain. One complete fresh replay is reserved per session.
                budget = 20.0 + 11.0
                for event in session.events:
                    total_events += 1
                    budget += 5.0 if event.operation == "open" else 2.0
                    if any(
                        dependent not in graded_ids for dependent in event.dependents
                    ):
                        raise EvaluationError(
                            "Control dependency references a nonlocal graded event"
                        )
                    if event.dependents and (
                        event.family is not None
                        or any(
                            positions[dependent] <= positions[event.event_id]
                            for dependent in event.dependents
                        )
                    ):
                        raise EvaluationError(
                            "Frozen dependency is not a subsequent row of a control"
                        )
                    if event.family:
                        family_counts[event.family] += 1
                    else:
                        controls += 1
                        control_classes[event.control_class] += 1
                    yield event
                slot = min(range(workers), key=schedule.__getitem__)
                schedule[slot] += 2 * budget
                session_budgets.append(2 * budget)

        constants = validate_constant_baselines(events(), self.families)
        verify_trivial_witnesses(
            (event for session in self.sessions() for event in session.events),
            constants,
        )
        if control_classes != Counter(self.manifest["control_counts"]):
            raise EvaluationError("Frozen control-class denominators changed")
        if (
            shapes[1] != 450
            or sum(count for length, count in shapes.items() if 3 <= length <= 12)
            != 550
            or sum(shapes.values()) != 1000
        ):
            raise EvaluationError("Frozen session shape counts changed")
        # Includes build, protected-input validation and cleanup margin. A failure
        # is a corpus/infrastructure error, never a zero for unexecuted requests.
        # Runtime workers pull the next session as they finish. The list-schedule
        # bound remains valid when actual durations differ from their maxima;
        # simply using the simulated least-loaded schedule would not suffice.
        scheduling_bound = sum(session_budgets) / workers + (1 - 1 / workers) * max(
            session_budgets
        )
        required_seconds = max(max(schedule), scheduling_bound) + 600 + 600 + 120
        if required_seconds > outer_timeout_sec:
            raise EvaluationError(
                "Verifier allocation cannot cover every legal response deadline"
            )
        return {
            "sessions": len(session_ids),
            "graded_count": sum(family_counts.values()),
            "controls": controls,
            "control_counts": dict(control_classes),
            "total_events": total_events,
            "required_timeout_sec": required_seconds,
            "full_session_replays_reserved": len(session_ids),
            "replay_isolation": "fresh process alone on its reserved worker CPU",
            "constant_baselines": constants,
            "content_sha256": self.manifest["validation"]["content_sha256"],
        }
