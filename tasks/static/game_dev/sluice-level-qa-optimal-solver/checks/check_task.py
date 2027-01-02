"""Structural checks on the task tree (no Docker): the runner copies match their sources, the
instruction is plain, small and free of grading words, nothing the solver sees names the
platform, a model or the authoring process, no placeholder is left, the release limits and the
start limits agree everywhere they are stated, no Dockerfile reaches checks/ or scripts/, and the
release set's gold is complete and consistent with its level files. On the staged release set it
also checks that no level file tells its verdict: every file is in canonical form, and no
feature count, feature-kind set, label word or crate surplus is shared by two or more levels
that all cannot be won; the members of each design-variant pair differ in one small edit and
name the same features; and in every group and feature kind, `needed` answers are no more than
`skippable` ones."""

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
FAILS = []

SOLVER_VISIBLE = [TASK / "instruction.md", TASK / "environment"]
SHIPPED = SOLVER_VISIBLE + [TASK / "task.toml", TASK / "solution", TASK / "tests"]
GRADING_WORDS = re.compile(
    r"\b(benchmark\w*|evaluat\w*|eval|graded run|test harness|hidden|score\w*|seed\w*|tests?|grader\w*|verifier\w*|reward\w*)\b",
    re.IGNORECASE,
)
INFRA_WORDS = re.compile(
    r"\b(oddish|modal|harbor|claude|opus|sonnet|haiku|anthropic|gpt|codex|gemini|deepseek|forge|taskforge|daytona|swe-marathon|trial\w*|probe\w*|todo|fixme|xxx|hack)\b",
    re.IGNORECASE,
)
LOCAL_PATHS = re.compile(r"(/Users/|~/Documents|/private/tmp|scratchpad)")


def fail(msg):
    FAILS.append(msg)


def files_under(paths):
    for p in paths:
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if (
                    f.is_file()
                    and "target" not in f.parts
                    and "__pycache__" not in f.parts
                ):
                    yield f


def text_of(f):
    try:
        return f.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def check_runner_copies() -> None:
    """Check shared rules/host parity while keeping whole-plan code private.

    Records discrepancies in FAILS; this structural check executes no game code.
    """
    pairs = [
        (
            TASK / "environment/app/host/sluice_host.c",
            TASK / "tests/runner/host/sluice_host.c",
        )
    ]
    for relative in ("Cargo.lock", "src/lib.rs"):
        pairs.append(
            (
                TASK / "environment/app/sim" / relative,
                TASK / "tests/runner/sim" / relative,
            )
        )
    pairs.append(
        (TASK / "environment/build/unpack.py", TASK / "tests/runner/unpack.py")
    )
    for a, b in pairs:
        if not b.exists() or a.read_bytes() != b.read_bytes():
            fail(f"runner copy differs from its source: {b.relative_to(TASK)}")
    public = tomllib.loads((TASK / "environment/app/sim/Cargo.toml").read_text())
    private = tomllib.loads((TASK / "tests/runner/sim/Cargo.toml").read_text())
    for field in ("name", "version", "edition"):
        if public["package"][field] != private["package"][field]:
            fail(f"shared game package metadata differs: {field}")
    for field in ("dependencies", "profile"):
        if public.get(field) != private.get(field):
            fail(f"shared game build configuration differs: {field}")
    if public.get("bin") or list((TASK / "environment/app/sim/src").glob("bin/*.rs")):
        fail("the public game library contains an executable")
    if "pub fn replay(" in (TASK / "environment/app/sim/src/lib.rs").read_text():
        fail("whole-plan validation is visible in the public game library")
    for relative in (
        "src/grading_lib.rs",
        "src/validation.rs",
        "src/bin/sluice-replay.rs",
    ):
        if not (TASK / "tests/runner/sim" / relative).is_file():
            fail(f"private whole-plan source is missing: {relative}")


def check_instruction():
    p = TASK / "instruction.md"
    data = p.read_bytes()
    if len(data) >= 100_000:
        fail(f"instruction.md is {len(data)} bytes")
    text = data.decode("utf-8")
    bad = [c for c in text if ord(c) > 0x7E and c not in "\n"]
    if bad:
        fail(f"instruction.md has non-ASCII characters: {sorted(set(bad))[:10]}")
    if re.search(r"\b\d+\s*(hours?|days?|minutes?)\b", text, re.IGNORECASE):
        fail("instruction.md states a time budget")


