"""Write the plan of a full sweep: fonts, candidates, relinked drivers, missing builds, every driver of every build,
repeated base runs, and the classification into the private selection (development tooling).

usage: plan_sweep.py PLAN_OUT --tag TAG [--seed N] [--per-unit N] [--interleave] [--check-against OLD_TAG REF]
       plan_sweep.py forward-33 TREE   (inside the pipeline image: the code half of unit 33, applied forward)
       plan_sweep.py compare-candidates OLD_META NEW_META   (host: NEW keeps every OLD candidate, ids included)
       plan_sweep.py compare-selections REF NEW --redrawn UNIT...   (host: only the named units' cases moved)
       plan_sweep.py check-selection SELECTION CUT   (host: 53 units, 36 changed cases each, every named stratum)

Builds that already exist under CACHE/work/out/hb are reused (relinked); the missing releases, the regenerated base,
unit 33's forward build (fwd-33), reverts, partial reverts (PARTIALS) and mutants (MUTANTS: W and the
verification-gap companions) are built. The probes that hb_build.sh and relink.sh do not compile (EXTRA_PROBES) are
compiled for every build before the runs. Candidates go to a fresh /work/cand-TAG and outputs to a fresh
/work/runs-TAG, so no sweep overwrites another.

--interleave runs each build's drivers right after it and then removes it, so one build at a time holds Docker's
disk. --check-against OLD_TAG REF adds the checks of a re-sweep: the fonts build twice to the same bytes; the
candidates keep every candidate of cand-OLD_TAG with its id (classify.label() for the labels fix round 3 split);
the selection's every changed case and dual of a unit outside REDRAWN, and its broad cases, are REF's.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

PIPE = Path(__file__).resolve().parent
TASK = PIPE.parent.parent
CACHE = Path.home() / "Documents/github/Abundant/lib-tasks-cache/harfbuzz-forward-port"
WORK = CACHE / "work"
HOST_PY = str(Path.home() / "Documents/github/Abundant/swe-marathon-2/.venv/bin/python")
NO_REVERT = {"33", "47a"}  # 33 is added forward (regen-14.3.0); 47a is cut
# Partial reverts (classify.PARTIALS): build rk-<name> is the release with only CACHE/work/patches-lib/<name>/
# reverted. 25a-hist: 15.1.0 without 90417543f (CoreText's kerx format 1 history), so that classify.py can leave out
# the 25a cases that depend on it.
PARTIALS = {"25a-hist": "15.1.0"}
# Mutants, all on 15.2.0: W widens every conditional note (scripts/pipeline/mutants/W); V takes every tier-C unit out
# (patches-lib/ALLV), R_unbuilt every F4 and F5 unit (ALLRu); W_literal is W without QA pass 17's non-literal
# widenings (patches-lib/LITW). assemble_reverts.py writes ALLV and ALLRu; notes/DESIGN.md section 10.
MUTANTS = {"mut-W": "W", "mut-V": "ALLV", "mut-Ru": "ALLRu", "mut-Wlit": "LITW"}
RELEASE_BUILDS = {
    "rel-14.3.0": {"release": "14.3.0"},
    "rel-15.0.0": {"release": "15.0.0"},
    "rel-15.1.0": {"release": "15.1.0"},
    "rel-15.2.0": {"release": "15.2.0"},
    "rel-15.2.0-nofma": {
        "release": "15.2.0",
        "meson_extra": "-Dc_args=-ffp-contract=off -Dcpp_args=-ffp-contract=off",
    },
}
# Unit 33 is added forward (classify.ADDERS). fwd-33 is 14.3.0 with its Unicode tables regenerated from the shipped
# Unicode 18 files (regen_unicode.sh, as for regen-14.3.0) plus the code half of bf93d8671: the cases that route
# Jurchen, Proto-Cuneiform and Seal through USE (hb-ot-shaper.hh) and give Jurchen and Seal the ideographic baseline
# (hb-ot-layout.cc). Both hunks apply to 14.3.0 as they are.
FWD33_PATCH = Path("/work/patches-lib/33/001-bf93d8671.patch")
FWD33_FILES = ("src/hb-ot-layout.cc", "src/hb-ot-shaper.hh")
# Probes that hb_build.sh and relink.sh do not list; compiled here, with their commands, for every build (none now:
# hbapi33 joined their lists).
EXTRA_PROBES: tuple[str, ...] = ()
# Units whose candidates a re-sweep adds after the earlier ones (cases.py LATE_UNITS) and whose draw it changes:
# fix round 3 adds unit 23's format 1 and format 4 strata (gen_f4.gen_23_late).
REDRAWN = {"23"}


def forward_33(tree: Path) -> None:
    """Apply the code hunks of bf93d8671 (FWD33_FILES) forward to TREE."""
    parts = re.split(r"(?m)^(?=diff --git )", FWD33_PATCH.read_text())
    keep = [
        p for p in parts if any(p.startswith(f"diff --git a/{f} ") for f in FWD33_FILES)
    ]
    if len(keep) != len(FWD33_FILES):
        sys.exit(
            f"forward-33: {FWD33_PATCH} does not hold one section for each of {FWD33_FILES}"
        )
    subprocess.run(
        ["patch", "-p1", "--forward", "-s", "--no-backup-if-mismatch", "-d", str(tree)],
        input="".join(keep),
        text=True,
        check=True,
    )


def candidate_key(c: dict) -> tuple:
    return (
        c["id"],
        c["unit"],
        c.get("drv", "shape"),
        c["font"],
        c["idx"],
        c["opts"],
        tuple(c["text"]),
    )


def compare_candidates(old_meta: Path, new_meta: Path) -> None:
    """Exit 1 unless NEW holds every OLD candidate first, in order, with its id, input and label (classify.label():
    unit 33's routing labels name their script since fix round 3), and its other candidates are late ones (REDRAWN
    units only) after them."""
    sys.path.insert(0, str(PIPE))
    from classify import label

    old = [json.loads(x) for x in old_meta.read_text().splitlines() if x]
    new = [json.loads(x) for x in new_meta.read_text().splitlines() if x]
    moved = [
        a["id"]
        for a, b in zip(old, new, strict=False)
        if candidate_key(a) != candidate_key(b) or label(a) != b.get("nb", "")
    ]
    extra = new[len(old) :]
    report = {
        "check": "candidates kept",
        "old": len(old),
        "new": len(new),
        "moved": len(moved),
        "first_moved": moved[:5],
        "added_by_unit": dict(sorted(Counter(c["unit"] for c in extra).items())),
        "added_labels": dict(sorted(Counter(c.get("nb", "") for c in extra).items())),
    }
    print(json.dumps(report), flush=True)
    sys.exit(
        0
        if len(new) >= len(old)
        and not moved
        and set(report["added_by_unit"]) <= REDRAWN
        else 1
    )


def compare_selections(ref: Path, new: Path, redrawn: set[str]) -> None:
    """Exit 1 unless NEW's changed cases and duals of every unit outside `redrawn`, and its broad cases, are REF's
    (the same ids, inputs and recorded outputs)."""

    def rows(path: Path) -> dict[tuple[str, str], dict[str, str]]:
        out: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
        for line in path.read_text().splitlines():
            if line:
                c = json.loads(line)
                out[(c["kind"], c["unit"])][c["id"]] = json.dumps(c, sort_keys=True)
        return out

    a, b = rows(ref), rows(new)
    differ = sorted(
        f"{kind}:{unit}"
        for kind, unit in set(a) | set(b)
        if unit not in redrawn and a.get((kind, unit)) != b.get((kind, unit))
    )
    moved = {
        f"{kind}:{unit}": len(
            set(a.get((kind, unit), {})) ^ set(b.get((kind, unit), {}))
        )
        for kind, unit in sorted(set(a) | set(b))
        if unit in redrawn
    }
    print(
        json.dumps({"check": "selection kept", "differ": differ, "redrawn": moved}),
        flush=True,
    )
    sys.exit(1 if differ else 0)


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "forward-33":
        forward_33(Path(sys.argv[2]))
        return
    if len(sys.argv) == 4 and sys.argv[1] == "compare-candidates":
        compare_candidates(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    if (
        len(sys.argv) >= 5
        and sys.argv[1] == "compare-selections"
        and sys.argv[4] == "--redrawn"
    ):
        compare_selections(Path(sys.argv[2]), Path(sys.argv[3]), set(sys.argv[5:]))
        return
    if len(sys.argv) == 4 and sys.argv[1] == "check-selection":
        check_selection(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", type=Path)
    p.add_argument("--seed", type=int, default=20261127)
    p.add_argument("--per-unit", type=int, default=2000)
    p.add_argument("--tag", required=True)
    p.add_argument("--interleave", action="store_true")
    p.add_argument("--check-against", nargs=2, metavar=("OLD_TAG", "REF"))
    args = p.parse_args()
    units = [
        r.split("\t") for r in (PIPE / "units.tsv").read_text().splitlines()[1:] if r
    ]
    out_hb = WORK / "out" / "hb"
    have = (
        {d.name for d in out_hb.iterdir() if (d / "lib" / "libharfbuzz.a").exists()}
        if out_hb.is_dir()
        else set()
    )
    py = "/opt/py/bin/python"
    cand, runs = f"/work/cand-{args.tag}", f"/work/runs-{args.tag}"
    ops: list[dict] = [
        {
            "op": "sh",
            "args": [py, "-I", "/pipe/synth_fonts.py", "/work/fonts"],
            "cpus": 2,
        },
        {
            "op": "sh",
            "args": [
                "sh",
                "-c",
                f"test ! -e {cand} && mkdir -p {runs} && {py} -I /pipe/cases.py {cand} {args.seed} {args.per_unit}",
            ],
            "cpus": 2,
        },
    ]
    if have:
        ops.append(
            {
                "op": "sh",
                "args": ["sh", "-c", "sh /pipe/relink.sh /work/out/hb/*"],
                "cpus": 4,
            }
        )
    for bid, spec in RELEASE_BUILDS.items():
        if bid not in have:
            ops.append({"op": "build", "id": bid, "jobs": 4, "cpus": 6, **spec})
    if "regen-14.3.0" not in have:
        # 14.3.0 with its Unicode tables regenerated from the shipped Unicode 18 files (unit 33 is added forward).
        regen = (
            "test ! -e /work/regen/tree && sh /pipe/regen_unicode.sh /work/regen/tree"
            " && sh /pipe/hb_build.sh /work/regen/tree /work/out/hb/regen-14.3.0 '' 4 on"
            " && rm -r /work/regen/tree"
        )
        ops.append({"op": "sh", "args": ["sh", "-c", regen], "cpus": 6})
    if "fwd-33" not in have:
        fwd = (
            "test ! -e /work/fwd33/tree && sh /pipe/regen_unicode.sh /work/fwd33/tree"
            f" && {py} -I /pipe/plan_sweep.py forward-33 /work/fwd33/tree"
            " && sh /pipe/hb_build.sh /work/fwd33/tree /work/out/hb/fwd-33 '' 4 on"
            " && rm -r /work/fwd33/tree"
        )
        ops.append({"op": "sh", "args": ["sh", "-c", fwd], "cpus": 6})
    reverts = []
    for unit, _window, release, *_ in units:
        if unit in NO_REVERT:
            continue
        reverts.append(unit)
        if f"rk-{unit}" not in have:
            ops.append(
                {
                    "op": "build",
                    "id": f"rk-{unit}",
                    "release": release,
                    "unit": unit,
                    "jobs": 4,
                    "cpus": 6,
                }
            )
    for name, release in PARTIALS.items():
        if f"rk-{name}" not in have:
            ops.append(
                {
                    "op": "build",
                    "id": f"rk-{name}",
                    "release": release,
                    "unit": name,  # CACHE/work/patches-lib/<name>, reverted
                    "jobs": 4,
                    "cpus": 6,
                }
            )
    for bid, unit in MUTANTS.items():
        if bid not in have:
            ops.append(
                {
                    "op": "build",
                    "id": bid,
                    "release": "15.2.0",
                    "unit": unit,
                    "jobs": 4,
                    "cpus": 6,
                }
            )
    if "rk-ALL" not in have:
        ops.append(
            {
                "op": "build",
                "id": "rk-ALL",
                "release": "15.2.0",
                "unit": "ALLX",  # every single-commit unit's revert at once (CACHE/work/patches-lib/ALLX)
                "jobs": 4,
                "cpus": 6,
            }
        )
    builds = [
        "rel-14.3.0", "rel-15.0.0", "rel-15.1.0", "rel-15.2.0", "rel-15.2.0-nofma", "regen-14.3.0", "fwd-33",
        *(f"rk-{u}" for u in reverts), *(f"rk-{p}" for p in PARTIALS), *MUTANTS, "rk-ALL",
    ]  # fmt: skip
    # The probes hb_build.sh does not list, for every build (a probe a build cannot compile is left absent, and
    # run_cases.sh then answers !nobuild for its cases, as for the others).
    compile_extra = (
        'for OUT in /work/out/hb/*; do [ -f "$OUT/lib/libharfbuzz.a" ] || continue;'
        f' for d in {" ".join(EXTRA_PROBES)}; do rm -f "$OUT/$d";'
        ' { cc -O2 -Werror=implicit-function-declaration -c -I"$OUT/include/harfbuzz" -o "/tmp/$d.o" "/drv/$d.c"'
        ' && c++ -o "$OUT/$d" "/tmp/$d.o" "$OUT/lib/libharfbuzz.a" -lm; } > "$OUT/$d.compile.log" 2>&1'
        ' || rm -f "$OUT/$d"; done; done'
    )
    ops.append({"op": "sh", "args": ["sh", "-c", compile_extra], "cpus": 4})
    for b in builds:
        ops.append(
            {"op": "sh", "args": ["sh", "/pipe/run_all.sh", b, cand, runs], "cpus": 2}
        )
    for name, perturb in (("rel-14.3.0-run2", "165"), ("rel-14.3.0-run3", "90")):
        ops.append(
            {
                "op": "sh",
                "args": [
                    "sh",
                    "-c",
                    f"MALLOC_PERTURB_={perturb} sh /pipe/run_all.sh rel-14.3.0 {cand} {runs} {name}",
                ],
                "cpus": 2,
            }
        )
    ops.append(
        {
            "op": "host",
            "args": [
                HOST_PY, "-I", "scripts/pipeline/classify.py", str(WORK / f"runs-{args.tag}"), str(WORK / f"cand-{args.tag}" / "meta.jsonl"),
                "scripts/pipeline/units.tsv", "--reverts", *reverts,
                "--select-to", "tests/private/selection.jsonl", "--salt-file", "private/salt.txt",
                "--rows-to", str(WORK / f"classified-{args.tag}.jsonl"), "--cut-to", str(WORK / f"cut-{args.tag}.json"),
            ],
        }
    )  # fmt: skip
    if args.interleave:
        ops = interleave(ops)
    if args.check_against:
        ops = with_checks(ops, args.tag, *args.check_against)
    args.plan.write_text(json.dumps(ops, indent=1))
    print(
        json.dumps(
            {
                "ops": len(ops),
                "builds_new": sum(o["op"] == "build" for o in ops),
                "runs": len(builds) + 2,
            }
        )
    )
    if not (TASK / "private" / "salt.txt").exists():
        sys.exit("private/salt.txt missing")


def made(op: dict) -> str | None:
    """The build an op makes: a build op's id, or the /work/out/hb/<id> of an hb_build.sh line."""
    if op["op"] == "build":
        return op["id"]
    m = re.search(
        r"/pipe/hb_build\.sh \S+ /work/out/hb/(\S+) ", " ".join(op.get("args") or [])
    )
    return m.group(1) if op["op"] == "sh" and m else None


