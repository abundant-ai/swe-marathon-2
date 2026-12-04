"""Record the expected results with Flow 0.343.0's release build, while the checking image is built.

usage: python3 -I record.py REFERENCE POOL EXAMPLE_CODES OUT [JOBS]
       python3 -I record.py --shard I/N REFERENCE POOL OUT [JOBS]
       python3 -I record.py --choose REFERENCE POOL EXAMPLE_CODES OUT RUNS_DIR

The first form records the whole pool and chooses. The image build splits the same work: N
build stages each record one share of the pool's pairs (--shard writes
OUT/runs-I-of-N.json), and --choose reads every share from RUNS_DIR, refuses a missing share or
a run that is missing or recorded twice, and chooses exactly as the first form does.

Inputs. REFERENCE is the launcher (`flow`) with the release build beside it in `flow-0.343.0/`,
the same launcher the reference implementation installs. POOL is the private pool of candidate
pairs (pool.jsonl: one JSON object per line with id, source, topic, template, base, prio, clean
and broken projects, and for the larger kinds area and parts). EXAMPLE_CODES is the
examples-codes.json that record_examples.py --codes wrote: what the working machine's examples
show (error codes, pragmas, syntax-slip kinds and core-subset constructs). Beside this file:
example-candidates.json and docs-blocks.json (the text a checked project may not share, see
flowcheck.overlap) and frozen-choice.json (the pinned checked set).

Recording. Every project of the pool is checked twice, from two differently named folders,
with its memory measured as flowcheck.usage measures it while checking (Pss of the run's
processes, sampled every MEMORY_SECONDS while the run's end is watched every POLL_SECONDS). A
project whose two results differ, that takes over MAX_SECONDS seconds or that uses over 1.5 GB is
not used. A pair is eligible (flowcheck.rules.eligible) when its clean
project passes with no error and exit status 0 and its counterpart has exactly one error and
exit status 2, or for the larger kinds exactly the errors of its parts. A pair is not used either
when its counterpart shows an error code no example shows, when it uses a pragma no example
shows, when (in F0) its slip kind or a core-subset construct is one no example shows, or when it
shares text with an example candidate or a docs code block.

Choice. flowcheck.rules.choose, which depends only on the pool and these results; it takes dense
pairs first in every area F1-F9, up to their minimum where the recording leaves that many. The
build stops when the recording passes its deadline or most of its first runs give no full-check
JSON, when an area has fewer than FLOOR pairs, when the whole set has fewer than DENSE_TOTAL_MIN
dense pairs, when a listed feature has no pair, or when the choice differs from
frozen-choice.json while that file is pinned. While it is not pinned the build goes on and report.json carries the
choice to pin.

Writes OUT/gold.json (the chosen pairs, their projects and expected signatures), OUT/lib/ (the
library files the build unpacks, which it carries inside itself) and OUT/report.json.
"""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from flowcheck import overlap, project, rules, slips, usage
from flowcheck.signature import signature
from record_examples import capture_lib, run_all

VARIANTS = (1, 2)
MAX_SECONDS = 15.0
MAX_MEMORY = 1536 << 20
RUN_LIMIT = 30.0
DEADLINE = 4200.0
POLL_SECONDS = 0.05
MEMORY_SECONDS = 0.25
FLOOR = 15
DENSE_TOTAL_MIN = 12
MAX_PAIRS = 640
CANDIDATES = os.path.join(HERE, "example-candidates.json")
DOCS_BLOCKS = os.path.join(HERE, "docs-blocks.json")
FROZEN = os.path.join(HERE, "frozen-choice.json")
# What a pin must hold. Together they fix the checked set: the pairs, their expected results
# (gold_sha256 covers every chosen project and its recorded signature) and the inputs they rest on.
PIN_KEYS = (
    "pair_ids",
    "pairs_per_area",
    "gold_sha256",
    "lib_sha256",
    "examples_sha256",
)


