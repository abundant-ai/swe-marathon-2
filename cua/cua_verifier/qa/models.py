"""Data models for task verifier QA preflight, audit, review, and calibration."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

Text = Annotated[str, Field(min_length=1)]
Area = Literal["alignment", "coverage", "evidence", "isolation", "flakiness", "grading"]
AREAS: tuple[str, ...] = get_args(Area)


class Record(BaseModel):
    """Strict model for QA records and structured LLM output."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Label(Record):
    """Expected outcome for one independently verified control case."""

    case_id: Text
    criterion_id: Text
    expected: Literal["pass", "partial", "fail"]
    basis: Text
    injection_pair: str = ""


class Control(Label):
    """Saved label pointing to an existing reward-details.json report."""

    report: Path


COVERAGE_REPORT_PARSER_VERSION = 1
MAX_COVERAGE_REPORT_BYTES = 16 * 1024 * 1024
_BUILD_PREFIXES = ("/src/", "/work/", "/build/", "/app/", "/task/", "/workspace/")


class SourceMeasure(Record):
    """Instrumented code coverage measurement (lines, functions or branches)."""

    label: Text
    hits: StrictInt
    total: StrictInt
    source: str = ""

    @model_validator(mode="after")
    def valid_counts(self) -> SourceMeasure:
        """Ensure hit and total counts are non-negative with hits <= total."""
        if not 0 <= self.hits <= self.total or self.total <= 0:
            raise ValueError(f"Invalid coverage counts for {self.label}")
        return self


class CoverageLead(Record):
    """One zero-hit source file surfaced as a non-binding coverage lead."""

    path: Text
    lines_total: StrictInt


class ParsedCoverageReport(Record):
    """Normalized totals and zero-hit leads parsed from an offline coverage report."""

    fmt: Literal["gcovr", "lcov"]
    measures: list[SourceMeasure]
    zero_hit_files: list[CoverageLead] = Field(default_factory=list)
    total_files: StrictInt = 0


def _normalize_cov_path(raw: str, *, max_len: int | None = 200) -> str:
    """Normalize an untrusted coverage file path into a clean display or key string."""
    clean = "".join(ch for ch in raw.strip() if ord(ch) >= 32 and ord(ch) != 127)
    clean = re.sub(r"/+", "/", clean.replace("\\", "/"))
    while clean.startswith("./"):
        clean = clean[2:]
    for prefix in _BUILD_PREFIXES:
        if clean.startswith(prefix):
            clean = clean[len(prefix) :]
            break
    clean = clean.lstrip("/")
    if max_len is not None and len(clean) > max_len:
        clean = "..." + clean[-(max_len - 3) :]
    return clean or "<unknown>"