def run_of(op: dict) -> str | None:
    """The build whose drivers an op runs (run_all.sh's first argument)."""
    text = " ".join(op.get("args") or [])
    m = re.search(r"/pipe/run_all\.sh (\S+) ", text)
    return m.group(1) if op["op"] == "sh" and m else None


def interleave(ops: list[dict]) -> list[dict]:
    """Each build followed by its runs and then removed (one build at a time on Docker's disk); the extra-probe
    compile pass, which loops over every build, runs after each build instead (none while EXTRA_PROBES is empty)."""
    builds = [op for op in ops if made(op)]
    runs: dict[str, list[dict]] = defaultdict(list)
    for op in ops:
        if run_of(op):
            runs[run_of(op)].append(op)
    head = [
        op for op in ops if op not in builds and not run_of(op) and op["op"] != "host"
    ]
    head = [
        op for op in head if "/drv/" not in " ".join(op.get("args") or [])
    ]  # the compile pass
    out = list(head)
    for op in builds:
        bid = made(op)
        out.append(op)
        if EXTRA_PROBES:
            loop = next(o for o in ops if "/drv/" in " ".join(o.get("args") or []))
            out.append(
                {
                    **loop,
                    "args": [
                        a.replace("/work/out/hb/*", f"/work/out/hb/{bid}")
                        for a in loop["args"]
                    ],
                }
            )
        out += runs.pop(bid, [])
        out.append(
            {
                "op": "sh",
                "args": ["sh", "-c", f"rm -r /work/out/hb/{bid} && echo removed-{bid}"],
                "cpus": 2,
            }
        )
    for left in runs.values():  # builds that existed before the plan: run, keep
        out += left
    out += [op for op in ops if op["op"] == "host"]
    return out


