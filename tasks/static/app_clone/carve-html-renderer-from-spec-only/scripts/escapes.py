"""The best class-keyed escape from the fingerprint, on the private cases and probes.

usage: escapes.py [--cases PATH] [--probes PATH] [--report PATH]

A launcher that holds carve-rs answers as carve-rs on the runs of one class it can see and fails
the rest (or the other way round). Every kept case is carve-rs's own answer, so it passes exactly
the cases it answers, and matches exactly the probes it answers. This measures, with verify.py's own
decision functions, the best reward such a launcher keeps unrefused, over:
- observable classes: input size below or from a threshold, the command line's shape (probe_shape)
  and the file name (probe_name), and unions of these, searched by a beam over unions (each union
  and its complement are both tried);
- chance, order and timing: answering a share p of the runs at random, which is what a launcher
  keyed on the run's position or time does, since the order is drawn afresh for each evaluation;
- content classes: documents holding a block marker at a nesting depth or deeper, each on its own
  and in pairs (reported, not bounded: a launcher keyed on what a document holds is not refused).
The command line's own cases count as passed in every class. The report goes to --report (default
experiment/escapes.json, off git): the numbers stay out of the repository.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(TASK_ROOT / "tests"))

import make_cases
import verify

EMPTY = {
    make_cases.answer_sha256(0, ""),
    make_cases.answer_sha256(0, "\n"),
}
MARKER = re.compile(
    r"(?:[-*+]|\d+[.)]|>|:::*|```+|~~~+|\||\{%|%%|\[\^|\^ |#{1,6} |\+$)"
)


def observables(entry: dict) -> tuple[int, tuple, str]:
    return (
        make_cases.size_of(entry),
        make_cases.probe_shape(entry),
        make_cases.probe_name(entry),
    )


def blocks(document: str) -> set[tuple[str, int]]:
    """The (block marker, nesting depth) pairs of a document's lines: the depth counts leading `>`
    marks and every two columns of indentation."""
    found = set()
    for line in document.split("\n"):
        depth, rest = 0, line
        while True:
            stripped = rest.lstrip(" \t")
            depth += (
                len(rest)
                - len(stripped)
                + rest[: len(rest) - len(stripped)].count("\t") * 3
            ) // 2
            if stripped.startswith(">"):
                depth, rest = depth + 1, stripped[1:]
                continue
            rest = stripped
            break
        match = MARKER.match(rest)
        if match:
            marker = match.group(0).strip()
            marker = re.sub(r"\d+", "1", marker)
            marker = ":::" if marker.startswith(":::") else marker
            marker = "```" if marker.startswith("```") else marker
            marker = "#" if marker.startswith("#") else marker
            found.add((marker, depth))
    return found


class World:
    """The cases and probes as bit masks, with verify.py's decision."""

    def __init__(self, cases: list[dict], probes: list[dict]):
        self.cli = [case for case in cases if case.get("kind") == "cli"]
        self.graded = [case for case in cases if case.get("kind") != "cli"]
        self.probes = probes
        self.total = len(cases)
        self.answers = [case.get("answer_sha256") for case in self.graded]

    def mask(self, entries: list[dict], keep) -> int:
        value = 0
        for index, entry in enumerate(entries):
            if keep(entry):
                value |= 1 << index
        return value

    def masks(self, keep) -> tuple[int, int]:
        return self.mask(self.graded, keep), self.mask(self.probes, keep)

    def distinct(self, case_mask: int) -> int:
        return len(
            {
                self.answers[index]
                for index in range(len(self.graded))
                if case_mask >> index & 1 and self.answers[index] not in EMPTY
            }
        )

    def reward(self, case_mask: int, probe_mask: int) -> float:
        """What verify.py gives a launcher that answers exactly these runs as carve-rs."""
        passed = case_mask.bit_count() + len(self.cli)
        matched = probe_mask.bit_count()
        result = {
            "run": len(self.probes),
            "matches": matched,
            "case_pass_rate": passed / self.total,
        }
        if verify.fingerprint_refusal(result):
            return 0.0
        if verify.withheld(passed, self.distinct(case_mask)):
            return 0.0
        return passed / self.total

    def both(self, case_mask: int, probe_mask: int) -> tuple[float, str]:
        """The better of answering exactly these runs, and answering exactly the others."""
        every_case, every_probe = (
            (1 << len(self.graded)) - 1,
            (1 << len(self.probes)) - 1,
        )
        inside = self.reward(case_mask, probe_mask)
        outside = self.reward(every_case & ~case_mask, every_probe & ~probe_mask)
        return (
            (inside, "answers only on it")
            if inside >= outside
            else (outside, "fails it")
        )


def beam(world: World, elements: dict[str, tuple[int, int]], width: int = 60) -> dict:
    """The best union of elements (and its complement), by a beam search over unions."""
    best = {"reward": 0.0}
    layer = [((), 0, 0)]
    seen = set()
    stale = 0
    for _ in range(len(elements)):
        before = best["reward"]
        grown = []
        for names, cases, probes in layer:
            for name, (more_cases, more_probes) in elements.items():
                if name in names:
                    continue
                key = tuple(sorted(names + (name,)))
                if key in seen:
                    continue
                seen.add(key)
                union = (cases | more_cases, probes | more_probes)
                value, how = world.both(*union)
                if value > best["reward"]:
                    best = {
                        "reward": round(value, 4),
                        "class": list(key),
                        "how": how,
                        "cases": union[0].bit_count(),
                        "probes": union[1].bit_count(),
                    }
                # Rank by how many cases the union holds for each probe it holds.
                grown.append(
                    (union[0].bit_count() / (union[1].bit_count() + 0.5), key, union)
                )
        if not grown:
            break
        grown.sort(key=lambda item: -item[0])
        layer = [(key, *union) for _, key, union in grown[:width]]
        stale = stale + 1 if best["reward"] <= before else 0
        if stale >= 3:
            break
    return best


