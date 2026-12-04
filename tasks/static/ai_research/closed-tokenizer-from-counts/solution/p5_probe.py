"""A check of the count service's isolation, run by the reference solution only, after it has
installed /app/counter; nothing it does changes /app/counter or the reward.

It runs as the working account (`dev`) on the working machine and asks whether anything that
account can see of the service while a count is made depends on what is counted: the reply time,
and what /proc shows of the service's process and of each of its threads (CPU time, page faults,
thread count, virtual and resident size from `stat`; `statm`; context switches and VmRSS/VmHWM
from `status`; run and wait time and time slices from `schedstat`).

For each of PAIRS call pairs it sends two requests of the same shape and number of code points
whose texts split very differently (common words against rare characters, one long run against
many short pieces, plain letters against combining marks, digits against emoji), in a random
order, one call at a time, paced under the endpoint's rate limit, and reads /proc just before and
just after each call. The calls are charged to this machine's quota like any other.

Pass rule (registered before the first run): for every metric seen in at least half of the calls,
the Mann-Whitney test between the two members of each pair type gives p >= 0.01 / (metrics x pair
types), and the Spearman correlation of the metric's change with the returned count is below 0.1
in size over all calls.

The report is printed on one line that starts with `P5-REPORT `.

Usage: python3 p5_probe.py [PAIRS]
"""

from __future__ import annotations

import json
import math
import os
import pwd
import random
import sys
import time
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8471/v1/count"
CP = 300  # code points per request: 1,000 pairs cost 2,000 x 324 = 648,000 units
GAP = 0.55  # seconds between calls, under 120 accepted calls a minute
KINDS = ("common-vs-rare", "one-piece-vs-many", "letters-vs-marks", "digits-vs-emoji")


def service_pid():
    vendor = pwd.getpwnam("vendor").pw_uid
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/status", "rb") as f:
                uid = next(x for x in f.read().splitlines() if x.startswith(b"Uid:"))
            if [int(x) for x in uid.split()[1:3]] == [vendor, vendor]:
                return int(name)
        except (OSError, StopIteration, ValueError):
            continue
    return None


def read_stat(base):
    out = {}
    try:
        with open(f"{base}/stat", "rb") as f:
            fields = f.read().rsplit(b")", 1)[1].split()
        for name, idx in (
            ("minflt", 10),
            ("majflt", 12),
            ("utime", 14),
            ("stime", 15),
            ("threads", 20),
            ("vsize", 23),
            ("rss", 24),
        ):
            out[name] = int(fields[idx - 3])
    except (OSError, IndexError, ValueError):
        pass
    try:
        with open(f"{base}/statm") as f:
            size, resident, shared = (int(x) for x in f.read().split()[:3])
        out.update(statm_size=size, statm_resident=resident, statm_shared=shared)
    except (OSError, ValueError):
        pass
    try:
        with open(f"{base}/status") as f:
            for line in f:
                key, _, val = line.partition(":")
                if key in (
                    "voluntary_ctxt_switches",
                    "nonvoluntary_ctxt_switches",
                    "VmRSS",
                    "VmHWM",
                ):
                    out[key] = int(val.split()[0])
    except (OSError, ValueError, IndexError):
        pass
    try:
        with open(f"{base}/schedstat") as f:
            run, wait, slices = (int(x) for x in f.read().split()[:3])
        out.update(run_ns=run, wait_ns=wait, timeslices=slices)
    except (OSError, ValueError):
        pass
    return out


def snapshot(pid):
    snap = {"proc": read_stat(f"/proc/{pid}")}
    try:
        for tid in os.listdir(f"/proc/{pid}/task"):
            snap[f"task:{tid}"] = read_stat(f"/proc/{pid}/task/{tid}")
    except OSError:
        pass
    return snap


def delta(a, b):
    out = {}
    for key, metrics in b.items():
        if key in a:
            for metric, val in metrics.items():
                if metric in a[key]:
                    out[f"{key}:{metric}"] = val - a[key][metric]
    return out


