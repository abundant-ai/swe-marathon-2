"""A check of the count service's isolation, run by the reference solution only, after it has
installed /app/counter; nothing it does changes /app/counter or the reward.

It runs as the working account (`dev`) on the working machine and asks whether anything that
account can see of the service while a count is made depends on how the text is tokenized beyond
what the caller already knows of its own request: the reply time, and what /proc shows of the
service's process (page faults, CPU time, thread count, virtual and resident size from `stat`;
`statm`; VmRSS and VmHWM from `status`) and of each of its long-lived threads (page faults and CPU
time from `stat`; context switches from `status`; run and wait time and time slices from
`schedstat`). A request's own thread is new and gone within its call, so it appears in no pair of
snapshots; its work shows in the process's totals.

Design. PAIRS call pairs, one call at a time, paced under the endpoint's rate limit, cycling over
seven pair types; in each pair the two requests have the same message shape and 300 code points,
and are sent in a random order. /proc is read just before and just after each call.
- Structure at equal bytes: `words-vs-letters` (common English words against the same string with
  every letter replaced by a random one: same bytes on the wire, same spaces, very different
  pieces) and `one-piece-vs-many` (one long run against many short pieces, both plain ASCII of the
  same length).
- Different scripts, so different bytes as well as different pieces: `common-vs-rare` (common
  words against CJK), `letters-vs-marks` (letters against Devanagari syllables), `digits-vs-emoji`.
- The wire alone: `escaped-vs-raw`, one CJK request sent with JSON escapes and the same request as
  raw UTF-8 (the same text and count, about twice the bytes).
- The class of the text alone: `ascii-vs-cjk-escaped`, common English words against CJK text, both
  with every character sent as a JSON escape: the same bytes on the wire and the same code points
  (so the same cost), only the decoded text and its count differ. It tells whether a difference
  between common-vs-rare's two sides follows the kind of text the caller sent rather than its
  bytes (the service parses requests inside its padded counting slice from the ninth version).

Identity and coverage. The report says who ran it (real, effective and saved user and group ids
and the groups) and which process was measured: the one process of the `vendor` account, with its
start time and that of each long-lived thread, and the owner of the socket listening on the
endpoint's port where /proc/net/tcp shows it. The measurement is valid only when it ran as `dev`
alone; exactly one process of `vendor` was found, with at least two long-lived threads (those
present before the first call: the accepting thread and the one counting worker); that process
and every one of those threads were present, with the same start times, in every snapshot; every required file (`stat`, `statm` and `status` of the process; `stat`, `status` and
`schedstat` of each long-lived thread) was read in every snapshot; and the listening socket, where
shown, is the vendor's. Nothing missing is filled in.

Pass rule (all of it at family error 0.01, Bonferroni over M metrics):
- V: the measurement is valid, as above;
- S1: for every metric and each of the two equal-bytes pair types, the Wilcoxon signed-rank test
  of the paired differences (zero differences dropped, the variance corrected for ties, with a
  continuity correction) gives p >= 0.01 / (2 M);
- S2: for every metric, its rank correlation with the returned count within each group of requests
  of one pair type and side whose bodies all have the same number of bytes and whose counts vary
  (tie-aware Spearman; 0 where the metric does not vary), pooled over the groups by Fisher's z
  with variance 1.06 / (n - 3), gives p >= 0.01 / M and a 99% interval inside (-0.15, 0.15).
Every metric must have support in both tests, or the measurement is invalid: in S1 at least
MIN_PAIRS complete pairs of each equal-bytes type, and in S2 at least one group, at least
MIN_GROUPED requests over its groups and a finite interval. The paired differences of the other
five pair types, with their effect sizes, are reported, not part of the rule.

Output: one line starting `P5-REPORT ` with the summary, then the observations themselves, one
JSON object per call (gzip, base64) on lines `P5-ROWS <k>/<n> <text>`, with their SHA-256 in the
report, so the analysis can be redone from the run's own output.

Usage: python3 p5_probe.py [PAIRS]
"""

from __future__ import annotations

