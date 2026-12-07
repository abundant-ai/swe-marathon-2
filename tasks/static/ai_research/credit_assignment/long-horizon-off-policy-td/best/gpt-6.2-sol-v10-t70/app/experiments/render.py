"""Render compact tuning tables and dependency-free SVG figures from held-out runs."""

import argparse
import csv
import gzip
import json
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

from experiments.run import LEARNER_REVISION, criterion
from experiments.suite import cases, grid


BLUE = "#126b88"
ORANGE = "#b74926"
COLORS = {"EBD": BLUE, "selected reference": ORANGE, "Q(λ)": "#7b79a3", "no-pool": "#419658",
          "no-denoise": ORANGE, "no-impute": "#ab7e20", "one-sweep": "#7b59a3", "no-strata": "#85475c",
          "feedback": "#b74926", "tail threshold": "#6d7d48"}


def array(rows, field="metric"):
    return np.asarray([row[field] for row in rows], dtype=float)


def mean_se(values):
    return float(np.mean(values)), float(np.std(values, ddof=1) / np.sqrt(len(values))) if len(values) > 1 else 0.0


def compact(value):
    if value is None or not np.isfinite(value):
        return ""
    return f"{value:.6g}"


def records(data):
    """Per case, summarize the held-out curves without averaging away failures."""
    baseline = data["compared"].get(data["champion"], [])
    ref = array(baseline) if baseline and not any(row["diverged"] for row in baseline) else None
    ebd = array(data["compared"]["EBD"])
    features = data["features"]
    family = data["family"]
    stable = np.isfinite(ebd).all()
    evaluating = data["mode"] == "evaluation"
    primary = lambda curve: curve.mean(axis=1) if evaluating else curve[:, -1]
    ebd_mean, ebd_se = mean_se(primary(ebd)) if stable else (None, None)
    ref_mean, ref_se = mean_se(primary(ref)) if ref is not None else (None, None)
    check = ""
    if family == "counterexample" and ref is not None:
        check = str(bool(stable and np.all(ebd[:, -5:] <= 2 * ref[:, -5:].max(axis=0) + 0.001)))
    if evaluating and features == "one_hot" and data["budget"] == 200000:
        check = str(bool(stable and np.max(ebd[:, -5:]) < 0.01))
    if not evaluating:
        check = str(bool(stable and (ebd_mean >= 0.99 or (ref_mean is not None and ebd_mean + 0.01 >= ref_mean))))
    row = dict(case=data["name"], features=features, d=data["dimension"], budget=data["budget"],
               state_actions=data["state_actions"], champion=data["champion"] or "none",
               ebd=compact(ebd_mean), ebd_se=compact(ebd_se), reference=compact(ref_mean),
               reference_se=compact(ref_se), ebd_worst_tail=compact(np.max(ebd[:, -5:])) if stable else "",
               ref_worst_tail=compact(np.max(ref[:, -5:])) if ref is not None else "",
               goal=check, engine=data.get("reference_engine", "native"))
    return row


def tabulate(data, root):
    root.mkdir(parents=True, exist_ok=True)
    schedule = cases()
    with (root / "cases.tsv").open("w", encoding="utf-8") as stream:
        rows = [records(item) for item in data.values()]
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    with (root / "selection.tsv").open("w", encoding="utf-8") as selections, gzip.open(root / "methods.tsv.gz",
            "wt", encoding="utf-8") as methods:
        selected = csv.writer(selections, delimiter="\t")
        scores = csv.writer(methods, delimiter="\t")
        selected.writerow(("case", "reference", "grid_index", "selection", "status"))
        scores.writerow(("case", "method", "mean_score", "se", "mean_final", "peak_theta", "failed"))
        for name, item in data.items():
            case = schedule[name]
            settings = grid(case.instance)
            for method in settings:
                if method not in item["chosen"]:
                    status = "dimension" if method in item["ineligible"] else "no-stable-selection"
                    selected.writerow((name, method, "", "", status))
            for method, config in item["chosen"].items():
                native = "lstd" if method == "lstd_criterion" else method
                outcome = next(row for row in item["selection"][native] if row["setting"] == config)
                selected.writerow((name, method, settings[native].index(config), compact(criterion(case, outcome)), "ok"))
            for method, rows in item["compared"].items():
                failed = sum(row["diverged"] for row in rows)
                peaks = [row["peak_theta"] for row in rows]
                peak = "inf" if None in peaks else compact(max(peaks))
                if failed:
                    scores.writerow((name, method, "", "", "", peak, failed))
                    continue
                curves = array(rows)
                mean, se = mean_se(curves.mean(axis=1) if item["mode"] == "evaluation" else curves[:, -1])
                scores.writerow((name, method, compact(mean), compact(se), compact(curves[:, -1].mean()), peak, failed))


