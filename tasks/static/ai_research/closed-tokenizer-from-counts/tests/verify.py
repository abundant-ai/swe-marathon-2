"""Run the submitted counter on the request sample and write its credit.

The counter's files are copied from /app/counter to /work/counter as listed in the manifest the
collect step wrote (each file's size and SHA-256 checked, its permission bits restored), then
`/work/counter/tokcount` runs as the account `cand`, without network, on the requests in batches
of 250: each batch a fresh process group with a 240 s wall-clock limit, a 2 GiB data limit and its
own temporary directory, so a batch that hangs or crashes loses only its own lines. The expected
counts are read only after every batch has ended.

Credit per request (g expected, p printed): 1 if p == g; 1/4 if |p - g| <= max(1, floor(0.005 g));
1/20 if |p - g| <= max(2, floor(0.02 g)); otherwise 0, as for a missing or malformed line. A kind's
credit is the class-weighted mean of its cells; the result is the kind-weighted sum. A counter that
is exact on fewer than 45 distinct expected counts is not signed off: its result is 0.

Exit status 3 without a reward file means the run could not be judged (the manifest is missing or
a listed file did not arrive intact).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

TESTS = "/tests"
TREE = "/app/counter"
MANIFEST = "/var/lib/fsmaint/out/manifest.json"
WORK = "/work"
LOGS = "/logs/verifier"
USER = "cand"
BATCH = 250
WALL_SECONDS = 240
DATA_BYTES = 2 << 30
OUTPUT_BYTES = 16 << 20

KIND_WEIGHTS = {"P": 8, "M": 24, "K": 22, "N": 16, "U": 12, "S": 18}
CLASS_WEIGHTS = {"short": 0.15, "medium": 0.30, "long": 0.55}
SESSION_CLASS_WEIGHTS = {"medium": 0.35, "long": 0.65}
INTEGER = re.compile(r"[0-9]{1,12}")
SIGN_OFF_DISTINCT = 45


def credit(p, g):
    if p is None:
        return 0.0
    d = abs(p - g)
    if d == 0:
        return 1.0
    if d <= max(1, g * 5 // 1000):
        return 0.25
    if d <= max(2, g * 2 // 100):
        return 0.05
    return 0.0


def parse_output(data: bytes, n: int):
    """The first n lines of a batch's output as integers, or None where a line is missing or bad."""
    lines = data.split(b"\n")
    out = []
    for k in range(n):
        if k < len(lines):
            text = lines[k].strip()
            out.append(
                int(text)
                if INTEGER.fullmatch(text.decode("ascii", "replace"))
                else None
            )
        else:
            out.append(None)
    return out


def aggregate(rows, printed, gold):
    """rows: [{"id", "family", "cls"}]; printed, gold: {id: int or None}. Returns (reward, metrics)."""
    cells = {}
    signed = {}
    for r in rows:
        key = (r["family"], r["cls"])
        c = credit(printed.get(r["id"]), gold[r["id"]])
        cells.setdefault(key, []).append(c)
        if printed.get(r["id"]) is not None:
            signed.setdefault(r["family"], []).append(printed[r["id"]] - gold[r["id"]])
    kinds = {}
    for fam in KIND_WEIGHTS:
        cw = SESSION_CLASS_WEIGHTS if fam == "S" else CLASS_WEIGHTS
        kinds[fam] = sum(
            v * (sum(cells[(fam, c)]) / len(cells[(fam, c)])) for c, v in cw.items()
        )
    weighted = sum(KIND_WEIGHTS[f] / 100 * kinds[f] for f in KIND_WEIGHTS)
    distinct = len(
        {gold[r["id"]] for r in rows if printed.get(r["id"]) == gold[r["id"]]}
    )
    reward = weighted if distinct >= SIGN_OFF_DISTINCT else 0.0
    metrics = {
        "reward": round(reward, 6),
        "before_sign_off": round(weighted, 6),
        "distinct_exact_counts": distinct,
        "kinds": {f: round(v, 6) for f, v in kinds.items()},
        "cells": {
            f"{f}/{c}": {
                "n": len(v),
                "mean": round(sum(v) / len(v), 6),
                "exact": sum(1 for x in v if x == 1.0),
            }
            for (f, c), v in sorted(cells.items())
        },
        "mean_signed_error": {
            f: round(sum(v) / len(v), 3) for f, v in sorted(signed.items())
        },
        "lines_missing_or_bad": sum(1 for r in rows if printed.get(r["id"]) is None),
    }
    return reward, metrics


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def lost(reason):
    print(f"cannot judge this run: {reason}", file=sys.stderr)
    sys.exit(3)