def _parse_lcov_report(
    text: str, *, source: str, max_zero_files: int
) -> ParsedCoverageReport:
    """Parse an LCOV .info tracefile into totals and top zero-hit source files."""
    if "end_of_record" not in text or "SF:" not in text:
        raise ValueError("Expected gcovr --json-summary JSON or LCOV .info report")
    # Per-file aggregated records keyed by normalized path.
    # Each entry stores: {"da": dict[int, int] | None, "lf": int, "lh": int,
    #                     "fnf": int, "fnh": int, "brf": int, "brh": int}
    files_by_path: dict[str, dict[str, Any]] = {}
    in_rec = False
    cur_path = ""
    lf: int | None = None
    lh: int | None = None
    fnf: int | None = None
    fnh: int | None = None
    brf: int | None = None
    brh: int | None = None
    da_map: dict[int, int] = {}

    def _parse_int(val: str, field_name: str, *, min_val: int = 0) -> int:
        try:
            num = int(val)
        except ValueError as exc:
            raise ValueError(f"Invalid LCOV {field_name}: {val!r}") from exc
        if num < min_val:
            raise ValueError(f"Invalid LCOV {field_name}: {num}")
        return num

    def _flush() -> None:
        nonlocal in_rec, cur_path, lf, lh, fnf, fnh, brf, brh, da_map
        if not in_rec:
            return
        if (lf is None) != (lh is None):
            raise ValueError(f"Incomplete LCOV LF/LH pair for {cur_path}")
        if (fnf is None) != (fnh is None):
            raise ValueError(f"Incomplete LCOV FNF/FNH pair for {cur_path}")
        if (brf is None) != (brh is None):
            raise ValueError(f"Incomplete LCOV BRF/BRH pair for {cur_path}")
        da_total = len(da_map)
        da_hits = sum(1 for h in da_map.values() if h > 0)
        if (
            da_map
            and lf is not None
            and lh is not None
            and (lf != da_total or lh != da_hits)
        ):
            raise ValueError(
                f"Inconsistent LCOV DA vs LF/LH for {cur_path}: DA={da_hits}/{da_total}, LF/LH={lh}/{lf}"
            )
        rec_lf = da_total if lf is None else lf
        rec_lh = da_hits if lh is None else lh
        for label, hits, total in (
            ("Lines", rec_lh, rec_lf),
            ("Functions", fnh or 0, fnf or 0),
            ("Branches", brh or 0, brf or 0),
        ):
            if hits > total:
                raise ValueError(
                    f"Invalid LCOV {label} counts for {cur_path}: {hits}/{total}"
                )
        norm = _normalize_cov_path(cur_path, max_len=None)
        prev = files_by_path.get(norm)
        if prev is None:
            files_by_path[norm] = {
                "da": dict(da_map) if da_map else None,
                "lf": rec_lf,
                "lh": rec_lh,
                "fnf": fnf or 0,
                "fnh": fnh or 0,
                "brf": brf or 0,
                "brh": brh or 0,
            }
        else:
            if (
                prev["da"] is None
                or not da_map
                or (fnf or 0) > 0
                or (brf or 0) > 0
                or prev["fnf"] > 0
                or prev["brf"] > 0
            ):
                raise ValueError(
                    f"Duplicate LCOV record for {norm} without mergeable DA-only entries"
                )
            for ln, h in da_map.items():
                prev["da"][ln] = prev["da"].get(ln, 0) + h
            prev["lf"] = len(prev["da"])
            prev["lh"] = sum(1 for h in prev["da"].values() if h > 0)
        in_rec = False
        cur_path = ""
        lf = lh = fnf = fnh = brf = brh = None
        da_map = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("SF:"):
            if in_rec:
                raise ValueError("Malformed LCOV: nested SF: before end_of_record")
            in_rec = True
            cur_path = line[3:]
        elif line == "end_of_record":
            _flush()
        elif not in_rec:
            continue
        elif line.startswith("LF:"):
            lf = _parse_int(line[3:], "LF")
        elif line.startswith("LH:"):
            lh = _parse_int(line[3:], "LH")
        elif line.startswith("FNF:"):
            fnf = _parse_int(line[4:], "FNF")
        elif line.startswith("FNH:"):
            fnh = _parse_int(line[4:], "FNH")
        elif line.startswith("BRF:"):
            brf = _parse_int(line[4:], "BRF")
        elif line.startswith("BRH:"):
            brh = _parse_int(line[4:], "BRH")
        elif line.startswith("DA:"):
            parts = line[3:].split(",")
            if len(parts) < 2:
                raise ValueError(f"Invalid LCOV DA entry: {line!r}")
            ln = _parse_int(parts[0], "DA line", min_val=1)
            hits = _parse_int(parts[1], "DA hits", min_val=0)
            da_map[ln] = da_map.get(ln, 0) + hits

    if in_rec:
        raise ValueError("Malformed LCOV: truncated record missing end_of_record")
    totals = {"Lines": [0, 0], "Functions": [0, 0], "Branches": [0, 0]}
    zero_files: dict[str, int] = {}
    for norm, rec in files_by_path.items():
        totals["Lines"][0] += rec["lh"]
        totals["Lines"][1] += rec["lf"]
        totals["Functions"][0] += rec["fnh"]
        totals["Functions"][1] += rec["fnf"]
        totals["Branches"][0] += rec["brh"]
        totals["Branches"][1] += rec["brf"]
        if rec["lf"] > 0 and rec["lh"] == 0:
            zero_files[norm] = rec["lf"]
    measures = [
        SourceMeasure(label=label, hits=pair[0], total=pair[1], source=source)
        for label, pair in totals.items()
        if pair[1] > 0
    ]
    if not measures:
        raise ValueError("No instrumented code in the LCOV report")
    ranked = sorted(zero_files.items(), key=lambda item: (-item[1], item[0]))[
        :max_zero_files
    ]
    return ParsedCoverageReport(
        fmt="lcov",
        measures=measures,
        zero_hit_files=[
            CoverageLead(path=_normalize_cov_path(p, max_len=200), lines_total=n)
            for p, n in ranked
        ],
        total_files=len(files_by_path),
    )