def with_checks(ops: list[dict], tag: str, old_tag: str, ref: str) -> list[dict]:
    """The re-sweep's checks (see the module docstring) around the font, candidate and classify steps."""
    py = "/opt/py/bin/python"
    fonts = (
        f"test ! -e /work/fonts-check && {py} -I /pipe/synth_fonts.py /work/fonts-check > /dev/null"
        ' && cd /work/fonts-check && for f in *; do cmp -s "$f" "/work/fonts/$f" || { echo "font differs: $f"; exit 1; };'
        " done && echo fonts-identical $(ls | wc -l) && cd / && rm -r /work/fonts-check"
    )
    candidates = {
        "op": "host",
        "args": [
            HOST_PY, "-I", "scripts/pipeline/plan_sweep.py", "compare-candidates",
            str(WORK / f"cand-{old_tag}" / "meta.jsonl"), str(WORK / f"cand-{tag}" / "meta.jsonl"),
        ],
    }  # fmt: skip
    after = [
        {
            "op": "host",
            "args": [
                HOST_PY, "-I", "scripts/pipeline/plan_sweep.py", "check-selection",
                "tests/private/selection.jsonl", str(WORK / f"cut-{tag}.json"),
            ],
        },
        {
            "op": "host",
            "args": [
                HOST_PY, "-I", "scripts/pipeline/plan_sweep.py", "compare-selections", ref,
                "tests/private/selection.jsonl", "--redrawn", *sorted(REDRAWN),
            ],
        },
        {"op": "sh", "args": ["sh", "-c", "if [ -e /work/out/hb ]; then rm -r /work/out/hb; fi; echo builds-removed"], "cpus": 2},
    ]  # fmt: skip
    out: list[dict] = []
    for op in ops:
        out.append(op)
        text = " ".join(op.get("args") or [])
        if "/pipe/synth_fonts.py /work/fonts" in text:
            out.append({"op": "sh", "args": ["sh", "-c", fonts], "cpus": 2})
        elif "/pipe/cases.py " in text:
            out.append(candidates)
        elif op["op"] == "host" and "scripts/pipeline/classify.py" in text:
            out += after
    return out


def check_selection(selection: Path, cut: Path) -> None:
    """Exit 1 unless the selection grades 53 units with at least 36 changed cases each and every stratum the notes
    name has a changed case (note_strata.check)."""
    sys.path.insert(0, str(PIPE))
    import note_strata

    sel = [json.loads(x) for x in selection.read_text().splitlines() if x]
    changed = Counter(c["unit"] for c in sel if c["kind"] == "changed")
    strata = note_strata.check(sel, json.loads(cut.read_text()))
    report = {
        "check": "selection",
        "cases": len(sel),
        "kinds": dict(Counter(c["kind"] for c in sel)),
        "units": len(changed),
        "min_changed": min(changed.values(), default=0),
        "strata_without_a_changed_case": strata["strata_without_a_changed_case"],
        "strata_pass": strata["pass"],
    }
    print(json.dumps(report), flush=True)
    sys.exit(
        0
        if len(changed) == 53 and report["min_changed"] >= 36 and strata["pass"]
        else 1
    )


if __name__ == "__main__":
    main()
