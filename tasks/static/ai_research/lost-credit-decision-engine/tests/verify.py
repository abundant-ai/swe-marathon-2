"""Run the delivered decision engine on the private applications and write the reward.

The engine arrives at /app/engine with the manifest the working machine wrote when the session
ended (/var/lib/engine-collect/out/manifest.json). It is checked against that manifest, moved
aside, and copied back to /app/engine root-owned and read-only, with the file modes the manifest
records; it then runs as `/usr/local/bin/python3 /app/engine/decide`, as the user `engine` (see
verifier/runner.py). Its results are scored against the expected results (verifier/scoring.py).

Candidate failures (no engine, a missing `decide`, crashes, hangs, wrong or malformed results)
are results. A failure of the check itself (no manifest, a manifest the working machine could
not finish, an engine that did not arrive as it was listed, missing private data, a process that
could not be started or ended) leaves no reward and exits non-zero.
"""

from __future__ import annotations

import hashlib
import json
import lzma
import os
import shutil
import stat
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier import runner, scoring

LOGS = Path("/logs/verifier")
OUTPUTS = ("reward.txt", "reward.json", "metrics.json", "evaluation-error.txt")
TREE = Path("/app/engine")
MANIFEST = Path("/var/lib/engine-collect/out/manifest.json")
PRIVATE = Path("/tests/private")
WORK = Path("/var/lib/engine-check")
ARRIVED = WORK / "arrived"
RUN_BUDGET = 6000.0
EvaluationError = runner.EvaluationError


def prepare_outputs() -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    os.chown(LOGS, 0, 0)
    os.chmod(LOGS, 0o755)
    for name in OUTPUTS:
        path = LOGS / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()


