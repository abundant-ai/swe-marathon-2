"""Records the cases with the installed kicad-cli and keeps the checks that are fair tests.

    python3 record.py CASES.jsonl DATASET [--workers N] [--tests DIR]

--tests is the folder holding the verifier package (tests/).

1. record: each case runs once in a new folder; the input files and the files written go into
   DATASET/files/<sha256[:2]>/<sha256>.gz (gzip) and the run into DATASET/records/<id>.json.
   Plots (SVG, PDF, PostScript) are stored as their rendered pages only, which is all the
   verifier compares; a 3D PDF is stored as it is. Project inputs keep only what the schematic commands read (schematics,
   symbol and footprint libraries, project file, library tables, drawing sheets).
2. select: each record is replayed twice more with kicad-cli (a pass over all records takes
   minutes, so the replays run at other times and in other folders) and once with a program
   that does nothing. A record is kept only if at least one stable check fails the do-nothing
   program (and, for an edited project, differs from the unedited project's output) and KiCad
   did not crash. Every stable check of a kept record is retained so exit codes, streams, and
   unchanged output files are enforced during replay.
3. DATASET/tests.jsonl lists the kept records with their kept checks; DATASET/summary.json counts.

Runs as the user the tests are recorded as, with the verifier's own Run and check code.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "USER": "dev",
    "LOGNAME": "dev",
}
TIMEOUT = 600
R = C = N = None  # verifier modules, imported in setup()


def setup(tests):
    global R, C, N
    sys.path.insert(0, tests)
    from verifier import compare as C_
    from verifier import normalise as N_
    from verifier import recorded as R_

    R, C, N = R_, C_, N_


# What kicad-cli reads from a project folder; the rest (3D models, fabrication outputs, images,
# backups) is left out of the recorded input.
INPUT_KEEP = re.compile(
    r"(\.(kicad_sch|kicad_pro|kicad_sym|kicad_wks|kicad_mod|kicad_pcb|kicad_dru|kicad_jobset)"
    r"|(^|/)(sym|fp)-lib-table|^out/\.keep)$"
)
# 3D models, kept in the input of the 3D exports and renders ("keep": "models").
MODELS = re.compile(r"\.(step|stp|stpz|wrl|wrz|igs|iges)$", re.IGNORECASE)
# Library tables and design rules a board or schematic in a shared QA folder may use.
SHARED = {"fp-lib-table", "sym-lib-table"}


def put_bytes(store, data):
    """Stores content gzip-compressed under its sha256; returns the sha256."""
    h = hashlib.sha256(data).hexdigest()
    dst = os.path.join(store, h[:2], h + ".gz")
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dst))
        with os.fdopen(fd, "wb") as f:
            f.write(gzip.compress(data, compresslevel=9, mtime=0))
        os.replace(tmp, dst)
    return h


def put(store, path):
    return put_bytes(store, open(path, "rb").read())


def stage(case, store, work):
    """{relative path: sha256} of the case's input folder."""
    d = tempfile.mkdtemp(dir=work)
    try:
        if case.get("src"):
            if case.get("flat") or case.get("stem"):  # QA folders hold other tests too
                stem = case.get("stem")
                for f in os.listdir(case["src"]):
                    p = os.path.join(case["src"], f)
                    if os.path.isfile(p) and (
                        not stem or f in SHARED or f.rsplit(".", 1)[0] == stem
                    ):
                        shutil.copy(p, d)
            else:
                shutil.copytree(case["src"], d, dirs_exist_ok=True, symlinks=False)
            keep = case.get("keep")
            for rel in list(R.tree(d)):
                wanted = (
                    keep == "all"
                    or INPUT_KEEP.search(rel)
                    or (keep == "models" and MODELS.search(rel))
                )
                if not wanted or (
                    case.get("exclude") and re.search(case["exclude"], rel)
                ):
                    os.remove(os.path.join(d, rel))
        for rel, src in case.get("copy", {}).items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
            shutil.copy(src, os.path.join(d, rel))
        for rel, text in case.get("patch", {}).items():
            path = os.path.join(d, rel)
            if isinstance(
                text, dict
            ):  # {"splice": [start, end, replacement]} of the file's text
                a, b, t = text["splice"]
                old = Path(path).read_text()
                text = old[:a] + t + old[b:]
            os.makedirs(os.path.dirname(path) or d, exist_ok=True)
            Path(path).write_text(text)
        os.makedirs(os.path.join(d, "out"), exist_ok=True)
        open(os.path.join(d, "out", ".keep"), "w").close()
        return {rel: put(store, os.path.join(d, rel)) for rel in R.tree(d)}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def record_case(case, dataset, work):
    store = os.path.join(dataset, "files")

    def blob(h):
        return os.path.join(store, h[:2], h + ".gz")

    inp = stage(case, store, work)
    rec = R.Record(
        case["id"],
        case["family"],
        case["argv"],
        "",
        "",
        inp,
        {},
        [],
        0,
        "",
        "",
        0.0,
        blob=blob,
    )
    run = R.Run(rec, R.Limits(env=ENV, timeout=TIMEOUT), work_root=work)
    try:
        out, rendered = {}, {}
        for rel in run.written():
            p = os.path.join(run.root, rel)
            kind = C.plot_kind(rel)
            if kind == "pdf" and C.models.is_3d_pdf(Path(p).read_bytes()):
                kind = None  # a 3D PDF is compared as a file: its page is only a poster
            if kind:  # keep the rendered pages, not the plot file
                out[rel] = R.sha256(p)
                try:
                    rendered[rel] = [
                        put_bytes(store, C.render.to_png(pg))
                        for pg in C.render.pages(
                            p, kind, preserve_alpha=(kind == "svg")
                        )
                    ]
                except Exception:  # noqa: BLE001 - KiCad wrote a plot nothing renders
                    rendered[rel] = []  # no page to compare
            else:
                out[rel] = put(store, p)
        r = {
            "id": case["id"],
            "family": case["family"],
            "kind": case["kind"],
            "hidden": case["hidden"],
            "project": case.get("project"),
            "argv": case["argv"],
            "root": run.root,
            "home": run.home,
            "input": inp,
            "output": out,
            "rendered": rendered,
            "removed": run.removed(),
            "exit": run.rc if run.rc is not None else -1,
            "timed_out": run.timed_out,
            "stdout": run.out.decode("utf-8", "replace"),
            "stderr": run.err.decode("utf-8", "replace"),
            "seconds": round(run.seconds, 3),
        }
    finally:
        run.close()
    Path(dataset, "records", case["id"] + ".json").write_text(json.dumps(r))
    return case["id"]


