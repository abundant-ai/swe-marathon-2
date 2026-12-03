#!/usr/bin/env python3
"""Grade batch cases: run the gold and the candidate on every case and compare the graded outputs.

    grade.py <graded.jsonl> <bundle_dir> <out_dir> --cand-bin /app/rebuild/bin [--gold-bin /opt/gold/bin]
             [--uid 10001] [--jobs N] [--timeout 120] [--fresh-seed S --fresh-dir D]

- Each case runs at the same fixed path (/work/<id>): first the gold (as root, from a directory
  only root can read), then the candidate (as --uid, with a clean environment). cgx writes input
  paths into some outputs, so the path must be the same for both.
- A case passes when the candidate's exit codes (of every program run in the case) equal the
  gold's, every graded output (listed in graded.jsonl, chosen by the dataset's stability filter;
  files, and the standard output and error of each run) matches by compare.py, and the candidate
  writes no file the gold does not write (status, convergence and solver logs, restart and .eig
  files excepted).
- With --fresh-seed, it also generates new decks (gen_cases.py with that seed), runs the gold on
  them twice and grades the outputs whose two gold runs agree: family "fresh".
Writes <out_dir>/results.jsonl (per case: family, pass, first difference) and summary.json
(per family: passed, total, share).
"""
import argparse, json, os, shutil, signal, stat, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "harvest"))
from compare import FrdError, compare, gradable_binary, is_stream, output_kind  # noqa: E402
from normalize import masked  # noqa: E402

MAX_FILE = 256 * 2**20   # no run may write a larger file (also protects the verifier's disk); files are read whole
MAX_TOTAL = 1024 * 2**20   # all files one case writes, together (instruction); more is not read: the case fails
TOO_MUCH = "\0too much output"   # marker key in a case's outputs (never a file name)


def _limits():
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))


def read_outputs(work: Path, before: set) -> dict:
    """Regular files the run created (no links followed), whole (RLIMIT_FSIZE bounds each one);
    when they hold more than MAX_TOTAL together, none is read and the TOO_MUCH marker is returned."""
    out = {}
    total = 0
    for name in set(os.listdir(work)) - before:
        try:
            st = os.lstat(work / name)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            total += st.st_size
    if total > MAX_TOTAL:
        return {TOO_MUCH: str(total).encode()}
    for name in sorted(set(os.listdir(work)) - before):
        p = work / name
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode):
            continue
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        if not stat.S_ISREG(os.fstat(fd).st_mode):   # replaced since lstat
            os.close(fd)
            continue
        with os.fdopen(fd, "rb") as f:
            out[name] = f.read()
    return out