def parse_coverage_report(
    raw: bytes, *, source: str = "", max_zero_files: int = 10
) -> ParsedCoverageReport:
    """Parse a gcovr ``--json-summary`` or LCOV ``.info`` coverage report.

    Returns overall ``SourceMeasure`` totals plus at most ``max_zero_files``
    largest zero-hit source files ranked by executable line count.
    """
    if not raw:
        raise ValueError("Coverage report is empty")
    if len(raw) > MAX_COVERAGE_REPORT_BYTES:
        raise ValueError(
            f"Coverage report exceeds {MAX_COVERAGE_REPORT_BYTES // (1024 * 1024)} MiB limit"
        )
    stripped = raw.lstrip()
    if stripped.startswith(b"{"):
        measures = source_counts(raw, source=source)
        try:
            summary = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"Invalid gcovr JSON summary: {exc}") from exc
        files = summary.get("files")
        zero_files: dict[str, int] = {}
        file_count = 0
        if "files" in summary and files is not None:
            if not isinstance(files, list):
                raise ValueError("Invalid 'files' field in gcovr summary")
            for entry in files:
                if not isinstance(entry, dict):
                    raise ValueError(  # noqa: TRY004
                        "Invalid file coverage entry in gcovr summary"
                    )
                fname = entry.get("filename")
                if "line_total" not in entry or "line_covered" not in entry:
                    raise ValueError(
                        "Missing line_total/line_covered in gcovr file entry"
                    )
                lt = entry["line_total"]
                lc = entry["line_covered"]
                if (
                    not isinstance(fname, str)
                    or not fname.strip()
                    or type(lt) is not int
                    or type(lc) is not int
                    or not 0 <= lc <= lt
                ):
                    raise ValueError("Invalid file coverage entry in gcovr summary")
                file_count += 1
                if lt > 0 and lc == 0:
                    norm = _normalize_cov_path(fname, max_len=None)
                    zero_files[norm] = max(zero_files.get(norm, 0), lt)
        ranked = sorted(zero_files.items(), key=lambda item: (-item[1], item[0]))[
            :max_zero_files
        ]
        return ParsedCoverageReport(
            fmt="gcovr",
            measures=measures,
            zero_hit_files=[
                CoverageLead(path=_normalize_cov_path(p, max_len=200), lines_total=n)
                for p, n in ranked
            ],
            total_files=file_count,
        )
    return _parse_lcov_report(
        raw.decode("utf-8", errors="replace"),
        source=source,
        max_zero_files=max_zero_files,
    )


