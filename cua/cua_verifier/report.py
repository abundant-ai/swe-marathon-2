"""Render the same pre-trial evidence in the terminal and in Markdown."""

from __future__ import annotations

from textwrap import shorten, wrap
from typing import Any

from cua_verifier.review import CHECKS


def clean(value: object) -> str:
    """Keep untrusted evidence on one line without terminal escapes or HTML."""
    plain = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())
    return plain.replace("<", "‹").replace("[", "(").replace("]", ")").replace("|", "¦")


def scores(data: dict[str, Any]) -> list[tuple[str, str]]:
    """Report errors over the relevant class and avoid percentages on empty sets."""
    rows = []
    for label, error, correct in (
        ("Valid cases rejected (FP)", "fp", "tn"),
        ("Broken cases accepted (FN)", "fn", "tp"),
    ):
        total = data[error] + data[correct]
        rows.append((label, f"{data[error]}/{total}" if total else "unmeasured"))
    for label, key in (
        ("Precision", "precision"),
        ("Recall", "recall"),
        ("F1", "f1"),
        ("Exact grade accuracy", "status_accuracy"),
    ):
        rows.append(
            (label, f"{data[key]:.3f}" if data[key] is not None else "unmeasured")
        )
    return rows


def render(report: dict[str, Any], markdown: bool = False) -> str:
    """Show priority, scope and next actions. Keep long citations in the saved copy."""
    c = report["controls"]
    generated = report.get("generated", {})
    review = report["review"]
    groups = review["mechanisms"]
    tested = generated.get("tested", [])
    gaps = [m["name"] for m in groups if m["name"] not in tested]
    findings = review["action_items"]
    opened = sorted(
        (f for f in findings if f["status"] == "open"), key=lambda f: f["tier"]
    )
    fixed = [f for f in findings if f["status"] == "fixed"]
    checks = {e["area"]: e for e in review["checklist"]}
    mismatches = c.get("mismatches", 0) + generated.get("mismatches", 0)
    live = any(r["kind"] == "run" for r in c.get("cases", []))
    lines = [
        f"{'# ' if markdown else ''}{clean(report['task'])} — Verifier QA",
        "",
        f"Overall   {report['result']}    {len(opened)} open findings · {mismatches} mismatches · {len(fixed)} fixed",
    ]
    if markdown:
        lines.extend(["", f"Local pre-trial review · `{report['revision']}`"])

    def section(title: str) -> None:
        """Use a short heading in both views."""
        lines.extend(["", f"## {title}" if markdown else title.upper()])

    def table(headers: tuple[str, ...], rows: list[tuple]) -> None:
        """Keep the terminal compact and the Markdown easy to scan."""
        if markdown:
            lines.extend(
                ["", "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
            )
            lines.extend("| " + " | ".join(map(clean, row)) + " |" for row in rows)
        else:
            for row in ([headers] if len(headers) > 2 else []) + rows:
                label, *continuation = wrap(clean(row[0]), width=38) or [""]
                values = "  ".join(f"{clean(x):<15}" for x in row[1:]).rstrip()
                lines.append(f"  {label:<40}{values}")
                lines.extend(f"  {part}" for part in continuation)

    section("Checks")
    rows = [("Rubric validity", "FAIL" if report["lint_error"] else "PASS")]
    for key, label in CHECKS.items():
        issues = [f for f in opened if f["area"] == key]
        status = checks.get(key, {}).get("outcome", "pending").upper()
        if issues:
            status = (
                "FAIL" if any(f["tier"] == "must_fix" for f in issues) else "REVIEW"
            )
            status += "  " + ", ".join(f["id"] for f in issues)
        rows.append((label, status))
    rows.append(("Independent challenges", generated.get("result", "PENDING")))
    if c["result"] != "SKIPPED" and not report["lint_error"]:
        rows.append(
            ("Explorer + Judge trials" if live else "Saved task tests", c["result"])
        )
    table(("Area", "Status"), rows)
    for key, message in (
        ("review_error", "Reviewer unavailable"),
        ("probe_error", "Unmeasured challenges"),
        ("mapping_error", "Check criterion IDs"),
    ):
        if error := report.get(key):
            lines.extend(["", f"{message} — {clean(error)}"])
    if error := c.get("error"):
        lines.extend(["", f"Check error — {clean(error)}"])

    section("Coverage investigation")
    mode = review.get("reference", "pending")
    evidence = report.get("evidence", {})
    if (
        mode == "live"
        and not evidence.get("sessions")
        and not (evidence.get("live") and evidence.get("traverse.py"))
    ):
        mode = "unconfirmed"
    if mode == "blocked" and any(s.get("log") for s in evidence.get("sessions", [])):
        mode = "attempted, unconfirmed"
    rows = [("Reference interaction", mode.replace("_", " ").upper())]
    if evidence.get("model"):
        rows.append(("Review model", evidence["model"]))
    if live and evidence.get("label_source"):
        rows.append(("Live case labels", evidence["label_source"]))
    if c.get("criteria"):
        rows.append(
            (
                "Rubric criteria inspected",
                f"{c['criteria'] - len(report['unreviewed'])}/{c['criteria']}",
            )
        )
    if groups:
        rows.append(
            ("Checks with working and broken cases", f"{len(tested)}/{len(groups)}")
        )
    if generated.get("cases"):
        exercised = {
            r["criterion_id"] for r in generated["cases"] if r["status"] != "error"
        }
        if c.get("criteria"):
            rows.append(
                ("Criteria with a helper result", f"{len(exercised)}/{c['criteria']}")
            )
        rows.extend(
            [
                ("Helper probes", len(generated["cases"])),
                ("Blocked helper probes", generated["errors"]),
            ]
        )
    coverage = report.get("coverage")
    if coverage:
        rows.extend(
            [
                (
                    "Session reviews returned",
                    f"{coverage['reviewed_sessions']}/{coverage['sessions']}",
                ),
                (
                    "Reference criteria fully exercised",
                    f"{coverage['fully_exercised']}/{coverage['criteria']}",
                ),
                (
                    "Criteria graded by Explorer + Judge",
                    f"{coverage['graded']}/{coverage['criteria']}",
                ),
                (
                    "Criteria with paired live grades",
                    f"{coverage['paired']}/{coverage['criteria']}",
                ),
            ]
        )
    if live:
        rows.extend(
            [("Live cases", len(c["cases"])), ("Blocked live cases", c["errors"])]
        )
    elif c.get("cases"):
        rows.extend(
            [("Saved task tests", len(c["cases"])), ("Blocked task tests", c["errors"])]
        )
    table(("Scope", "Result"), rows)
    if coverage and evidence.get("scope"):
        section("Alignment within reviewed workflows")
        rows = []
        counts = coverage["scope"]
        hits = counts["tested"]
        for label, key, other in (
            ("Required effects tested", "coverage", "missing"),
            ("Graded demands justified", "fairness", "unsupported"),
        ):
            value = coverage[key]
            rows.append(
                (
                    label,
                    f"{hits}/{hits + counts[other]}",
                    f"{value:.1%}" if value is not None else "unmeasured",
                )
            )
        table(("Measure", "Count", "Share"), rows)
        lines.append(
            f"Reviewer estimates. {counts['uncertain']} unresolved effects excluded. Unreviewed sessions are outside this sample."
        )
        if markdown:
            table(
                ("Session", "Effect", "Assessment", "Evidence"),
                [
                    (r["session"], r["effect"], r["status"], r["evidence"])
                    for r in evidence["scope"]
                ],
            )
    if sessions := evidence.get("sessions"):
        section("Reference sessions")
        table(
            ("Session", "Fully exercised", "Pending or partial"),
            [
                (
                    s["id"],
                    f"{s['total'] - len(s['missing'])}/{s['total']}",
                    ", ".join(s["missing"]) or "—",
                )
                for s in sessions
            ],
        )
        for session in sessions:
            if markdown or (not session["evidence"] and session["log"]):
                lines.append(f"- {clean(session['id'])} — {clean(session['detail'])}")
                if markdown and session.get("log"):
                    lines.append(f"  [Last attempt]({session['log']})")
                if markdown and session["evidence"]:
                    lines.append(f"  [Actions and outputs]({session['evidence']})")
                    for effect in session["effects"]:
                        lines.append(
                            f"  - {clean(effect['criterion_id'])} · [Frame {effect['frame']}]({effect['file']}) — {clean(effect['observed'])}"
                        )
    if review.get("traversal"):
        description = clean(review["traversal"])
        lines.append(
            description
            if markdown
            else shorten(description, width=240, placeholder="…")
        )
    if gaps and not markdown:
        examples = ", ".join(map(clean, gaps[:3]))
        extra = f" (+{len(gaps) - 3} in report.md)" if len(gaps) > 3 else ""
        lines.append(f"Missing challenges — {examples}{extra}")
    if markdown and groups:
        table(
            ("Grading check", "Criteria", "Both cases run", "Evidence or next test"),
            [
                (
                    m["name"],
                    ", ".join(m["criteria"]),
                    "yes" if m["name"] in tested else "no",
                    m["evidence"],
                )
                for m in groups
            ],
        )
    if markdown and evidence.get("live"):
        lines.extend(["", "Reference launch output", "", clean(evidence["live"])])
    for dataset, title in (
        (generated, "QA-generated probes"),
        (c, "Explorer + Judge" if live else "Saved task tests"),
    ):
        for layer, current in dataset.get("metrics", {}).items():
            section(
                title + " · " + ("local comparisons" if layer == "probe" else layer)
            )
            before = dataset.get("before", {}).get("metrics", {}).get(layer)
            if before:
                old = dict(scores(before))
                table(
                    ("Measure", "Before", "Current"),
                    [(key, old[key], value) for key, value in scores(current)],
                )
            else:
                table(("Measure", "Current"), scores(current))
            if layer == "run":
                table(
                    ("Verifier", "Working", "Defective"),
                    [
                        ("Passed", current["tn"], current["fn"]),
                        ("Rejected or partial", current["fp"], current["tp"]),
                    ],
                )
                if not markdown:
                    table(
                        ("Case", "Expected", "Observed"),
                        [
                            (r["case_id"], r["expected"], r["status"])
                            for r in dataset["cases"]
                            if r["kind"] == "run"
                        ],
                    )
            if markdown:
                table(
                    ("Case", "Criterion", "Expected", "Observed", "Basis", "Output"),
                    [
                        (
                            r["case_id"],
                            r["criterion_id"],
                            r["expected"],
                            r["status"],
                            r["basis"],
                            r["reason"],
                        )
                        for r in dataset["cases"]
                        if r["kind"] == layer
                    ],
                )
    if markdown and live:
        for row in c["cases"]:
            if row.get("report"):
                lines.append(
                    f"- [{clean(row['case_id'])} · verdict and trace paths]({row['report']})"
                )
        if c.get("unpaired"):
            lines.append(
                "Still missing paired grades — " + ", ".join(map(clean, c["unpaired"]))
            )
    if not generated.get("metrics") and not c.get("metrics"):
        lines.append("Independent grading accuracy is unmeasured.")
    section("Coverage evidence")
    if live:
        profiles = [
            (
                r["case_id"],
                m["label"],
                f"{m['hits']}/{m['total']}",
                f"{m['hits'] / m['total']:.2%}",
            )
            for r in c["cases"]
            for m in r.get("source", [])
        ]
        if profiles:
            table(("Case", "Source", "Covered", "Share"), profiles)
        else:
            lines.append("Reference source coverage unmeasured for these trials.")
        for row in c["cases"]:
            if row.get("coverage_error"):
                lines.append(
                    f"- {clean(row['case_id'])} — {clean(row['coverage_error'])}"
                )
    if review["coverage"]:
        rows = [
            (
                m["label"],
                f"{m['hits']:,}/{m['total']:,}",
                f"{m['hits'] / m['total']:.2%}",
                m["source"],
            )
            for m in review["coverage"]
        ]
        lines.append("Each percentage applies only to its named workload.")
        if markdown:
            table(("Scope", "Reached", "Share", "Evidence"), rows)
        else:
            table(("Scope", "Reached", "Share"), [row[:3] for row in rows[:6]])
            if len(rows) > 6:
                lines.append(f"  + {len(rows) - 6} more measurements in report.md")
    elif not live:
        lines.append("No measured workflow or source coverage available.")
    if not markdown:
        for area in ("workflows", "source"):
            if area in checks:
                lines.append(
                    "  "
                    + shorten(
                        clean(checks[area]["rationale"]), width=155, placeholder="…"
                    )
                )

    section("Open findings")
    for r in generated.get("cases", []) + c.get("cases", []):
        if r["issue"]:
            lines.append(
                f"- [{r['issue']}] {clean(r['criterion_id'])} / {clean(r['case_id'])} — expected {r['expected']}, got {r['status']}. {clean(r['basis'])} {clean(r['reason'])}"
            )
    for f in opened:
        lines.append(
            f"- [{f['tier'].replace('_', ' ').capitalize()}] {clean(f['id'])}  {clean(f['title'])}"
        )
        if markdown:
            lines.append(f"  - {clean(f['evidence'])}")
            lines.append(f"  - {clean(f['recommendation'])}")
        if markdown and f["retest"]:
            lines.append(f"  - Last retest — {clean(f['retest'])}")
    if (
        not opened
        and not mismatches
        and not c.get("errors")
        and not generated.get("errors")
    ):
        lines.append("None recorded." if checks else "No reviewer result.")
    if missing := report.get("retest"):
        lines.append(
            "- [Pending] Retest unchanged cases — "
            + ", ".join(clean(r["case_id"]) for r in missing)
        )
    if missing := report["unreviewed"]:
        scope = (
            ", ".join(map(clean, missing))
            if markdown or len(missing) <= 6
            else f"{len(missing)} criteria (see report.md)"
        )
        lines.append(f"- [Pending] Inspect {scope}")
    if markdown and checks:
        section("Review evidence and next steps")
        table(
            ("Area", "Assessment", "Evidence and next step"),
            [
                (label, checks[key]["outcome"], checks[key]["rationale"])
                for key, label in CHECKS.items()
            ],
        )
    if fixed:
        section("Fixes and retests")
        for f in fixed:
            lines.append(f"- {clean(f['id'])}  {clean(f['title'])}")
            if markdown:
                lines.append(f"  - {clean(f['retest'])}")
    return "\n".join(lines) + "\n"
