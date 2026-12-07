"""Generate readable held-out tables and small dependency-free SVG learning curves."""

from __future__ import annotations

import argparse
import csv
import gzip
from html import escape
import json
from pathlib import Path

import numpy as np

from experiments.cases import cases

COLORS = {"resolvent": "#151a26", "q_lambda": "#a65321", "tree_backup": "#3c8e1c",
          "retrace": "#0679b8", "truncated_is": "#e07862", "rbis": "#8574a6", "gq": "#a2278f",
          "emphatic": "#18957d", "lstd": "#725277", "target_network": "#b58e12"}
FLOOR = 1e-6


def load(directory: Path) -> list[dict]:
    records = []
    for case in cases():
        filename = directory / f"{case.mode}-{case.key}.json.gz"
        if filename.is_file():
            with gzip.open(filename, "rt", encoding="utf-8") as handle:
                records.append(json.load(handle))
    return records


def stats(run_list: list[dict], summary: str) -> tuple[float, float] | None:
    if not run_list or any(run["failure"] for run in run_list):
        return None
    curves = np.asarray([run["metrics"] for run in run_list])
    values = curves.mean(axis=1) if summary == "mean" else curves[:, -1]
    return float(values.mean()), float(values.std(ddof=1) / np.sqrt(len(values))) if len(values) > 1 else 0.0


def display_number(value: float | None) -> str:
    if value is None:
        return "—"
    if 0 < abs(value) < 1e-3:
        return f"{value:.2e}"
    return f"{value:.4f}"


def display_stats(value: tuple[float, float] | None) -> str:
    return "failed" if value is None else f"{display_number(value[0])} ± {display_number(value[1])}"


def reference_row(record: dict) -> tuple[str, list[dict]]:
    name = record.get("best", "none")
    return name, record["runs"].get(name, [])


def selection_table(records: list[dict], directory: Path) -> None:
    with (directory / "selection.csv").open("w", encoding="utf-8", newline="") as handle:
        table = csv.writer(handle)
        table.writerow(["run", "reference", "grid_index", "default_screen", "full_selection"])
        for record in records:
            run_id = f"{record['mode'][0]}:{record['case']}"
            for name in COLORS:
                if name == "resolvent":
                    continue
                picked = record["settings"].get(name)
                if picked is None:
                    table.writerow([run_id, name, "inapplicable"])
                    continue
                screen = record["screen"][name]
                default_score = next(entry["score"] for entry in screen if entry["default"])
                grid_index = next(pos for pos, entry in enumerate(screen) if entry["params"] == picked["params"])
                table.writerow([run_id, name, grid_index,
                                f"{default_score:.5g}" if default_score is not None else "failed",
                                f"{picked['score']:.5g}" if picked["score"] is not None else "failed"])


