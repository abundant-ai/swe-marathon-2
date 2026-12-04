#!/usr/bin/python3
"""Author-side: replay the recorded customer traces against an engine and report where its answers differ.

Not shipped to the agent (D22 removed it from the image: a replayer that applies the scoring comparison is
grader-shaped under HANDBOOK section 14); the trace format and request sequence are stated in instruction.md.
checks/relocation_check.py runs it against a relocated reference build.

usage: python3 -I checks/trace_replay.py [--engine ENGINE/bin/ssm] [--app APP] [TRACE.json ...]

Each trace (/app/traces) names a customer schema (/app/customers), a vocabulary (/app/vocab), a whitespace
mode, and a series of requests with the answers an exact engine gives: the compile answer, then for every
mask its SHA-256 (over the raw mask bytes), the number of tokens allowed and, on some steps when there
are few, the allowed or refused ids, and the `accepting` answer; advances (`ok`, or `no` for a token the
mask refuses), rollbacks (`ok`, or `no` past the start) and resets in between. Every trace runs in a fresh
engine process, the way our build machine runs a session: `vocab`, `compile`, then (for a schema that
compiles `ok`) `free`, `compile` again and `reset`, then the steps, then `quit`, which must end the
process with status 0 and no answer. For the first difference in a trace, the tokens that differ are
listed when the trace has them. Build the engine first (`bash build.sh` in its folder makes `bin/ssm`).
"""

import argparse
import glob
import hashlib
import json
import os
import statistics
import subprocess
import sys
import time

APP = "/app"


def show(vocab_bytes, ids):
    out = []
    for t in ids[:12]:
        b = vocab_bytes.get(t)
        out.append(f"{t} {b!r}" if b is not None else f"{t} (special)")
    more = f" and {len(ids) - 12} more" if len(ids) > 12 else ""
    return ", ".join(out) + more


def load_bytes(path):
    out = {}
    with open(path, encoding="ascii") as f:
        for _ in range(4):
            f.readline()
        for line in f:
            i, k, hx = line.rstrip("\n").split("\t")
            if k == "t":
                out[int(i)] = bytes.fromhex(hx)
    return out


def run(engine, path, cache):
    with open(path) as f:
        tr = json.load(f)
    vpath = os.path.join(APP, "vocab", tr["vocab"] + ".vocab")
    p = subprocess.Popen(
        [engine, "serve"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    def req(line):
        p.stdin.write(line + "\n")
        p.stdin.flush()
        t0 = time.perf_counter()
        ans = p.stdout.readline()
        return ans.rstrip("\n"), time.perf_counter() - t0

    times = []
    try:
        with open(vpath) as f:
            size = int(f.read(200).split("\n")[2].split()[1])
        ans, _ = req("vocab " + vpath)
        if ans != f"ok {size}":
            return False, f"vocab answer {ans!r}", times
        ans, _ = req(
            "compile {} {}".format(
                tr["mode"], os.path.join(APP, "customers", tr["schema"])
            )
        )
        if ans.split(" ")[0] != tr["compile"]:
            return (
                False,
                "compile answered {!r}, expected {}".format(ans, tr["compile"]),
                times,
            )
        if tr["compile"] == "ok":
            for line in (
                "free",
                "compile {} {}".format(
                    tr["mode"], os.path.join(APP, "customers", tr["schema"])
                ),
                "reset",
            ):
                ans, _ = req(line)
                if ans.split(" ")[0] != "ok":
                    return (
                        False,
                        f"{line.split()[0]} answered {ans!r} before the steps",
                        times,
                    )
        nb = (size + 7) // 8
        for i, st in enumerate(tr["steps"]):
            if "advance" in st:
                want = st.get("answer", "ok")
                ans, _ = req(f"advance {st['advance']}")
                if ans != want:
                    return (
                        False,
                        f"step {i}: advance {st['advance']} answered {ans!r}, expected {want}",
                        times,
                    )
            elif "rollback" in st:
                want = st.get("answer", "ok")
                ans, _ = req(f"rollback {st['rollback']}")
                if ans != want:
                    return (
                        False,
                        f"step {i}: rollback {st['rollback']} answered {ans!r}, expected {want}",
                        times,
                    )
            elif "reset" in st:
                ans, _ = req("reset")
                if ans != "ok":
                    return False, f"step {i}: reset answered {ans!r}", times
            else:
                ans, dt = req("mask")
                times.append(dt)
                if not ans.startswith("mask ") or len(ans) != 5 + 2 * nb:
                    return (
                        False,
                        f"step {i}: mask answer malformed ({len(ans)} characters)",
                        times,
                    )
                raw = bytes.fromhex(ans[5:])
                m = st["mask"]
                if hashlib.sha256(raw).hexdigest() != m["sha256"]:
                    mine = int.from_bytes(raw, "little")
                    n = (mine).bit_count()
                    msg = f"step {i}: mask differs: you allow {n} tokens, {m['allowed']} expected"
                    if vpath not in cache:
                        cache[vpath] = load_bytes(vpath)
                    vb = cache[vpath]
                    if "ids" in m:
                        want = set(m["ids"])
                        got = {t for t in range(size) if mine >> t & 1}
                        if got - want:
                            msg += "\n    allowed but should not be: " + show(
                                vb, sorted(got - want)
                            )
                        if want - got:
                            msg += "\n    refused but should be allowed: " + show(
                                vb, sorted(want - got)
                            )
                    elif "refused" in m:
                        want = set(m["refused"])
                        got = {t for t in range(size) if not mine >> t & 1}
                        if got - want:
                            msg += "\n    refused but should be allowed: " + show(
                                vb, sorted(got - want)
                            )
                        if want - got:
                            msg += "\n    allowed but should not be: " + show(
                                vb, sorted(want - got)
                            )
                    return False, msg, times
                ans, _ = req("accepting")
                if (ans == "yes") != st["accepting"] or ans not in ("yes", "no"):
                    return False, f"step {i}: accepting answered {ans!r}", times
        p.stdin.write("quit\n")
        p.stdin.flush()
        p.stdin.close()
        try:
            status = p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            return False, "the engine did not exit after quit", times
        rest = p.stdout.read()
        if rest:
            return False, f"quit was answered: {rest[:40]!r}", times
        if status != 0:
            return False, f"quit ended with status {status}", times
        return True, "", times
    except (BrokenPipeError, OSError) as e:
        return False, f"the engine stopped: {e}", times
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


def main():
    global APP
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--engine", default=None)
    ap.add_argument(
        "--app",
        default=APP,
        help="the folder that holds customers/, traces/ and vocab/",
    )
    ap.add_argument("traces", nargs="*")
    a = ap.parse_args()
    APP = a.app
    if a.engine is None:
        a.engine = os.path.join(APP, "engine", "bin", "ssm")
    paths = a.traces or sorted(glob.glob(os.path.join(APP, "traces", "*.json")))
    ok = 0
    cache = {}
    all_times = []
    for path in paths:
        good, msg, times = run(a.engine, path, cache)
        all_times.extend(times)
        ok += good
        print(f"{os.path.basename(path):<40} {'ok' if good else 'DIFFERS: ' + msg}")
    med = statistics.median(all_times) * 1000 if all_times else 0.0
    print(f"{ok} of {len(paths)} traces match; median mask time {med:.1f} ms")
    return 0 if ok == len(paths) else 1


if __name__ == "__main__":
    sys.exit(main())
