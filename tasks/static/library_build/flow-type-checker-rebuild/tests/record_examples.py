"""Record the example projects with Flow 0.343.0's release build, while an image is built.

usage: python3 -I record_examples.py REFERENCE CANDIDATES OUT [JOBS]
       python3 -I record_examples.py --codes REFERENCE CANDIDATES OUT [JOBS]

CANDIDATES is a JSON list of projects, each {"id", "area", "page", "files"} with optional
"always": true; `files` maps a relative path to its text and holds the project's `.flowconfig`.
Projects whose `page` names a page of Flow's documentation (website/docs at tag v0.343.0, MIT
licence, documentation under CC BY 4.0) are that page's code blocks with the page's own
settings. REFERENCE is the launcher, with the release build beside it in `flow-0.343.0/`.

Recording. Each candidate is checked twice, from two differently named folders, with the same
fixed environment. A candidate is usable when both runs print full-check JSON with the same
signature (flowcheck.signature) and no error's primary location is in the library folder the
build unpacks to a new temporary folder on every run.

Choice, in order of the candidates' ids, depending only on the usable candidates:
1. every project that shows an error code (of an error or a warning) no earlier one shows, and a
   syntax error with no code;
2. every project of area "MF" and every project marked "always";
3. more from each area until it has 10 (20 for F0), alternating projects that check clean and
   projects with errors;
4. more projects that check clean, one area at a time, until 45% check clean, up to 260 in all.
The build fails unless every area F0-F10 and MF has 8 examples or more, 40% or more check clean,
every listed feature appears in one, and a syntax error is shown.

The chosen examples are written under opaque ids (ex-0001, ...) in an order drawn from a fixed
seed, so the ids say nothing of where a project came from.

Writes OUT/examples/examples.json (id and files), OUT/examples/outputs.json (for each id the
build's full stdout and exit status) and OUT/lib/ (the library files the build unpacks on every
run). With --codes nothing but OUT/examples-codes.json is written: what the chosen examples show
(error codes, pragmas, syntax-slip kinds, core-subset constructs of the F0 examples) and the
digest of the examples listing. When frozen-examples.json beside this file is pinned, a listing
with another digest stops the build.
"""

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flowcheck.signature import signature
from flowcheck.slips import constructs, pragmas, slip_kind

RUN_LIMIT = 30.0
DEADLINE = 2700.0
EARLY_RUNS = 20
EARLY_FAILURES = 10
TOTAL = 260
PER_AREA = 10
PER_AREA_CORE = 20
MIN_PER_AREA = 8
CLEAN_TARGET = 0.45
CLEAN_FLOOR = 0.40
LIB_FILES_MIN = 50
VARIANTS = (1, 2)
ID_SEED = "flow-examples-ids"
FROZEN_EXAMPLES = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "frozen-examples.json"
)
AREAS = ["F0", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "MF", ""]
CHECKED_AREAS = [a for a in AREAS if a]

# The listed settings and features, as they are recognised in a project.
FEATURES = [
    ("opt:react.runtime", None),
    ("opt:no_unchecked_indexed_access", None),
    ("opt:enums", None),
    ("opt:component_syntax", None),
    ("opt:all", None),
    ("section:strict", None),
    ("section:lints", None),
    ("js.flow", None),
    ("flow-strict", re.compile(r"@flow\s+strict")),
    (
        "commonjs",
        re.compile(r"\brequire\(|\bmodule\.exports\b|^\s*exports\.\w", re.MULTILINE),
    ),
    ("suppression", re.compile(r"\$Flow(FixMe|ExpectedError|Ignore|Issue)")),
    (
        "component",
        re.compile(
            r"^\s*(export\s+)?(default\s+)?(declare\s+)?component\s+[A-Za-z_$]",
            re.MULTILINE,
        ),
    ),
    (
        "hook",
        re.compile(
            r"^\s*(export\s+)?(default\s+)?hook\s+use|\buse[A-Z]\w*\(", re.MULTILINE
        ),
    ),
    ("enum", re.compile(r"^\s*(export\s+)?enum\s+[A-Za-z_$]", re.MULTILINE)),
    ("opaque", re.compile(r"\bopaque\s+type\b")),
    ("match", re.compile(r"\bmatch\s*\([^\n]*\)\s*\{")),
    ("es-import", re.compile(r"^\s*import\s", re.MULTILINE)),
    ("multi-file", None),
]


