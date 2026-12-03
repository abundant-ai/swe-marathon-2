"""Record the example projects with Flow 0.343.0's release build, while the working image is built.

usage: python3 -I record_examples.py REFERENCE CANDIDATES OUT [JOBS]

The candidates are code blocks of Flow's documentation, each a project with the documentation's
own `.flowconfig` setting (some with a slip typed into a core-subset snippet). Each is checked
twice through REFERENCE (the launcher, with the release build beside it in `flow-0.343.0/`);
one whose two results differ, or that takes over 5 seconds, is not used. The examples are then
chosen in order of their names: first every project that shows an error code no earlier one
shows, then more from each documentation area until each has 10 (20 for core-subset snippets),
alternating projects that check clean and projects with errors, up to 200 in all.

Writes OUT/examples/examples.json, OUT/examples/outputs.json and OUT/lib/ (the library files the
build unpacks on every run).
"""

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from signature import signature

MAX_SECONDS = 5.0
RUN_LIMIT = 60.0
TOTAL = 200
PER_AREA = 10
PER_AREA_CORE = 20
AREAS = ["F0", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", ""]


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


def capture_lib(build, out_lib, scratch):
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
        timeout=RUN_LIMIT,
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


def main():
    reference, cands_path, out = sys.argv[1:4]
    jobs = int(sys.argv[4]) if len(sys.argv) > 4 else 3
    scratch = tempfile.mkdtemp(prefix="examples-")
    build = os.path.join(
        os.path.dirname(os.path.abspath(reference)), "flow-0.343.0", "flow"
    )
    capture_lib(build, os.path.join(out, "lib"), scratch)
    with open(cands_path, encoding="utf-8") as h:
        cands = sorted(json.load(h), key=lambda c: c["id"])
    tasks = [(c["id"], v) for c in cands for v in (1, 2)]
    by_id = {c["id"]: c for c in cands}

    def one(task):
        return task, run_reference(reference, by_id[task[0]]["files"], task[1], scratch)

    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        for task, got in ex.map(one, tasks):
            results[task] = got
    usable = []
    for c in cands:
        a, b = results[(c["id"], 1)], results[(c["id"], 2)]
        sa = signature(a["stdout"], a["exit"]) if a["exit"] is not None else None
        sb = signature(b["stdout"], b["exit"]) if b["exit"] is not None else None
        if sa is None or sa != sb or max(a["seconds"], b["seconds"]) > MAX_SECONDS:
            continue
        codes = {code for e in sa["errors"] for code in e[0]}
        usable.append(dict(c, sig=sa, codes=codes, stdout=a["stdout"], exit=a["exit"]))

    chosen, covered = [], set()
    for c in usable:
        if len(chosen) < TOTAL and c["codes"] - covered:
            chosen.append(c)
            covered |= c["codes"]
    for area in AREAS:
        want = PER_AREA_CORE if area == "F0" else PER_AREA
        have = [c for c in chosen if c["area"] == area]
        rest = [c for c in usable if c["area"] == area and c not in chosen]
        clean = [c for c in rest if not c["sig"]["errors"]]
        erring = [c for c in rest if c["sig"]["errors"]]
        turn = 0
        while len(have) < want and (clean or erring) and len(chosen) < TOTAL:
            src = clean if (turn % 2 == 0 and clean) or not erring else erring
            c = src.pop(0)
            chosen.append(c)
            have.append(c)
            turn += 1
    chosen.sort(key=lambda c: c["id"])
    os.makedirs(os.path.join(out, "examples"), exist_ok=True)
    with open(
        os.path.join(out, "examples", "examples.json"), "w", encoding="utf-8"
    ) as h:
        json.dump(
            [{"id": c["id"], "files": c["files"]} for c in chosen],
            h,
            indent=1,
            sort_keys=True,
        )
    with open(
        os.path.join(out, "examples", "outputs.json"), "w", encoding="utf-8"
    ) as h:
        json.dump(
            {c["id"]: {"stdout": c["stdout"], "exit": c["exit"]} for c in chosen},
            h,
            indent=1,
            sort_keys=True,
        )
    print(
        json.dumps(
            {
                "candidates": len(cands),
                "usable": len(usable),
                "examples": len(chosen),
                "clean": sum(1 for c in chosen if not c["sig"]["errors"]),
                "error_codes_shown": len(covered),
            },
            sort_keys=True,
        )
    )
    shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