def safe_copy(work: Path, src: str, dst: str, uid):
    """Copy one file inside a work folder the candidate owns, as root, without following links:
    the source is opened with O_NOFOLLOW, the target is unlinked and created with O_EXCL."""
    if "/" in src or "/" in dst:
        return
    try:   # non-blocking: a named pipe planted under the name must not stall the grader
        fi = os.open(work / src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return
    with os.fdopen(fi, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return
        data = f.read(MAX_FILE + 1)
    try:
        os.unlink(work / dst)            # does not follow a link
    except FileNotFoundError:
        pass
    try:
        fo = os.open(work / dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except OSError:
        return                           # something was planted again: the step just does not happen
    with os.fdopen(fo, "wb") as f:
        f.write(data)
        if uid is not None:
            os.fchown(f.fileno(), uid, uid)


def run_case(case, bundle: Path, bindir: Path, uid, timeout, workroot: Path):
    src = bundle / case.get("set", "")
    work = workroot / case["id"]
    shutil.rmtree(work, ignore_errors=True)
    work.parent.mkdir(parents=True, exist_ok=True)
    work.mkdir(mode=0o700)   # private from the start; the candidate's run is given it below
    for f in case.get("inputs", [f"{case['id']}.inp"]):
        shutil.copy(src / f, work / Path(f).name)
    home = work.parent / (case["id"] + ".home")
    shutil.rmtree(home, ignore_errors=True); home.mkdir(mode=0o700)
    if uid is not None:
        for p in (work, home):
            os.chown(p, uid, uid)
        for p in work.iterdir():
            os.chown(p, uid, uid)
    else:  # the gold's run: nobody else may look while it writes (cases run in parallel)
        os.chmod(work, 0o700); os.chmod(home, 0o700)
    before = set(os.listdir(work))
    env = {"PATH": f"{bindir}:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "OMP_NUM_THREADS": "1",
           "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
    rc, out, err = 0, b"", b""
    runs = {}   # earlier program runs: step index -> (rc, stdout, stderr)
    steps = case.get("steps", [{"job": case["id"]}])
    last = max(k for k, s in enumerate(steps) if "copy" not in s)
    for k, st in enumerate(steps):
        if "copy" in st:
            safe_copy(work, st["copy"][0], st["copy"][1], uid)
            continue
        if "cgx" in st:
            argv = [str(bindir / "cgx"), "-bg", st["cgx"]]
        elif "ccx" in st:  # ccx with its own arguments (command-line forms: no -i, -v, none)
            argv = [str(bindir / "ccx"), *st["ccx"]]
        else:
            argv = [str(bindir / "ccx"), "-i", st["job"]]
        kw = {"user": uid, "group": uid, "extra_groups": []} if uid is not None else {}
        # own process group, killed as a whole after the step (other cases run in parallel). Output
        # goes to files (size-limited by RLIMIT_FSIZE), never into the grader's memory unbounded.
        logs = [home.parent / (case["id"] + s) for s in (".stdout", ".stderr")]
        fds = [os.open(l, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600) for l in logs]   # the gold's: root only
        lo, le = os.fdopen(fds[0], "wb"), os.fdopen(fds[1], "wb")
        with lo, le:
            if uid is not None:
                for l in logs:
                    os.chown(l, uid, uid)
            try:
                p = subprocess.Popen(argv, cwd=work, env=env, stdout=lo, stderr=le,
                                     stdin=subprocess.DEVNULL, start_new_session=True, preexec_fn=_limits, **kw)
            except OSError as e:
                p, rc, spawn_error = None, 127, str(e).encode()
            if p is not None:
                try:
                    p.wait(timeout=timeout)
                    rc = p.returncode
                except subprocess.TimeoutExpired:
                    rc = 124
                finally:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    if p.poll() is None:
                        p.wait()
        out, err = (open(l, "rb").read(MAX_FILE + 1) for l in logs)
        for l in logs:
            l.unlink()
        if p is None:
            err = spawn_error
        if k != last:
            runs[k] = (rc, out, err)
    files = read_outputs(work, before)
    for k, (r, o, e) in runs.items():
        files[f"stdout@{k}"], files[f"stderr@{k}"], files[f"rc@{k}"] = o, e, str(r).encode()
    files["stdout"], files["stderr"] = out, err
    shutil.rmtree(work, ignore_errors=True); shutil.rmtree(home, ignore_errors=True)
    return rc, files


# Outputs never graded:
# the SPOOLES library's log, the iteration residuals (.cvg) and counts (.sta), and the undocumented
# .12d file, and the CFD solver's convergence log (.fcv).
NOT_GRADED_NAMES = {"spooles.out"}
NOT_GRADED_SUFFIXES = (".cvg", ".12d", ".sta", ".fcv")
# Files a candidate may write although the gold does not (instruction: optional logs and the
# private binary restart and eigenmode files).
OPTIONAL_SUFFIXES = NOT_GRADED_SUFFIXES + (".rout", ".rin", ".eig")


def gradable(name: str) -> bool:
    return is_stream(name) or (name not in NOT_GRADED_NAMES and not name.endswith(NOT_GRADED_SUFFIXES))


def optional(name: str) -> bool:
    return name in NOT_GRADED_NAMES or name.endswith(OPTIONAL_SUFFIXES)


def no_messages(name: str, data: bytes, case) -> bool:
    """ccx's stdout of a run without message blocks (not graded: an empty one would match)."""
    return (name.split("@")[0] == "stdout" and output_kind(name, case) == "ccx-stdout"
            and compare(name, data, b"", "ccx-stdout")[0])


def grade_case(case, a, lock):
    """-> result dict; None for a fresh case the gold does not reproduce (not graded); a result with
    "gold_error" when the live gold run disagrees with the recording (a grader failure)."""
    # the gold and the candidate share /work/<id>; one at a time per case
    rg, fg = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
    graded = case.get("graded")
    if graded is None:  # fresh decks: the gold run twice decides what is graded
        rg2, fg2 = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
        if rg2 != rg or rg in (124,) or rg < 0:
            if case.get("family") == "cli":   # a fixed command-line case: the gold must reproduce it
                return {"id": case["id"], "family": "cli", "pass": None,
                        "gold_error": f"gold exits {rg} then {rg2}"}
            return None
        graded = [n for n, b in fg.items() if gradable(n) and n in fg2 and (b.strip() or is_stream(n))
                  and (b"\0" not in b[:65536] or gradable_binary(n, b))
                  and compare(n, b, fg2[n], output_kind(n, case))[0] and not no_messages(n, b, case)]
        if not [n for n in graded if not (n.split("@")[0] == "stderr" or n.startswith("rc@"))]:
            if case.get("family") == "cli":
                return {"id": case["id"], "family": "cli", "pass": None,
                        "gold_error": "no stable output to grade"}
            return None
    else:  # recorded case: the live gold must reproduce the recording, or the grader is broken
        graded = [n for n in graded if gradable(n)]
        missing = [n for n in graded if n not in fg]
        if rg != case.get("rc", rg) or missing:
            # a slow machine or a stall: run the gold once more with five times the time limit
            rg, fg = run_case(case, a.bundle, a.gold_bin, None, a.timeout * 5, a.workroot)
            missing = [n for n in graded if n not in fg]
        if rg != case.get("rc", rg) or missing:
            return {"id": case["id"], "family": case.get("family"), "pass": None,
                    "gold_error": f"gold exit {rg} (recorded {case.get('rc')}), missing {missing[:3]}"}
        # an output the gold leaves empty (a file opened and never written) is not graded
        graded = [n for n in graded if is_stream(n) or fg[n].strip()] or graded
    if TOO_MUCH in fg:
        return {"id": case["id"], "family": case.get("family"), "pass": None,
                "gold_error": f"the gold wrote {fg[TOO_MUCH].decode()} bytes"}
    rc, fc = run_case(case, a.bundle, a.cand_bin, a.uid, a.timeout, a.workroot)
    res = {"id": case["id"], "family": case.get("family"), "pass": True, "detail": "ok"}
    if TOO_MUCH in fc:
        res.update({"pass": False, "detail": f"wrote {fc[TOO_MUCH].decode()} bytes of files (limit {MAX_TOTAL})"})
        return res
    if rc != rg:
        res.update({"pass": False, "detail": f"exit code {rc}, gold {rg}"})
        return res
    # every file the gold writes must be written (also those not compared: unstable values)
    absent = sorted(n for n in fg if not is_stream(n) and not optional(n) and n not in fc)
    if absent:
        res.update({"pass": False, "detail": f"{absent[0]} not written"})
        return res
    for name in graded:
        if name not in fc:
            res.update({"pass": False, "detail": f"{name} not written"})
            return res
        try:
            ok, msg = compare(name, fg[name], fc[name], output_kind(name, case))
        except FrdError as e:
            return {"id": case["id"], "family": case.get("family"), "pass": None,
                    "gold_error": f"the gold's {name} does not decode: {e}"}
        if not ok:
            res.update({"pass": False, "detail": f"{name}: {msg}"})
            return res
    extra = sorted(n for n in fc if not is_stream(n) and n not in fg and not optional(n))
    if extra:
        res.update({"pass": False, "detail": f"wrote {extra[0]}, which the gold does not write"
                                              + (f" (and {len(extra) - 1} more)" if len(extra) > 1 else "")})
    return res


def fresh_cases(seed, outdir: Path):
    d = outdir / "fresh"
    subprocess.run([sys.executable, str(HERE / "harvest/gen_cases.py"), str(d), "--seed", str(seed)],
                   check=True, stdout=subprocess.DEVNULL)
    rows = [json.loads(l) for l in (d / "cases.jsonl").read_text().splitlines()]
    return [dict(r, family="fresh", set="") for r in rows], d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("graded", type=Path); ap.add_argument("bundle", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--cand-bin", type=Path, required=True); ap.add_argument("--gold-bin", type=Path, default=Path("/opt/gold/bin"))
    ap.add_argument("--uid", type=int, default=10001); ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--timeout", type=int, default=120); ap.add_argument("--workroot", type=Path, default=Path("/work"))
    ap.add_argument("--fresh-seed", type=int); ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    for d in (a.out, a.workroot):   # created fresh by root: nothing left in them by anyone else
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.exists():
            shutil.rmtree(d)
    a.out.mkdir(mode=0o700, parents=True); a.workroot.mkdir(parents=True)
    os.chmod(a.out, 0o700)   # results and gold details: root only
    os.chmod(a.workroot, 0o755)
    cases = [json.loads(l) for l in a.graded.read_text().splitlines() if l.strip()]
    # command-line forms (no recorded outputs: graded by two live gold runs, like fresh decks)
    cli = HERE / "harvest/data/cli.jsonl"
    if not cli.is_file():
        sys.exit(f"GRADER ERROR: {cli} missing")
    cases += [json.loads(l) for l in cli.read_text().splitlines() if l.strip()]
    if a.limit:
        cases = cases[:a.limit]
    recorded = [c for c in cases if c.get("graded") is not None or c.get("family") == "cli"]
    expected_families = sorted({c.get("family") for c in recorded} | {"cli"} | ({"fresh"} if a.fresh_seed is not None else set()))
    t0 = time.time()
    results = []
    with ThreadPoolExecutor(a.jobs) as ex, open(a.out / "results.jsonl", "w") as f:
        for r in ex.map(lambda c: grade_case(c, a, None), cases):
            if r is not None:   # None: a case graded by live gold runs that the gold does not reproduce
                results.append(r); f.write(json.dumps(r) + "\n")
        if a.fresh_seed is not None:
            fresh, d = fresh_cases(a.fresh_seed, a.out)
            bundle = a.bundle
            a.bundle = d
            for r in ex.map(lambda c: grade_case(c, a, None), fresh):
                if r is not None:
                    results.append(r); f.write(json.dumps(r) + "\n")
            a.bundle = bundle
    gold_errors = [r for r in results if r.get("pass") is None]
    results = [r for r in results if r.get("pass") is not None]
    fam = {}
    for r in results:
        s_ = fam.setdefault(r["family"], {"passed": 0, "total": 0})
        s_["total"] += 1; s_["passed"] += r["pass"]
    for s_ in fam.values():
        s_["share"] = s_["passed"] / s_["total"] if s_["total"] else 0.0
    summary = {"families": fam, "cases": len(results), "passed": sum(r["pass"] for r in results),
               "seconds": round(time.time() - t0), "fresh_seed": a.fresh_seed, "gold_errors": len(gold_errors),
               "expected_families": expected_families}
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "families"}))
    # grader failures: the gold did not reproduce its recording, or no fresh case could be graded
    if gold_errors:
        print(f"GRADER ERROR: {len(gold_errors)} recorded cases not reproduced by the gold, e.g. "
              f"{gold_errors[0]['id']}: {gold_errors[0]['gold_error']}", file=sys.stderr)
        sys.exit(2)
    # the roster: every recorded case has a result and every family is scored
    done = {r["id"] for r in results}
    lost = [c["id"] for c in recorded if c["id"] not in done]
    if lost:
        print(f"GRADER ERROR: {len(lost)} recorded cases have no result, e.g. {lost[0]}", file=sys.stderr)
        sys.exit(2)
    for need in expected_families:
        if need not in fam:
            print(f"GRADER ERROR: no {need} case could be graded", file=sys.stderr)
            sys.exit(2)


if __name__ == "__main__":
    main()