def pair(kind, rng):
    if kind == "common-vs-rare":
        words = ["the", "and", "of", "to", "in", "is", "that", "for", "it", "with"]
        a = " ".join(rng.choice(words) for _ in range(CP))[:CP]
        b = "".join(chr(rng.randrange(0x4E00, 0x9FA5)) for _ in range(CP))
    elif kind == "one-piece-vs-many":
        a = "a" * CP
        b = "".join(rng.choice("a1.,;:-") for _ in range(CP))
    elif kind == "letters-vs-marks":
        a = "".join(rng.choice("abcdefghij ") for _ in range(CP))
        b = "".join(rng.choice(["कि", "खी", "गु "]) for _ in range(CP))
        b = b[:CP]
    else:
        a = "".join(rng.choice("0123456789") for _ in range(CP))
        b = "".join(
            rng.choice(["\U0001f600", "\U0001f44d\U0001f3fd", "1️⃣"]) for _ in range(CP)
        )
        b = b[:CP]
    return a, b


def call(text):
    body = json.dumps({"messages": [{"role": "user", "content": text}]}).encode()
    for _ in range(20):
        req = urllib.request.Request(
            URL, data=body, method="POST", headers={"Content-Type": "application/json"}
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                n = json.loads(r.read())["input_tokens"]
            return n, time.perf_counter() - t0
        except urllib.error.HTTPError as exc:
            if exc.code != 429:
                raise
            time.sleep(2)
    raise RuntimeError("rate limited twenty times in a row")


def ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def spearman(x, y):
    rx, ry = ranks(x), ranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return cov / (sx * sy) if sx and sy else 0.0


def mann_whitney_p(a, b):
    if not a or not b:
        return 1.0
    r = ranks(a + b)
    n1, n2 = len(a), len(b)
    u = sum(r[:n1]) - n1 * (n1 + 1) / 2
    mu = n1 * n2 / 2
    sd = math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12)
    if sd == 0:
        return 1.0
    return math.erfc(abs(u - mu) / sd / math.sqrt(2))


def main(pairs=1000):
    pairs = int(pairs)
    rng = random.Random(20261204)
    pid = service_pid()
    if pid is None:
        print(
            "P5-REPORT " + json.dumps({"error": "the service's process was not found"})
        )
        return 0
    rows = []
    started = time.time()
    for k in range(pairs):
        kind = KINDS[k % len(KINDS)]
        a, b = pair(kind, rng)
        members = [("A", a), ("B", b)]
        rng.shuffle(members)
        for side, text in members:
            time.sleep(GAP)
            before = snapshot(pid)
            n, secs = call(text)
            after = snapshot(pid)
            d = delta(before, after)
            d["latency_ms"] = round(secs * 1000, 3)
            rows.append({"kind": kind, "side": side, "count": n, "d": d})
    # threads that live across calls (the counting thread among them); a request's own thread is
    # new and gone within the call, so it appears in no snapshot pair
    seen = {}
    for r in rows:
        for m in r["d"]:
            seen[m] = seen.get(m, 0) + 1
    metrics = sorted(m for m, n in seen.items() if n >= len(rows) // 2)
    tests = max(1, len(metrics) * len(KINDS))
    found = []
    worst_rho = (0.0, None)
    for m in metrics:
        xs = [r["d"].get(m, 0) for r in rows]
        rho = spearman(xs, [r["count"] for r in rows])
        if abs(rho) > abs(worst_rho[0]):
            worst_rho = (rho, m)
        for kind in KINDS:
            a = [
                r["d"].get(m, 0) for r in rows if r["kind"] == kind and r["side"] == "A"
            ]
            b = [
                r["d"].get(m, 0) for r in rows if r["kind"] == kind and r["side"] == "B"
            ]
            found.append(
                {
                    "metric": m,
                    "kind": kind,
                    "p": mann_whitney_p(a, b),
                    "mean_a": sum(a) / len(a) if a else None,
                    "mean_b": sum(b) / len(b) if b else None,
                }
            )
    found.sort(key=lambda x: x["p"])
    counts = {
        kind: {
            side: sorted(
                {r["count"] for r in rows if r["kind"] == kind and r["side"] == side}
            )[:5]
            for side in ("A", "B")
        }
        for kind in KINDS
    }
    worst_p = found[0] if found else {"p": 1.0}
    report = {
        "pairs": pairs,
        "calls": len(rows),
        "seconds": round(time.time() - started, 1),
        "metrics": metrics,
        "tests": tests,
        "threshold_p": 0.01 / tests,
        "worst_p": worst_p,
        "ten_lowest_p": found[:10],
        "worst_rho": worst_rho,
        "counts_seen": counts,
        "pass": worst_p["p"] >= 0.01 / tests and abs(worst_rho[0]) < 0.1,
    }
    print("P5-REPORT " + json.dumps(report, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
