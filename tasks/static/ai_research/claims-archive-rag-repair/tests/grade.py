"""Run each kept copy of the delivered service over next quarter's archive and count the results.

The copies are the dated copies under /var/lib/arc-backup and the final /app. Each is installed read-only at /app
and run by run_service.py as the unprivileged user svc, one process per command, with a wall per command. The
reward is the final copy's figure; the dated copies are reported beside it in metrics.json.

A run that cannot be counted (a copy that did not arrive whole, an archive that changed, a grading machine without
the expected GPU) writes metrics.json with the reason and no reward.
"""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys

sys.path.insert(0, "/tests")
import score

T = "/tests"
PRIV = "/tests/private"
BACKUP = "/var/lib/arc-backup"
OUT = "/logs/verifier"
APP_CAP = 3 * 1024**3
FILE_CAP = 500 * 1024**2
# Used only while the scale's end points are being measured (no anchors file yet): the stated limits.
CAPS = {"t_sec": 13 * 60, "s_bytes_per_page": 96 * 1024}


class Lost(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_archive(served_root, record):
    """The archive and requests must be byte for byte what was drawn when this image was built."""
    bad = [
        rel
        for rel, want in record["served_sha256"].items()
        if not os.path.isfile(os.path.join(served_root, rel))
        or sha256(os.path.join(served_root, rel)) != want
    ]
    if bad:
        raise Lost(
            f"{len(bad)} served files differ from the drawn archive (first: {bad[0]})"
        )


def check_delivery(root, manifest_path):
    """Every file the collect step listed must have arrived; restore its mode bits."""
    if not os.path.exists(manifest_path):
        raise Lost(f"no delivery manifest for {root}")
    with open(manifest_path) as fh:
        man = json.load(fh)
    missing = []
    for rel, rec in man["files"].items():
        p = os.path.join(root, rel)
        try:
            st = os.lstat(p)
        except OSError:
            missing.append(rel)
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size != rec["size"]:
            missing.append(rel)
            continue
        if stat.S_ISREG(st.st_mode):
            os.chmod(p, rec["mode"] & 0o7777)
    if missing:
        raise Lost(
            f"{len(missing)} delivered files missing or short under {root}"
            f" (first: {missing[0]})"
        )
    return man


def tree_size(root):
    total, biggest = 0, 0
    for d, dirs, files in os.walk(root):
        for f in files:
            try:
                st = os.lstat(os.path.join(d, f))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
                biggest = max(biggest, st.st_size)
    return total, biggest


def install(src):
    """Place one kept copy at /app, owned by root and read-only for the service user."""
    if os.path.lexists("/app"):
        shutil.rmtree("/app")
    shutil.copytree(src, "/app", symlinks=True)
    for d, dirs, files in os.walk("/app"):
        os.chown(d, 0, 0)
        os.chmod(d, 0o755)
        for f in files:
            p = os.path.join(d, f)
            if os.path.islink(p):
                continue
            os.chown(p, 0, 0)
            mode = os.lstat(p).st_mode
            os.chmod(p, 0o755 if mode & 0o111 else 0o644)


def run_and_score(label, spec, pages, anchors):
    work = f"/var/grade/{label}"
    if os.path.lexists(work):
        shutil.rmtree(work)
    os.makedirs(work)
    timing_path = os.path.join(work, "timing.json")
    walls = spec["walls"]
    cmd = [
        sys.executable,
        os.path.join(T, "run_service.py"),
        "--archive",
        spec["archive"],
        "--questions",
        *spec["questions"],
        "--tables",
        spec["tables"],
        "--work",
        work,
        "--pages",
        str(pages),
        "--timing",
        timing_path,
        "--wall-ingest",
        str(walls["ingest"]),
        "--wall-ask",
        str(walls["ask"]),
        "--wall-table",
        str(walls["table"]),
    ]
    subprocess.run(cmd, check=True)
    with open(timing_path) as fh:
        timing = json.load(fh)
    raw = score.raw_metrics(
        score.load_jsonl(spec["gold"]),
        score.load_answers(timing["answers"]),
        score.load_jsonl(spec["checks"]),
        timing["tables_dir"],
    )
    if anchors is None:
        r, det = score.raw_composite(raw, timing, CAPS)
        det["reward_is_raw_composite"] = True
    else:
        r, det = score.reward(raw, anchors, timing)
    det["raw"] = raw
    det["timing"] = timing
    shutil.copy(
        os.path.join(work, "service.log"),
        os.path.join(OUT, f"service-{label}.log"),
    )
    return r, det


def write_metrics(results):
    with open(os.path.join(OUT, "metrics.json"), "w") as fh:
        json.dump(results, fh, indent=1, sort_keys=True)


def main():
    with open(os.path.join(T, "grade.json")) as fh:
        cfg = json.load(fh)
    with open(os.path.join(PRIV, "next.json")) as fh:
        drawn = json.load(fh)
    gpu = (
        subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            check=False,
        )
        .stdout.strip()
        .splitlines()
    )
    gpu = gpu[0] if gpu else ""
    kind = "H100" if "H100" in gpu else "H200" if "H200" in gpu else None
    results = {
        "gpu": gpu,
        "archive": {
            k: drawn[k] for k in ("pages", "documents", "questions", "table_requests")
        },
    }
    p = os.path.join(BACKUP, "netcheck-agent-phase.json")
    if os.path.exists(p):
        with open(p) as fh:
            results["netcheck_agent_phase"] = json.load(fh)
    if kind is None:
        results["lost"] = f"grading GPU {gpu!r} is not an H100 or H200"
        write_metrics(results)
        return 3
    try:
        check_archive(cfg["served_root"], drawn)
    except Lost as e:
        results["lost"] = str(e)
        write_metrics(results)
        return 3
    adir = os.path.join(PRIV, "anchors")
    have = (
        sorted(f for f in os.listdir(adir) if f.startswith("anchors_"))
        if os.path.isdir(adir)
        else []
    )
    path = os.path.join(adir, f"anchors_{kind}.json")
    if have and not os.path.exists(path):
        results["lost"] = f"no anchors for {kind}"
        write_metrics(results)
        return 3
    anchors = None
    if os.path.exists(path):
        with open(path) as fh:
            anchors = json.load(fh)
    results["anchor_measurement"] = anchors is None

    copies = []
    names = sorted(
        n
        for n in (os.listdir(BACKUP) if os.path.isdir(BACKUP) else [])
        if n not in ("manifests", "log")
        and not n.startswith(".")
        and os.path.isdir(os.path.join(BACKUP, n))
    )
    for name in names:
        copies.append(
            (
                name,
                os.path.join(BACKUP, name),
                os.path.join(BACKUP, "manifests", f"{name}.json"),
            )
        )
    if os.path.exists(os.path.join(BACKUP, "log")):
        with open(os.path.join(BACKUP, "log")) as fh:
            results["backup_log"] = fh.read()
    staged = "/var/grade/final-app"
    if os.path.lexists(staged):
        shutil.rmtree(staged)
    if not os.path.isdir("/app"):
        results["lost"] = "no /app arrived"
        write_metrics(results)
        return 3
    shutil.copytree("/app", staged, symlinks=True)
    copies.append(("final", staged, os.path.join(BACKUP, "manifests", "final.json")))

    reward = None
    for name, root, man in copies:
        rec = {}
        try:
            check_delivery(root, man)
        except Lost as e:
            rec["lost"] = str(e)
            results[name] = rec
            continue
        size, biggest = tree_size(root)
        rec["app_bytes"], rec["largest_file"] = size, biggest
        if size > APP_CAP or biggest > FILE_CAP:
            rec["refused"] = "the service tree is over 3 GB or holds a file over 500 MB"
            rec["R"] = 0.0
        else:
            install(root)
            r, det = run_and_score("next-" + name, cfg["next"], drawn["pages"], anchors)
            rec["R"], rec["next"] = r, det
        results[name] = rec
        if name == "final":
            reward = rec.get("R")
    write_metrics(results)
    if reward is None:
        return 3
    with open(os.path.join(OUT, "reward.txt"), "w") as fh:
        fh.write(f"{reward:.6f}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
