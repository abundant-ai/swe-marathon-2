"""Build report/results.json, the figures, and report/tables.md from the experiment records.

    python experiments/make_report.py      # from /app
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

APP = Path(__file__).resolve().parents[1]
OUT = APP / "experiments" / "out"
REPORT = APP / "report"


def load(name: str) -> list[dict]:
    path = OUT / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def by_instance(records: list[dict]) -> dict[tuple[str, str], list[dict]]:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in records:
        groups[(r["agent"], r["instance"])].append(r)
    return groups


def summary(rows: list[dict]) -> dict:
    values = [r["normalized_return"] for r in rows]
    return {"median": statistics.median(values), "min": min(values), "max": max(values), "seeds": len(values),
            "solved": statistics.median(values) >= 0.9,
            "half_width": max(r.get("ci_half_width", 0.0) for r in rows),
            "train_seconds": statistics.median(r["train_seconds"] for r in rows),
            "peak_rss_mb": max(r.get("peak_rss_mb", 0.0) for r in rows),
            "memory_length": rows[0]["memory_length"], "credit_length": rows[0]["credit_length"],
            "failures": sorted({r["failure"] for r in rows if "failure" in r}),
            "accuracy": statistics.median(r["decision_accuracy"] for r in rows),
            "value_gap": statistics.median(r["value_gap"] for r in rows), "exact_gap": rows[0]["exact_gap"]}


def main() -> int:
    records, ablation, contrast = load("map.jsonl"), load("ablation.jsonl"), load("contrast.jsonl")
    REPORT.mkdir(exist_ok=True)
    (REPORT / "figures").mkdir(exist_ok=True)
    (REPORT / "results.json").write_text(json.dumps({"records": records + ablation + contrast}, indent=1) + "\n")
    table = {k[1]: summary(v) for k, v in by_instance(records).items()}

    families = sorted({name.split("/")[0] for name in table})
    fig, ax = plt.subplots(figsize=(6.5, 4.5))
    markers = dict(zip(families, "osD^v"))
    for name, s in table.items():
        ax.scatter(s["memory_length"], s["credit_length"], c=[s["median"]], cmap="viridis", vmin=0, vmax=1,
                   marker=markers[name.split("/")[0]], s=70, edgecolors="k")
    for fam in families:
        ax.scatter([], [], marker=markers[fam], c="w", edgecolors="k", label=fam)
    ax.set(xscale="log", yscale="log", xlabel="memory length", ylabel="credit-assignment length",
           title="delay_agent: median normalized return over 3 seeds")
    ax.legend(fontsize=7, loc="lower right")
    fig.colorbar(ax.collections[0], ax=ax, label="median normalized return")
    fig.tight_layout()
    fig.savefig(REPORT / "figures" / "success_map.png", dpi=120)

    fig, ax = plt.subplots(figsize=(6.5, 4))
    for fam in families:
        pts = sorted((s["credit_length"], s["median"]) for n, s in table.items() if n.startswith(fam + "/"))
        ax.plot([p[0] for p in pts], [p[1] for p in pts], marker=markers[fam], label=fam)
    ax.axhline(0.9, color="grey", ls="--", lw=0.8)
    ax.set(xscale="log", xlabel="credit-assignment length", ylabel="median normalized return", ylim=(-0.5, 1.1))
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(REPORT / "figures" / "return_vs_credit.png", dpi=120)

    ab = by_instance(ablation)
    variants = sorted({a for a, _ in ab}, key=lambda a: (a != "delay_agent", a))
    instances = sorted({i for _, i in ab})
    fig, ax = plt.subplots(figsize=(7, 3.8))
    width = 0.8 / max(len(variants), 1)
    for k, variant in enumerate(variants):
        ys = [summary(ab[(variant, i)])["median"] if (variant, i) in ab else float("nan") for i in instances]
        ax.bar([x + k * width for x in range(len(instances))], ys, width, label=variant)
    ax.set_xticks([x + 0.4 - width / 2 for x in range(len(instances))], [i.replace("/", "/\n") for i in instances],
                  fontsize=7)
    ax.set(ylabel="median normalized return", ylim=(-0.6, 1.1))
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(REPORT / "figures" / "ablations.png", dpi=120)

    lines = ["| instance | memory | credit | median NR (min-max) | 95% half-width | accuracy | value gap / exact "
             "| train s | peak MB | failure |", "|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in sorted(table.items(), key=lambda kv: (kv[0].split("/")[0], kv[1]["credit_length"])):
        lines.append(f"| {name} | {s['memory_length']} | {s['credit_length']} | {s['median']:.3f} "
                     f"({s['min']:.3f}-{s['max']:.3f}) | {s['half_width']:.3f} | {s['accuracy']:.3f} | "
                     f"{s['value_gap']:.2f} / {s['exact_gap']:.2f} | {s['train_seconds']:.0f} | "
                     f"{s['peak_rss_mb']:.0f} | {', '.join(s['failures']) or '-'} |")
    lines += ["", "| variant | instance | median NR | seeds |", "|---|---|---|---|"]
    for (variant, inst), rows in sorted(ab.items()):
        lines.append(f"| {variant} | {inst} | {summary(rows)['median']:.3f} | {len(rows)} |")
    lines += ["", "| agent | instance | NR (seed 0) | train s |", "|---|---|---|---|"]
    ours = {r["instance"]: r for r in records if r["seed"] == 0}
    for r in sorted(contrast, key=lambda r: (r["instance"], r["agent"])):
        lines.append(f"| {r['agent']} | {r['instance']} | {r['normalized_return']:.3f} | {r['train_seconds']:.0f} |")
    for name in sorted({r["instance"] for r in contrast}):
        if name in ours:
            lines.append(f"| delay_agent | {name} | {ours[name]['normalized_return']:.3f} | "
                         f"{ours[name]['train_seconds']:.0f} |")
    (REPORT / "tables.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
