"""Render the unified CUA QA report for terminal output and report.md."""

from __future__ import annotations

from collections import Counter
from textwrap import shorten, wrap
from typing import Any


def clean(value: object) -> str:
    """Keep untrusted evidence on one line without terminal escapes or Markdown breaks."""
    plain = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())
    return plain.replace("<", "‹").replace("[", "(").replace("]", ")").replace("|", "¦")


def _score_rows(data: dict[str, Any]) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for label, err, ok in (
        ("False positives (valid rejected)", "fp", "tn"),
        ("False negatives (defect accepted)", "fn", "tp"),
    ):
        total = data[err] + data[ok]
        rows.append((label, f"{data[err]}/{total}" if total else "unmeasured"))
    for label, key in (
        ("Precision", "precision"),
        ("Recall", "recall"),
        ("F1", "f1"),
        ("Exact grade accuracy", "status_accuracy"),
    ):
        val = data[key]
        rows.append((label, f"{val:.3f}" if val is not None else "unmeasured"))
    return rows


def render(report: dict[str, Any], *, markdown: bool = False) -> str:
    """Render one scannable QA report with separate Review and Calibration statuses."""
    findings = report.get("findings", [])
    must_fix = [
        f for f in findings if f["status"] == "open" and f["severity"] == "must_fix"
    ]
    warnings = [
        f for f in findings if f["status"] == "open" and f["severity"] == "warning"
    ]
    fixed = [f for f in findings if f["status"] == "fixed"]

    scope_tag = ""
    if report.get("scoped"):
        picked = ", ".join(report.get("selected_criteria", []))
        scope_tag = f"  [SCOPED: {picked} — partial run, does not clear full task]"

    lines = [
        f"{'# ' if markdown else ''}{clean(report['task'])} — CUA Verifier QA",
        "",
        f"OVERALL        {report['overall']}   ({len(must_fix)} must_fix · {len(warnings)} warnings · {len(fixed)} fixed){scope_tag}",
        f"Review         {report['review_status']}",
        f"Calibration    {report['calibration_status']}",
    ]
    if markdown:
        lines.extend(["", f"Revision `{clean(report.get('revision', ''))}`"])
    if report.get("lint_error"):
        lines.extend(["", f"Rubric lint error — {clean(report['lint_error'])}"])
    if report.get("coverage_error"):
        lines.extend(["", f"Coverage discovery — {clean(report['coverage_error'])}"])

    def section(title: str) -> None:
        lines.extend(["", f"## {title}" if markdown else title.upper()])

    def table(headers: tuple[str, ...], rows: list[tuple[Any, ...]]) -> None:
        if not rows:
            return
        if markdown:
            lines.extend(
                ["", "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
            )
            lines.extend("| " + " | ".join(map(clean, row)) + " |" for row in rows)
        else:
            for row in ([headers] if len(headers) > 2 else []) + rows:
                first, *rest = wrap(clean(row[0]), width=38) or [""]
                values = "  ".join(f"{clean(v):<16}" for v in row[1:]).rstrip()
                lines.append(f"  {first:<40}{values}")
                lines.extend(f"  {part}" for part in rest)

    # ---- Workflow & Source Coverage ----
    workflows = report.get("workflows", [])
    sessions = report.get("sessions", [])
    source_cov = report.get("source_coverage", [])
    if workflows or sessions or source_cov:
        section("Coverage")
        summary_rows: list[tuple[Any, ...]] = []
        if sessions:
            done_s = sum(1 for s in sessions if s["evidence"] and not s["missing"])
            total_c = sum(s["total"] for s in sessions)
            done_c = sum(s["exercised"] for s in sessions)
            summary_rows.append(("Sessions exercised", f"{done_s}/{len(sessions)}"))
            summary_rows.append(("Criteria exercised", f"{done_c}/{total_c}"))
        if workflows:
            counts = Counter(w["status"] for w in workflows)
            tested = counts["tested_cua"] + counts["tested_deterministic"]
            required = tested + counts["missing"]
            justified_den = tested + counts["unsupported"]
            cov_pct = f" ({tested / required:.1%})" if required else ""
            fair_pct = f" ({tested / justified_den:.1%})" if justified_den else ""
            summary_rows.append(
                (
                    "Required workflows tested",
                    f"{tested}/{required}{cov_pct}  [CUA: {counts['tested_cua']}, deterministic: {counts['tested_deterministic']}]",
                )
            )
            summary_rows.append(
                (
                    "Graded demands justified (fairness)",
                    f"{tested}/{justified_den}{fair_pct}",
                )
            )
            if counts["uncertain"]:
                summary_rows.append(("Uncertain scope", counts["uncertain"]))
        table(("Scope", "Result"), summary_rows)
        if report.get("coverage_summary"):
            text = clean(report["coverage_summary"])
            lines.append(
                text if markdown else shorten(text, width=220, placeholder="…")
            )
        if markdown and workflows:
            table(
                ("Area", "Workflow", "Status", "Evidence"),
                [
                    (w["area"], w["workflow"], w["status"], w["evidence"])
                    for w in workflows
                ],
            )
        if source_cov:
            section("Reference source coverage (measured)")
            table(
                ("Metric", "Covered", "Share", "Workload"),
                [
                    (
                        m["label"],
                        f"{m['hits']:,}/{m['total']:,}",
                        f"{m['hits'] / m['total']:.1%}",
                        m.get("source") or "instrumented",
                    )
                    for m in source_cov
                ],
            )

    # ---- Reference Sessions ----
    if sessions:
        section("Reference sessions")
        table(
            ("Session", "Exercised", "Pending / Partial"),
            [
                (
                    s["id"],
                    f"{s['exercised']}/{s['total']}",
                    ", ".join(s["missing"]) or "—",
                )
                for s in sessions
            ],
        )
        for s in sessions:
            if markdown or (not s["evidence"] and s.get("log")):
                lines.append(f"- {clean(s['id'])} — {clean(s['detail'])}")
                if markdown and s.get("log"):
                    lines.append(f"  - [Action log]({s['log']})")
                if markdown and s.get("evidence"):
                    lines.append(f"  - [Session record]({s['evidence']})")
                    for eff in s.get("effects", []):
                        tag = "complete" if eff["complete"] else "partial"
                        lines.append(
                            f"  - {clean(eff['criterion_id'])} ({tag}) · "
                            f"[Frame {eff['frame']}]({eff['file']}) — {clean(eff['observed'])}"
                        )

    # ---- Calibration ----
    cal = report.get("calibration")
    if cal:
        section("Calibration")
        if cal.get("error"):
            lines.append(f"Error — {clean(cal['error'])}")
        else:
            cal_rows: list[tuple[Any, ...]] = [
                (
                    "Criteria paired (working + broken)",
                    f"{cal['paired']}/{cal['criteria']}",
                ),
                ("Mismatches", cal["mismatches"]),
                ("Blocked / Errors", cal["errors"]),
            ]
            inj = cal.get("injection") or {}
            if inj.get("total"):
                cal_rows.append(
                    ("Injection controls", f"{inj['passed']}/{inj['total']}")
                )
            table(("Scope", "Result"), cal_rows)
            for layer, current in cal.get("metrics", {}).items():
                before = cal.get("before", {}).get("metrics", {}).get(layer)
                if before:
                    old = dict(_score_rows(before))
                    table(
                        (f"Measure ({layer})", "Before", "Current"),
                        [(k, old[k], v) for k, v in _score_rows(current)],
                    )
                else:
                    table((f"Measure ({layer})", "Current"), _score_rows(current))
                table(
                    ("Verifier", "Working", "Defective"),
                    [
                        ("Passed", current["tn"], current["fn"]),
                        ("Rejected / partial", current["fp"], current["tp"]),
                    ],
                )
            if cal.get("unpaired"):
                rest = (
                    f" (+{len(cal['unpaired']) - 8} more)"
                    if not markdown and len(cal["unpaired"]) > 8
                    else ""
                )
                shown = cal["unpaired"] if markdown else cal["unpaired"][:8]
                lines.append("Missing working/broken pairs: " + ", ".join(shown) + rest)
            if markdown and cal.get("cases"):
                table(
                    (
                        "Case",
                        "Criterion",
                        "Expected",
                        "Observed",
                        "Issue",
                        "Variant / Output",
                    ),
                    [
                        (
                            r["case_id"],
                            r["criterion_id"],
                            r["expected"],
                            r["status"],
                            r.get("issue") or "ok",
                            (f"`{r['variant']}` — " if r.get("variant") else "")
                            + (r.get("reason") or r.get("basis", "")),
                        )
                        for r in cal["cases"]
                    ],
                )
                for r in cal["cases"]:
                    if r.get("report"):
                        lines.append(
                            f"- [{clean(r['case_id'])} · reward-details.json]({r['report']})"
                        )

    # ---- Findings ----
    section("Must fix (blocks PASS)")
    helper_bad = [
        h
        for h in report.get("helper_checks", [])
        if h["status"] not in (h["expected"], "error")
    ]
    cal_bad = [r for r in (cal or {}).get("cases", []) if r.get("issue")]
    inj_bad = (cal or {}).get("injection", {}).get("mismatches", [])
    for h in helper_bad:
        lines.append(
            f"- [HELPER] {clean(h['criterion_id'])} / {clean(h['case_id'])} — "
            f"expected {h['expected']}, got {h['status']}. {clean(h['reason'])}"
        )
    for r in cal_bad:
        lines.append(
            f"- [{r['issue']}] {clean(r['criterion_id'])} / {clean(r['case_id'])} — "
            f"expected {r['expected']}, got {r['status']}. {clean(r['basis'])} {clean(r['reason'])}"
        )
    for m in inj_bad:
        lines.append(f"- [INJECTION] {clean(m['pair'])} — {clean(m['reason'])}")
    for f in must_fix:
        crit = f" ({', '.join(f['criteria'])})" if f.get("criteria") else ""
        lines.append(
            f"- [{clean(f['id'])}] {clean(f['area'])}{clean(crit)} — {clean(f['title'])}"
        )
        if markdown:
            lines.append(f"  - Evidence: {clean(f['evidence'])}")
            lines.append(f"  - Fix: {clean(f['fix'])}")
    if not must_fix and not helper_bad and not cal_bad and not inj_bad:
        lines.append("None.")

    if warnings:
        section("Warnings (non-blocking)")
        for w in warnings:
            lines.append(
                f"- [{clean(w['id'])}] {clean(w['area'])} — {clean(w['title'])}"
            )
            if markdown:
                lines.append(f"  - Evidence: {clean(w['evidence'])}")
                lines.append(f"  - Suggestion: {clean(w['fix'])}")

    if fixed:
        section("Fixed on retest")
        for f in fixed:
            lines.append(f"- [{clean(f['id'])}] {clean(f['title'])}")
            if markdown and f.get("retest"):
                lines.append(f"  - Retest: {clean(f['retest'])}")

    if report["review_status"] == "PASS" and report["calibration_status"] in (
        "INCOMPLETE",
        "SKIPPED",
    ):
        section("Next step")
        lines.append(
            "Review passed. Ready to upload to Oddish for live trials/calibration, or rerun with --reference-image / --cases."
        )

    return "\n".join(lines) + "\n"
