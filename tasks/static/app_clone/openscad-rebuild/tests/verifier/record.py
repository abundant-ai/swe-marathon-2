"""Record cases from the gold OpenSCAD.

Each group runs twice, each time in a fresh {OUT} folder and a fresh copy of the
data tree. Per step it keeps the exit code, stdout, stderr (paths replaced by
placeholders, timing lines dropped) and every file the step wrote, and whether
the two runs agreed. Files a step reads from {OUT} that an earlier step (or the
test driver) wrote are saved as that step's fixtures, so the verifier can replay
any step alone.

usage: record.py cases.jsonl OUTDIR [--openscad BIN] [--jobs N] [--limit N]
  --data DIR --examples DIR   source trees (default /src/tests/data, /src/examples)
  --extra-data DIR            overlay on the data tree (default /bc/tests/data if present)
writes OUTDIR/records.jsonl and OUTDIR/files/<group>/<run>/...
"""

import argparse
import concurrent.futures as cf
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time

TIMING = re.compile(
    r"^(Total rendering time|Rendering finished|   Total rendering time).*$",
    re.MULTILINE,
)
CACHE_SUMMARY_LINE = re.compile(
    r"(?m)^\s*(?:Geometries in cache|Geometry cache size(?:\s+in\s+bytes)?|CGAL Polyhedrons in cache|CGAL cache size(?:\s+in\s+bytes)?):\s*\d+"
)
TIMEOUT = 120
XFAIL = b"Unable to open a connection to the X server"
# message lines: what a user reads in the console (the rest is statistics)
MESSAGE = re.compile(
    r"^(ECHO|WARNING|ERROR|TRACE|DEPRECATED|FONT-WARNING|UI-WARNING|EXPORT-WARNING|EXPORT-ERROR|PARSER-ERROR):"
)


TEXT_EXT = {
    "echo",
    "ast",
    "csg",
    "term",
    "deps",
    "svg",
    "dxf",
    "off",
    "obj",
    "wrl",
    "pov",
    "json",
    "param",
    "scad",
    "stl",
    "amf",
    "txt",
}


SUMMARY_TOP_KEYS = frozenset(
    {"time", "cache", "camera", "geometry", "bounding_box", "area"}
)
SUMMARY_DICT_KEYS = frozenset({"time", "cache", "camera", "geometry", "bounding_box"})
VOLATILE_TIME = "<VOLATILE_TIME>"
SUMMARY_TIME_STR_RE = re.compile(r"^\d+:\d{2}:\d{2}\.\d{3}$")


def _is_summary_json(obj):
    if not isinstance(obj, dict) or not obj:
        return False
    keys = set(obj.keys())
    if not keys <= SUMMARY_TOP_KEYS:
        return False
    for k in keys & SUMMARY_DICT_KEYS:
        if not isinstance(obj[k], dict):
            return False
    return not (
        "area" in obj
        and (
            isinstance(obj["area"], bool)
            or not isinstance(obj["area"], (int, float, dict))
        )
    )


def _mask_summary_time(obj):
    """Mask volatile values inside a summary JSON 'time' dict while preserving its structure and types."""
    if not isinstance(obj, dict) or not obj:
        return None
    out = {}
    for k, v in obj.items():
        if isinstance(v, dict):
            sub = _mask_summary_time(v)
            if sub is None:
                return None
            out[k] = sub
        elif k == "time":
            if isinstance(v, str) and (
                bool(SUMMARY_TIME_STR_RE.match(v)) or v == VOLATILE_TIME
            ):
                out[k] = VOLATILE_TIME
            else:
                return None
        elif (
            not isinstance(v, bool)
            and isinstance(v, (int, float))
            and math.isfinite(v)
            and v >= 0
        ) or v == VOLATILE_TIME:
            out[k] = VOLATILE_TIME
        else:
            return None
    return out


def _reject_json_constant(val):
    raise ValueError(f"non-standard JSON constant: {val!r}")


