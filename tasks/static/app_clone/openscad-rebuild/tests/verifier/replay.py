"""Replay recorded cases against a submission and score them.

replay.py REC_DIR CANDIDATE_BIN OUT_DIR --data D --examples E --gen G [--jobs N] [--limit N]

Every step runs at the same fixed path as when it was recorded (/tmp/cases/<group>), in a
fresh copy of the data tree. Before a step that read files an earlier step wrote, the gold's
copies of those files (the step's recorded fixtures) are put in place, so each step is graded
on its own. A step passes when its exit code, its console messages (ECHO, WARNING, ERROR, ...
lines), its stdout and every file the gold wrote match by compare.py's rules, and it wrote no
file the gold did not. Steps whose recording was unstable on the gold are graded only on what
was stable. The reward is the mean over families of the share of steps passed.
"""

import argparse
import collections
import concurrent.futures as cf
import itertools
import json
import multiprocessing
import os
import re
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nonet
import safeio
from compare import compare
from record import MESSAGE, TIMEOUT, TIMING, XFAIL, build_tree, normalise


def family(case):
    """Scoring family of a case, from where it came from."""
    s = case["suite"]
    if case["source"] == "gen":
        head = s.split("-")[0]
        return {
            "cli": "command-line",
            "defines": "command-line",
            "summary": "command-line",
            "customizer": "customizer",
            "export": "export-3d",
            "export2d": "export-2d",
            "import": "import",
            "png": "render",
            "animate": "render",
            "lang": "language",
        }.get(head, head)
    if s in ("echo", "dump", "astdump", "csgterm") or s.startswith(
        ("ast", "customizer", "export-param")
    ):
        return (
            "language"
            if not s.startswith(("customizer", "export-param"))
            else "customizer"
        )
    if s.startswith("export_import_pngtest"):
        return (
            "import"
            if s.endswith(("-csg",))
            else "export-3d"
            if not s.endswith(("-svg", "-dxf"))
            else "export-2d"
        )
    if s.startswith(("export-svg", "export_pngtest", "svg")):
        return "export-2d"
    if s.startswith("export") or s in ("shouldfail",):
        return "export-3d"
    if s == "ctest":
        return "command-line"
    return "render"


# When the harness runs as root, the submission runs as this user (it cannot read the
# recorded answers, which stay root-only).
RUN_AS = int(os.environ.get("OPENSCAD_RUN_AS", "0")) if os.geteuid() == 0 else 0
SUB_XAUTH = os.environ.get("OPENSCAD_SUB_XAUTH", "")


# Steps that would start after this much replay time fail without running, so a submission that
# stalls every run still gets a score inside the stage's time limit.
REPLAY_BUDGET = (
    3 * 3600
)  # 3 h aggregate budget inside REPLAY_TIMEOUT = 11400 s (600 s headroom)
DEADLINE = float("inf")


def as_user():
    """The submission's user, without network sockets (nonet.py)."""
    return (
        {
            "user": RUN_AS,
            "group": RUN_AS,
            "extra_groups": [],
            "preexec_fn": nonet.install,
        }
        if RUN_AS
        else {}
    )


def chown_tree(path):
    if RUN_AS:
        for d, ds, fs in os.walk(path):
            for n in ds + fs:
                os.lchown(os.path.join(d, n), RUN_AS, RUN_AS)
        os.chown(path, RUN_AS, RUN_AS)


def schemes_sorted(text):
    """--help lists the colour schemes in the order of their folder, which differs between
    machines: the list (from "=colorscheme:" to the next option) is compared as a sorted set."""
    ls = text.split("\n")
    for i, l in enumerate(ls):
        if "--colorscheme" in l and "=colorscheme:" in l:
            j = i + 1
            while j < len(ls) and not ls[j].lstrip().startswith("-"):
                j += 1
            head, rest = l.split("=colorscheme:", 1)
            names = sorted(
                n.strip()
                for n in " ".join([rest] + [x.strip() for x in ls[i + 1 : j]]).split(
                    "|"
                )
                if n.strip()
            )
            return "\n".join(
                ls[:i]
                + [head.rstrip() + " =colorscheme: " + " | ".join(names)]
                + ls[j:]
            )
    return text