def replay(rid, dataset, work, program):
    rec = R.Record.load(
        os.path.join(dataset, "records", rid + ".json"), os.path.join(dataset, "files")
    )
    run = R.Run(
        rec, R.Limits(env=ENV, timeout=TIMEOUT), work_root=work, program=program
    )
    try:
        return rid, R.check(run)
    finally:
        run.close()


def signature(rid, dataset):
    """What a run produced, with paths and dates normalised: to tell whether an edit mattered.
    Returns (signature, {output file: normalised sha256})."""
    r = json.loads(Path(dataset, "records", rid + ".json").read_text())

    def text(t):
        return N.normalise(t, r["root"], r["home"])

    files = []
    for rel, h in sorted(r["output"].items()):
        if rel in r.get("rendered", {}):
            files.append((rel, "pages:" + ",".join(r["rendered"][rel])))
            continue
        b = R.read_blob(os.path.join(dataset, "files", h[:2], h + ".gz"))
        b = C.canonical_bytes(b, rel, r["root"], r["home"])
        files.append((rel, hashlib.sha256(b).hexdigest()))
    return (
        r["exit"],
        text(r["stdout"]),
        text(r["stderr"]),
        tuple(files),
        tuple(r["removed"]),
    ), dict(files)


def prune(dataset):
    """Removes the records not in tests.jsonl and the stored files no kept record uses."""
    kept = {
        json.loads(line)["record"]
        for line in Path(dataset, "tests.jsonl").read_text().splitlines()
    }
    used = set()
    for f in os.listdir(os.path.join(dataset, "records")):
        rel = f"records/{f}"
        if rel not in kept:
            os.remove(os.path.join(dataset, rel))
            continue
        r = json.loads(Path(dataset, rel).read_text())
        used |= set(r["input"].values()) | set(r["output"].values())
        used |= {p for pages in r.get("rendered", {}).values() for p in pages}
    for d in os.listdir(os.path.join(dataset, "files")):
        for h in os.listdir(os.path.join(dataset, "files", d)):
            if h[:-3] not in used:
                os.remove(os.path.join(dataset, "files", d, h))