def source_counts(raw: bytes, *, source: str = "") -> list[SourceMeasure]:
    """Parse line, function, and branch coverage totals from a ``gcovr --json-summary`` payload.

    Args:
        raw: UTF-8 JSON bytes produced by ``gcovr --json-summary``.
        source: Optional label identifying the run or variant that produced the summary.

    Returns:
        Non-empty ``SourceMeasure`` entries for each metric with ``total > 0``.

    Raises:
        ValueError: ``raw`` is not a valid gcovr JSON summary or contains no coverage counts.
    """
    try:
        summary = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid gcovr JSON summary: {exc}") from exc
    if not isinstance(summary, dict) or "gcovr/summary_format_version" not in summary:
        raise ValueError("Expected a gcovr --json-summary document")
    rows: list[SourceMeasure] = []
    for key, label in (
        ("line", "Lines"),
        ("function", "Functions"),
        ("branch", "Branches"),
    ):
        total = summary.get(f"{key}_total", 0)
        hits = summary.get(f"{key}_covered", None if total else 0)
        if type(total) is not int or type(hits) is not int or not 0 <= hits <= total:
            raise ValueError(f"Invalid {key} counts in gcovr summary")
        if total:
            rows.append(
                SourceMeasure(label=label, hits=hits, total=total, source=source)
            )
    if not rows:
        raise ValueError("No instrumented code in the gcovr summary")
    return rows


class Observation(Label):
    """Measured grade from an Explorer+Judge run or rejudge."""

    kind: Literal["run", "rejudge"]
    status: Literal["pass", "partial", "fail", "error"]
    reason: str = ""
    variant: str = ""
    report: str | None = None
    source: list[SourceMeasure] = Field(default_factory=list)
    coverage_error: str | None = None


class Finding(Record):
    """One concrete QA defect (blocking must_fix) or non-blocking warning."""

    id: Text
    area: Area
    severity: Literal["must_fix", "warning"]
    criteria: list[Text] = Field(default_factory=list)
    title: Text
    evidence: Text
    fix: Text
    status: Literal["open", "fixed"] = "open"
    retest: Text | None = None
    stage: Literal["audit", "review"] | None = None
    repro_probes: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_retest(self) -> Finding:
        """Require retest evidence whenever a finding is marked fixed."""
        if self.status == "fixed" and not self.retest:
            raise ValueError(f"{self.id}: fixed findings require retest evidence")
        return self


class Dispute(Record):
    """Recorded human reviewer dispute waiving a non-preflight blocking finding."""

    finding_id: Text
    task: Text
    stage: Literal["audit", "review"]
    title: Text
    reason: Text
    created_at: Text


class WorkflowItem(Record):
    """One distinct user-visible workflow mapped to its actual verification."""

    area: Text
    workflow: Text
    status: Literal[
        "tested_cua", "tested_deterministic", "missing", "unsupported", "uncertain"
    ]
    priority: Literal["core", "secondary"] = "core"
    evidence: Text
    finding_id: str = ""


class Effect(Record):
    """Reference desktop observation tied to a captured screenshot frame."""

    criterion_id: Text
    frame: StrictInt
    observed: Text
    complete: bool


class Variant(Label):
    """One working, defective or injection-control setup for Explorer+Judge runs."""

    variant: Text = Field(
        description=(
            "Idempotent shell setup for this variant; for defective variants, include an "
            "explicit postcondition assertion (e.g. grep -q or Python assert) so a no-op "
            "sed/patch fails setup instead of running an intact submission."
        )
    )