def features(files):
    """The listed features a project uses."""
    got = set()
    sources = {p: t for p, t in files.items() if p != ".flowconfig"}
    section = None
    for raw in files.get(".flowconfig", "").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
        elif section == "options":
            got.add("opt:" + line.split("=", 1)[0].strip())
        elif section in ("strict", "lints"):
            got.add("section:" + section)
    if any(p.endswith(".js.flow") for p in sources):
        got.add("js.flow")
    if len(sources) > 1:
        got.add("multi-file")
    text = "\n".join(sources.values())
    for name, rx in FEATURES:
        if rx is not None and rx.search(text):
            got.add(name)
    return got


def write_project(root, files):
    os.makedirs(root)
    for rel, text in sorted(files.items()):
        parts = rel.split("/")
        if rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
            raise ValueError(f"bad project path {rel!r}")
        path = os.path.join(root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as h:
            h.write(text)


def run_reference(reference, files, variant, scratch):
    top = tempfile.mkdtemp(prefix=f"e{variant}-", dir=scratch)
    try:
        root = os.path.join(top, "project" if variant == 1 else "other-folder")
        write_project(root, files)
        env = {"PATH": "/usr/bin:/bin", "HOME": top, "TMPDIR": top, "LANG": "C.UTF-8"}
        t0 = time.monotonic()
        try:
            p = subprocess.run(
                [reference, "full-check", "--json", root],
                check=False,
                cwd=top,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=RUN_LIMIT,
            )
            out, code = p.stdout.decode("utf-8", "replace"), p.returncode
        except subprocess.TimeoutExpired:
            out, code = "", None
        return {"stdout": out, "exit": code, "seconds": round(time.monotonic() - t0, 3)}
    finally:
        shutil.rmtree(top, ignore_errors=True)


def run_all(fn, tasks, jobs, deadline, what):
    """Run fn(task) for every task with `jobs` threads. Stops the build when most of the first
    runs give no full-check JSON, or when the deadline passes."""
    results = {}
    t0 = time.monotonic()
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        futures = {ex.submit(fn, t): t for t in tasks}
        for n, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            task = futures[fut]
            got = fut.result()
            results[task] = got
            if got["exit"] is None or signature(got["stdout"], got["exit"]) is None:
                bad += 1
            if n == EARLY_RUNS and bad >= EARLY_FAILURES:
                ex.shutdown(wait=False, cancel_futures=True)
                sys.exit(
                    f"{bad} of the first {n} {what} runs gave no full-check JSON "
                    f"(last exit {got['exit']}): the release build does not run here"
                )
            if time.monotonic() - t0 > deadline:
                ex.shutdown(wait=False, cancel_futures=True)
                sys.exit(f"{what}: {n} of {len(tasks)} runs done in {deadline:g} s")
            if n % 200 == 0:
                print(
                    f"{what}: {n} of {len(tasks)} runs ({time.monotonic() - t0:.0f} s)",
                    flush=True,
                )
    return results


def capture_lib(build, out_lib, scratch):
    """The library files the release build unpacks into its temporary folder on every run."""
    top = tempfile.mkdtemp(prefix="lib-", dir=scratch)
    root = os.path.join(top, "root")
    write_project(
        root, {".flowconfig": "[options]\n", "a.js": "// @flow\nconst x: number = 1;\n"}
    )
    tdir = os.path.join(top, "t")
    os.mkdir(tdir)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": top,
        "TMPDIR": top,
        "FLOW_TEMP_DIR": tdir,
        "LANG": "C.UTF-8",
    }
    p = subprocess.run(
        [build, "full-check", "--json", "--strip-root", "--max-workers", "1", root],
        check=False,
        cwd=top,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=RUN_LIMIT * 2,
    )
    if p.returncode != 0:
        sys.exit(
            "the release build failed on a one-line project (exit {}): {}".format(
                p.returncode, p.stderr.decode("utf-8", "replace")[:2000]
            )
        )
    found = [d for d in os.listdir(tdir) if d.startswith("flowlib_")]
    if len(found) != 1:
        sys.exit(f"expected one unpacked library folder, found {found!r}")
    shutil.copytree(os.path.join(tdir, found[0]), out_lib)
    shutil.rmtree(top, ignore_errors=True)
    names = sorted(
        os.path.relpath(os.path.join(d, f), out_lib)
        for d, _, fs in os.walk(out_lib)
        for f in fs
    )
    if len(names) < LIB_FILES_MIN:
        sys.exit(f"the unpacked library folder holds only {len(names)} files")
    digest = hashlib.sha256()
    for name in names:
        with open(os.path.join(out_lib, name), "rb") as h:
            digest.update(name.encode() + b"\0" + hashlib.sha256(h.read()).digest())
    return {"files": len(names), "sha256": digest.hexdigest()}