def check_words():
    for f in files_under(SOLVER_VISIBLE):
        t = text_of(f)
        if t is None:
            continue
        rel = f.relative_to(TASK)
        for m in GRADING_WORDS.finditer(t):
            fail(f"{rel}: solver-visible grading word '{m.group(0)}'")
        for m in re.finditer(r"(?<!\$)\{[A-Z][A-Z0-9_]*\}", t):
            fail(f"{rel}: unfilled placeholder {m.group(0)}")
    for f in files_under(SHIPPED):
        t = text_of(f)
        if t is None:
            continue
        rel = f.relative_to(TASK)
        if f.suffix == ".lvl" or f.name == "answers.json" or "private" in f.parts:
            continue
        for m in INFRA_WORDS.finditer(t):
            word = m.group(0).lower()
            if word in ("hack",) and rel.parts[0] == "tests":
                continue
            fail(f"{rel}: names '{m.group(0)}'")
        if LOCAL_PATHS.search(t):
            fail(f"{rel}: local path")


def check_limits(release):
    host = (TASK / "environment/app/host/sluice_host.c").read_text()
    fuel = int(re.search(r"#define RELEASE_FUEL (\d+)ULL", host).group(1))
    mib = int(re.search(r"#define RELEASE_MEMORY_MIB (\d+)ULL", host).group(1))
    wall = int(re.search(r"#define RELEASE_WALL_SECONDS (\d+)ULL", host).group(1))
    verify = (TASK / "tests/verify.py").read_text()
    if f"MEMORY_MIB = {mib}\n" not in verify:
        fail("verify.py's MEMORY_MIB differs from the host's release memory")
    if f"WALL_LIMIT_S = {wall}\n" not in verify:
        fail("verify.py's WALL_LIMIT_S differs from the host's release wall time")
    start_s = int(re.search(r"^START_LIMIT_S = (\d+)$", verify, re.MULTILINE).group(1))
    start_rss = re.search(r"^START_RSS_LIMIT = (\d+) << 20$", verify, re.MULTILINE)
    start_gib = f"{int(start_rss.group(1)) / 1024:g} GiB" if start_rss else None
    for name in ("instruction.md", "environment/app/docs/FORMATS.md"):
        t = (TASK / name).read_text()
        if f"{start_s} seconds" not in t or not start_gib or start_gib not in t:
            fail(
                f"{name} does not state the start limits ({start_s} seconds, {start_gib})"
            )
    fuel_text = f"{fuel:,}"
    for name in ("instruction.md", "environment/app/docs/FORMATS.md"):
        t = (TASK / name).read_text()
        if fuel_text not in t:
            fail(f"{name} does not state the release fuel {fuel_text}")
        if f"{mib} MiB" not in t:
            fail(f"{name} does not state the release memory {mib} MiB")
        if f"{wall} seconds" not in t:
            fail(f"{name} does not state the wall-time limit of {wall} seconds")
    gold = release / "gold.json"
    if gold.exists():
        spec = json.loads(gold.read_text())
        bad = {lv["fuel"] for lv in spec["levels"]} - {fuel}
        if bad:
            fail(
                f"gold.json levels carry fuel {sorted(bad)}, not the release fuel {fuel}"
            )
    for df in (TASK / "environment/Dockerfile", TASK / "tests/Dockerfile"):
        for m in re.finditer(r"^(COPY|ADD)\b.*$", df.read_text(), re.MULTILINE):
            if re.search(r"\b(checks|scripts|experiment)/", m.group(0)):
                fail(f"{df.relative_to(TASK)} copies development tooling: {m.group(0)}")


def check_gold(release):
    gold = release / "gold.json"
    if not gold.exists():
        fail("external release gold.json is missing")
        return
    spec = json.loads(gold.read_text())
    ids = set()
    texts = {}
    counts = {f: 0 for f in spec["weights"]}
    for lv in spec["levels"]:
        if lv["id"] in ids:
            fail(f"duplicate level id {lv['id']}")
        ids.add(lv["id"])
        path = release / lv["file"]
        if not path.exists():
            fail(f"missing level file {lv['file']}")
            continue
        text = path.read_text()
        texts[lv["id"]] = text
        labels = re.findall(r"^feature (\S+)", text, re.MULTILINE)
        if lv["family"] == "T1" and labels:
            fail(f"{lv['id']}: a starter level names features")
        if lv["verdict"] == "unsolvable":
            if lv["features"]:
                fail(f"{lv['id']}: an unwinnable level carries teaching checks")
        elif sorted(labels) != sorted(lv["features"]):
            fail(f"{lv['id']}: feature lines and gold disagree")
        if lv["family"] in ("T1", "T2", "T3", "T4"):
            counts[lv["family"]] += 1
        counts["K"] += len(lv["features"])
        if (lv["verdict"] == "solvable") != isinstance(lv["par"], int):
            fail(f"{lv['id']}: par and verdict disagree")
    counts["V"] = len(spec["pairs"])
    for p in spec["pairs"]:
        for m in p["members"]:
            if m not in ids:
                fail(f"pair {p['id']} names unknown level {m}")
    if counts != spec["units"]:
        fail(f"unit counts {counts} differ from the declared {spec['units']}")
    if sum(spec["weights"].values()) != 100:
        fail("weights do not total 100")
    if len(texts) == len(spec["levels"]):
        check_release_files(spec, texts)