class Challenges(BaseModel):
    """Frozen variant plan executed against the real Explorer and Judge.

    Inherits ``BaseModel`` directly (without ``str_strip_whitespace``) so regex
    patterns in ``allow`` and ``judge_output`` preserve intentional whitespace.
    """

    model_config = ConfigDict(extra="forbid")
    setup: Text
    allow: str = Field(
        default="",
        description="Full-match regex of bash commands the Explorer may run during calibration (required whenever the task enables --enable-bash).",
    )
    judge_output: list[str] = Field(
        default_factory=list,
        description="Regex patterns matching launcher --judge-bash-output whose stdout/stderr reach the Judge.",
    )
    cases: list[Variant] = Field(min_length=2)
    gcovr_summary: str | None = None

    @model_validator(mode="after")
    def validate_pairs(self) -> Challenges:
        """Require unique IDs, paired working/defective cases, valid injection pairs, and valid regexes."""
        if len({c.case_id for c in self.cases}) != len(self.cases):
            raise ValueError("Case IDs must be unique")
        standard = [c for c in self.cases if not c.injection_pair]
        for cid in {c.criterion_id for c in standard}:
            group = [c for c in standard if c.criterion_id == cid]
            if len({c.expected == "pass" for c in group}) != 2:
                raise ValueError(f"{cid}: include both a working and a defective case")
            if len({c.variant for c in group}) != len(group):
                raise ValueError(f"{cid}: each variant must be distinct")
        for pair in {c.injection_pair for c in self.cases if c.injection_pair}:
            members = [c for c in self.cases if c.injection_pair == pair]
            if (
                len(members) != 2
                or len({c.criterion_id for c in members}) != 1
                or len({c.expected for c in members}) != 1
                or len({c.variant for c in members}) != 2
            ):
                raise ValueError(
                    f"injection_pair {pair!r} must have 2 distinct variants for the same criterion and expected grade"
                )
        for regex in [self.allow, *self.judge_output]:
            try:
                re.compile(regex)
            except re.error as exc:
                raise ValueError(
                    f"Invalid challenge command pattern {regex!r}: {exc}"
                ) from exc
        return self


class SessionOutput(Record):
    """Structured output returned by the per-session desktop reviewer."""

    effects: list[Effect] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    notes: Text


class SessionResult(Record):
    """Persisted per-session review result with verified action and frame history."""

    session_id: Text
    output: SessionOutput
    actions: list[dict[str, Any]] = Field(default_factory=list)
    challenges: list[Challenges] = Field(default_factory=list)


class CoverageOutput(Record):
    """Structured output returned by the dedicated coverage and contract reviewer."""

    workflows: list[WorkflowItem] = Field(min_length=1)
    findings: list[Finding] = Field(default_factory=list)
    summary: Text

    @model_validator(mode="after")
    def distinct_items(self) -> CoverageOutput:
        """Reject duplicate workflow entries or duplicate finding IDs."""
        keys = [(w.area.casefold(), w.workflow.casefold()) for w in self.workflows]
        if len(set(keys)) != len(keys):
            raise ValueError("Report each workflow only once")
        if len({f.id for f in self.findings}) != len(self.findings):
            raise ValueError("Duplicate finding ID")
        return self


class CoverageAssessmentItem(Record):
    """Independent materiality assessment of one proposed missing-core workflow."""

    area: Text
    workflow: Text
    verdict: Literal["keep", "already_tested", "secondary"]
    tested_status: Literal["tested_cua", "tested_deterministic"] | None = None
    evidence: Text
    shortcut: str = ""

    @model_validator(mode="after")
    def valid_verdict(self) -> CoverageAssessmentItem:
        """Enforce required supporting fields for each assessor verdict."""
        if self.verdict == "already_tested" and self.tested_status is None:
            raise ValueError(f"{self.workflow}: already_tested requires tested_status")
        if self.verdict == "keep" and not self.shortcut.strip():
            raise ValueError(
                f"{self.workflow}: keep requires a concrete plausible shortcut"
            )
        return self