def shown_codes(sig_any):
    """Codes of every error and warning, and "" for a syntax error with no code."""
    out = set()
    for e in sig_any:
        out.update(e or [""])
    return out


def all_codes(stdout):
    """The code lists of every entry (errors and warnings) of a full-check JSON output."""
    data = json.loads(stdout)
    out = []
    for e in data.get("errors") or []:
        if isinstance(e, dict):
            codes = e.get("error_codes") or []
            out.append(sorted(str(c) for c in codes if c))
    return out


def choose(usable):
    """The examples, from the usable candidates (sorted by id). Depends only on them."""
    chosen, ids, covered = [], set(), set()

    def add(c):
        chosen.append(c)
        ids.add(c["id"])

    for c in usable:
        if c["codes"] - covered:
            add(c)
            covered |= c["codes"]
    for c in usable:
        if (c["area"] == "MF" or c.get("always")) and c["id"] not in ids:
            add(c)
    for area in AREAS:
        want = PER_AREA_CORE if area == "F0" else PER_AREA
        have = sum(1 for c in chosen if c["area"] == area)
        rest = [c for c in usable if c["area"] == area and c["id"] not in ids]
        clean = [c for c in rest if c["clean"]]
        erring = [c for c in rest if not c["clean"]]
        turn = 0
        while have < want and (clean or erring) and len(chosen) < TOTAL:
            src = clean if (turn % 2 == 0 and clean) or not erring else erring
            add(src.pop(0))
            have += 1
            turn += 1
    spare = {
        a: [c for c in usable if c["area"] == a and c["clean"] and c["id"] not in ids]
        for a in AREAS
    }
    while len(chosen) < TOTAL and sum(c["clean"] for c in chosen) < CLEAN_TARGET * len(
        chosen
    ):
        moved = False
        for a in AREAS:
            if spare[a] and len(chosen) < TOTAL:
                add(spare[a].pop(0))
                moved = True
        if not moved:
            break
    chosen.sort(key=lambda c: c["id"])
    return chosen


def summarise(chosen):
    feats = {}
    shown_pragmas, kinds, f0 = set(), set(), set()
    for c in chosen:
        for x in features(c["files"]):
            feats[x] = feats.get(x, 0) + 1
        shown_pragmas |= pragmas(c["files"])
        kind = slip_kind(c.get("stdout", ""))
        if kind:
            kinds.add(kind)
        if c["area"] == "F0":
            f0 |= constructs(c["files"])
    return {
        "examples": len(chosen),
        "clean": sum(1 for c in chosen if c["clean"]),
        "per_area": {a: sum(1 for c in chosen if c["area"] == a) for a in AREAS},
        "features": dict(sorted(feats.items())),
        "codes": sorted(set().union(*[c["codes"] for c in chosen])) if chosen else [],
        "pragmas": sorted(shown_pragmas),
        "slip_kinds": sorted(kinds),
        "f0_constructs": sorted(f0),
    }


def opaque(chosen):
    """The chosen examples under ids ex-0001, ... in an order drawn from a fixed seed."""
    order = sorted(
        chosen,
        key=lambda c: hashlib.sha256(f"{ID_SEED}|{c['id']}".encode()).hexdigest(),
    )
    return [dict(c, id=f"ex-{k:04d}") for k, c in enumerate(order, 1)]