def write_summary(records: list[dict], directory: Path) -> None:
    lines = ["# Held-out results", "", "Values are mean ± seed standard error; full curves in the archives.",
             "", "## Task-family evaluation", "",
             "| Case | Feature | Budget | OMR mean | Selected ref | Ref mean | Ref / OMR | OMR final | OMR worst last five |",
             "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |"]
    counters, controls, ablations = [], [], []
    wins = eight = tasks = 0
    for record in records:
        method, comparison = reference_row(record)
        model = record["runs"]["resolvent"]
        ours = stats(model, "mean")
        their = stats(comparison, "mean")
        variants = ("raw_rewards", "one_backup", "projected_feedback")
        if any(name in record["runs"] for name in variants):
            ablations.append([record["case"], display_stats(ours), *[
                display_stats(stats(record["runs"][name], "mean")) if name in record["runs"] else "—"
                for name in variants]])
        if record["mode"] == "control":
            ours = stats(model, "last")
            their = stats(comparison, "last")
            controls.append([record["case"], record["feature"], method, display_stats(ours), display_stats(their),
                             "yes" if ours and ours[0] >= 0.99 else "no",
                             "yes" if ours and their and ours[0] >= their[0] - 0.01 else "no"])
            continue
        tail = np.array([run["metrics"][-5:] for run in model]) if ours else None
        worst = None if tail is None else float(tail.max())
        if record["family"] == "counterexample":
            ref_tail = np.array([run["metrics"][-5:] for run in comparison]) if their else None
            margin = None if tail is None or ref_tail is None else float(np.max(tail.max(0) - 2 * ref_tail.max(0) - 0.001))
            counters.append([record["case"], method, display_stats(stats(model, "last")),
                             display_stats(stats(comparison, "last")), display_number(worst),
                             display_number(None if ref_tail is None else float(ref_tail.max())),
                             display_number(max(run["peak_norm"] or 0 for run in model)),
                             display_number(max((run["peak_norm"] or 0 for run in comparison), default=0)),
                             display_number(margin)])
            continue
        tasks += 1
        ratio = None
        if ours is not None and their is not None:
            if ours[0] < their[0]:
                wins += 1
                eight += int(ours[0] <= max(1e-9, their[0] / 8))
            if ours[0] > 1e-12:
                ratio = their[0] / ours[0]
        row = [record["case"], record["feature"], str(record["budget"]), display_stats(ours),
               method, display_stats(their), "—" if ratio is None else f"{ratio:.3g}×",
               display_stats(stats(model, "last")), display_number(worst)]
        lines.append("| " + " | ".join(row) + " |")
    lines += ["", f"OMR is strictly faster on **{wins}/{tasks}** tasks; **{eight}** wins achieve at least 8× or zero at numerical tolerance."]

    def add_block(title, headings, rows):
        lines.extend(["", title, "", "| " + " | ".join(headings) + " |",
                      "| " + " | ".join("---" for _ in headings) + " |"])
        lines.extend("| " + " | ".join(row) + " |" for row in rows)

    add_block("## Counterexamples", ["Case", "Selected ref", "OMR final", "Ref final", "OMR worst tail",
              "Ref worst tail", "OMR peak ∥θ∥", "Ref peak ∥θ∥", "Worst pointwise margin (≤0 passes)"], counters)
    add_block("## Control", ["Case", "Feature", "Selected ref", "OMR scaled final", "Ref scaled final",
              "Optimal ±0.01?", "Reaches ref ±0.01?"], controls)
    add_block("## Ablations (mean excess error)", ["Case", "OMR", "Raw rewards", "One warm sweep",
              "Projected feedback"], ablations)
    lines += ["", "## Held-out failures", "", "Curves requiring finite results on all seeds omit the following failures:"]
    for record in records:
        failures = [f"{name} ({sum(run['failure'] is not None for run in runs)}/{len(runs)})"
                    for name, runs in record["runs"].items() if any(run["failure"] for run in runs)]
        if failures:
            lines.append(f"- {record['mode']}/{record['case']}: " + ", ".join(failures))
    (directory / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def curves(record: dict) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    series = {}
    for name, runs in record["runs"].items():
        if name not in COLORS or any(run["failure"] for run in runs):
            continue
        x_values = np.mean([run["steps"] for run in runs], axis=0) / 1000
        y_values = np.array([run["metrics"] for run in runs])
        error = y_values.std(0, ddof=1) / np.sqrt(len(runs)) if len(runs) > 1 else np.zeros(20)
        series[name] = (x_values, y_values.mean(0), error)
    return series


def svg_panel(record: dict, x0: int, y0: int) -> str:
    series = curves(record)
    control = record["mode"] == "control"
    if not series:
        return (f'<g transform="translate({x0} {y0})"><text x="8" y="17">'
                f'{escape(record["case"])}: every run failed</text></g>')
    minimum = min(0.0, *(float(item[1].min()) for item in series.values())) if control else -6
    maximum = max(1.0, *(float(item[1].max()) for item in series.values()))
    if not control:
        maximum = max(0, np.ceil(np.log10(maximum)))
    xmax = max(float(item[0].max()) for item in series.values())
    xplot, yplot, width, height = 47, 33, 285, 139

    def px(step):
        return xplot + step / xmax * width

    def py(metric):
        return yplot + (maximum - metric) / (maximum - minimum) * height

    def render(steps, metrics):
        if not control:
            metrics = np.log10(np.maximum(FLOOR, metrics))
        pixels = zip(px(steps), py(np.clip(metrics, minimum, maximum)))
        return " ".join(f"{pixel_x:.0f},{pixel_y:.0f}" for pixel_x, pixel_y in pixels)

    label = escape(f"{record['case']} · {record['feature']} · {record['budget']//1000}k")
    parts = [f'<g transform="translate({x0} {y0})"><text class="panel" x="8" y="17">{label}</text>']
    for tick in np.linspace(minimum, maximum, 4):
        position = py(tick)
        tag = f"{tick:.2g}" if control else f"1e{tick:g}"
        parts.append(f'<path class="grid" d="M{xplot} {position:.0f}h{width}"/>'
                     f'<text x="{xplot-4}" y="{position+3:.0f}" text-anchor="end">{tag}</text>')
    for tick in (0, xmax / 2, xmax):
        parts.append(f'<text x="{px(tick):.0f}" y="{yplot+height+15}" text-anchor="middle">{tick:.0f}</text>')
    best = record.get("best")
    for name in (best, "resolvent"):
        if name in series:
            steps, mean, se = series[name]
            area = render(steps, mean + se) + " " + render(steps[::-1], (mean - se)[::-1])
            parts.append(f'<polygon points="{area}" fill="{COLORS[name]}" opacity=".13"/>')
    for name in [*filter(lambda method: method != "resolvent", series), "resolvent"]:
        if name not in series:
            continue
        steps, mean, _ = series[name]
        weight = 2.2 if name == "resolvent" else 1.7 if name == best else 0.9
        parts.append(f'<polyline points="{render(steps, mean)}" fill="none" stroke="{COLORS[name]}" '
                     f'stroke-width="{weight:g}"/>')
    parts.append(f'<text x="{xplot}" y="{yplot+height+31}">selected: {escape(best or "none")}</text></g>')
    return "\n".join(parts)


def write_figure(records: list[dict], output: Path, label: str, control: bool) -> None:
    if not records:
        return
    width = 1080
    height = 81 + ((len(records) + 2) // 3) * 215
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
           '<style>text{font:11px sans-serif;fill:#202839}.title{font:bold 17px sans-serif}.panel{font:bold 12px sans-serif}'
           '.grid{stroke:#dfe4ed;fill:none}</style>', '<rect width="100%" height="100%" fill="white"/>',
           f'<text class="title" x="14" y="23">{escape(label)}</text>']
    axis = "Scaled policy return" if control else "Excess error (log scale, floor 1e-6)"
    svg.append(f'<text x="14" y="41">{axis} vs observed environment steps (thousands); '
               'seed means, ±1 SE ribbons for OMR and the selected reference</text>')
    for position, (name, color) in enumerate(COLORS.items()):
        legend_x = 14 + 105 * position
        svg.append(f'<path d="M{legend_x} 60h13" stroke="{color}" stroke-width="2"/>'
                   f'<text x="{legend_x+16}" y="64">{"OMR" if name == "resolvent" else name}</text>')
    for position, record in enumerate(records):
        svg.append(svg_panel(record, (position % 3) * 360, 74 + (position // 3) * 215))
    svg.append("</svg>")
    output.write_text("\n".join(svg), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("experiments/results"))
    parser.add_argument("--figures", type=Path, default=Path("report/figures"))
    options = parser.parse_args()
    options.figures.mkdir(parents=True, exist_ok=True)
    records = load(options.data)
    if not records:
        raise SystemExit("No recorded comparisons found")
    selection_table(records, options.data)
    write_summary(records, options.data)
    for family in ("key_door", "umbrella", "discount_chain", "sparse_random", "counterexample"):
        subset = [record for record in records if record["mode"] == "evaluation" and record["family"] == family]
        write_figure(subset, options.figures / f"{family}.svg", family.replace("_", " ").title(), False)
    subset = [record for record in records if record["mode"] == "control"]
    write_figure(subset, options.figures / "control.svg", "Greedy Control", True)


if __name__ == "__main__":
    main()
