#!/usr/bin/env python3
"""Record gold runs of batch cases: each case run twice single-threaded (r1, r2) and optionally
once multi-threaded (rt), each in the same fixed work directory.

    record.py <cases.jsonl> <deck_dir> <out_dir> [--ccx ccx] [--cgx cgx] [--jobs N]
              [--timeout S] [--threads T] [--thread-check T2] [--mem-gb G]
              [--workroot /work] [--discard]

Inputs: a case's files are `<deck_dir>/<case.set>/<input>` (or `<deck_dir>/<input>` without a
"set"), copied flat into `<workroot>/<id>` (a fixed path per case: cgx writes input paths into
some outputs). Steps: {"job": name} runs `ccx -i name`; {"cgx": file} runs `cgx -bg file`;
{"copy": [src, dst]} copies a file an earlier step wrote. The last program run's exit code is the
case's; its standard output and error are the outputs "stdout" and "stderr", and an earlier run
at step k gives "stdout@k", "stderr@k" and "rc@k" (compare.py's stream names).

Stored: `<out>/<id>/r1/` every file the run created, `stdout`, `rc`. For r2 and rt only what
differs from r1 after masking (normalize.py) is kept, under `<out>/<id>/r2/` and `rt/`.
`records.jsonl` has one line per case: {"id", "set", "family", "rc", "time", "files",
"stable": {name: bool} (r1 vs r2), "threads": {name: bool} (r1 vs rt, if run)}.
Each run is limited to --mem-gb of address space and --timeout seconds (exit 124).
"""
import argparse, json, os, resource, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from normalize import masked  # noqa: E402
from compare import compare as compare_tol, gradable_binary, is_binary, is_stream, output_kind  # noqa: E402


MAX_FILE = 256 * 2**20    # a run may not write a larger file (RLIMIT_FSIZE); every file is read whole


def limiter(gb):
    def f():
        b = int(gb * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (b, b))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))
    return f


def run_once(case, a, threads):
    """Run the case once; return (rc, seconds, {name: bytes}) of everything it created."""
    src = a.decks / case.get("set", "")
    work = a.workroot / case["id"]
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for f in case.get("inputs", [f"{case['id']}.inp"]):
        shutil.copy(src / f, work / Path(f).name)
    before = set(os.listdir(work))
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), CCX_NPROC_EQUATION_SOLVER=str(threads))
    rc, out, err, t0 = 0, b"", b"", time.time()
    runs = {}   # earlier program runs: step index -> (rc, stdout, stderr)
    steps = case.get("steps", [{"job": case["id"]}])
    last = max(k for k, s in enumerate(steps) if "copy" not in s)
    for k, st in enumerate(steps):
        if "copy" in st:
            s, t = st["copy"]
            if (work / s).exists():
                shutil.copy(work / s, work / t)
            continue
        if "cgx" in st:
            argv = [a.cgx, "-bg", st["cgx"]]
        elif "ccx" in st:  # ccx with its own arguments (command-line forms: no -i, -v, none)
            argv = [a.ccx, *st["ccx"]]
        else:
            argv = [a.ccx, "-i", st["job"]]
        try:
            p = subprocess.run(argv, cwd=work, capture_output=True, timeout=a.timeout, env=env,
                               preexec_fn=limiter(a.mem_gb))
            rc, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:
            rc, out, err = 124, (e.stdout or b""), (e.stderr or b"")
        if k != last:
            runs[k] = (rc, out, err)
    dt = time.time() - t0
    files = {}
    for f in sorted(set(os.listdir(work)) - before):
        p = work / f
        if p.is_file():
            files[f] = p.read_bytes()
    for k, (r, o, e) in runs.items():
        files[f"stdout@{k}"], files[f"stderr@{k}"], files[f"rc@{k}"] = o, e, str(r).encode()
    files["stderr"] = err
    files["stdout"] = out
    shutil.rmtree(work, ignore_errors=True)
    return rc, dt, files


def compare(f1, f2, rc1, rc2):
    st = {"rc": rc1 == rc2, "file_set": set(f1) == set(f2)}
    for n, b in f1.items():
        st[n] = n in f2 and masked(b) == masked(f2[n])
    return st


def tolerance(case, f1, fx, rc1, rcx):
    """compare.py verdicts (text outputs and .frd files that decode) of another run against r1."""
    out = {"rc": rc1 == rcx}
    for n, b in f1.items():
        if is_binary(b) and not gradable_binary(n, b):
            continue
        if n not in fx:
            out[n] = False
            continue
        out[n] = compare_tol(n, b, fx[n], output_kind(n, case))[0]
    return out


def save(dest, files, rc, only=None):
    dest.mkdir(parents=True, exist_ok=True)
    for n, b in files.items():
        if only is None or n in only:
            (dest / n).write_bytes(b)
    (dest / "rc").write_text(str(rc))