def run_root(top, variant):
    """The project folder of a recording: the same project under a different name for each
    variant."""
    tag = hashlib.sha256(top.encode()).hexdigest()[:6]
    if variant == 1:
        return os.path.join(top, "root")
    if variant == 2:
        return os.path.join(top, "w" + tag, "project-" + tag)
    return os.path.join(top, "a", "b", "c", tag + "-p")


def run_reference(reference, files, variant, scratch):
    """One run, with its wall time and the peak memory of its processes."""
    top = tempfile.mkdtemp(prefix=f"r{variant}-", dir=scratch)
    try:
        root = run_root(top, variant)
        project.write(root, files)
        env = {"PATH": "/usr/bin:/bin", "HOME": top, "TMPDIR": top, "LANG": "C.UTF-8"}
        out_path = os.path.join(top, "stdout")
        peak, method = 0, None
        t0 = time.monotonic()
        sampled = None
        with open(out_path, "wb") as out:
            proc = subprocess.Popen(
                [reference, "full-check", "--json", root],
                cwd=top,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            code = None
            while True:
                code = proc.poll()
                if code is not None:
                    break
                if time.monotonic() - t0 > RUN_LIMIT:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    proc.wait()
                    code = None
                    break
                now = time.monotonic()
                if sampled is None or now - sampled >= MEMORY_SECONDS:
                    used, method = usage.memory(usage.tasks(session=proc.pid))
                    peak = max(peak, used)
                    sampled = now
                time.sleep(POLL_SECONDS)
        seconds = round(time.monotonic() - t0, 3)
        with open(out_path, "rb") as h:
            stdout = h.read().decode("utf-8", "replace")
        return {
            "stdout": stdout,
            "exit": code,
            "seconds": seconds,
            "peak": peak,
            "method": method,
        }
    finally:
        shutil.rmtree(top, ignore_errors=True)


def load_pool(pool_path):
    pool = []
    with open(pool_path, encoding="utf-8") as h:
        for line in h:
            if line.strip():
                pool.append(json.loads(line))
    return pool


def pool_tasks(pool, shard=None):
    """Every project of the pool, once per variant. With shard (i, n), only the pairs at positions
    i, i + n, i + 2n, ... of the pool."""
    return [
        (p["id"], twin, variant)
        for k, p in enumerate(pool)
        if shard is None or k % shard[1] == shard[0]
        for twin in ("clean", "broken")
        for variant in VARIANTS
    ]


def record_runs(reference, pool, tasks, jobs, scratch):
    by_id = {p["id"]: p for p in pool}

    def one(task):
        pid, twin, variant = task
        return run_reference(reference, by_id[pid][twin], variant, scratch)

    return run_all(one, tasks, jobs, DEADLINE, "pool")


def parse_shard(text):
    try:
        i, n = (int(x) for x in text.split("/"))
    except ValueError:
        sys.exit(f"--shard takes I/N, not {text!r}")
    if not 0 <= i < n:
        sys.exit(f"--shard {text}: I must be from 0 to N - 1")
    return i, n


def load_shards(runs_dir, pool):
    """The runs the shards recorded. Refuses a missing shard, a run recorded twice and any run
    that is not one of the pool's."""
    results, shards, count = {}, [], None
    for name in sorted(os.listdir(runs_dir)):
        if not (name.startswith("runs-") and name.endswith(".json")):
            continue
        with open(os.path.join(runs_dir, name), encoding="utf-8") as h:
            doc = json.load(h)
        i, n = doc["shard"]
        if count is None:
            count = n
        if n != count or doc["pool_pairs"] != len(pool):
            sys.exit(f"{name} was recorded for another split or another pool")
        shards.append(
            {
                "shard": i,
                "jobs": doc["jobs"],
                "seconds": doc["seconds"],
                "runs": len(doc["runs"]),
            }
        )
        for pid, twin, variant, got in doc["runs"]:
            key = (pid, twin, variant)
            if key in results:
                sys.exit(f"{name}: run {key!r} was recorded twice")
            results[key] = got
    if count is None or sorted(s["shard"] for s in shards) != list(range(count)):
        sys.exit(f"the shards in {runs_dir} are not all there: {shards!r}")
    if set(results) != set(pool_tasks(pool)):
        sys.exit("the shards' runs are not exactly the pool's runs")
    return results, shards


def main():
    args = sys.argv[1:]
    if args[:1] == ["--shard"]:
        shard = parse_shard(args[1])
        reference, pool_path, out = args[2:5]
        jobs = int(args[5]) if len(args) > 5 else 3
        os.makedirs(out, exist_ok=True)
        scratch = tempfile.mkdtemp(prefix="record-")
        pool = load_pool(pool_path)
        tasks = pool_tasks(pool, shard)
        t0 = time.monotonic()
        results = record_runs(reference, pool, tasks, jobs, scratch)
        doc = {
            "shard": list(shard),
            "jobs": jobs,
            "seconds": round(time.monotonic() - t0),
            "pool_pairs": len(pool),
            "runs": [[*task, results[task]] for task in tasks],
        }
        name = f"runs-{shard[0]}-of-{shard[1]}.json"
        with open(os.path.join(out, name), "w", encoding="utf-8") as h:
            json.dump(doc, h, sort_keys=True)
        print(
            f"pool shard {shard[0]} of {shard[1]}: {len(tasks)} runs in {doc['seconds']} s "
            f"with {jobs} at a time",
            flush=True,
        )
        shutil.rmtree(scratch, ignore_errors=True)
        return
    if args[:1] == ["--choose"]:
        reference, pool_path, codes_path, out, runs_dir = args[1:6]
        os.makedirs(out, exist_ok=True)
        scratch = tempfile.mkdtemp(prefix="record-")
        pool = load_pool(pool_path)
        results, shards = load_shards(runs_dir, pool)
        timing = {
            "jobs": sum(s["jobs"] for s in shards),
            "seconds": max(s["seconds"] for s in shards),
            "shards": shards,
        }
        choose_and_write(reference, pool, results, codes_path, out, scratch, timing)
        return
    reference, pool_path, codes_path, out = args[0:4]
    jobs = int(args[4]) if len(args) > 4 else 3
    os.makedirs(out, exist_ok=True)
    scratch = tempfile.mkdtemp(prefix="record-")
    pool = load_pool(pool_path)
    t0 = time.monotonic()
    results = record_runs(reference, pool, pool_tasks(pool), jobs, scratch)
    timing = {"jobs": jobs, "seconds": round(time.monotonic() - t0)}
    choose_and_write(reference, pool, results, codes_path, out, scratch, timing)


def overlap_index():
    with open(CANDIDATES, encoding="utf-8") as h:
        cands = json.load(h)
    with open(DOCS_BLOCKS, encoding="utf-8") as h:
        blocks = json.load(h)
    files = [t for c in cands for p, t in c["files"].items() if p != ".flowconfig"]
    return overlap.Index(files, blocks)


def load_frozen():
    try:
        with open(FROZEN, encoding="utf-8") as h:
            return json.load(h)
    except FileNotFoundError:
        return {"pinned": False}


def compare_frozen(choice, frozen):
    """The keys on which a pinned choice differs from this build's: every key of PIN_KEYS (one
    the pin lacks counts as differing) and any other key of the choice that the pin carries."""
    if not frozen.get("pinned"):
        return []
    keys = set(PIN_KEYS) | {k for k in choice if k in frozen}
    return sorted(k for k in keys if frozen.get(k) != choice.get(k))


def check_recordings(p, results):
    """(signatures per twin, broken stdout, None) or (None, None, why not)."""
    rec = {}
    stdout = None
    for twin in ("clean", "broken"):
        runs = [results[(p["id"], twin, v)] for v in VARIANTS]
        sigs = [
            signature(r["stdout"], r["exit"]) if r["exit"] is not None else None
            for r in runs
        ]
        if any(s is None for s in sigs):
            return None, None, "no full-check JSON"
        if any(s != sigs[0] for s in sigs):
            return None, None, "the runs differ"
        if max(r["seconds"] for r in runs) > MAX_SECONDS:
            return None, None, f"slower than {MAX_SECONDS:g} s"
        if max(r["peak"] for r in runs) > MAX_MEMORY:
            return None, None, "over 1.5 GB of memory"
        rec[twin] = sigs[0]
        if twin == "broken":
            stdout = runs[0]["stdout"]
    return rec, stdout, None


def choose_and_write(reference, pool, results, codes_path, out, scratch, timing):
    """Check the recorded runs, choose the checked pairs and write gold.json, lib/ and
    report.json."""
    build = os.path.join(
        os.path.dirname(os.path.abspath(reference)), "flow-0.343.0", "flow"
    )
    lib = capture_lib(build, os.path.join(out, "lib"), scratch)
    with open(codes_path, encoding="utf-8") as h:
        shown_by_examples = json.load(h)
    shown = set(shown_by_examples["codes"])
    shown_pragmas = set(shown_by_examples.get("pragmas", []))
    shown_slips = set(shown_by_examples.get("slip_kinds", []))
    shown_constructs = set(shown_by_examples.get("f0_constructs", []))
    index = overlap_index()
    by_id = {p["id"]: p for p in pool}

    drops = {}
    cands = []
    sigs = {}
    agree = disagree = 0
    unshown = {}
    peak = max(r["peak"] for r in results.values())
    slowest = max(r["seconds"] for r in results.values())
    methods = sorted({r["method"] for r in results.values() if r["method"]})
    for p in pool:
        parts = p.get("parts")
        kind = rules.kind_of(parts)
        rec, broken_out, bad = check_recordings(p, results)
        if not bad and not rules.eligible(rec["clean"], rec["broken"], parts):
            bad = (
                "not a clean project and a counterpart with exactly its parts' errors"
                if parts
                else "not a clean project and a one-error counterpart"
            )
        if not bad:
            missing = rules.broken_codes(rec["broken"]) - shown
            if missing:
                bad = "an error code no example shows"
                for c in missing:
                    unshown[c] = unshown.get(c, 0) + 1
        if (
            not bad
            and (rules.pragmas(p["clean"]) | rules.pragmas(p["broken"])) - shown_pragmas
        ):
            bad = "a pragma no example shows"
        fam = None
        if not bad:
            if parts:
                fam = p["area"]
                code = kind + ":" + ",".join(sorted(parts))
            else:
                code = rules.broken_code(rec["broken"])
                fam = rules.pair_family(p["source"], p["topic"], code)
                if fam is None:
                    bad = "no area"
                elif code == p.get("intended_code"):
                    agree += 1
                else:
                    disagree += 1
        if not bad and fam == "F0":
            if slips.slip_kind(broken_out) not in shown_slips:
                bad = "a syntax-slip kind no example shows"
            elif slips.constructs(p["clean"]) - shown_constructs:
                bad = "a core-subset construct no example shows"
        if not bad:
            bad = index.clash(p["clean"]) or index.clash(p["broken"])
        if bad:
            drops[bad] = drops.get(bad, 0) + 1
            continue
        sigs[p["id"]] = rec
        cands.append(
            {
                "id": p["id"],
                "family": fam,
                "code": code,
                "kind": kind,
                "source": p["source"],
                "lineage": bool(p.get("lineage"))
                or p["source"] in rules.LINEAGE_SOURCES,
                "template": p.get("template") or "",
                "base": p["base"],
                "prio": p["prio"],
                "near_miss": bool(p.get("near_miss")),
                "features": rules.features(p["clean"]) | rules.features(p["broken"]),
                "sigkey": rules.sigkey(rec["broken"]),
            }
        )

    chosen = rules.choose(cands, rules.FINAL_LIMITS)
    per_family = {f: len(chosen[f]) for f in rules.FAMILIES}
    feats = {}
    for f in rules.FAMILIES:
        for c in chosen[f]:
            for x in c["features"]:
                feats[x] = feats.get(x, 0) + 1
    shares = rules.shares(chosen)
    gold = {"points": rules.POINTS, "pairs_per_area": per_family, "pairs": []}
    for f in rules.FAMILIES:
        for c in sorted(chosen[f], key=lambda c: c["id"]):
            p = by_id[c["id"]]
            gold["pairs"].append(
                {
                    "id": c["id"],
                    "area": f,
                    "code": c["code"],
                    "kind": c["kind"],
                    "base": c["base"],
                    "clean": {"files": p["clean"], "sig": sigs[c["id"]]["clean"]},
                    "broken": {"files": p["broken"], "sig": sigs[c["id"]]["broken"]},
                }
            )
    gold_text = json.dumps(gold, sort_keys=True)
    choice = {
        "pair_ids": sorted(c["id"] for f in rules.FAMILIES for c in chosen[f]),
        "pairs_per_area": per_family,
        "gold_sha256": hashlib.sha256(gold_text.encode()).hexdigest(),
        "lib_sha256": lib.get("sha256") if isinstance(lib, dict) else None,
        "examples_sha256": shown_by_examples.get("examples_sha256"),
        "codes_shown": sorted(shown),
    }
    frozen = load_frozen()
    differs = compare_frozen(choice, frozen)
    report = {
        "runs": len(results),
        "recordings_per_project": len(VARIANTS),
        **timing,
        "library": lib,
        "examples": {
            "sha256": shown_by_examples.get("examples_sha256"),
            "count": shown_by_examples.get("examples"),
            "codes_shown": len(shown),
            "pragmas_shown": sorted(shown_pragmas),
            "slip_kinds_shown": sorted(shown_slips),
            "f0_constructs_shown": sorted(shown_constructs),
        },
        "pool_pairs": len(pool),
        "eligible_pairs": len(cands),
        "dropped": drops,
        "refused_for_shared_text": sum(
            v for k, v in drops.items() if k.startswith("shares ")
        ),
        "codes_not_shown_by_examples": dict(sorted(unshown.items())),
        "pairs_with_intended_code": agree,
        "pairs_with_another_code": disagree,
        "pairs_per_area": per_family,
        "dense_eligible": {
            f: sum(1 for c in cands if c["family"] == f and c["kind"] == "dense")
            for f in rules.DENSE_FAMILIES
        },
        "shares": shares,
        "share_limits": rules.FINAL_LIMITS["shares"],
        "features": dict(sorted(feats.items())),
        "reference_peak_memory_bytes": peak,
        "reference_slowest_seconds": slowest,
        "memory_method": methods,
        "pinned": bool(frozen.get("pinned")),
        "pin_differs_on": differs,
        "choice": dict(choice, pinned=bool(frozen.get("pinned"))),
    }
    print(json.dumps(report, indent=1, sort_keys=True), flush=True)
    problems = []
    short = [f for f in rules.FAMILIES if per_family[f] < FLOOR]
    if short:
        problems.append(f"areas under {FLOOR} pairs {short!r}")
    dense_total = sum(shares[f]["dense"] for f in rules.DENSE_FAMILIES)
    if dense_total < DENSE_TOTAL_MIN:
        problems.append(f"{dense_total} dense pairs, under {DENSE_TOTAL_MIN}")
    missing = [x for x in rules.STATED_FEATURES if not feats.get(x)]
    if missing:
        problems.append(f"features with no pair {missing!r}")
    odd = [
        c["id"]
        for f in rules.FAMILIES
        for c in chosen[f]
        if (
            rules.pragmas(by_id[c["id"]]["clean"])
            | rules.pragmas(by_id[c["id"]]["broken"])
        )
        - shown_pragmas
    ]
    if odd:
        problems.append(f"chosen pairs with a pragma no example shows {odd!r}")
    if len(gold["pairs"]) > MAX_PAIRS:
        problems.append(f"{len(gold['pairs'])} pairs, over {MAX_PAIRS}")
    if differs:
        problems.append(f"the choice differs from frozen-choice.json on {differs!r}")
    if not frozen.get("pinned"):
        print(
            "frozen-choice.json is not pinned: pin this build's choice (report.json 'choice')",
            flush=True,
        )
    if problems:
        sys.exit("cannot make the checked set: " + "; ".join(problems))
    with open(os.path.join(out, "gold.json"), "w", encoding="utf-8") as h:
        h.write(gold_text)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as h:
        json.dump(report, h, indent=1, sort_keys=True)
    shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