def normalise(b, name, unfill, *, mask_summary=True):
    """Text outputs: paths -> placeholders; summary JSON: mask volatile 'time' values when recording."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in TEXT_EXT and name != "stdout":
        return b
    try:
        t = b.decode("utf-8")
    except UnicodeDecodeError:
        return b  # binary STL and friends
    t = unfill(t)
    if mask_summary and '"time"' in t:
        try:
            j = json.loads(t, parse_constant=_reject_json_constant)
            if _is_summary_json(j) and "time" in j:
                masked_time = _mask_summary_time(j["time"])
                if masked_time is not None:
                    j = dict(j)
                    j["time"] = masked_time
                    t = json.dumps(j, indent=1, sort_keys=True)
        except (ValueError, RecursionError):
            pass
    return t.encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()[:16]


def build_tree(base, data, extra, examples, gen=None):
    os.makedirs(base)
    if gen:
        shutil.copytree(gen, f"{base}/gen", symlinks=True)
    shutil.copytree(data, f"{base}/data", symlinks=True)
    if extra and os.path.isdir(extra):
        shutil.copytree(extra, f"{base}/data", symlinks=True, dirs_exist_ok=True)
    shutil.copytree(examples, f"{base}/examples", symlinks=True)
    os.makedirs(f"{base}/libraries")


def snapshot(root):
    snap = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            snap[p] = (st.st_size, st.st_mtime_ns)
    return snap


def run_group(case, args, run_idx, master):
    # fixed paths: outputs that embed a path (PDF file names, deps files) do not vary
    work = os.path.join(args.tmp or "/tmp", "cases", case["group"])
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    tree = f"{work}/tree"
    shutil.copytree(master, tree, symlinks=True)
    out = f"{work}/out"
    home = f"{work}/home"
    os.makedirs(out)
    os.makedirs(home)
    ph = {
        "{DATA}": f"{tree}/data",
        "{EXAMPLES}": f"{tree}/examples",
        "{LIBRARIES}": f"{tree}/libraries",
        "{GEN}": f"{tree}/gen",
        "{OUT}": out,
    }

    def fill(s):
        for k, v in ph.items():
            s = s.replace(k, v)
        return s

    def unfill(s):
        for k, v in sorted(ph.items(), key=lambda kv: -len(kv[1])):
            s = s.replace(v, k)
        return s

    keep = f"{args.outdir}/files/{case['group']}/{run_idx}"
    steps = []
    for si, st in enumerate(case["steps"]):
        argv = [fill(a) for a in st["argv"]] + list(args.append)
        fixtures = []
        # inputs the case writes itself (an import wrapper with options, ...)
        for wpath, body in st.get("write", {}).items():
            wp = fill(wpath)
            os.makedirs(os.path.dirname(wp), exist_ok=True)
            with open(wp, "w") as f:
                f.write(fill(body))
        # files the step reads from {OUT}: earlier outputs, or the driver's import wrapper
        outs = {
            st["argv"][i + 1]
            for i, x in enumerate(st["argv"])
            if x == "-o" and i + 1 < len(st["argv"])
        }
        for a, raw in zip(argv, st["argv"]):
            if not raw.startswith("{OUT}/") or raw in outs:
                continue
            if not os.path.exists(a) and a.endswith(".scad"):
                os.makedirs(os.path.dirname(a), exist_ok=True)
                target = os.path.basename(a)[: -len(".scad")]
                with open(a, "w") as f:
                    f.write(f'import("{target}");\n')
            if os.path.exists(a):
                fixtures.append(raw)
                # an import wrapper's target is a fixture too
                if a.endswith(".scad"):
                    with open(a, errors="replace") as fh:
                        txt = fh.read()
                    for m in re.finditer(r'import\("([^"]+)"\)', txt):
                        tp = os.path.join(os.path.dirname(a), m.group(1))
                        if os.path.exists(tp):
                            fixtures.append(unfill(tp))
        # csg export-import: step 2 reads a .csg written next to the model in {DATA}
        for a, raw in zip(argv, st["argv"]):
            if (
                raw.startswith(("{DATA}/", "{GEN}/"))
                and si > 0
                and os.path.exists(a)
                and not os.path.exists(a.replace(tree, master))
            ):
                fixtures.append(raw)
        fixtures = sorted(set(fixtures))
        for fx in fixtures:
            src = fill(fx)
            dst = f"{keep}/{si}/fixtures/{fx}"
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": home,
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "DISPLAY": os.environ.get("DISPLAY", ":7"),
        }
        env.update({k: fill(v) for k, v in st.get("env", {}).items()})
        stdin_fh = open(fill(st["stdin"]), "rb") if st.get("stdin") else None  # noqa: SIM115
        stdin = stdin_fh if stdin_fh is not None else subprocess.DEVNULL
        before = snapshot(work)
        try:
            for attempt in range(3):
                if attempt:
                    if stdin_fh is not None:
                        stdin_fh.seek(0)
                    time.sleep(1)
                t0 = time.time()
                try:
                    p = subprocess.run(
                        [args.openscad] + argv,
                        cwd=out,
                        env=env,
                        stdin=stdin,
                        capture_output=True,
                        timeout=TIMEOUT,
                        check=False,
                    )
                    rc, so, se = p.returncode, p.stdout, p.stderr
                except subprocess.TimeoutExpired as e:
                    rc, so, se = "timeout", e.stdout or b"", e.stderr or b""
                dt = time.time() - t0
                if XFAIL not in se:  # Xvfb refused a connection: run again
                    break
        finally:
            if stdin_fh is not None:
                stdin_fh.close()
        raw_err = unfill(se.decode("utf-8", "replace"))
        stderr_has_time = bool(
            re.search(
                r"(?m)^\s*Total rendering time:\s*\d+:\d{2}:\d{2}\.\d{3}\s*$", raw_err
            )
        )
        stderr_has_cache = bool(CACHE_SUMMARY_LINE.search(raw_err))
        err = TIMING.sub("", raw_err)
        err = re.sub(r"\n{2,}", "\n", err)
        after = snapshot(work)
        written = sorted(
            p for p, v in after.items() if before.get(p) != v and not p.startswith(home)
        )
        files = {}
        for pth in written:
            rel = unfill(pth)
            with open(pth, "rb") as fh:
                b = normalise(fh.read(), pth, unfill)
            files[rel] = {"sha": sha(b), "size": len(b)}
            dst = f"{keep}/{si}/outputs/{rel}"
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as fh:
                fh.write(b)
        os.makedirs(f"{keep}/{si}", exist_ok=True)
        so = normalise(so, "stdout", unfill)
        with open(f"{keep}/{si}/stdout", "wb") as fh:
            fh.write(so)
        with open(f"{keep}/{si}/stderr", "w") as fh:
            fh.write(err)
        steps.append(
            {
                "rc": rc,
                "time": round(dt, 3),
                "stdout": sha(so),
                "stdout_size": len(so),
                "stderr": sha(err.encode()),
                "stderr_has_time": stderr_has_time,
                "stderr_has_cache": stderr_has_cache,
                "messages": sha(
                    "\n".join(l for l in err.splitlines() if MESSAGE.match(l)).encode()
                ),
                "files": files,
                "fixtures": fixtures,
            }
        )
    shutil.rmtree(work, ignore_errors=True)
    return steps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("outdir")
    ap.add_argument("--openscad", default="/opt/openscad/bin/openscad")
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--data", default="/src/tests/data")
    ap.add_argument("--extra-data", default="/bc/tests/data")
    ap.add_argument("--examples", default="/src/examples")
    ap.add_argument("--gen", default=None, help="generated inputs, available as {GEN}")
    ap.add_argument("--tmp", default=None)
    ap.add_argument(
        "--append",
        action="append",
        default=[],
        help="extra argument for every call (calibration)",
    )
    ap.add_argument(
        "--runs", type=int, default=2, help="1 = coverage replay, no stability check"
    )
    args = ap.parse_args()
    with open(args.cases, encoding="utf-8") as fh:
        cases = [json.loads(l) for l in fh]
    if args.limit:
        cases = cases[: args.limit]
    os.makedirs(args.outdir, exist_ok=True)
    master = tempfile.mkdtemp(prefix="master-", dir=args.tmp)
    shutil.rmtree(master)
    build_tree(master, args.data, args.extra_data, args.examples, args.gen)

    def one(case):
        r1 = run_group(case, args, 1, master)
        if args.runs == 1:
            return dict(case, record=r1)
        r2 = run_group(case, args, 2, master)
        for a, b in zip(r1, r2):
            a["stable"] = {
                "rc": a["rc"] == b["rc"],
                "stdout": a["stdout"] == b["stdout"],
                "stderr": a["stderr"] == b["stderr"],
                "messages": a["messages"] == b["messages"],
                "files": {
                    k: (k in b["files"] and b["files"][k]["sha"] == v["sha"])
                    for k, v in a["files"].items()
                },
                "nonempty": {
                    k: (v["size"] > 0 and k in b["files"] and b["files"][k]["size"] > 0)
                    for k, v in a["files"].items()
                },
                "same_file_set": sorted(a["files"]) == sorted(b["files"]),
            }
        # keep run 1's files; run 2 only served the comparison
        shutil.rmtree(f"{args.outdir}/files/{case['group']}/2", ignore_errors=True)
        return dict(case, record=r1)

    t0 = time.time()
    done = 0
    with (
        open(f"{args.outdir}/records.jsonl", "w", encoding="utf-8") as fo,
        cf.ThreadPoolExecutor(args.jobs) as ex,
    ):
        for rec in ex.map(one, cases):
            fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
            done += 1
            if done % 200 == 0:
                print(f"{done}/{len(cases)} {time.time() - t0:.0f}s", flush=True)
    print(f"recorded {done} groups in {time.time() - t0:.0f}s")
    shutil.rmtree(master, ignore_errors=True)


if __name__ == "__main__":
    main()