def run_case(case, rec_dir, args, master):
    work = os.path.join("/tmp/cases", case["group"])
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    tree, out, home = f"{work}/tree", f"{work}/out", f"{work}/home"
    shutil.copytree(master, tree, symlinks=True)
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

    gold_files = f"{rec_dir}/files/{case['group']}/1"
    if len(case["steps"]) != len(case["record"]):
        raise RuntimeError(
            f"{case['group']}: {len(case['steps'])} steps != {len(case['record'])} records"
        )
    sub_xauth = f"{home}/.Xauthority"
    if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
        shutil.copyfile(SUB_XAUTH, sub_xauth)
        os.chmod(sub_xauth, 0o600)
    results = []
    for si, (st, gold) in enumerate(zip(case["steps"], case["record"])):
        # Inputs go in as the submission's user: the folders are the submission's, and may hold
        # links it planted.
        items = [
            (fill(wpath), fill(body).encode())
            for wpath, body in st.get("write", {}).items()
        ]
        for fx in gold.get("fixtures", []):  # the gold's inputs for this step
            src = f"{gold_files}/{si}/fixtures/{fx}"
            if os.path.exists(src):
                with open(src, "rb") as fh:
                    items.append((fill(fx), fh.read()))
        if si == 0:
            chown_tree(
                work
            )  # before the submission first runs; afterwards only as_user touches it
        try:
            safeio.write_files(items)
        except (
            OSError
        ) as e:  # the submission's folders refused its inputs (a planted link)
            results.append(
                {
                    "ok": False,
                    "graded": gold.get("graded", True),
                    "checks": {"inputs": [False, str(e)[:300]]},
                }
            )
            continue
        argv = [fill(a) for a in st["argv"]]
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": home,
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "DISPLAY": os.environ.get("DISPLAY", ":7"),
        }
        if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
            env["XAUTHORITY"] = sub_xauth
        env.update({k: fill(v) for k, v in st.get("env", {}).items()})
        try:
            before = safeio.snapshot(work)
        except OSError as e:
            results.append(
                {
                    "ok": False,
                    "graded": gold.get("graded", True),
                    "checks": {"snapshot": [False, str(e)[:300]]},
                }
            )
            continue
        budget_exceeded = False
        for attempt in range(3):
            if time.time() > DEADLINE:
                budget_exceeded = True
                break
            # stdin is read as the submission (no links followed), like every input in its folder
            try:
                data = (
                    safeio.read_files([fill(st["stdin"])])[fill(st["stdin"])]
                    if st.get("stdin")
                    else b""
                )
            except OSError:
                data = None
            if data is None:
                rc, so, se = "stdin refused", b"", b""
                break
            proc = None
            try:
                proc = subprocess.Popen(
                    [args.candidate] + argv,
                    cwd=out,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                    **as_user(),
                )
                try:
                    so, se = proc.communicate(input=data, timeout=TIMEOUT)
                    rc = proc.returncode
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    so, se = proc.communicate()
                    rc = "timeout"
            except OSError as e:
                rc, so, se = f"exec-error {e.errno}", b"", b""
            finally:
                if proc is not None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    if proc.poll() is None:
                        proc.wait()
            if XFAIL not in se:
                break
            time.sleep(1)
        else:
            # Probe the display without killing sibling parallel workers; this step's own process
            # group was already cleaned up in finally above.
            probe_env = {"DISPLAY": env["DISPLAY"], "PATH": "/usr/bin:/bin"}
            if SUB_XAUTH and os.path.isfile(SUB_XAUTH):
                probe_env["XAUTHORITY"] = SUB_XAUTH
            probe = subprocess.run(
                ["xdpyinfo"],
                env=probe_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            )
            if probe.returncode != 0:
                raise RuntimeError(
                    f"X server unavailable for {case['group']} step {si}"
                )
        if budget_exceeded:
            # Aggregate 3-hour batch budget exhausted before invoking this step: classify as
            # unevaluated due to stage time budget rather than fabricating stream mismatches.
            results.append(
                {
                    "ok": False,
                    "graded": gold.get("graded", True),
                    "unevaluated": True,
                    "reason": "aggregate replay time budget exceeded",
                    "checks": {
                        "budget": [False, "aggregate replay time budget exceeded"]
                    },
                }
            )
            continue
        err = TIMING.sub("", unfill(se.decode("utf-8", "replace")))
        msgs = "\n".join(l for l in err.splitlines() if MESSAGE.match(l))
        after_err: str | None = None
        try:
            after = safeio.snapshot(work)
        except OSError as e:
            after = {}
            after_err = f"post-step snapshot failed: {e}"
        written = {
            unfill(p_)
            for p_, v in after.items()
            if before.get(p_) != v and not p_.startswith(home)
        }
        checks = {}
        if after_err is not None:
            checks["snapshot"] = (False, after_err)
        stab = gold["stable"]
        if stab["rc"]:
            checks["rc"] = (str(rc) == str(gold["rc"]), f"{rc} vs {gold['rc']}")
        if stab.get("messages", True):
            with open(f"{gold_files}/{si}/stderr") as fh:
                gm = fh.read()
            gm = "\n".join(l for l in gm.splitlines() if MESSAGE.match(l))
            ok_m = compare("messages.txt", gm.encode(), msgs.encode())[0]
            checks["messages"] = (
                ok_m,
                "" if ok_m else f"{msgs[:200]!r} vs {gm[:200]!r}",
            )
        if gold.get("stdout_size"):
            with open(f"{gold_files}/{si}/stdout", "rb") as fh:
                g_out = fh.read()
        else:
            g_out = b""
        # 3MF and PDF bytes vary between runs of the gold; they are compared by content
        fmt = None  # the last --export-format names what stdout holds
        for i, x in enumerate(argv):
            if x.startswith("--export-format="):
                fmt = x.split("=", 1)[1]
            elif x == "--export-format" and i + 1 < len(argv):
                fmt = argv[i + 1]
        out_name = (
            f"stdout.{fmt.lower()}"
            if fmt and re.fullmatch(r"[A-Za-z0-9]+", fmt)
            else "stdout"
        )
        if stab["stdout"] or g_out[:2] == b"PK" or g_out[:5] == b"%PDF-":
            checks["stdout"] = (
                compare(out_name, g_out, normalise(so, "stdout", unfill))
                if g_out
                else (so == b"", f"{len(so)} bytes on stdout, the gold wrote none")
            )
        own_text = any(
            a in ("--help", "-h", "--help-export", "--version", "-v")
            for a in st["argv"]
        ) or (str(gold["rc"]) != "0" and not gold["files"])
        if (
            case.get("source") == "gen"
            and case["suite"].startswith("cli")
            and own_text
            and stab.get("stderr", True)
        ):
            # the command line's own text (help, version, argument errors) is on stderr; other
            # stderr lines (cache sizes, system details) vary with the machine
            def lines(t):  # the recording keeps no blank lines
                return schemes_sorted(
                    "\n".join(l.rstrip() for l in t.splitlines() if l.strip())
                )

            with open(f"{gold_files}/{si}/stderr") as fh:
                ge = TIMING.sub("", fh.read())
            checks["stderr"] = compare(
                "stderr.txt", lines(ge).encode(), lines(err).encode()
            )
        try:
            got = safeio.read_files([fill(f) for f in gold["files"]])
        except OSError:
            got = {}
        for f in gold["files"]:
            if not stab["files"].get(f, True) and not f.endswith((".3mf", ".pdf")):
                continue  # unstable on the gold: not graded
            with open(f"{gold_files}/{si}/outputs/{f}", "rb") as fh:
                g = fh.read()
            cp = fill(f)
            c = normalise(got[cp], cp, unfill) if got.get(cp) is not None else None
            checks["file:" + f] = compare(f, g, c)
        extra = sorted(
            w
            for w in written - set(gold["files"])
            if not w.startswith("{DATA}/") and "/home/" not in w
        )
        if stab.get("same_file_set", True):
            if after_err is not None:
                checks["no-extra-files"] = (False, after_err)
            else:
                checks["no-extra-files"] = (not extra, ", ".join(extra)[:200])
        ok = all(v[0] for v in checks.values())
        results.append(
            {
                "ok": ok,
                "graded": gold.get("graded", True),
                "checks": {k: [bool(v[0]), str(v[1])[:300]] for k, v in checks.items()},
            }
        )
    shutil.rmtree(work, ignore_errors=True)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rec_dir")
    ap.add_argument("candidate")
    ap.add_argument("out_dir")
    ap.add_argument("--data", required=True)
    ap.add_argument("--examples", required=True)
    ap.add_argument("--gen", required=True)
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    with open(f"{args.rec_dir}/records.jsonl", encoding="utf-8") as fh:
        cases = [json.loads(l) for l in fh]
    if not cases:
        raise RuntimeError("records.jsonl is empty")
    if args.limit:
        cases = cases[: args.limit]
    os.makedirs(args.out_dir, exist_ok=True)
    master = "/tmp/cases-master"
    shutil.rmtree(master, ignore_errors=True)
    build_tree(master, args.data, None, args.examples, args.gen)
    fam = collections.defaultdict(lambda: [0, 0])
    unevaluated_budget_steps = 0
    t0 = time.time()
    global DEADLINE
    DEADLINE = t0 + REPLAY_BUDGET  # set before the workers fork, so they inherit it
    # Processes, not threads: trimesh/rtree are not thread-safe and spun forever when shared.
    with (
        open(f"{args.out_dir}/results.jsonl", "w") as fo,
        cf.ProcessPoolExecutor(
            args.jobs, mp_context=multiprocessing.get_context("fork")
        ) as ex,
    ):
        runs = ex.map(
            run_case,
            cases,
            itertools.repeat(args.rec_dir),
            itertools.repeat(args),
            itertools.repeat(master),
        )
        for case, res in zip(cases, runs):
            f = family(case)
            for r in res:
                if not r[
                    "graded"
                ]:  # passed by a do-nothing program, or kept only as input
                    continue
                if r.get("unevaluated"):
                    unevaluated_budget_steps += 1
                fam[f][0] += r["ok"]
                fam[f][1] += 1
            fo.write(
                json.dumps(
                    {
                        "group": case["group"],
                        "suite": case["suite"],
                        "name": case["name"],
                        "family": f,
                        "steps": res,
                    }
                )
                + "\n"
            )
    shares = {f: c / t for f, (c, t) in fam.items() if t}
    reward = sum(shares.values()) / len(shares) if shares else 0.0
    summary = {
        "reward": reward,
        "families": {
            f: {"passed": c, "total": t, "share": round(c / t, 4)}
            for f, (c, t) in sorted(fam.items())
        },
        "unevaluated_budget_steps": unevaluated_budget_steps,
        "seconds": round(time.time() - t0),
    }
    with open(f"{args.out_dir}/summary.json", "w") as fh:
        json.dump(summary, fh, indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