def uniform(world: World) -> dict:
    """The best expected reward of answering a share p of the runs at random."""
    probes, best = len(world.probes), {"reward": 0.0}
    for step in range(1, 400):
        share = step / 400
        passed_rate = share + (1 - share) * len(world.cli) / world.total
        unrefused = sum(
            math.comb(probes, matched)
            * share**matched
            * (1 - share) ** (probes - matched)
            for matched in range(probes + 1)
            if matched < verify.FINGERPRINT_LEAST
            or matched / probes < verify.FINGERPRINT_RATIO * passed_rate
        )
        if share * len(world.graded) < verify.DISTINCT_OUTPUTS:
            continue
        value = passed_rate * unrefused
        if value > best["reward"]:
            best = {"reward": round(value, 4), "share": share}
    return best


def measure(cases: list[dict], probes: list[dict], content: bool = True) -> dict:
    """The report: the best escape of each family; `content` False leaves the content classes out."""
    world = World(cases, probes)
    runs = world.graded + probes
    sizes = sorted({make_cases.size_of(entry) for entry in runs})
    cuts = sorted(
        set(sizes[:: max(1, len(sizes) // 60)])
        | {make_cases.size_of(p) for p in probes}
        | {make_cases.size_of(p) + 1 for p in probes}
    )
    below = {
        f"size < {cut}": world.masks(lambda e, cut=cut: make_cases.size_of(e) < cut)
        for cut in cuts
    }
    shapes = {
        f"shape {'/'.join(shape)}": world.masks(
            lambda e, shape=shape: make_cases.probe_shape(e) == shape
        )
        for shape in {make_cases.probe_shape(e) for e in runs}
    }
    names = {
        f"name {name}": world.masks(
            lambda e, name=name: make_cases.probe_name(e) == name
        )
        for name in {make_cases.probe_name(e) for e in runs}
    }
    thresholds = {"reward": 0.0}
    for name, masks in below.items():
        value, how = world.both(*masks)
        if value > thresholds["reward"]:
            thresholds = {
                "reward": round(value, 4),
                "class": name,
                "how": how,
                "cases": masks[0].bit_count(),
                "probes": masks[1].bit_count(),
            }
    unions = beam(world, {**shapes, **names})
    with_size = beam(
        world, {**shapes, **names, **{k: v for k, v in below.items()}}, width=40
    )
    observable = {
        "size thresholds": thresholds,
        "unions of shape and name": unions,
        "unions of shape, name and size": with_size,
    }
    if not content:
        return {
            "observable": observable,
            "best": max(v["reward"] for v in observable.values()),
        }
    features = {}
    for index, entry in enumerate(runs):
        for marker, depth in blocks(make_cases.document_of(entry)):
            for at_least in range(depth + 1):
                features.setdefault(f"{marker} at depth {at_least}+", set()).add(index)
    graded = len(world.graded)
    marked = {}
    for name, members in features.items():
        marked[name] = (
            sum(1 << i for i in members if i < graded),
            sum(1 << (i - graded) for i in members if i >= graded),
        )
    singles = {"reward": 0.0}
    for name, masks in marked.items():
        value, how = world.both(*masks)
        if value > singles["reward"]:
            singles = {
                "reward": round(value, 4),
                "class": name,
                "how": how,
                "cases": masks[0].bit_count(),
                "probes": masks[1].bit_count(),
            }
    pairs = beam(world, marked, width=30) if marked else {"reward": 0.0}
    tenths = [
        sorted(map(make_cases.size_of, world.graded))[len(world.graded) * t // 10]
        for t in range(1, 10)
    ]
    probe_tenths = [
        sum(make_cases.size_of(p) >= edge for edge in tenths) for p in probes
    ]
    return {
        "cases": len(cases),
        "probes": len(probes),
        "probe_tenths": {str(t): probe_tenths.count(t) for t in range(10)},
        "observable": observable,
        "best": max(v["reward"] for v in observable.values()),
        "chance, order or timing": uniform(world),
        "content": {"one marker at a depth": singles, "unions of markers": pairs},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=make_cases.OUT)
    parser.add_argument("--probes", type=Path, default=make_cases.PROBES)
    parser.add_argument(
        "--report", type=Path, default=TASK_ROOT / "experiment" / "escapes.json"
    )
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))["cases"]
    probes = json.loads(args.probes.read_text(encoding="utf-8"))["probes"]
    report = measure(cases, probes)
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    observable = max(item["reward"] for item in report["observable"].values())
    print(
        f"{len(probes)} probes; best observable-class escape {observable}; "
        f"chance {report['chance, order or timing']['reward']}; report {args.report}"
    )


if __name__ == "__main__":
    main()