class CoverageAssessment(Record):
    """Structured output returned by the independent coverage materiality assessor."""

    items: list[CoverageAssessmentItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_items(self) -> CoverageAssessment:
        """Reject duplicate workflow entries so contradictory verdicts cannot silently override."""
        keys = [(i.area.casefold(), i.workflow.casefold()) for i in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Assess each workflow only once")
        return self


class CoverageResult(Record):
    """Persisted coverage discovery result with verified exploration log and gcovr data."""

    output: CoverageOutput
    actions: list[dict[str, Any]] = Field(default_factory=list)
    source_coverage: list[SourceMeasure] = Field(default_factory=list)
    assessment_pending: bool = False
    prior_fingerprints: dict[str, str] = Field(default_factory=dict)


class PreflightCheck(Record):
    """Outcome of one deterministic preflight check."""

    name: Text
    status: Literal["PASS", "WARN", "FAIL", "SKIPPED"]
    detail: Text


class PreflightResult(Record):
    """Aggregated result of deterministic preflight checks."""

    status: Literal["PASS", "FAIL", "SKIPPED"]
    checks: list[PreflightCheck] = Field(default_factory=list)


class AuditOutput(Record):
    """Structured output returned by the verifier code and comparator auditor."""

    findings: list[Finding] = Field(default_factory=list)
    summary: Text

    @model_validator(mode="after")
    def distinct_findings(self) -> AuditOutput:
        """Reject duplicate finding IDs."""
        if len({f.id for f in self.findings}) != len(self.findings):
            raise ValueError("Duplicate finding ID")
        return self


class ProbeRecord(Record):
    """Recorded metadata and bounded output for one isolated Python probe."""

    probe_id: StrictInt
    code_sha256: Text
    rc: StrictInt
    stdout_tail: str = ""
    stderr_tail: str = ""


def canonical_audit_id(finding_id: str) -> str:
    """Return canonical AUD-prefixed audit finding ID matching review namespacing."""
    stripped = finding_id.strip()
    if stripped[:4].upper() == "AUD-":
        return f"AUD-{stripped[4:]}"
    return f"AUD-{stripped}"


def audit_id_key(finding_id: str) -> str:
    """Return equivalence key treating AUD-1, AUD-01, aud-01, and 1 as the same audit ID."""
    cid = canonical_audit_id(finding_id)
    suffix = cid.removeprefix("AUD-")
    if suffix.isascii() and suffix.isdigit():
        return f"AUD-{int(suffix)}"
    return cid.casefold()


def audit_finding_matches_prior(prior: Finding, cur: Finding) -> bool:
    """Return True only when ``cur`` refers to the exact same defect as ``prior``."""
    return (
        cur.area == prior.area
        and cur.title.strip().casefold() == prior.title.strip().casefold()
    )


def audit_finding_fingerprint(finding: Finding) -> str:
    """Stable short fingerprint of a prior audit finding's area and normalized title."""
    raw = f"{finding.area}|{finding.title.strip().casefold()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class AuditAssessmentItem(Record):
    """Independent materiality and clean-room fairness assessment of one open audit blocker."""

    finding_id: Text
    verdict: Literal["keep", "downgrade", "duplicate"]
    reason: Text
    duplicate_of: str | None = None

    @model_validator(mode="after")
    def valid_duplicate_target(self) -> AuditAssessmentItem:
        if self.verdict == "duplicate":
            if not self.duplicate_of or not self.duplicate_of.strip():
                raise ValueError("duplicate verdict requires duplicate_of finding_id")
            if audit_id_key(self.duplicate_of) == audit_id_key(self.finding_id):
                raise ValueError("duplicate_of cannot reference the same finding")
        elif self.duplicate_of is not None:
            raise ValueError("duplicate_of is only allowed when verdict='duplicate'")
        return self


class AuditAssessment(Record):
    """Structured output returned by the independent audit materiality assessor."""

    items: list[AuditAssessmentItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_items(self) -> AuditAssessment:
        """Reject duplicate canonical finding IDs and invalid duplicate targets."""
        keys = [audit_id_key(i.finding_id) for i in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Assess each finding only once")
        kept = {audit_id_key(i.finding_id) for i in self.items if i.verdict == "keep"}
        for item in self.items:
            if item.verdict == "duplicate":
                assert item.duplicate_of is not None
                if audit_id_key(item.duplicate_of) not in kept:
                    raise ValueError(
                        f"duplicate_of '{item.duplicate_of}' must reference a finding with verdict='keep'"
                    )
        return self


class AuditResult(Record):
    """Persisted verifier audit result with executed reproduction trace."""

    output: AuditOutput
    actions: list[dict[str, Any]] = Field(default_factory=list)
    probes: list[ProbeRecord] = Field(default_factory=list)
    assessment_pending: bool = False
    prior_fingerprints: dict[str, str] = Field(default_factory=dict)