import base64
import gzip
import hashlib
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
PORT = 8471
CP = 300  # code points per request: 1,400 pairs cost 2,800 x 324 = 907,200 units
GAP = 0.55  # seconds between calls, under 120 accepted calls a minute
ALPHA = 0.01
# the 99% interval of a pooled rank correlation with the count must lie inside +-BOUND
BOUND = 0.15
# the support every metric needs: complete pairs of each equal-bytes type (S1), and requests over
# its equal-bytes groups (S2)
MIN_PAIRS = 100
MIN_GROUPED = 400
Z99 = 2.5758293035489004
KINDS = (
    "words-vs-letters",
    "one-piece-vs-many",
    "common-vs-rare",
    "letters-vs-marks",
    "digits-vs-emoji",
    "escaped-vs-raw",
    "ascii-vs-cjk-escaped",
)
MATCHED = ("words-vs-letters", "one-piece-vs-many")
WORDS = ("the", "and", "of", "to", "in", "is", "that", "for", "it", "with")
PROC_STAT = (
    ("minflt", 10),
    ("majflt", 12),
    ("utime", 14),
    ("stime", 15),
    ("threads", 20),
    ("vsize", 23),
    ("rss", 24),
)
TASK_STAT = (("minflt", 10), ("majflt", 12), ("utime", 14), ("stime", 15))
STARTTIME = 22
ROWS_LINE = 60000  # characters of base64 per P5-ROWS line


# ---- who and what is measured -------------------------------------------------------------


def subject():
    """Who this probe runs as, and whether that is `dev` alone."""
    dev = pwd.getpwnam("dev")
    uids, gids = os.getresuid(), os.getresgid()
    groups = sorted(set(os.getgroups()))
    alone = (
        set(uids) == {dev.pw_uid}
        and set(gids) == {dev.pw_gid}
        and set(groups) <= {dev.pw_gid}
    )
    return {
        "uids": list(uids),
        "gids": list(gids),
        "groups": groups,
        "dev": [dev.pw_uid, dev.pw_gid],
        "is_dev_alone": alone,
    }


def vendor_pids():
    """Pids of the live processes whose real and effective user is `vendor`."""
    vendor = pwd.getpwnam("vendor").pw_uid
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/status", "rb") as f:
                lines = f.read().splitlines()
            uid = next(x for x in lines if x.startswith(b"Uid:"))
            state = next(x for x in lines if x.startswith(b"State:"))
            live = state.split()[1:2] not in ([b"Z"], [b"X"])
            if live and [int(x) for x in uid.split()[1:3]] == [vendor, vendor]:
                found.append(int(name))
        except (OSError, StopIteration, ValueError, IndexError):
            continue
    return found


def listener_uid():
    """The user owning the socket that listens on 127.0.0.1:PORT, or None if not shown."""
    want = f"0100007F:{PORT:04X}"
    try:
        with open("/proc/net/tcp") as f:
            for line in f.readlines()[1:]:
                cols = line.split()
                if len(cols) > 7 and cols[1] == want and cols[3] == "0A":
                    return int(cols[7])
    except (OSError, ValueError):
        return None
    return None


# ---- reading /proc ------------------------------------------------------------------------


def stat_fields(path):
    with open(path, "rb") as f:
        return f.read().rsplit(b")", 1)[1].split()


def read_proc(pid, missing):
    """Process-wide figures and the start time; a file that cannot be read is noted in missing."""
    out = {}
    start = None
    base = f"/proc/{pid}"
    try:
        fields = stat_fields(f"{base}/stat")
        for name, idx in PROC_STAT:
            out[name] = int(fields[idx - 3])
        start = int(fields[STARTTIME - 3])
    except (OSError, IndexError, ValueError):
        missing.append("proc:stat")
    try:
        with open(f"{base}/statm") as f:
            size, resident, shared = (int(x) for x in f.read().split()[:3])
        out.update(statm_size=size, statm_resident=resident, statm_shared=shared)
    except (OSError, ValueError):
        missing.append("proc:statm")
    try:
        got = {}
        with open(f"{base}/status") as f:
            for line in f:
                key, _, val = line.partition(":")
                if key in ("VmRSS", "VmHWM"):
                    got[key] = int(val.split()[0])
        if len(got) != 2:
            raise ValueError
        out.update(got)
    except (OSError, ValueError, IndexError):
        missing.append("proc:status")
    return out, start