def series(item, kind):
    yield "EBD", item["compared"]["EBD"]
    if kind == "ablation":
        for name in ("no-pool", "no-denoise", "no-impute", "no-strata", "one-sweep", "feedback"):
            if name in item["compared"]:
                yield name, item["compared"][name]
    else:
        chosen = item["champion"]
        if chosen is not None:
            yield "selected reference", item["compared"][chosen]
        if chosen != "q_lambda" and "q_lambda" in item["compared"]:
            yield "Q(λ)", item["compared"]["q_lambda"]


def path(points):
    return " ".join(f"{xx:.1f},{yy:.1f}" for xx, yy in points)


def draw_panel(parts, item, left, top, width, height, kind):
    axis_left, axis_top = left + 48, top + 34
    axis_width, axis_height = width - 64, height - 70
    curves = list(series(item, kind))
    available = [rows for _, rows in curves if not any(run["diverged"] for run in rows)]
    data_max = max((np.max(array(rows, "steps")) for rows in available), default=item["budget"])
    steps_max = max(data_max, item["budget"])
    control = kind == "control"
    ymin, ymax = (-0.2, 1.05) if control else (-5.0, 0.5)
    major_ticks = (0, .5, 1) if control else (-5, -3, -1, 0)

    def place(values):
        normalized = np.asarray(values) if control else np.log10(np.maximum(1e-5, values))
        return axis_top + axis_height * (ymax - np.clip(normalized, ymin, ymax)) / (ymax - ymin)

    def step_pos(values):
        return axis_left + axis_width * np.asarray(values) / steps_max

    parts.append(f'<text x="{left + 10}" y="{top + 14}" class="label">{escape(item["name"])}</text>')
    app = item["champion"] or "no reference selected"
    tie = f"selection: {app}" if kind != "ablation" else "one mechanism removed per curve"
    parts.append(f'<text x="{left + 10}" y="{top + 27}" class="sub">{escape(tie)}</text>')
    for tick in major_ticks:
        yy = float(place(tick if control else 10.0**tick))
        text = f"{tick:g}" if control else f"1e{tick}" if tick else "1"
        parts.append(f'<path d="M {axis_left} {yy:.1f} h {axis_width}" class="grid"/>'
                     f'<text x="{axis_left - 5}" y="{yy + 3:.1f}" text-anchor="end" class="tick">{text}</text>')
    parts.append(f'<path d="M {axis_left} {axis_top} v {axis_height} h {axis_width}" class="axis"/>')
    for mark in (0, item["budget"] // 2, item["budget"]):
        xx = step_pos(mark)
        parts.append(f'<text x="{xx:.1f}" y="{axis_top + axis_height + 16}" text-anchor="middle" '
                     f'class="tick">{mark / 1000:g}k</text>')

    for name, rows in reversed(curves):
        values = array(rows)
        if not np.all(np.isfinite(values)):
            continue
        color = COLORS[name]
        mean = values.mean(axis=0)
        stderr = values.std(axis=0, ddof=1) / np.sqrt(values.shape[0]) if values.shape[0] > 1 else np.zeros_like(mean)
        xx = step_pos(array(rows, "steps").mean(axis=0))
        if name in ("EBD", "selected reference"):
            polygon = list(zip(xx, place(mean + stderr))) + list(zip(xx[::-1], place((mean - stderr)[::-1])))
            parts.append(f'<polygon points="{path(polygon)}" fill="{color}" opacity="0.13"/>')
        parts.append(f'<polyline points="{path(zip(xx, place(mean)))}" fill="none" stroke="{color}" '
                     f'stroke-width="{2.3 if name == "EBD" else 1.7}"/>')
        if kind == "counter" and name == "selected reference":
            cutoff = 2 * values[:, -5:].max(axis=0) + 0.001
            parts.append(f'<polyline points="{path(zip(xx[-5:], place(cutoff)))}" fill="none" '
                         f'stroke="{COLORS["tail threshold"]}" stroke-dasharray="4 2"/>')
    if len(available) < len(curves):
        absent = [name for name, rows in curves if not np.isfinite(array(rows)).all()]
        if absent:
            parts.append(f'<text x="{axis_left}" y="{top + height - 3}" class="sub">'
                         f'{escape(", ".join(absent))} omitted: failed seed</text>')


def figure(output, title, caption, requested, data, kind):
    shown = [data[name] for name in requested if name in data]
    if not shown:
        return
    width, panel_width, panel_height = 906, 296, 206
    height = 86 + panel_height * ((len(shown) + 2) // 3)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
             f'<title>{escape(title)}</title>',
             '<style>text{font-family:system-ui,sans-serif;fill:#223142}.h{font-weight:700;font-size:21px}'
             '.label{font-weight:700;font-size:13px}.sub{font-size:10px;fill:#526473}.tick{font-size:10px}'
             '.grid{stroke:#dbe4e9;stroke-width:1}.axis{stroke:#91a4b1;fill:none}</style>',
             f'<rect width="{width}" height="{height}" fill="#fcfdfe"/>',
             f'<text x="16" y="29" class="h">{escape(title)}</text>',
             f'<text x="16" y="46" class="sub">{escape(caption)}</text>']
    offset = 16
    labels = ("EBD", "no-pool", "no-denoise", "no-impute", "no-strata", "one-sweep") if kind == "ablation" else (
        "EBD", "selected reference", "Q(λ)")
    if kind == "counter":
        labels += ("tail threshold",)
    elif kind == "ablation":
        labels += ("feedback",)
    for label in labels:
        parts.append(f'<path d="M {offset} 63 h 20" stroke="{COLORS[label]}" stroke-width="2.3"/>'
                     f'<text x="{offset + 25}" y="67" class="sub">{escape(label)}</text>')
        offset += len(label) * 6 + 45
    for position, item in enumerate(shown):
        draw_panel(parts, item, 8 + position % 3 * panel_width, 76 + position // 3 * panel_height,
                   panel_width, panel_height, kind)
    parts.append("</svg>\n")
    output.write_text("\n".join(parts), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=Path("experiments/runs"))
    parser.add_argument("--tables", type=Path, default=Path("experiments/results"))
    parser.add_argument("--figures", type=Path, default=Path("report/figures"))
    args = parser.parse_args()
    data = {}
    for path in sorted(args.runs.glob("*.json.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            item = json.load(stream)
        if item.get("learner_revision") != LEARNER_REVISION:
            raise ValueError(f"{path} needs --refresh-ebd")
        data[item["name"]] = item
    if not data:
        parser.error("no runs to render")
    tabulate(data, args.tables)
    args.figures.mkdir(parents=True, exist_ok=True)
    captions = "Excess error vs actual environment steps; log scale floored at 1e−5. Shading: ±1 SE."
    for filename, title, names, kind in (
        ("tabular", "Tabular evaluation", ("key50", "key150", "umbrella50", "chain50", "chain60", "random200", "random5000"), "eval"),
        ("linear", "Linear-feature evaluation", ("key-tile", "key-alias", "key-random", "umbrella-tile", "umbrella-alias",
                                                  "umbrella-random", "chain-tile", "chain-alias", "chain-random",
                                                  "random-tile", "random-alias", "random-random"), "eval"),
        ("counterexamples", "Off-policy counterexamples and stress tests", ("baird", "baird-small-scale", "two-state", "two-state-rare",
            "kolter", "ce0", "ce11", "ce25", "ce-alias"), "counter"),
        ("axes", "Controlled degradation in key-door", tuple(f"axis-{axis}" for axis in ("base", "delay", "off", "noise", "alias", "joint")), "eval"),
        ("control", "Greedy return in control", tuple(name for name, item in data.items() if item["mode"] == "control"), "control"),
        ("ablations", "Ablations of the episode-model learner", ("key50", "key-tile", "umbrella50", "axis-noise", "axis-joint", "two-state"), "ablation"),
    ):
        caption = "Exact scaled return vs actual environment steps. Uniform = 0, optimal = 1. Shading: ±1 SE." if kind == "control" else captions
        figure(args.figures / f"{filename}.svg", title, caption, names, data, kind)


if __name__ == "__main__":
    main()
