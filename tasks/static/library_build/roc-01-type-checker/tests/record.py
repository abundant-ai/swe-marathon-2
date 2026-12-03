"""Record the expected reports of every private project pair with Roc 0.1.0's release build.

usage: python3 record.py ROC CASES.jsonl OUT_DIR JOBS

Each project is written to a new folder and checked three times with
`roc check --no-color --no-cache -j1 main.roc`, from inside that folder, with a minimal
environment and a new home and temporary folder each time. A pair is kept only if:
- every run finishes (within 120 seconds, without a crash);
- the clean twin's three runs exit 0 and print no report;
- the broken program's three runs print the same reports, and those reports are exactly the
  pair's planted problems (marker, title, path, line and column), one each, and nothing else.
How long a run takes never drops a pair. A family that loses more than a fifth of its pairs (and
more than three) stops the build; otherwise the pairs left out are listed in gold.json and in
the summary this prints, beside the expected reports per family that were planned and that were
kept, and the SHA-256 of gold.json.

Writes OUT_DIR/gold.json (the kept projects with their files and expected reports) and
OUT_DIR/reference.json (digests of the release build: its SHA-256, size and 64 samples of 64
bytes, used to recognise a copy of it).
"""

import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from roccheck import report

RUNS = 3
RUN_TIMEOUT = 120
FAMILY_FLOOR = 0.2


def run_once(roc, files):
    top = tempfile.mkdtemp(prefix="rec-")
    try:
        work = os.path.join(top, "p")
        home = os.path.join(top, "h")
        os.mkdir(work)
        os.mkdir(home)
        for rel, text in files.items():
            path = os.path.join(work, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as h:
                h.write(text)
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": home,
            "TMPDIR": home,
            "XDG_CACHE_HOME": home,
            "LANG": "C.UTF-8",
            "TZ": "UTC",
        }
        t0 = time.monotonic()
        try:
            p = subprocess.run(
                [roc, "check", "--no-color", "--no-cache", "-j1", "main.roc"],
                check=False,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=RUN_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return None, None, time.monotonic() - t0
        secs = time.monotonic() - t0
        text = (
            p.stderr.decode("utf-8", "replace")
            + "\n"
            + p.stdout.decode("utf-8", "replace")
        )
        return p.returncode, report.reports(text), secs
    finally:
        shutil.rmtree(top, ignore_errors=True)


def record_pair(roc, pair):
    clean, broken = [], []
    for _ in range(RUNS):
        clean.append(run_once(roc, pair["clean"]))
        broken.append(run_once(roc, pair["broken"]))
    slow = max(s for _, _, s in clean + broken)
    if any(code is None for code, _, _ in clean + broken):
        return None, "a run did not finish", slow
    if any(code < 0 for code, _, _ in clean + broken):
        return None, "the release build crashed", slow
    if any(code != 0 or reps for code, reps, _ in clean):
        return None, "the clean twin printed a report", slow
    first = broken[0][1]
    if any(reps != first for _, reps, _ in broken[1:]):
        return None, "the broken program's runs differ", slow
    want = Counter(
        (e["marker"], e["title"], e["path"], e["line"], e["col"]) for e in pair["edits"]
    )
    got = Counter(tuple(r["key"]) for r in first)
    if want != got:
        return None, "the reports are not exactly the planted problems", slow
    return first, "", slow


def sample_reference(roc):
    """64 samples of 64 bytes spread over the middle half of the build, each with at least 48
    distinct byte values, so that no sample is padding or a table any other program could hold."""
    with open(roc, "rb") as h:
        data = h.read()
    n = len(data)
    step = (n // 2) // 64
    chunks = []
    for i in range(64):
        off = n // 4 + i * step
        end = min(off + step, n - 64)
        while off < end and len(set(data[off : off + 64])) < 48:
            off += 61
        if off < end:
            chunks.append(data[off : off + 64].hex())
    if len(chunks) < 32:
        sys.exit("the release build has too few distinctive samples")
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": n, "chunks": chunks}


def main():
    roc, cases_path, out, jobs = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
    with open(cases_path, encoding="utf-8") as h:
        pairs = [json.loads(line) for line in h if line.strip()]
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = {ex.submit(record_pair, roc, p): p["pair"] for p in pairs}
        for fut in concurrent.futures.as_completed(futs):
            results[futs[fut]] = fut.result()
    projects, dropped = [], {}
    per_family = Counter()
    lost = Counter()
    planned = Counter()
    slowest = 0.0
    for p in pairs:
        reps, why, secs = results[p["pair"]]
        slowest = max(slowest, secs)
        per_family[p["family"]] += 1
        planned[p["family"]] += len(p["edits"])
        if reps is None:
            dropped[p["pair"]] = why
            lost[p["family"]] += 1
            continue
        projects.append(
            {
                "id": p["pair"] + "/broken",
                "family": p["family"],
                "files": p["broken"],
                "expected": reps,
            }
        )
        projects.append(
            {
                "id": p["pair"] + "/clean",
                "family": p["family"],
                "files": p["clean"],
                "expected": [],
            }
        )
    for f, n in per_family.items():
        if lost[f] > max(3, FAMILY_FLOOR * n):
            sys.exit(
                f"family {f}: {lost[f]} of {n} pairs could not be recorded: {sorted(dropped.items())[:5]}"
            )
    expected = Counter()
    for pr in projects:
        expected[pr["family"]] += len(pr["expected"])
    gold = {
        "projects": projects,
        "expected_per_family": dict(sorted(expected.items())),
        "planned_per_family": dict(sorted(planned.items())),
        "dropped": dropped,
    }
    os.makedirs(out, exist_ok=True)
    data = json.dumps(gold, sort_keys=True).encode("utf-8")
    with open(os.path.join(out, "gold.json"), "wb") as h:
        h.write(data)
    with open(os.path.join(out, "reference.json"), "w", encoding="utf-8") as h:
        json.dump(sample_reference(roc), h, sort_keys=True)
    print(
        json.dumps(
            {
                "pairs": len(pairs),
                "dropped": dropped,
                "expected": gold["expected_per_family"],
                "planned": gold["planned_per_family"],
                "as_planned": gold["expected_per_family"] == gold["planned_per_family"],
                "slowest_run_seconds": round(slowest, 2),
                "gold_sha256": hashlib.sha256(data).hexdigest(),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