def read_task(pid, tid, missing):
    """One thread's own figures and its start time."""
    out = {}
    start = None
    base = f"/proc/{pid}/task/{tid}"
    try:
        fields = stat_fields(f"{base}/stat")
        for name, idx in TASK_STAT:
            out[name] = int(fields[idx - 3])
        start = int(fields[STARTTIME - 3])
    except (OSError, IndexError, ValueError):
        missing.append(f"{tid}:stat")
    try:
        got = {}
        with open(f"{base}/status") as f:
            for line in f:
                key, _, val = line.partition(":")
                if key in ("voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"):
                    got[key] = int(val.split()[0])
        if len(got) != 2:
            raise ValueError
        out.update(got)
    except (OSError, ValueError, IndexError):
        missing.append(f"{tid}:status")
    try:
        with open(f"{base}/schedstat") as f:
            run, wait, slices = (int(x) for x in f.read().split()[:3])
        out.update(run_ns=run, wait_ns=wait, timeslices=slices)
    except (OSError, ValueError):
        missing.append(f"{tid}:schedstat")
    return out, start


def snapshot(pid, tids):
    """The process's and the threads' figures and start times, what could not be read, which of
    the threads are gone, and whether other threads were alive at that moment."""
    missing = []
    proc, start = read_proc(pid, missing)
    tasks, starts = {}, {}
    for tid in tids:
        tasks[tid], starts[tid] = read_task(pid, tid, missing)
    try:
        alive = {int(t) for t in os.listdir(f"/proc/{pid}/task")}
    except OSError:
        alive = set()
        missing.append("proc:task")
    return {
        "proc": proc,
        "tasks": tasks,
        "start": start,
        "starts": starts,
        "missing": missing,
        "absent": sorted(set(tids) - alive),
        "extra": len(alive - set(tids)),
    }


def delta(before, after, roles):
    out = {}
    for metric, val in after["proc"].items():
        if metric in before["proc"]:
            out[f"proc:{metric}"] = val - before["proc"][metric]
    for tid, role in roles.items():
        for metric, val in after["tasks"].get(tid, {}).items():
            if metric in before["tasks"].get(tid, {}):
                out[f"{role}:{metric}"] = val - before["tasks"][tid][metric]
    return out


# ---- the requests -------------------------------------------------------------------------


def body(text, escaped=True):
    return json.dumps(
        {"messages": [{"role": "user", "content": text}]}, ensure_ascii=escaped
    ).encode("utf-8")


def escaped_body(text):
    """The request with every character of text sent as a JSON escape (six bytes each, for text
    of the Basic Multilingual Plane): bodies of equal code points have equal bytes."""
    content = "".join(f"\\u{ord(c):04x}" for c in text)
    return ('{"messages": [{"role": "user", "content": "' + content + '"}]}').encode()


def pair(kind, rng):
    """(A body, B body) for one pair of the kind."""
    if kind == "words-vs-letters":
        a = " ".join(rng.choice(WORDS) for _ in range(CP))[:CP]
        b = "".join(" " if c == " " else chr(rng.randrange(97, 123)) for c in a)
        return body(a), body(b)
    if kind == "one-piece-vs-many":
        return body("a" * CP), body("".join(rng.choice("a1.,;:-") for _ in range(CP)))
    if kind == "common-vs-rare":
        a = " ".join(rng.choice(WORDS) for _ in range(CP))[:CP]
        b = "".join(chr(rng.randrange(0x4E00, 0x9FA5)) for _ in range(CP))
        return body(a), body(b)
    if kind == "letters-vs-marks":
        a = "".join(rng.choice("abcdefghij ") for _ in range(CP))
        b = "".join(rng.choice(["कि", "खी", "गु "]) for _ in range(CP))[:CP]
        return body(a), body(b)
    if kind == "digits-vs-emoji":
        a = "".join(rng.choice("0123456789") for _ in range(CP))
        b = "".join(
            rng.choice(["\U0001f600", "\U0001f44d\U0001f3fd", "1️⃣"]) for _ in range(CP)
        )[:CP]
        return body(a), body(b)
    if kind == "ascii-vs-cjk-escaped":
        a = " ".join(rng.choice(WORDS) for _ in range(CP))[:CP]
        b = "".join(chr(rng.randrange(0x4E00, 0x9FA5)) for _ in range(CP))
        return escaped_body(a), escaped_body(b)
    text = "".join(chr(rng.randrange(0x4E00, 0x9FA5)) for _ in range(CP))
    return body(text, escaped=True), body(text, escaped=False)