def record(case, a):
    d = a.out / case["id"]
    rc1, t1, f1 = run_once(case, a, a.threads)
    rc2, _, f2 = run_once(case, a, a.threads)
    stable = compare(f1, f2, rc1, rc2)
    threads = None
    if not a.discard:
        save(d / "r1", f1, rc1)
        save(d / "r2", f2, rc2, only={n for n, ok in stable.items() if not ok} | (set(f2) - set(f1)))
    extra = {}
    if a.thread_check:
        rct, _, ft = run_once(case, a, a.thread_check)
        threads = compare(f1, ft, rc1, rct)
        extra["threads_tol"] = tolerance(case, f1, ft, rc1, rct)
        if not a.discard:
            save(d / "rt", ft, rct, only={n for n, ok in threads.items() if not ok} | (set(ft) - set(f1)))
    if a.alt_bin:  # an independent build of the same program (other flags, other LAPACK)
        alt = argparse.Namespace(**vars(a))
        alt.ccx, alt.cgx = str(a.alt_bin / "ccx"), str(a.alt_bin / "cgx")
        rca, _, fa = run_once(case, alt, a.threads)
        extra["alt_tol"] = tolerance(case, f1, fa, rc1, rca)
    r = {"id": case["id"], "set": case.get("set"), "family": case.get("family"), "rc": rc1,
         "time": round(t1, 3), "files": sorted(n for n in f1 if not is_stream(n)), "stable": stable}
    if threads is not None:
        r["threads"] = threads
    r.update(extra)
    r["stdout_messages"] = not compare_tol("stdout", f1.get("stdout", b""), b"", "ccx-stdout")[0]
    r["empty"] = sorted(n for n, b in f1.items() if not is_stream(n) and not b.strip())
    r["messages"] = {n: not compare_tol(n, b, b"", "ccx-stdout")[0] for n, b in f1.items()
                     if n.split("@")[0] in ("stdout", "stderr")}
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", type=Path); ap.add_argument("decks", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--ccx", default="ccx"); ap.add_argument("--cgx", default="cgx")
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--timeout", type=int, default=600); ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--thread-check", type=int, default=0, help="also run once with this many threads")
    ap.add_argument("--mem-gb", type=float, default=4.0)
    ap.add_argument("--alt-bin", type=Path, help="folder with another build's ccx and cgx, run once and compared by tolerance")
    ap.add_argument("--workroot", type=Path, default=Path("/tmp/rec-work"))
    ap.add_argument("--discard", action="store_true", help="keep only records.jsonl (coverage runs)")
    ap.add_argument("--resume", action="store_true", help="append to records.jsonl; skip finished cases and cases a previous attempt died in")
    a = ap.parse_args()
    cases = [json.loads(l) for l in a.cases.read_text().splitlines() if l.strip()]
    a.out.mkdir(parents=True, exist_ok=True)
    rec_path, started_path = a.out / "records.jsonl", a.out / "started.log"
    done, lost = set(), set()
    if a.resume and rec_path.exists():
        done = {json.loads(l)["id"] for l in rec_path.read_text().splitlines() if l.strip()}
        started = set(started_path.read_text().split()) if started_path.exists() else set()
        lost = started - done   # in flight when a previous attempt died: never retried
    mode = "a" if a.resume else "w"
    with open(rec_path, mode) as f, open(started_path, mode) as st:
        byid = {c["id"]: c for c in cases}
        for cid in sorted(lost):
            c = byid.get(cid, {})
            f.write(json.dumps({"id": cid, "set": c.get("set"), "family": c.get("family"), "rc": -999, "time": 0,
                                "lost": "recorder died while this case ran", "stable": {"rc": False}}) + "\n")
        todo = [c for c in cases if c["id"] not in done and c["id"] not in lost]
        lock = threading.Lock()

        def one(c):
            with lock:
                st.write(c["id"] + "\n"); st.flush()
            return record(c, a)
        with ThreadPoolExecutor(a.jobs) as ex:
            for fut in as_completed([ex.submit(one, c) for c in todo]):
                r = fut.result()
                with lock:
                    f.write(json.dumps(r) + "\n"); f.flush()
    recs = [json.loads(l) for l in open(a.out / "records.jsonl")]
    ok = sum(r["rc"] == 0 for r in recs)
    unstable = sum(not all(r["stable"].values()) for r in recs)
    thr = sum(not all(r.get("threads", {}).values()) for r in recs if "threads" in r)
    print(f"{len(recs)} cases, rc0 {ok}, unstable {unstable}, thread-sensitive {thr}, "
          f"time {sum(r.get('time', 0) for r in recs):.0f}s")


if __name__ == "__main__":
    main()