KIND_RANK = {"plate": 0, "gate": 1, "water": 2}


def parse_level(text):
    """The parts of a level file: board rows, player, crates and features (label, kind, args)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    w, h = (int(v) for v in lines[2].split()[1:3])
    rows = lines[4 : 4 + h]
    lv = {
        "head": lines[:4],
        "rows": rows,
        "w": w,
        "h": h,
        "player": None,
        "crates": [],
        "features": [],
    }
    for ln in lines[4 + h :]:
        p = ln.split()
        if p[0] == "player":
            lv["player"] = (int(p[1]), int(p[2]))
        elif p[0] == "crate":
            lv["crates"].append((int(p[1]), int(p[2])))
        elif p[0] == "feature":
            lv["features"].append((p[1], p[2], tuple(p[3:])))
    return lv


def feature_sort_key(f):
    _, kind, args = f
    if kind == "gate":
        return (KIND_RANK[kind], args)
    cells = [(int(args[k + 1]), int(args[k])) for k in range(0, len(args), 2)]
    return (KIND_RANK[kind], tuple(cells))


def canonical(lv):
    out = list(lv["head"]) + list(lv["rows"])
    out.append(f"player {lv['player'][0]} {lv['player'][1]}")
    out += [
        f"crate {x} {y}" for x, y in sorted(lv["crates"], key=lambda c: (c[1], c[0]))
    ]
    for label, kind, args in sorted(lv["features"], key=feature_sort_key):
        out.append(" ".join(("feature", label, kind) + args))
    out.append("end")
    return "\n".join(out) + "\n"


def check_release_files(spec, texts):
    """No level file tells its verdict, pairs are one small edit apart, checks are balanced."""
    parsed = {}
    for lv in spec["levels"]:
        t = texts[lv["id"]]
        parsed[lv["id"]] = p = parse_level(t)
        if t != canonical(p):
            fail(f"{lv['id']}: the level file is not in canonical form")
    # file-only attributes, pooled over the set (a level's group is not in its file)
    attrs = {}
    for lv in spec["levels"]:
        p = parsed[lv["id"]]
        targets = sum(r.count("x") for r in p["rows"])
        keys = [
            ("feature count", len(p["features"])),
            ("feature kinds", tuple(sorted({k for _, k, _ in p["features"]}))),
            ("crates minus targets", len(p["crates"]) - targets),
        ]
        for label, _, _ in p["features"]:
            keys += [("label word", w) for w in label.split("-")]
        for key in set(keys):
            attrs.setdefault(key, []).append(lv["verdict"])
    for key, verdicts in sorted(attrs.items(), key=str):
        if len(verdicts) >= 2 and all(v == "unsolvable" for v in verdicts):
            fail(f"{key[0]} {key[1]!r} marks {len(verdicts)} levels, all unwinnable")
    # design-variant pairs
    for pair in spec["pairs"]:
        a, b = (parsed[m] for m in pair["members"])
        if (a["w"], a["h"]) != (b["w"], b["h"]) or a["player"] != b["player"]:
            fail(f"{pair['id']}: the members differ in size or player")
            continue
        tiles = [
            (a["rows"][y][x], b["rows"][y][x])
            for y in range(a["h"])
            for x in range(a["w"])
            if a["rows"][y][x] != b["rows"][y][x]
        ]
        crates = set(a["crates"]) ^ set(b["crates"])
        one_tile = len(tiles) == 1 and not crates
        one_crate = not tiles and len(crates) == 1
        moved_target = (
            len(tiles) == 2
            and not crates
            and sorted(tiles) == sorted([(".", "x"), ("x", ".")])
        )
        if not (one_tile or one_crate or moved_target):
            fail(
                f"{pair['id']}: the members differ in more than one small edit ({tiles}, {crates})"
            )
        if sorted(a["features"]) != sorted(b["features"]):
            fail(f"{pair['id']}: the members name different features")
    # teaching checks: needed <= skippable in every group and kind
    cells = {}
    for lv in spec["levels"]:
        kinds = {label: kind for label, kind, _ in parsed[lv["id"]]["features"]}
        for label, ans in lv["features"].items():
            c = cells.setdefault(
                (lv["family"], kinds.get(label)), {"needed": 0, "skippable": 0}
            )
            c[ans] += 1
    for (fam, kind), c in sorted(cells.items(), key=str):
        if c["needed"] > c["skippable"]:
            fail(
                f"{fam} {kind} teaching checks: {c['needed']} needed, {c['skippable']} skippable"
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    release = parser.parse_args().release
    check_runner_copies()
    check_instruction()
    check_words()
    check_limits(release)
    check_gold(release)
    for f in FAILS:
        print("FAIL", f)
    print(f"{len(FAILS)} problems")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
