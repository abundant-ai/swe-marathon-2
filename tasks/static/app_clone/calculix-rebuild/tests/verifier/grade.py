#!/usr/bin/env python3
"""Grade batch cases: run the gold and the candidate on every case and compare the graded outputs.

    grade.py <graded.jsonl> <bundle_dir> <out_dir> --cand-bin /app/rebuild/bin [--gold-bin /opt/gold/bin]
             [--uid 10001] [--jobs N] [--timeout 120] [--fresh-seed S --fresh-dir D]

- Each case runs at the same fixed path (/work/<id>): first the gold (as root, from a directory
  only root can read), then the candidate (as --uid, with a clean environment). cgx writes input
  paths into some outputs, so the path must be the same for both.
- A case passes when the candidate's exit code equals the gold's and every graded output (listed
  in graded.jsonl, chosen by the dataset's stability filter) matches by compare.py.
- With --fresh-seed, it also generates new decks (gen_cases.py with that seed), runs the gold on
  them twice and grades the outputs whose two gold runs agree: family "fresh".
Writes <out_dir>/results.jsonl (per case: family, pass, first difference) and summary.json
(per family: passed, total, share).
"""
import argparse, json, os, shutil, signal, stat, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "harvest"))   # synced copy of scripts/harvest
from compare import compare  # noqa: E402
from normalize import masked  # noqa: E402

MAX_READ = 64 * 2**20
MAX_FILE = 256 * 2**20   # no run may write a larger file (also protects the verifier's disk)


def _limits():
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))


def read_outputs(work: Path, before: set) -> dict:
    """Regular files the run created (no links followed), at most MAX_READ bytes each."""
    out = {}
    for name in sorted(set(os.listdir(work)) - before):
        p = work / name
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_READ:
            continue
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            out[name] = f.read()
    return out


def safe_copy(work: Path, src: str, dst: str, uid):
    """Copy one file inside a work folder the candidate owns, as root, without following links:
    the source is opened with O_NOFOLLOW, the target is unlinked and created with O_EXCL."""
    if "/" in src or "/" in dst:
        return
    try:
        fi = os.open(work / src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return
    with os.fdopen(fi, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return
        data = f.read(MAX_READ)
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
    rc, out = 0, b""
    for st in case.get("steps", [{"job": case["id"]}]):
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
        # goes to a file (size-limited by RLIMIT_FSIZE), never into the grader's memory unbounded.
        log = home.parent / (case["id"] + ".stdout")
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # the gold's: root only
        with os.fdopen(fd, "wb") as lf:
            if uid is not None:
                os.chown(log, uid, uid)
            try:
                p = subprocess.Popen(argv, cwd=work, env=env, stdout=lf, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, start_new_session=True, preexec_fn=_limits, **kw)
            except OSError as e:
                rc, out = 127, str(e).encode()
                continue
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
        with open(log, "rb") as lf:
            out = lf.read(MAX_READ)
        log.unlink()
    files = read_outputs(work, before)
    files["stdout"] = out
    shutil.rmtree(work, ignore_errors=True); shutil.rmtree(home, ignore_errors=True)
    return rc, files


# Outputs never graded (also applied when the dataset was packaged, scripts/harvest/package.py):
# the SPOOLES library's log, the iteration residuals (.cvg) and counts (.sta), and the undocumented
# .12d file, and the CFD solver's convergence log (.fcv).
NOT_GRADED_NAMES = {"spooles.out"}
NOT_GRADED_SUFFIXES = (".cvg", ".12d", ".sta", ".fcv")


def gradable(name: str) -> bool:
    return name not in NOT_GRADED_NAMES and not name.endswith(NOT_GRADED_SUFFIXES)


def grade_case(case, a, lock):
    """-> result dict; None for a fresh case the gold does not reproduce (not graded); a result with
    "gold_error" when the live gold run disagrees with the recording (a grader failure)."""
    # the gold and the candidate share /work/<id>; one at a time per case
    rg, fg = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
    graded = case.get("graded")
    if graded is None:  # fresh decks: the gold run twice decides what is graded
        rg2, fg2 = run_case(case, a.bundle, a.gold_bin, None, a.timeout, a.workroot)
        if rg2 != rg or rg in (124,) or rg < 0:
            return None
        text_stdout = case.get("stdout_kind") == "text"   # graded whole, not only its message lines
        graded = [n for n, b in fg.items() if gradable(n) and n in fg2 and b.strip() and b"\0" not in b[:65536]
                  and compare(n, b, fg2[n], "text" if (n == "stdout" and text_stdout) else None)[0]
                  and not (n == "stdout" and not text_stdout and compare(n, b, b"")[0])]
        if not graded:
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
        graded = [n for n in graded if gradable(n)]
        # an output the gold leaves empty (a file opened and never written) is not graded
        graded = [n for n in graded if fg[n].strip()] or graded
    rc, fc = run_case(case, a.bundle, a.cand_bin, a.uid, a.timeout, a.workroot)
    res = {"id": case["id"], "family": case.get("family"), "pass": True, "detail": "ok"}
    if rc != rg:
        res.update({"pass": False, "detail": f"exit code {rc}, gold {rg}"})
        return res
    for name in graded:
        if name not in fc:
            res.update({"pass": False, "detail": f"{name} not written"})
            return res
        kind = case.get("kinds", {}).get(name)
        if kind is None and name == "stdout" and (case.get("stdout_kind") == "text"
                                                  or any("cgx" in s for s in case.get("steps", []))):
            kind = "text"
        ok, msg = compare(name, fg[name], fc[name], kind)
        if not ok:
            res.update({"pass": False, "detail": f"{name}: {msg}"})
            return res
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
    if cli.is_file():
        cases += [json.loads(l) for l in cli.read_text().splitlines() if l.strip()]
    if a.limit:
        cases = cases[:a.limit]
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
               "seconds": round(time.time() - t0), "fresh_seed": a.fresh_seed, "gold_errors": len(gold_errors)}
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "families"}))
    # grader failures: the gold did not reproduce its recording, or no fresh case could be graded
    if gold_errors:
        print(f"GRADER ERROR: {len(gold_errors)} recorded cases not reproduced by the gold, e.g. "
              f"{gold_errors[0]['id']}: {gold_errors[0]['gold_error']}", file=sys.stderr)
        sys.exit(2)
    for need in (["fresh"] if a.fresh_seed is not None else []) + (["cli"] if cli.is_file() else []):
        if need not in fam:
            print(f"GRADER ERROR: no {need} case could be graded", file=sys.stderr)
            sys.exit(2)


if __name__ == "__main__":
    main()