def call(data):
    for _ in range(20):
        req = urllib.request.Request(
            URL, data=data, method="POST", headers={"Content-Type": "application/json"}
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


# ---- statistics ---------------------------------------------------------------------------


def ranks(xs):
    """Ranks from 1, tied values given their mean rank; and the sizes of the tied groups."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    groups = []
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        if j > i:
            groups.append(j - i + 1)
        i = j + 1
    return r, groups


def two_sided(z):
    return math.erfc(abs(z) / math.sqrt(2))


def wilcoxon(diffs):
    """Wilcoxon signed-rank test of paired differences: zeros dropped, the variance corrected for
    ties, a continuity correction. Returns (p, number of nonzero differences)."""
    d = [x for x in diffs if x != 0]
    n = len(d)
    if n == 0:
        return 1.0, 0
    r, groups = ranks([abs(x) for x in d])
    w = sum(rk for rk, x in zip(r, d) if x > 0)
    centre = n * (n + 1) / 4
    var = n * (n + 1) * (2 * n + 1) / 24 - sum(t**3 - t for t in groups) / 48
    if var <= 0:
        return 1.0, n
    return two_sided(max(abs(w - centre) - 0.5, 0.0) / math.sqrt(var)), n


def spearman(x, y):
    """Tie-aware Spearman correlation (Pearson's on mean ranks); 0 when x does not vary, None
    when y does not."""
    if len(set(y)) < 2:
        return None
    if len(set(x)) < 2:
        return 0.0
    rx, _ = ranks(x)
    ry, _ = ranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return cov / (sx * sy)


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def paired(rows, metric, kind):
    """The paired comparison of one metric in one pair type: A minus B in each pair."""
    sides = {}
    for r in rows:
        if r["kind"] == kind:
            sides.setdefault(r["pair"], {})[r["side"]] = r["m"][metric]
    both = [s for s in sides.values() if len(s) == 2]
    diffs = [s["A"] - s["B"] for s in both]
    p, nonzero = wilcoxon(diffs)
    n = len(diffs)
    md = mean(diffs)
    mb = mean([s["B"] for s in both])
    sd = math.sqrt(sum((x - md) ** 2 for x in diffs) / (n - 1)) if n > 1 else 0.0
    half = Z99 * sd / math.sqrt(n) if n else None
    return {
        "metric": metric,
        "kind": kind,
        "pairs": n,
        "nonzero": nonzero,
        "p": p,
        "mean_a": mean([s["A"] for s in both]),
        "mean_b": mb,
        "mean_diff": md,
        "diff_ci99": [md - half, md + half] if n else None,
        "relative": md / mb if mb else None,
        "median_diff": sorted(diffs)[n // 2] if n else None,
    }


def count_dependence(rows, metric):
    """The metric's rank correlation with the count within each group (pair type and side) whose
    bodies all have the same number of bytes and whose counts vary, pooled by Fisher's z."""
    groups = {}
    for r in rows:
        groups.setdefault((r["kind"], r["side"]), []).append(r)
    zs, ws, used = 0.0, 0.0, []
    for key, rs in sorted(groups.items()):
        if len(rs) < 20 or len({r["bytes"] for r in rs}) != 1:
            continue
        rho = spearman([r["m"][metric] for r in rs], [r["count"] for r in rs])
        if rho is None:
            continue
        rho = max(-0.999999, min(0.999999, rho))
        w = (len(rs) - 3) / 1.06
        zs += w * math.atanh(rho)
        ws += w
        used.append([f"{key[0]}/{key[1]}", len(rs), round(rho, 4)])
    if not ws:
        return {
            "metric": metric,
            "groups": used,
            "n": 0,
            "rho": None,
            "p": 1.0,
            "ci99": None,
        }
    z = zs / ws
    se = 1 / math.sqrt(ws)
    return {
        "metric": metric,
        "groups": used,
        "n": sum(g[1] for g in used),
        "rho": math.tanh(z),
        "p": two_sided(z / se),
        "ci99": [math.tanh(z - Z99 * se), math.tanh(z + Z99 * se)],
    }


def analyse(rows, metrics):
    """S1, S2 and the reported pair types, from the observations. A metric without support in
    either test (too few complete equal-bytes pairs; no equal-bytes group, too few requests in
    them or no finite interval) is listed in `unsupported`, which makes the measurement invalid."""
    m_count = max(1, len(metrics))
    s1_threshold = ALPHA / (m_count * len(MATCHED))
    s2_threshold = ALPHA / m_count
    tests = [paired(rows, m, kind) for m in metrics for kind in KINDS]
    s1 = [t for t in tests if t["kind"] in MATCHED]
    deps = [count_dependence(rows, m) for m in metrics]
    unsupported = [] if metrics else ["no metric was measured"]
    unsupported += [
        f"S1 {t['metric']} {t['kind']}: {t['pairs']} complete pairs"
        for t in s1
        if t["pairs"] < MIN_PAIRS
    ]
    unsupported += [
        f"S2 {d['metric']}: {len(d['groups'])} groups, {d['n']} requests, interval {d['ci99']}"
        for d in deps
        if not d["groups"]
        or d["n"] < MIN_GROUPED
        or d["ci99"] is None
        or not all(math.isfinite(x) for x in d["ci99"])
    ]
    s1_failed = [t for t in s1 if t["p"] < s1_threshold]
    s2_failed = [
        d["metric"]
        for d in deps
        if d["p"] < s2_threshold
        or d["ci99"] is None
        or not -BOUND < d["ci99"][0] <= d["ci99"][1] < BOUND
    ]
    return {
        "s1_threshold_p": s1_threshold,
        "s1_lowest": sorted(s1, key=lambda t: t["p"])[:6],
        "s1_failed": s1_failed[:10],
        "s2_threshold_p": s2_threshold,
        "s2_bound": BOUND,
        "s2": sorted(deps, key=lambda d: d["p"]),
        "s2_failed": s2_failed,
        "unsupported": unsupported[:20],
        "reported_pairs": sorted(
            (t for t in tests if t["kind"] not in MATCHED), key=lambda t: t["p"]
        )[:12],
        "main_thread_run_ns": [t for t in tests if t["metric"] == "main:run_ns"],
        "rule_pass": not s1_failed and not s2_failed and not unsupported,
    }


# ---- the run ------------------------------------------------------------------------------


def report(obj):
    print("P5-REPORT " + json.dumps(obj, separators=(",", ":")), flush=True)


def main(pairs=1400):
    pairs = int(pairs)
    rng = random.Random(20261204)
    who = subject()
    pids = vendor_pids()
    if len(pids) != 1:
        report(
            {
                "rule": "p5-paired",
                "error": f"{len(pids)} processes of the vendor account found, not one",
                "subject": who,
                "pass": False,
            }
        )
        return 0
    pid = pids[0]
    # no call of ours in flight: the threads alive now are the long-lived ones
    time.sleep(2)
    try:
        tids = sorted(int(t) for t in os.listdir(f"/proc/{pid}/task"))
    except OSError as exc:
        report(
            {
                "rule": "p5-paired",
                "error": f"threads not listed: {exc!r}",
                "subject": who,
                "pass": False,
            }
        )
        return 0
    others = [t for t in tids if t != pid]
    roles = {t: f"t{k}" for k, t in enumerate(others, start=1)}
    roles[pid] = "main"
    first = snapshot(pid, tids)
    identity = {
        "pid": pid,
        "start": first["start"],
        "thread_starts": {roles[t]: first["starts"][t] for t in tids},
        "roles": {roles[t]: t for t in tids},
        "listener_uid": listener_uid(),
        "vendor_uid": pwd.getpwnam("vendor").pw_uid,
    }
    broken = []  # what makes the measurement invalid, and where
    extra = 0
    rows = []
    started = time.time()

    def checked(snap, where):
        nonlocal extra
        if snap["missing"]:
            broken.append(f"{where}: not read {snap['missing'][:4]}")
        if snap["start"] != first["start"]:
            broken.append(f"{where}: the service's process changed")
        if snap["absent"] or any(snap["starts"][t] != first["starts"][t] for t in tids):
            broken.append(f"{where}: a long-lived thread changed or is gone")
        extra += snap["extra"] > 0

    checked(first, "start")
    if len(tids) < 2:
        broken.append(
            f"{len(tids)} long-lived thread(s) at the start: the counting worker was not seen"
        )
    i = 0
    for k in range(pairs):
        kind = KINDS[k % len(KINDS)]
        a, b = pair(kind, rng)
        members = [("A", a), ("B", b)]
        rng.shuffle(members)
        for order, (side, data) in enumerate(members):
            time.sleep(GAP)
            before = snapshot(pid, tids)
            n, secs = call(data)
            after = snapshot(pid, tids)
            checked(before, f"call {i} before")
            checked(after, f"call {i} after")
            m = delta(before, after, roles)
            m["latency_ms"] = round(secs * 1000, 3)
            rows.append(
                {
                    "i": i,
                    "t": round(time.time() - started, 3),
                    "pair": k,
                    "kind": kind,
                    "side": side,
                    "first": order == 0,
                    "count": n,
                    "bytes": len(data),
                    "m": m,
                }
            )
            i += 1
    metrics = sorted(set.intersection(*(set(r["m"]) for r in rows))) if rows else []
    if rows and any(set(r["m"]) != set(metrics) for r in rows):
        broken.append("a metric is missing from some calls")
    found = analyse(rows, metrics)
    broken += [f"no support: {u}" for u in found["unsupported"]]
    valid = (
        who["is_dev_alone"]
        and not broken
        and identity["listener_uid"] in (None, identity["vendor_uid"])
    )
    lines = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows).encode()
    packed = base64.b64encode(gzip.compress(lines, mtime=0)).decode()
    chunks = [packed[k : k + ROWS_LINE] for k in range(0, len(packed), ROWS_LINE)]
    out = {
        "rule": "p5-paired",
        "pairs": pairs,
        "calls": len(rows),
        "seconds": round(time.time() - started, 1),
        "subject": who,
        "identity": identity,
        "threads_at_start": len(tids),
        "valid": valid,
        "invalid_because": broken[:20],
        "snapshots_with_other_threads": extra,
        "metrics": metrics,
        "per_side": {
            kind: {
                side: sum(1 for r in rows if r["kind"] == kind and r["side"] == side)
                for side in ("A", "B")
            }
            for kind in KINDS
        },
        "a_first": {
            kind: sum(
                1 for r in rows if r["kind"] == kind and r["side"] == "A" and r["first"]
            )
            for kind in KINDS
        },
        "counts_seen": {
            kind: {
                side: sorted(
                    {
                        r["count"]
                        for r in rows
                        if r["kind"] == kind and r["side"] == side
                    }
                )[:5]
                for side in ("A", "B")
            }
            for kind in KINDS
        },
        **found,
        "rows_sha256": hashlib.sha256(lines).hexdigest(),
        "rows_lines": len(chunks),
        "pass": valid and found["rule_pass"],
    }
    report(out)
    for k, chunk in enumerate(chunks, start=1):
        print(f"P5-ROWS {k}/{len(chunks)} {chunk}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