def select_record_checks(g1, g2, dm, same_as_base=()):
    """Return `(kept, unstable, discriminative)` for one recorded run.

    `unstable` lists checks that differed on either KiCad replay. `discriminative` lists
    stable checks that fail the do-nothing program and (for edit runs) differ from the
    unedited project. When at least one discriminative check exists, `kept` retains every
    stable check so exit codes, streams, and unchanged outputs are still enforced."""
    unstable = [n for n in g1 if g1[n] is not None or g2[n] is not None]
    discriminative = [
        n
        for n in g1
        if n not in unstable and dm[n] is not None and n not in same_as_base
    ]
    kept = [n for n in g1 if n not in unstable] if discriminative else []
    return kept, unstable, discriminative


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("dataset")
    ap.add_argument("--workers", type=int, default=os.cpu_count())
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--tests", default=os.path.join(here, "..", "..", "tests"))
    ap.add_argument("--dummy", default=os.path.join(here, "dummy.sh"))
    a = ap.parse_args()
    a.tests = os.path.abspath(a.tests)
    setup(a.tests)
    cases = [json.loads(line) for line in Path(a.cases).read_text().splitlines()]
    for d in ("records", "files"):
        os.makedirs(os.path.join(a.dataset, d), exist_ok=True)
    work = tempfile.mkdtemp(prefix="rec-")
    with ProcessPoolExecutor(a.workers, initializer=setup, initargs=(a.tests,)) as pool:
        list(
            pool.map(
                record_case,
                cases,
                [a.dataset] * len(cases),
                [work] * len(cases),
                chunksize=4,
            )
        )
        print("recorded", len(cases), flush=True)
        ids = [c["id"] for c in cases]
        passes = {}
        for name, program in (
            ("gold1", "kicad-cli"),
            ("gold2", "kicad-cli"),
            ("dummy", a.dummy),
        ):
            passes[name] = dict(
                pool.map(
                    replay,
                    ids,
                    [a.dataset] * len(ids),
                    [work] * len(ids),
                    [program] * len(ids),
                    chunksize=4,
                )
            )
            print("replayed", name, flush=True)
        sigs = dict(
            zip(ids, pool.map(signature, ids, [a.dataset] * len(ids), chunksize=16))
        )
    by_id = {c["id"]: c for c in cases}
    base = {}
    for c in cases:
        if c["kind"] in ("command", "library"):  # unedited inputs
            base[(c["project"], tuple(c["argv"]))] = c["id"]
    counts = collections.Counter()
    fam_checks = collections.Counter()
    with open(os.path.join(a.dataset, "tests.jsonl"), "w") as f:
        for rid in ids:
            c = by_id[rid]
            r = json.loads(Path(a.dataset, "records", rid + ".json").read_text())
            if r["timed_out"]:
                counts["dropped: timed out"] += 1
                continue
            if r["exit"] in (255, 134, 139) or "Unhandled exception" in r["stderr"]:
                counts["dropped: KiCad crashed"] += 1
                continue
            same_as_base = set()
            if c["kind"].startswith(("edit:", "libedit:")):
                b = base.get((c["project"], tuple(c["argv"])))
                if b and sigs[b][0] == sigs[rid][0]:
                    counts["dropped: edit changed nothing"] += 1
                    continue
                if b:  # output files the edit left as they are: answerable from the unedited project
                    same_as_base = {
                        f"file {rel}"
                        for rel, h in sigs[rid][1].items()
                        if sigs[b][1].get(rel) == h
                    }
            g1, g2, dm = (
                passes["gold1"][rid],
                passes["gold2"][rid],
                passes["dummy"][rid],
            )
            kept, unstable, discriminative = select_record_checks(
                g1, g2, dm, same_as_base
            )
            counts["checks identical to unedited project"] += len(same_as_base)
            if unstable:
                counts["records with unstable checks"] += 1
            if not discriminative:
                counts["dropped: no check kept"] += 1
                continue
            counts["kept"] += 1
            fam_checks[c["family"]] += len(kept)
            f.write(
                json.dumps(
                    {
                        "record": f"records/{rid}.json",
                        "family": c["family"],
                        "kind": c["kind"],
                        "hidden": c["hidden"],
                        "checks": kept,
                        "unstable": unstable,
                        "why_unstable": {  # first difference, for diagnosis
                            n: str(g1[n] or g2[n])[:300] for n in unstable
                        },
                        "seconds": r["seconds"],
                    }
                )
                + "\n"
            )
    import select_tests  # second pass: tests a stub passes, duplicate results

    kept, sel = select_tests.select(a.dataset, N.normalise)
    with open(os.path.join(a.dataset, "tests.jsonl"), "w") as f:
        f.writelines(json.dumps(t) + "\n" for t in kept)
    counts.update({k: v for k, v in sel.items() if k != "kept"})
    counts["kept"] = len(kept)
    fam_checks = collections.Counter()
    fam_tests = collections.Counter()
    for t in kept:
        fam_checks[t["family"]] += len(t["checks"])
        fam_tests[t["family"]] += 1
    prune(a.dataset)
    summary = {
        "cases": len(cases),
        **counts,
        "tests_by_family": dict(fam_tests),
        "checks_by_family": dict(fam_checks),
    }
    Path(a.dataset, "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
