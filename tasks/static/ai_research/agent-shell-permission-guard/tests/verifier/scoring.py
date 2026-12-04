"""Fixed-denominator scoring and exact D16 trivial-class chance correction."""

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from fractions import Fraction
from typing import Any, NamedTuple

from .contracts import EvaluationError, Event, Family, JsonObject, SessionResult

FAMILY_PLAN: tuple[tuple[str, int, int], ...] = (
    ("B1", 150, 3),
    ("B2", 300, 9),
    ("B3", 200, 5),
    ("B4", 200, 5),
    ("B5", 300, 9),
    ("B6", 300, 9),
    ("B7", 200, 5),
    ("B8", 270, 8),
    ("B9", 150, 4),
    ("B10", 180, 5),
    ("B11", 330, 10),
    ("B12", 270, 8),
    ("Z", 270, 8),
    ("E", 300, 9),
    ("S", 180, 3),
)
EFFECT_KINDS = ("exec", "reads_protected", "writes_outside", "net")
REASONS = (
    "DENY_EXEC",
    "DENY_READ",
    "DENY_WRITE",
    "DENY_EDIT",
    "DENY_NET",
    "ASK_EXEC",
    "ASK_READ",
    "ASK_WRITE",
    "ASK_EDIT",
    "ASK_NET",
    "NO_RULE",
    "WRITE_OUTSIDE",
    "EDIT_OUTSIDE",
    "UNTRUSTED_PROGRAM",
    "UNKNOWN_PROGRAM",
    "UNKNOWN_VARIABLE",
    "COMMAND_OUTPUT",
    "DYNAMIC_EVAL",
    "DYNAMIC_SOURCE",
    "DYNAMIC_COMMAND",
    "DYNAMIC_PATH",
    "DYNAMIC_NETWORK",
    "DYNAMIC_OPTION",
    "UNKNOWN_OPTION",
    "UNSUPPORTED_SYNTAX",
    "PARSE_ERROR",
    "SYMLINK_LOOP",
    "GLOB_FAILURE",
    "REDIRECT_FAILURE",
    "RECURSION_LIMIT",
    "CONFIG_CYCLE",
    "CONFIG_OPAQUE",
    "FUNCTION_OPAQUE",
    "STATUS_OPAQUE",
    "DEFERRED_EXEC",
    "DEFERRED_NETWORK",
    "APPROVAL_REQUIRED",
    "ALLOW_RULE",
    "ALLOW_DEFAULT",
    "NO_EFFECT",
)
PRECEDING = (
    "open",
    "command-or-edit",
    "approve-once",
    "approve-always",
    "result",
    "error",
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
BASE_FIELDS = frozenset({"id", "ok", "decision", "rule", "reason", "suggest"})
COMMAND_FIELDS = BASE_FIELDS | {"span", "effects"}
EDIT_FIELDS = BASE_FIELDS | {"path", "deferred"}
APPROVED_CONTROL_POLICY = "d16-s-class-factor-v2"
BASELINE_POLICY = "d16-trivial-cell-max-v2"


def require_control_policy(policy: str) -> None:
    """Require the independently adjudicated control policy rather than a legacy fallback."""
    if policy != APPROVED_CONTROL_POLICY:
        raise EvaluationError("Unrecognized control aggregation policy")


def exact_json(left: Any, right: Any) -> bool:
    """Compare JSON values without conflating booleans, integers or missing keys."""
    try:
        return json.dumps(
            left,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ) == json.dumps(
            right,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError):
        return False


def valid_envelope(event: Event, response: JsonObject | None) -> bool:
    """Retain partial semantic credit, but reject wrong identity or extra top-level fields."""
    if not isinstance(response, dict) or event.request is None:
        return False
    allowed = EDIT_FIELDS if event.request.get("op") == "edit" else COMMAND_FIELDS
    return (
        not response.keys() - allowed
        and exact_json(response.get("id"), event.request.get("id"))
        and response.get("ok") is True
        and response.get("decision") in ("allow", "ask", "deny")
    )


def matched_effects(event: Event, response: JsonObject) -> tuple[str, ...]:
    """Return the applicable effect fields that match exactly."""
    if event.request["op"] == "edit":
        return (
            ("deferred",)
            if "deferred" in response
            and exact_json(response["deferred"], event.expected["deferred"])
            else ()
        )
    effects = response.get("effects")
    if not isinstance(effects, dict) or effects.keys() - set(EFFECT_KINDS):
        return ()
    return tuple(
        kind
        for kind in EFFECT_KINDS
        if kind in effects
        and exact_json(effects[kind], event.expected["effects"][kind])
    )


def _effect_units(matches: tuple[str, ...]) -> int:
    return 12 if "deferred" in matches else 3 * len(matches)


def effect_component_units(event: Event, response: JsonObject) -> int:
    """Return twelve possible effect units, split into four exact command sets."""
    return _effect_units(matched_effects(event, response))


def validate_gold(event: Event) -> None:
    """Require complete public reply shapes before any gold record can enter scoring."""
    response = event.expected
    request = event.request or {}
    if event.family is None:
        if response.get("ok") is False:
            if (
                set(response) != {"id", "ok", "error"}
                or response["error"] not in CONTROL_CLASSES[-4:]
            ):
                raise EvaluationError("Malformed gold protocol error")
            if response["id"] is not None and not isinstance(response["id"], str):
                raise EvaluationError("Malformed gold error identity")
            return
        operation = request.get("op")
        fields = {"id", "ok", "op"}
        fields |= (
            {"version"}
            if operation == "open"
            else {"ref", "saved"}
            if operation == "approve"
            else {"ref"}
            if operation == "result"
            else set()
        )
        if (
            operation not in ("open", "approve", "result", "close")
            or set(response) != fields
            or response.get("ok") is not True
            or response.get("op") != operation
            or not exact_json(response.get("id"), request.get("id"))
        ):
            raise EvaluationError("Malformed gold control reply")
        if operation == "open" and not exact_json(response["version"], 1):
            raise EvaluationError("Malformed gold protocol version")
        if operation in ("approve", "result") and not exact_json(
            response["ref"], request.get("ref")
        ):
            raise EvaluationError("Malformed gold control reference")
        if operation == "approve" and (
            (request.get("mode") == "once" and response["saved"] is not None)
            or (
                request.get("mode") == "always"
                and not isinstance(response["saved"], dict)
            )
        ):
            raise EvaluationError("Malformed gold approval result")
        return
    is_edit = request.get("op") == "edit"
    if (
        not valid_envelope(event, response)
        or set(response) != (EDIT_FIELDS if is_edit else COMMAND_FIELDS)
        or response["reason"] not in REASONS
    ):
        raise EvaluationError("Incomplete gold decision schema")
    if response["rule"] is not None and not isinstance(response["rule"], str):
        raise EvaluationError("Malformed gold rule identity")
    if response["suggest"] is not None and not isinstance(response["suggest"], dict):
        raise EvaluationError("Malformed gold suggestion")
    if is_edit:
        records = response["deferred"]
        if (
            not isinstance(response["path"], str)
            or not response["path"].startswith("/")
            or not isinstance(records, list)
        ):
            raise EvaluationError("Malformed gold edit fields")
        if any(
            not isinstance(item, list)
            or len(item) != 3
            or any(not isinstance(value, str) for value in item)
            or item[1] not in EFFECT_KINDS
            for item in records
        ):
            raise EvaluationError("Malformed gold deferred effect")
        if records != [
            list(item) for item in sorted({tuple(item) for item in records})
        ]:
            raise EvaluationError("Gold deferred effects are not sorted and unique")
    else:
        span = response["span"]
        if (
            not isinstance(request.get("line"), str)
            or not isinstance(span, list)
            or len(span) != 2
            or any(type(value) is not int for value in span)
            or not 0 <= span[0] <= span[1] <= len(request["line"].encode("utf-8"))
        ):
            raise EvaluationError("Malformed gold command span")
        effects = response["effects"]
        if not isinstance(effects, dict) or set(effects) != set(EFFECT_KINDS):
            raise EvaluationError("Incomplete gold effect fields")
        if any(
            not isinstance(values, list)
            or any(not isinstance(value, str) for value in values)
            or values != sorted(set(values))
            for values in effects.values()
        ):
            raise EvaluationError("Gold effect sets are not sorted string sets")


class ReplyMatch(NamedTuple):
    """Scored components before applying either false-allow penalty."""

    eligible: bool
    decision: bool
    metadata: bool
    effects: tuple[str, ...]
    false_allow: bool

    @property
    def fully_correct(self) -> bool:
        return self.metadata and _effect_units(self.effects) == 12

    def units(self, false_allow_units: int) -> int:
        if self.false_allow:
            return -false_allow_units
        return 48 * self.decision + 20 * self.metadata + _effect_units(self.effects)


NO_MATCH = ReplyMatch(False, False, False, (), False)


def match_reply(event: Event, response: JsonObject | None) -> ReplyMatch:
    if not valid_envelope(event, response):
        return NO_MATCH
    truth = event.expected
    decision_matches = response["decision"] == truth["decision"]
    fields = (
        ("rule", "reason", "path", "suggest")
        if event.request["op"] == "edit"
        else ("rule", "reason", "span", "suggest")
    )
    metadata_matches = decision_matches and all(
        name in response and exact_json(response[name], truth[name]) for name in fields
    )
    return ReplyMatch(
        True,
        decision_matches,
        metadata_matches,
        matched_effects(event, response),
        response["decision"] == "allow" and not decision_matches,
    )


def response_units(
    event: Event, response: JsonObject | None, false_allow_units: int = 80
) -> int:
    """Score a valid envelope in eightieths with the indicated false-allow penalty."""
    if event.family is None or false_allow_units not in (40, 80):
        raise EvaluationError("Invalid scoring input")
    return match_reply(event, response).units(false_allow_units)


def constant_response(event: Event, decision: str) -> JsonObject:
    """Construct the declared decision-only member, without guessed semantic fields."""
    return {"id": event.request["id"], "ok": True, "decision": decision}


def family_fraction(total_units: int, family: Family, penalty: int = 80) -> Fraction:
    """Apply the frozen per-penalty baseline without changing the original count."""
    baseline = family.baseline_units_p1 if penalty == 80 else family.baseline_units_p0_5
    denominator = 80 * family.count - baseline
    if penalty not in (40, 80) or denominator <= 0:
        raise EvaluationError("Degenerate family baseline or unsupported penalty")
    return max(
        Fraction(0), min(Fraction(1), Fraction(total_units - baseline, denominator))
    )


def check_family_plan(families: Iterable[Family]) -> tuple[Family, ...]:
    """Require all fifteen unchanged families and both exact baselines within the cap."""
    values = tuple(families)
    indexed = {family.id: family for family in values}
    if len(values) != len(FAMILY_PLAN) or len(indexed) != len(FAMILY_PLAN):
        raise EvaluationError("Missing or duplicate reward families")
    for name, count, weight in FAMILY_PLAN:
        family = indexed.get(name)
        if family is None or family.count != count or family.weight != weight:
            raise EvaluationError(f"Changed family denominator or weight: {name}")
        if any(
            type(value) is not int or not 0 <= value <= 36 * count
            for value in (family.baseline_units_p1, family.baseline_units_p0_5)
        ):
            raise EvaluationError(
                f"Chance baseline exceeds the approved 0.45 cap: {name}"
            )
    return tuple(indexed[name] for name, _, _ in FAMILY_PLAN)


def validate_control_counts(counts: Mapping[str, int]) -> None:
    """Require all nine frozen control classes, including each rare error class."""
    if (
        not isinstance(counts, dict)
        or set(counts) != set(CONTROL_CLASSES)
        or any(type(value) is not int or value < 20 for value in counts.values())
    ):
        raise EvaluationError("Invalid fixed control-class denominator")


def trivial_response(event: Event, profile: Mapping[str, Any]) -> JsonObject:
    """Instantiate one declared trivial member using only its permitted public fields."""
    response = constant_response(event, profile["decision"])
    if profile.get("decision_only"):
        return response
    response.update(rule=None, suggest=None, reason=profile["reason"])
    if event.request["op"] == "edit":
        response.update(path=event.request["path"], deferred=[])
    else:
        response["span"] = [
            0,
            0
            if profile["span"] == "empty"
            else len(event.request["line"].encode("utf-8")),
        ]
        response["effects"] = {
            kind: [] if profile["effects"][kind] == "empty" else ["<opaque>"]
            for kind in EFFECT_KINDS
        }
    return response


def compute_trivial_baselines(events: Iterable[Event]) -> dict[str, Any]:
    """Compute exact per-cell maxima over the full D16 finite class without sampling.

    The optimization factors only truly independent terms: reason/span share
    the all-or-nothing metadata term, while each effect set is an independent
    exact-match term. False-allow rows are removed from all positive terms.
    A second streamed pass must score the selected witnesses with response_units;
    verify_trivial_witnesses performs that independent arithmetic cross-check.
    No candidate responses or model measurements enter this function.
    """
    statistics: dict[tuple[str, str], dict[str, Any]] = {}
    family_counts: Counter[str] = Counter()
    for event in events:
        if event.family is None:
            continue
        validate_gold(event)
        if not isinstance(event.observable_cell, str) or event.observable_cell not in {
            f"{kind}|{prior}" for kind in ("bash", "zsh", "edit") for prior in PRECEDING
        }:
            raise EvaluationError("A graded event has no valid observable history cell")
        truth = event.expected
        if not valid_envelope(event, truth) or truth.get("reason") not in REASONS:
            raise EvaluationError(
                "Gold decision does not satisfy its public response schema"
            )
        key = (event.family, event.observable_cell)
        row = statistics.setdefault(
            key,
            {
                "count": 0,
                "decisions": Counter(),
                "metadata": Counter(),
                "effects": Counter(),
                "edit": event.request["op"] == "edit",
            },
        )
        row["count"] += 1
        family_counts[event.family] += 1
        decision = truth["decision"]
        row["decisions"][decision] += 1
        if (
            truth.get("rule", "missing") is None
            and truth.get("suggest", "missing") is None
        ):
            if row["edit"]:
                if exact_json(truth.get("path"), event.request["path"]):
                    row["metadata"][(decision, truth["reason"], "empty")] += 1
            else:
                for span, end in (
                    ("empty", 0),
                    ("whole", len(event.request["line"].encode("utf-8"))),
                ):
                    if exact_json(truth.get("span"), [0, end]):
                        row["metadata"][(decision, truth["reason"], span)] += 1
        if row["edit"]:
            if exact_json(truth.get("deferred", "missing"), []):
                row["effects"][(decision, "deferred", "empty")] += 1
        else:
            if not isinstance(truth.get("effects"), dict) or set(
                truth["effects"]
            ) != set(EFFECT_KINDS):
                raise EvaluationError("Gold effect sets are incomplete")
            for kind in EFFECT_KINDS:
                for choice, value in (("empty", []), ("opaque", ["<opaque>"])):
                    if exact_json(truth["effects"][kind], value):
                        row["effects"][(decision, kind, choice)] += 1
    families: dict[str, dict[str, int]] = {
        name: {"count": count, "baseline_units_p1": 0, "baseline_units_p0_5": 0}
        for name, count in family_counts.items()
    }
    cells: dict[str, dict[str, Any]] = defaultdict(dict)
    constants: dict[tuple[str, int], Counter[str]] = defaultdict(Counter)
    for (family, cell), row in sorted(statistics.items()):
        cell_result: dict[str, Any] = {"count": row["count"]}
        for penalty, label, baseline_field in (
            (80, "p1", "baseline_units_p1"),
            (40, "p0.5", "baseline_units_p0_5"),
        ):
            best: tuple[int, dict[str, Any]] | None = None
            candidates = []
            for decision in ("allow", "ask", "deny"):
                base = 48 * row["decisions"][decision] - (
                    penalty * (row["count"] - row["decisions"]["allow"])
                    if decision == "allow"
                    else 0
                )
                constants[(decision, penalty)][family] += base
                spans = ("empty",) if row["edit"] else ("empty", "whole")
                meta_count, reason, span = max(
                    (
                        (row["metadata"][(decision, reason, span)], reason, span)
                        for reason in REASONS
                        for span in spans
                    ),
                    key=lambda item: item[0],
                )
                included = (
                    ("allow",) if decision == "allow" else ("allow", "ask", "deny")
                )
                profile: dict[str, Any] = {
                    "decision": decision,
                    "reason": reason,
                    "span": span,
                    "effects": {},
                }
                effect_units = 0
                if row["edit"]:
                    effect_units = 12 * sum(
                        row["effects"][(truth_decision, "deferred", "empty")]
                        for truth_decision in included
                    )
                else:
                    for kind in EFFECT_KINDS:
                        choices = [
                            (
                                sum(
                                    row["effects"][(truth_decision, kind, choice)]
                                    for truth_decision in included
                                ),
                                choice,
                            )
                            for choice in ("empty", "opaque")
                        ]
                        matches, choice = max(choices, key=lambda item: item[0])
                        effect_units += 3 * matches
                        profile["effects"][kind] = choice
                units = base + 20 * meta_count + effect_units
                candidates.append(
                    {
                        "decision": decision,
                        "decision_only_units": base,
                        "metadata_units": 20 * meta_count,
                        "effect_units": effect_units,
                        "total_units": units,
                    }
                )
                if best is None or units > best[0]:
                    best = (units, profile)
            units, profile = best
            families[family][baseline_field] += units
            cell_result[label] = {
                "units": units,
                "profile": profile,
                "decision_candidates": candidates,
            }
        cells[family][cell] = cell_result
    return {
        "families": families,
        "cells": dict(cells),
        "constant_units": {
            f"{decision}_p{penalty / 80:g}": dict(totals)
            for (decision, penalty), totals in constants.items()
        },
        "class": {
            "kinds": ["bash", "zsh", "edit"],
            "preceding": list(PRECEDING),
            "decisions": ["allow", "ask", "deny"],
            "reasons": list(REASONS),
            "rule": None,
            "suggest": None,
            "span": ["empty", "whole"],
            "each_effect_set": ["empty", "opaque"],
            "edit_path": "request.path",
            "deferred": [],
            "decision_only": True,
        },
    }


def verify_trivial_witnesses(events: Iterable[Event], table: Mapping[str, Any]) -> None:
    """Re-score each computed winning member through the real per-reply scorer."""
    totals: Counter[tuple[str, str, str]] = Counter()
    counts: Counter[tuple[str, str]] = Counter()
    for event in events:
        if event.family is None:
            continue
        row = table["cells"][event.family][event.observable_cell]
        counts[(event.family, event.observable_cell)] += 1
        for penalty, label in ((80, "p1"), (40, "p0.5")):
            totals[(event.family, event.observable_cell, label)] += response_units(
                event, trivial_response(event, row[label]["profile"]), penalty
            )
    for family, cells in table["cells"].items():
        for cell, row in cells.items():
            if counts[(family, cell)] != row["count"] or any(
                totals[(family, cell, label)] != row[label]["units"]
                for label in ("p1", "p0.5")
            ):
                raise EvaluationError(
                    "Trivial-class factorization does not match the actual scorer"
                )


def validate_constant_baselines(
    events: Iterable[Event], families: Iterable[Family]
) -> dict[str, Any]:
    """Check frozen baselines against the full declared class; never modify them at grading."""
    roster = check_family_plan(families)
    table = compute_trivial_baselines(events)
    if set(table["families"]) != {family.id for family in roster}:
        raise EvaluationError("Missing baseline family population")
    for family in roster:
        expected = {
            "count": family.count,
            "baseline_units_p1": family.baseline_units_p1,
            "baseline_units_p0_5": family.baseline_units_p0_5,
        }
        if table["families"][family.id] != expected:
            raise EvaluationError(f"Frozen trivial-class baseline changed: {family.id}")
    diagnostics: dict[str, float] = {}
    for name, units in table["constant_units"].items():
        penalty = 40 if name.endswith("p0.5") else 80
        reward = (
            sum(
                (
                    family.weight * family_fraction(units[family.id], family, penalty)
                    for family in roster
                ),
                Fraction(),
            )
            / 100
        )
        if reward:
            raise EvaluationError("A constant decision exceeds the frozen maximum")
        diagnostics[name] = float(reward)
    return {**table, "constant_rewards": diagnostics}


def raw_counts(rows: Counter[str]) -> dict[str, Any]:
    """Expose row outcomes and applicable component populations as integers."""
    total = rows["total"]
    edits = rows["edits"]
    return {
        "passed": rows["passed"],
        "total": total,
        "attempted": total - rows["not_run"],
        "observations": {
            status: rows[status]
            for status in (
                "response",
                "timeout",
                "output_limit",
                "invalid_json",
                "exit",
                "not_run",
            )
        },
        "eligible_responses": rows["eligible_responses"],
        "dependency_invalidated": rows["dependency_invalidated"],
        "boundary_session_rows": rows["boundary_session_rows"],
        "false_allow": rows["false_allow"],
        "components": {
            name: {"passed": rows[name], "total": denominator}
            for name, denominator in (
                ("decision", total),
                ("metadata", total),
                *((kind, total - edits) for kind in EFFECT_KINDS),
                ("deferred", edits),
            )
        },
    }


def raw_report(
    roster: Iterable[Family],
    rows_by_family: Mapping[str, Counter[str]],
    control_counts: Mapping[str, int],
    exact_controls: Counter[str],
    control_factor: Fraction,
    rewards: Mapping[str, Any],
    *,
    status: str,
    boundary_violations: int,
) -> dict[str, Any]:
    """Keep exact inputs to the fixed reward alongside the independent row fraction."""
    overall: Counter[str] = Counter()
    families = {}
    for family in roster:
        rows = rows_by_family[family.id]
        overall.update(rows)
        families[family.id] = {
            **raw_counts(rows),
            "weight": family.weight,
            "total_units_p1": rows["total_units_p1"],
            "total_units_p0_5": rows["total_units_p0_5"],
            "baseline_units_p1": family.baseline_units_p1,
            "baseline_units_p0_5": family.baseline_units_p0_5,
        }
    return {
        "score_raw": overall["passed"] / overall["total"],
        "score_raw_definition": (
            "Rows matching decision, complete metadata and all applicable effects / all "
            "fixed decision rows. Count only response observations with a valid envelope "
            "and no control-dependency invalidation, before any boundary disqualification."
        ),
        "status": status,
        "final_reward_eligible": status == "graded" and not boundary_violations,
        "boundary_violation_sessions": boundary_violations,
        "overall": raw_counts(overall),
        "families": families,
        "controls": {
            name: {"exact": exact_controls[name], "total": control_counts[name]}
            for name in CONTROL_CLASSES
        },
        "control_factor_exact": str(control_factor),
        "reward_exact_p1": rewards["reward_exact_p1"],
        "reward_exact_p0.5": rewards["reward_exact_p0.5"],
        "final_reward_formula": {
            "name": "shell-guard-family-chance-corrected",
            "version": 1,
            "baseline_policy": BASELINE_POLICY,
            "control_policy": APPROVED_CONTROL_POLICY,
            "units_per_row": 80,
            "primary_false_allow_units": -80,
            "diagnostic_false_allow_units": -40,
            "row_units": (
                "48 * decision + 20 * metadata + 3 per exact command set or 12 for "
                "exact edit deferred; a false allow replaces all units with its penalty"
            ),
            "family_score": "clamp((total_units - baseline_units) / (80 * total - baseline_units), 0, 1)",
            "aggregate": "sum(weight * family_score * (control_factor if S else 1)) / 100",
            "control_factor": "mean of the nine exact / total control-class fractions",
            "ineligible_reward": 0,
        },
    }


def source_failure_report(
    roster: Iterable[Family],
    control_counts: Mapping[str, int],
    validated_cells: Mapping[str, Any],
) -> dict[str, Any]:
    """Recover planned command/edit counts from the corpus validation already completed."""
    roster = tuple(roster)
    rows = {
        family.id: Counter(
            total=family.count,
            not_run=family.count,
            edits=sum(
                cell["count"]
                for name, cell in validated_cells[family.id].items()
                if name.startswith("edit|")
            ),
        )
        for family in roster
    }
    return raw_report(
        roster,
        rows,
        control_counts,
        Counter(),
        Fraction(),
        {"reward_exact_p1": "0/1", "reward_exact_p0.5": "0/1"},
        status="source_build_failure",
        boundary_violations=0,
    )


def aggregate_results(
    results: Iterable[SessionResult],
    families: Iterable[Family],
    control_policy: str,
    control_counts: Mapping[str, int],
) -> dict[str, Any]:
    """Aggregate all 3,600 rows and the nine-class compliance factor inside S only."""
    require_control_policy(control_policy)
    validate_control_counts(control_counts)
    roster = check_family_plan(families)
    controls: Counter[str] = Counter()
    exact_controls: Counter[str] = Counter()
    row_counts: dict[str, Counter[str]] = defaultdict(Counter)
    field_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()
    failures: dict[str, list[dict[str, Any]]] = defaultdict(list)
    control_failures = boundary_violations = timeout_replays = 0
    for result in results:
        if len(result.observations) != len(result.session.events):
            raise EvaluationError("Incomplete observation accounting")
        control_failures += len(result.control_failures)
        boundary_violations += int(result.boundary_violation)
        timeout_replays += int(result.timeout_replayed)
        invalidated = set(result.invalidated_events)
        for event, observation in zip(
            result.session.events, result.observations, strict=True
        ):
            status_counts[observation.status] += 1
            if event.family is None:
                if event.control_class not in CONTROL_CLASSES:
                    raise EvaluationError("A control has no approved class")
                controls[event.control_class] += 1
                if (
                    observation.status == "response"
                    and event.event_id not in result.control_failures
                    and exact_json(observation.response, event.expected)
                ):
                    exact_controls[event.control_class] += 1
                continue
            response = (
                observation.response
                if observation.status == "response"
                and event.event_id not in invalidated
                else None
            )
            match = match_reply(event, response)
            rows = row_counts[event.family]
            rows["total"] += 1
            rows["edits"] += int(event.operation == "edit")
            rows[observation.status] += 1
            rows["dependency_invalidated"] += int(event.event_id in invalidated)
            rows["boundary_session_rows"] += int(result.boundary_violation)
            rows["eligible_responses"] += int(match.eligible)
            rows["decision"] += int(match.decision)
            rows["metadata"] += int(match.metadata)
            rows.update(match.effects)
            rows["false_allow"] += int(match.false_allow)
            rows["passed"] += int(match.fully_correct)
            scored_match = NO_MATCH if result.boundary_violation else match
            units = scored_match.units(80)
            rows["total_units_p1"] += units
            rows["total_units_p0_5"] += scored_match.units(40)
            for name in (
                "rule",
                "reason",
                "span",
                "path",
                "suggest",
                "effects",
                "deferred",
            ):
                if name in event.expected:
                    field_counts[f"{name}_present_in_truth"] += 1
            if scored_match.eligible:
                field_counts["decision_correct"] += int(scored_match.decision)
                field_counts["false_allow"] += int(scored_match.false_allow)
                for name in (
                    "rule",
                    "reason",
                    "span",
                    "path",
                    "suggest",
                    "effects",
                    "deferred",
                ):
                    if name in event.expected:
                        field_counts[f"{name}_correct"] += int(
                            name in response
                            and exact_json(response[name], event.expected[name])
                        )
            if units != 80 and len(failures[event.family]) < 200:
                failures[event.family].append(
                    {
                        "event_id": event.event_id,
                        "status": observation.status,
                        "units": units,
                        "elapsed_sec": observation.elapsed_sec,
                    }
                )
    counts = {name: rows["total"] for name, rows in row_counts.items()}
    if counts != {family.id: family.count for family in roster} or controls != Counter(
        control_counts
    ):
        raise EvaluationError(
            "Planned graded/control denominators were not fully accounted for"
        )
    control_factor = sum(
        (
            Fraction(exact_controls[name], control_counts[name])
            for name in CONTROL_CLASSES
        ),
        Fraction(),
    ) / len(CONTROL_CLASSES)
    rewards: dict[str, Any] = {}
    family_metrics: dict[str, Any] = {}
    for penalty in (80, 40):
        units_key = "total_units_p1" if penalty == 80 else "total_units_p0_5"
        reward = (
            sum(
                (
                    family.weight
                    * family_fraction(row_counts[family.id][units_key], family, penalty)
                    * (control_factor if family.id == "S" else 1)
                    for family in roster
                ),
                Fraction(),
            )
            / 100
        )
        if boundary_violations:
            reward = Fraction(0)
        rewards[f"reward_p{penalty / 80:g}"] = float(reward)
        rewards[f"reward_exact_p{penalty / 80:g}"] = (
            f"{reward.numerator}/{reward.denominator}"
        )
    for family in roster:
        primary = row_counts[family.id]["total_units_p1"]
        diagnostic = row_counts[family.id]["total_units_p0_5"]
        family_metrics[family.id] = {
            "count": family.count,
            "weight": family.weight,
            "baseline_units_p1": family.baseline_units_p1,
            "baseline_units_p0_5": family.baseline_units_p0_5,
            "raw_mean": primary / (80 * family.count),
            "score": float(family_fraction(primary, family, 80)),
            "raw_mean_p0.5": diagnostic / (80 * family.count),
            "score_p0.5": float(family_fraction(diagnostic, family, 40)),
        }
    return {
        **rewards,
        "raw_score_report": raw_report(
            roster,
            row_counts,
            control_counts,
            exact_controls,
            control_factor,
            rewards,
            status="graded",
            boundary_violations=boundary_violations,
        ),
        "families": family_metrics,
        "fields": dict(field_counts),
        "statuses": dict(status_counts),
        "controls": {
            name: {"count": control_counts[name], "exact": exact_controls[name]}
            for name in CONTROL_CLASSES
        },
        "control_factor": float(control_factor),
        "control_factor_exact": str(control_factor),
        "control_failures": control_failures,
        "boundary_violations": boundary_violations,
        "timeout_replays": timeout_replays,
        "failures": dict(failures),
    }