def check_frozen(digest):
    """Stop the build when the pinned examples listing has another digest."""
    try:
        with open(FROZEN_EXAMPLES, encoding="utf-8") as h:
            frozen = json.load(h)
    except FileNotFoundError:
        return
    if frozen.get("pinned") and frozen.get("examples_sha256") != digest:
        sys.exit(
            "the examples listing has digest {}, but {} is pinned to {}".format(
                digest, FROZEN_EXAMPLES, frozen.get("examples_sha256")
            )
        )


def problems(summary):
    out = []
    for a in CHECKED_AREAS:
        if summary["per_area"][a] < MIN_PER_AREA:
            out.append(f"area {a} has {summary['per_area'][a]} examples")
    if summary["clean"] < CLEAN_FLOOR * summary["examples"]:
        out.append(f"{summary['clean']} of {summary['examples']} check clean")
    for name, _ in FEATURES:
        if not summary["features"].get(name):
            out.append(f"no example uses {name}")
    if "" not in summary["codes"]:
        out.append("no example shows a syntax error")
    return out


def main():
    args = sys.argv[1:]
    codes_only = args[:1] == ["--codes"]
    if codes_only:
        args = args[1:]
    reference, cands_path, out = args[:3]
    jobs = int(args[3]) if len(args) > 3 else 3
    os.makedirs(out, exist_ok=True)
    scratch = tempfile.mkdtemp(prefix="examples-")
    with open(cands_path, encoding="utf-8") as h:
        cands = sorted(json.load(h), key=lambda c: c["id"])
    by_id = {c["id"]: c for c in cands}
    variants = VARIANTS
    lib = None
    if not codes_only:
        build = os.path.join(
            os.path.dirname(os.path.abspath(reference)), "flow-0.343.0", "flow"
        )
        lib = capture_lib(build, os.path.join(out, "lib"), scratch)
    tasks = [(c["id"], v) for c in cands for v in variants]

    def one(task):
        return run_reference(reference, by_id[task[0]]["files"], task[1], scratch)

    results = run_all(one, tasks, jobs, DEADLINE, "examples")
    usable = []
    for c in cands:
        runs = [results[(c["id"], v)] for v in variants]
        sigs = [
            signature(r["stdout"], r["exit"]) if r["exit"] is not None else None
            for r in runs
        ]
        if any(s is None for s in sigs) or any(s != sigs[0] for s in sigs):
            continue
        sig = sigs[0]
        if any(e[1].startswith("/") for e in sig["errors"]):
            # the primary location is in the library folder the build unpacks to a new
            # temporary folder on every run, so its path is not stable
            continue
        usable.append(
            dict(
                c,
                clean=not sig["errors"] and sig["passed"] is True,
                codes=shown_codes(all_codes(runs[0]["stdout"])),
                stdout=runs[0]["stdout"],
                exit=runs[0]["exit"],
            )
        )
    chosen = choose(usable)
    summary = summarise(chosen)
    summary["candidates"] = len(cands)
    summary["usable"] = len(usable)
    shipped = opaque(chosen)
    listing = json.dumps(
        [{"id": c["id"], "files": c["files"]} for c in shipped],
        indent=1,
        sort_keys=True,
    )
    summary["examples_sha256"] = hashlib.sha256(listing.encode()).hexdigest()
    if codes_only:
        with open(os.path.join(out, "examples-codes.json"), "w", encoding="utf-8") as h:
            json.dump(summary, h, indent=1, sort_keys=True)
        print(json.dumps(summary, sort_keys=True), flush=True)
        shutil.rmtree(scratch, ignore_errors=True)
        return
    summary["library"] = lib
    print(json.dumps(summary, sort_keys=True), flush=True)
    check_frozen(summary["examples_sha256"])
    wrong = problems(summary)
    if wrong:
        sys.exit(
            "the examples do not cover the listed settings and features: "
            + "; ".join(wrong)
        )
    os.makedirs(os.path.join(out, "examples"), exist_ok=True)
    with open(
        os.path.join(out, "examples", "examples.json"), "w", encoding="utf-8"
    ) as h:
        h.write(listing)
    with open(
        os.path.join(out, "examples", "outputs.json"), "w", encoding="utf-8"
    ) as h:
        json.dump(
            {c["id"]: {"stdout": c["stdout"], "exit": c["exit"]} for c in shipped},
            h,
            indent=1,
            sort_keys=True,
        )
    shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