def write_output(name: str, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(LOGS / name, flags, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def load_private():
    apps, ids = [], []
    with lzma.open(PRIVATE / "applications.jsonl.xz", "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                apps.append(line)
                ids.append(json.loads(line)["application_id"])
    gold = [
        json.loads(x) for x in (PRIVATE / "gold.jsonl").read_text().splitlines() if x
    ]
    tags = [
        json.loads(x) for x in (PRIVATE / "tags.jsonl").read_text().splitlines() if x
    ]
    b = json.loads((PRIVATE / "baseline.json").read_text())["b"]
    if not (len(apps) == len(gold) == len(tags)) or not apps:
        raise EvaluationError("the private set is incomplete")
    for g, i in zip(gold, ids):
        if g["application_id"] != i:
            raise EvaluationError("the private set is out of order")
    return apps, ids, gold, tags, b


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        while chunk := os.read(fd, 1 << 20):
            h.update(chunk)
    finally:
        os.close(fd)
    return h.hexdigest()


def check_arrival(entries: list, tree: Path) -> None:
    """Every entry the manifest lists is here, with the same kind, size, digest or target."""
    for name, kind, size, digest, _mode in entries:
        path = tree / name
        try:
            st = os.lstat(path)
        except OSError as exc:
            raise EvaluationError(f"listed entry did not arrive: {name}") from exc
        if kind == "d" and not stat.S_ISDIR(st.st_mode):
            raise EvaluationError(f"listed directory did not arrive as one: {name}")
        if kind == "l" and (
            not stat.S_ISLNK(st.st_mode) or os.readlink(path) != digest
        ):
            raise EvaluationError(f"listed link did not arrive as listed: {name}")
        if kind == "f" and (
            not stat.S_ISREG(st.st_mode)
            or st.st_size != size
            or sha256_of(path) != digest
        ):
            raise EvaluationError(f"listed file did not arrive as listed: {name}")


def install(entries: list, src: Path, dest_root: Path) -> None:
    """The listed entries of `src`, copied to `dest_root` root-owned: directories 0755, files
    0755 when the manifest records any execute bit and 0644 otherwise, links as they are."""
    dest_root.mkdir(mode=0o755)
    os.chown(dest_root, 0, 0)
    os.chmod(dest_root, 0o755)
    for name, kind, _size, digest, mode in sorted(entries, key=lambda e: e[0]):
        dest = dest_root / name
        if kind == "d":
            dest.mkdir(mode=0o755, exist_ok=True)
            os.chmod(dest, 0o755)
        elif kind == "l":
            os.symlink(digest, dest)
        else:
            fd = os.open(src / name, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as source, open(dest, "wb") as out:
                shutil.copyfileobj(source, out)
            os.chmod(dest, 0o755 if mode & 0o111 else 0o644)


def per_file_value(gold: dict, got) -> float:
    p = scoring.file_parts(gold, got)
    line = p["line"] if p["line"] is not None else p["decision"]
    return 0.1 * p["decision"] + 0.1 * line + 0.3 * p["score"] + 0.5 * p["reasons"]


def main() -> int:
    started = time.time()
    prepare_outputs()
    WORK.mkdir(parents=True, exist_ok=True)
    os.chmod(WORK, 0o700)
    apps, ids, gold, tags, b = load_private()
    if not MANIFEST.is_file():
        raise EvaluationError("the manifest of the delivered engine did not arrive")
    manifest = json.loads(MANIFEST.read_text())
    entries = manifest.get("entries") or []
    state = manifest.get("state")
    delivered = {
        "state": state,
        "reason": manifest.get("reason"),
        "entries": len(entries),
    }
    if state == "error":
        raise EvaluationError(
            f"the working machine could not prepare the engine: {manifest.get('reason')}"
        )
    if not os.access(runner.PYTHON, os.X_OK):
        raise EvaluationError(f"no interpreter at {runner.PYTHON}")
    results: list = [None] * len(apps)
    run_record: dict = {}
    if state == "listed":
        check_arrival(entries, TREE)
        if ARRIVED.exists():
            shutil.rmtree(ARRIVED)
        os.rename(TREE, ARRIVED)
        install(entries, ARRIVED, TREE)
        decide = TREE / "decide"
        if decide.is_file():
            results, run_record = runner.run_all(str(decide), apps, ids, RUN_BUDGET)
        else:
            delivered["reason"] = "no file /app/engine/decide"
    fams = [t["family"] for t in tags]
    scored = scoring.raw_reward(gold, results, fams)
    value = round(min(1.0, scoring.reward(scored["raw"], b)), 6)
    # mean file value in the boundary family per reading code (R01...) the file separates
    by_reading: dict = {}
    for g, r, t in zip(gold, results, tags):
        if t["family"] != "F4":
            continue
        v = per_file_value(g, r)
        for code in t["readings"]:
            n, s = by_reading.get(code, (0, 0.0))
            by_reading[code] = (n + 1, s + v)
    metrics = {
        "reward": value,
        "raw": round(scored["raw"], 6),
        "stub_baseline": b,
        "families": {
            f: {k: (round(v, 6) if isinstance(v, float) else v) for k, v in fv.items()}
            for f, fv in scored["families"].items()
        },
        "weights": scoring.FAMILY_WEIGHTS,
        "delivered": delivered,
        "runs": run_record,
        "results_missing": sum(1 for r in results if r is None),
        "results_malformed": sum(
            1 for r, i in zip(results, ids) if r is not None and not scoring.valid(r, i)
        ),
        "boundary_value_by_reading": {
            k: {"files": n, "mean_value": round(s / n, 4)}
            for k, (n, s) in sorted(by_reading.items())
        },
        "seconds": round(time.time() - started, 1),
    }
    write_output("metrics.json", json.dumps(metrics, indent=1))
    write_output("reward.txt", f"{value}\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - a failure of the check leaves no reward
        try:
            for name in ("reward.txt", "reward.json"):
                path = LOGS / name
                if path.exists() or path.is_symlink():
                    path.unlink()
            write_output(
                "evaluation-error.txt", "".join(traceback.format_exception(exc))[-8000:]
            )
        except OSError:
            pass
        print(f"evaluation error: {exc}", file=sys.stderr)
        sys.exit(1)