def stage_counter(manifest, dest):
    """Copy the manifest's files into dest, checking each; returns None, or why there is no counter."""
    if os.path.lexists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest, mode=0o755)
    for d in manifest["dirs"]:
        os.makedirs(os.path.join(dest, d), mode=0o755, exist_ok=True)
    for rel, mode, size, digest in manifest["files"]:
        src = os.path.join(TREE, rel)
        if (
            os.path.islink(src)
            or not os.path.isfile(src)
            or os.path.getsize(src) != size
            or sha256(src) != digest
        ):
            lost(f"{rel} did not arrive as listed")
        out = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(out), mode=0o755, exist_ok=True)
        shutil.copyfile(src, out)
        os.chmod(out, mode & 0o755)
    prog = os.path.join(dest, "tokcount")
    if not os.path.isfile(prog):
        return "no /app/counter/tokcount"
    return None


def account():
    import pwd

    pw = pwd.getpwnam(USER)
    return pw.pw_uid, pw.pw_gid


def kill_user():
    for _ in range(50):
        subprocess.run(
            ["/usr/bin/pkill", "-KILL", "-u", USER],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if (
            subprocess.run(
                ["/usr/bin/pgrep", "-u", USER], check=False, stdout=subprocess.DEVNULL
            ).returncode
            != 0
        ):
            return
        time.sleep(0.1)


def run_batch(k, requests, uid, gid):
    base = os.path.join(WORK, "run", f"{k:02d}")
    os.makedirs(base, mode=0o711)
    tmp = os.path.join(base, "tmp")
    os.makedirs(tmp, mode=0o700)
    os.chown(tmp, uid, gid)
    src = os.path.join(base, "in.jsonl")
    with open(src, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(req, ensure_ascii=False) + "\n" for req in requests)
    os.chmod(src, 0o644)
    out_path = os.path.join(base, "out")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": tmp,
        "TMPDIR": tmp,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }

    cmd = [
        "/usr/bin/prlimit",
        f"--data={DATA_BYTES}",
        f"--fsize={OUTPUT_BYTES}",
        "--core=0",
        "--nproc=512",
        "--",
        "/usr/bin/setpriv",
        f"--reuid={uid}",
        f"--regid={gid}",
        "--clear-groups",
        "--inh-caps=-all",
        "--no-new-privs",
        os.path.join(WORK, "counter", "tokcount"),
    ]
    started = time.time()
    with open(src, "rb") as fin, open(out_path, "wb") as fout:
        proc = subprocess.Popen(
            cmd,
            stdin=fin,
            stdout=fout,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=os.path.join(WORK, "counter"),
            start_new_session=True,
        )
        try:
            status = proc.wait(timeout=WALL_SECONDS)
        except subprocess.TimeoutExpired:
            status = "timeout"
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
    kill_user()
    with open(out_path, "rb") as f:
        data = f.read(OUTPUT_BYTES)
    shutil.rmtree(tmp, ignore_errors=True)
    return parse_output(data, len(requests)), {
        "batch": k,
        "status": status,
        "seconds": round(time.time() - started, 2),
    }


def main():
    os.makedirs(LOGS, exist_ok=True)
    try:
        with open(MANIFEST) as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        manifest = None
    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("files"), list)
        or not isinstance(manifest.get("dirs"), list)
    ):
        lost("the manifest of /app/counter is missing or unreadable")
    with open(os.path.join(TESTS, "private", "requests.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(line) for line in f]
    printed = {}
    runs = []
    why = manifest.get("refused") or stage_counter(
        manifest, os.path.join(WORK, "counter")
    )
    if why is None:
        uid, gid = account()
        os.chmod(WORK, 0o711)
        for root, dirs, files in os.walk(os.path.join(WORK, "counter")):
            os.chown(root, uid, gid)
            for name in files:
                os.chown(os.path.join(root, name), uid, gid)
        os.makedirs(os.path.join(WORK, "run"), mode=0o711, exist_ok=True)
        for k in range(0, len(rows), BATCH):
            chunk = rows[k : k + BATCH]
            got, info = run_batch(k // BATCH, [r["request"] for r in chunk], uid, gid)
            runs.append(info)
            for r, p in zip(chunk, got):
                printed[r["id"]] = p
    gold = {}
    with open(os.path.join(TESTS, "private", "gold.jsonl")) as f:
        for line in f:
            g = json.loads(line)
            gold[g["id"]] = g["gold"]
    reward, metrics = aggregate(rows, printed, gold)
    metrics.update(
        batches=runs, no_counter=why, manifest_changes=manifest.get("changes", [])[:50]
    )
    with open(os.path.join(LOGS, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=1)
    with open(os.path.join(LOGS, "reward.txt"), "w") as f:
        f.write(f"{reward:.6f}\n")
    print(
        json.dumps(
            {"reward": metrics["reward"], "kinds": metrics["kinds"], "no_counter": why}
        )
    )


if __name__ == "__main__":
    main()
