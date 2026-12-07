"""Figures for the paper from the JSON results.

    python experiments/figures.py
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

RESULTS = Path("experiments/results")
FIGURES = Path("report/figures")


def tabular() -> None:
    """Mean area per instance relative to the best tuned reference, with the seed range."""
    data = json.loads((RESULTS / "tabular.json").read_text())["results"]
    names = list(data)
    families = {"budget": lambda k: k.startswith("budget"), "best Retrace": lambda k: k.startswith("retrace"),
                "best RBIS": lambda k: k.startswith("rbis"), "Tree-backup": lambda k: k.startswith("tree")}
    fig, ax = plt.subplots(figsize=(7, 3.2))
    width = 0.2
    for j, (label, match) in enumerate(families.items()):
        means, lows, highs = [], [], []
        for name in names:
            options = {k: np.asarray(v["area"]) for k, v in data[name].items() if match(k)}
            best = min(options, key=lambda k: options[k].mean())
            ref = min(np.mean(v["area"]) for k, v in data[name].items() if not k.startswith("budget"))
            a = options[best] / ref
            means.append(a.mean()), lows.append(a.mean() - a.min()), highs.append(a.max() - a.mean())
        ax.bar(np.arange(len(names)) + (j - 1.5) * width, means, width, yerr=[lows, highs], label=label, capsize=2)
    ax.axhline(1.0, color="k", lw=0.8)
    ax.set_xticks(np.arange(len(names)), [n.replace("-", "\n", 1) for n in names], fontsize=7)
    ax.set_ylabel("area / best reference area")
    ax.set_yscale("log")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(FIGURES / "tabular.png", dpi=150)


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    tabular()


if __name__ == "__main__":
    main()
