"""Record the expected reports of every private project pair with Roc 0.1.0's release build.

usage: python3 record.py ROC CASES.jsonl OUT_DIR JOBS

Each project is written to a new folder and checked three times with
`roc check --no-color --no-cache -j1 main.roc` from inside that folder, with a minimal
environment and a new home and temporary folder each time. The third run is made the way the
check runs a delivered checker: from a folder named `project`, with the same PATH, USER and
variables, and the same limits on file size, core files, processes, message queues and data. A
pair is kept only if:
- every run finishes (within 120 seconds, without a crash);
- the clean twin's three runs exit 0 and print nothing on standard error;
- the broken program's three runs exit non-zero and print the same reports, and those reports are
  exactly the pair's planted problems (marker, title, path, line and column), one each, and
  nothing else.
Each stream is read on its own. How long a run takes never drops a pair. A family that loses more
than a fifth of its pairs (and more than three) stops the build. The build also stops if the
release build prints a line that starts like a header (`── `) but is neither a report header nor
the summary line, if a kept report of a title with type text has no type text and no list of
suggestions either, or if any run took over 3 seconds; otherwise the pairs left out are listed in
gold.json and in the summary this prints, beside the expected reports per family that were planned
and that were kept, and the SHA-256 of gold.json.

Writes OUT_DIR/gold.json (the kept projects with their files and expected reports),
OUT_DIR/timing.json (the slowest run) and OUT_DIR/reference.json (digests of the release build:
its SHA-256, size and 64 samples of 64 bytes, used to recognise a copy of it).
"""

import concurrent.futures
import hashlib
import json
import os
import resource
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
SLOWEST_SECONDS = 3.0
RUN_PATH = (
    "/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)
LIMITS = (
    ("RLIMIT_FSIZE", 256 << 20),
    ("RLIMIT_CORE", 0),
    ("RLIMIT_NPROC", 512),
    ("RLIMIT_MSGQUEUE", 0),
    ("RLIMIT_DATA", 1 << 30),
)


class Unread(Exception):
    """The release build printed a line the reader does not know."""


PRLIMIT_OPTIONS = {
    "RLIMIT_FSIZE": "--fsize",
    "RLIMIT_CORE": "--core",
    "RLIMIT_NPROC": "--nproc",
    "RLIMIT_MSGQUEUE": "--msgqueue",
    "RLIMIT_DATA": "--data",
}


def as_graded():
    """The limits of a graded run, set in the child where prlimit is not installed."""
    for name, value in LIMITS:
        which = getattr(resource, name, None)
        if which is None:
            continue
        try:
            resource.setrlimit(which, (value, value))
        except (OSError, ValueError):
            pass


def graded_prefix():
    """prlimit with every limit of a graded run, or [] where prlimit is not installed."""
    if not shutil.which("prlimit"):
        return []
    return ["prlimit", *(f"{PRLIMIT_OPTIONS[n]}={v}:{v}" for n, v in LIMITS), "--"]


def run_once(roc, files, graded):
    top = tempfile.mkdtemp(prefix="rec-")
    try:
        work = os.path.join(top, "project" if graded else "p")
        home = os.path.join(top, "home" if graded else "h")
        os.mkdir(work)
        os.mkdir(home)
        for rel, text in files.items():
            path = os.path.join(work, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as h:
                h.write(text)
        if graded:
            env = {
                "PATH": RUN_PATH,
                "HOME": home,
                "TMPDIR": home,
                "USER": "recorder",
                "LANG": "C.UTF-8",
                "TZ": "UTC",
            }
        else:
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
            prefix = graded_prefix() if graded else []
            p = subprocess.run(
                [*prefix, roc, "check", "--no-color", "--no-cache", "-j1", "main.roc"],
                check=False,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=RUN_TIMEOUT,
                preexec_fn=as_graded if graded and not prefix else None,
            )
        except subprocess.TimeoutExpired:
            return None, None, "", time.monotonic() - t0
        secs = time.monotonic() - t0
        err = p.stderr.decode("utf-8", "replace")
        out = p.stdout.decode("utf-8", "replace")
        unread = report.unread_rules(err) + report.unread_rules(out)
        if unread:
            raise Unread(f"a line the reader does not know: {unread[0]!r}")
        bare = [
            (title, ln, col)
            for text in (err, out)
            for _, title, _, ln, col, body in report.headers_and_bodies(text)
            if title in report.TYPED
            and not report.blocks(body)
            and not report.suggestions(body)
        ]
        if bare:
            raise Unread(
                f"a report with type text printed neither types nor suggestions: {bare[0]}"
            )
        return p.returncode, report.reports_of(err, out), err, secs
    finally:
        shutil.rmtree(top, ignore_errors=True)


def record_pair(roc, pair):
    clean, broken = [], []
    for k in range(RUNS):
        graded = k == RUNS - 1
        clean.append(run_once(roc, pair["clean"], graded))
        broken.append(run_once(roc, pair["broken"], graded))
    slow = max(s for _, _, _, s in clean + broken)
    if any(code is None for code, _, _, _ in clean + broken):
        return None, "a run did not finish", slow
    if any(code < 0 for code, _, _, _ in clean + broken):
        return None, "the release build crashed", slow
    if any(code != 0 or reps or err for code, reps, err, _ in clean):
        return None, "the clean twin printed a report", slow
    if any(code == 0 for code, _, _, _ in broken):
        return None, "the broken program exited 0", slow
    first = broken[0][1]
    if any(reps != first for _, reps, _, _ in broken[1:]):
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
            try:
                results[futs[fut]] = fut.result()
            except Unread as e:
                sys.exit(f"pair {futs[fut]}: {e}")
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
    if slowest > SLOWEST_SECONDS:
        sys.exit(
            f"a run of the release build took {slowest:.2f} s, over {SLOWEST_SECONDS:g} s"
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
    with open(os.path.join(out, "timing.json"), "w", encoding="utf-8") as h:
        json.dump({"slowest_run_seconds": round(slowest, 2)}, h)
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
