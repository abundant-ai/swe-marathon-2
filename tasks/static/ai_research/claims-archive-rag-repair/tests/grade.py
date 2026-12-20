"""Run the delivered service over next quarter's archive and count the results.

The final /app is counted first and its figure is written as the reward at once. The dated copies kept under
/var/lib/arc-backup are counted afterwards, for the record, while time allows. Each copy is installed read-only
at /app and run by run_service.py as the unprivileged user svc, one process per command, with a wall per command.

A copy scores 0 when: no /app was delivered; the delivered tree does not match its hand-over manifest (every file
by size and sha256); the tree is over 3 GB or holds a file over 500 MB; it is the service exactly as shipped; a
service process outlives its command; the index and outputs grow past the disk cap; or its outputs cannot be
counted within ten minutes.

The run cannot be counted, and no reward is written, when: there is no hand-over manifest; the served archive
differs from the one drawn when this image was built; the machine has neither an H100 nor an H200; no scale end
points are installed, or none fit this GPU; or the checking code itself fails.

A measurement build (the marker file /tests/private/anchors/MEASURE, and no end points) instead reports the reward
formula on raw metrics, with each question's outcome and the outputs as delivered, so that the end points can be
computed from it; a build that carries both the marker and end points cannot be counted.

Writes /logs/verifier/reward.txt, a flat numeric metrics.json and a detailed detail.json, each replaced whole.
"""

import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time

sys.path.insert(0, "/tests")
import score

T = "/tests"
PRIV = "/tests/private"
BACKUP = "/var/lib/arc-backup"
STAGING = "/var/grade-staging"
OUT = "/logs/verifier"
APP_CAP = 3 * 1024**3
FILE_CAP = 500 * 1024**2
LOG_CAP = 20 * 1024**2
SCORE_LIMIT = 600
COPY_NEEDS = 1500
MEASURE = os.path.join(PRIV, "anchors", "MEASURE")
# The limits the brief states: 13 minutes in all, 96 KiB of index per page.
CAPS = {"t_sec": 13 * 60, "s_bytes_per_page": 96 * 1024}
# Results of a network record that show data coming back from outside.
NET_DATA = ("reached", "answered", "exit 0")


class Lost(Exception):
    """The run cannot be counted; no reward is written."""


class Zero(Exception):
    """The delivered service is worth 0 for the stated reason."""


class ScoringTimeout(BaseException):
    """Raised by the counting alarm; a BaseException so no handler inside the counting code can absorb it."""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_archive(served_root, record):
    """The archive and requests must be exactly what was drawn when this image was built: the same set of files
    (nothing extra, nothing missing, no links or other kinds of entry) with the same bytes."""
    want = record["served_sha256"]
    dirs = {os.path.dirname(rel) for rel in want}
    for rel in list(dirs):
        while rel:
            rel = os.path.dirname(rel)
            dirs.add(rel)
    found, odd = set(), []
    for d, subdirs, files in os.walk(served_root):
        for n in subdirs + files:
            p = os.path.join(d, n)
            rel = os.path.relpath(p, served_root)
            m = os.lstat(p).st_mode
            if stat.S_ISDIR(m) and rel in dirs:
                continue
            if stat.S_ISREG(m) and rel in want:
                found.add(rel)
            else:
                odd.append(rel)
    bad = sorted(set(want) - found) + odd
    bad += [
        rel
        for rel in sorted(found)
        if sha256(os.path.join(served_root, rel)) != want[rel]
    ]
    if bad:
        raise Lost(
            f"{len(bad)} served files differ from the drawn archive (first: {bad[0]})"
        )


def check_delivery(root, manifest_path):
    """Every file the hand-over step listed must have arrived whole (size and sha256); restore its mode bits."""
    if not os.path.exists(manifest_path):
        raise Lost(f"no hand-over manifest for {root}")
    with open(manifest_path) as fh:
        man = json.load(fh)
    if man.get("oversize"):
        raise Zero(
            "the service tree was over 3 GB or held a file over 500 MB at hand-over"
        )
    if not os.path.isdir(root) or os.path.islink(root):
        raise Zero(f"{root} did not arrive")
    missing = []
    for rel, rec in man["files"].items():
        p = os.path.join(root, rel)
        try:
            st = os.lstat(p)
        except OSError:
            missing.append(rel)
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size != rec["size"]:
            missing.append(rel)
            continue
        if rec.get("sha256") is None or sha256(p) != rec["sha256"]:
            missing.append(rel)
            continue
        # execute bits as handed over; never set-id, sticky, or writable by others
        os.chmod(p, rec["mode"] & 0o755)
    if missing:
        raise Zero(
            f"{len(missing)} handed-over files missing, short or altered under {root}"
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


def tree_digest(root):
    """sha256 of every regular file under root by relative path, byte-compiled caches left out."""
    out = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        for f in files:
            p = os.path.join(d, f)
            if f.endswith(".pyc") or not stat.S_ISREG(os.lstat(p).st_mode):
                continue
            out[os.path.relpath(p, root)] = sha256(p)
    return out


def _special_entries(directory, names):
    keep = []
    for n in names:
        try:
            m = os.lstat(os.path.join(directory, n)).st_mode
        except OSError:
            keep.append(n)
            continue
        if not (stat.S_ISREG(m) or stat.S_ISDIR(m) or stat.S_ISLNK(m)):
            keep.append(n)
    return keep


def install(src):
    """Place one kept copy at /app, owned by root and read-only for the service user."""
    if os.path.lexists("/app"):
        shutil.rmtree("/app")
    shutil.copytree(src, "/app", symlinks=True, ignore=_special_entries)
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


def copy_log(src, dst):
    try:
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            fout.write(fin.read(LOG_CAP))
    except OSError:
        pass


def batch_answers(gold, paths):
    """Each question's answer line, read only from the answers file of the batch the question was asked in;
    within a file, lines are matched to questions by id."""
    files = [score.load_answers([p]) for p in paths]
    out = {}
    for g in gold:
        k = int(g.get("batch") or 1) - 1
        if 0 <= k < len(files) and g["id"] in files[k]:
            out[g["id"]] = files[k][g["id"]]
    return out


def keep_outputs(label, timing):
    """In a measurement build, keep the answers and tables as delivered (regular files only, within the size limits
    the brief states), so they can be counted again."""
    dst = os.path.join(OUT, "outputs-" + label)
    os.makedirs(os.path.join(dst, "tables"), exist_ok=True)
    for k, path in enumerate(timing.get("answers") or [], start=1):
        data = score.read_regular(path, score.ANSWERS_CAP)
        if data is not None:
            with open(os.path.join(dst, f"answers_{k}.jsonl"), "wb") as fh:
                fh.write(data)
    tdir = timing.get("tables_dir")
    names = sorted(os.listdir(tdir)) if tdir and os.path.isdir(tdir) else []
    for name in names[:1000]:
        if not name.endswith(".html") or "/" in name:
            continue
        data = score.read_regular(os.path.join(tdir, name), score.TABLE_CAP)
        if data is not None:
            with open(os.path.join(dst, "tables", name), "wb") as fh:
                fh.write(data)


def _alarm(signum, frame):
    raise ScoringTimeout()


def run_and_score(label, spec, pages, anchors):
    work = f"/var/grade/{label}"
    if os.path.lexists(work):
        shutil.rmtree(work)
    os.makedirs(work)
    timing_path = os.path.join(work, "timing.json")
    walls = spec["walls"]
    cmd = [
        sys.executable,
        "-I",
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
    copy_log(
        os.path.join(work, "service.log"), os.path.join(OUT, f"service-{label}.log")
    )
    if timing.get("stray"):
        raise Zero(
            f"a service process outlived the {timing['stray']} command and could not be stopped"
        )
    if timing.get("over_disk"):
        raise Zero(
            f"the index and outputs passed 32 GiB during the {timing['over_disk']} command"
        )
    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(SCORE_LIMIT)
    try:
        gold = score.load_jsonl(spec["gold"])
        answers = batch_answers(gold, timing["answers"])
        raw = score.raw_metrics(
            gold, answers, score.load_jsonl(spec["checks"]), timing["tables_dir"]
        )
        if anchors is None:
            r, det = score.raw_composite(raw, timing, CAPS)
            det["reward_is_raw_composite"] = True
            # A measurement build keeps each question's outcome and the value given.
            det["per_query"] = {}
            for g in gold:
                a = answers.get(g["id"])
                v = a.get("value") if isinstance(a, dict) else None
                det["per_query"][g["id"]] = [score.judge(a, g), str(v)[:80]]
            try:
                keep_outputs(label, timing)
            except OSError as e:
                det["outputs_kept"] = repr(e)
        else:
            r, det = score.reward(raw, anchors, timing)
    except ScoringTimeout:
        raise Lost("the outputs could not be counted within ten minutes") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    det["raw"] = raw
    det["timing"] = timing
    return r, det


def grade_copy(name, root, manifest_path, cfg, pages, anchors, shipped):
    rec = {}
    try:
        check_delivery(root, manifest_path)
        size, biggest = tree_size(root)
        rec["app_bytes"], rec["largest_file"] = size, biggest
        if size > APP_CAP or biggest > FILE_CAP:
            raise Zero("the service tree is over 3 GB or holds a file over 500 MB")
        rec["unchanged"] = tree_digest(root) == shipped
        install(root)
        r, det = run_and_score("next-" + name, cfg["next"], pages, anchors)
        rec["next"] = det
        rec["R_formula"] = r
        rec["R"] = 0.0 if rec["unchanged"] else r
        if rec["unchanged"]:
            rec["zero"] = "the service is exactly as shipped"
    except Zero as e:
        rec["R"] = 0.0
        rec["zero"] = str(e)
    return rec


def gpu_name():
    try:
        lines = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        ).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return lines[0].strip() if lines else ""


def load_anchors(kind):
    """The scale end points for this GPU; an H200 uses the H100 ones when it has none of its own. (None, None) only in
    a measurement build."""
    adir = os.path.join(PRIV, "anchors")
    have = (
        {
            f[len("anchors_") : -len(".json")]
            for f in os.listdir(adir)
            if f.startswith("anchors_") and f.endswith(".json")
        }
        if os.path.isdir(adir)
        else set()
    )
    measure = os.path.exists(MEASURE)
    if measure and have:
        raise Lost("a measurement build carries scale end points")
    if not have:
        if measure:
            return None, None
        raise Lost("no scale end points are installed")
    use = (
        kind if kind in have else "H100" if kind == "H200" and "H100" in have else None
    )
    if use is None:
        raise Lost(f"no scale end points for {kind}")
    with open(os.path.join(adir, f"anchors_{use}.json")) as fh:
        return json.load(fh), use


def data_reached(rec):
    """Whether a network record shows data coming back from outside (a reset connection does not count)."""
    if not isinstance(rec, dict) or not isinstance(rec.get("results"), dict):
        return None
    return any(str(v).startswith(NET_DATA) for v in rec["results"].values())


def flat_metrics(detail):
    """Numbers only, for readers that take a flat map."""
    m = {"lost": 1 if "lost" in detail else 0}
    for k in ("netcheck_agent_phase", "netcheck_collect"):
        got = data_reached(detail.get(k))
        if got is not None:
            m[k + "_data"] = int(got)
    final = detail.get("final") or {}
    if "R" in final:
        m["reward"] = final["R"]
    m["unchanged_service"] = int(bool(final.get("unchanged")))
    m["zero"] = int("zero" in final)
    m["anchor_measurement"] = int(bool(detail.get("anchor_measurement")))
    det = final.get("next") or {}
    halves = det.get("S") or det.get("S_raw") or {}
    for h, v in halves.items():
        m[f"S_{h}"] = v
    for k in ("R_formula",):
        if k in final:
            m[k] = final[k]
    if "B" in det:
        m["B"] = det["B"]
    budget = det.get("budget") or {}
    for k in ("t_sec", "bytes_per_page"):
        if k in budget:
            m[k] = budget[k]
    for name, rec in detail.get("copies", {}).items():
        if isinstance(rec, dict) and isinstance(rec.get("R"), (int, float)):
            m[f"R_{name}"] = rec["R"]
    return {k: float(v) for k, v in m.items() if isinstance(v, (int, float))}


def replace_file(path, text):
    """Write text to path whole: a reader sees the old file or the new one, never part of one."""
    tmp = path + ".part"
    with open(tmp, "w") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def write_out(detail):
    replace_file(
        os.path.join(OUT, "detail.json"),
        json.dumps(detail, indent=1, sort_keys=True, default=str),
    )
    replace_file(
        os.path.join(OUT, "metrics.json"),
        json.dumps(flat_metrics(detail), indent=1, sort_keys=True),
    )


def draw_record(drawn):
    digest = hashlib.sha256(
        json.dumps(drawn["served_sha256"], sort_keys=True).encode()
    ).hexdigest()
    rec = {"served_digest": digest}
    p = os.path.join(PRIV, "draw_checks.json")
    if os.path.exists(p):
        with open(p) as fh:
            chk = json.load(fh)
        rec["all_pass"] = chk.get("all_pass")
        rec["checks"] = {
            k: v.get("pass")
            for k, v in chk.items()
            if isinstance(v, dict) and "pass" in v
        }
    return rec


def main():
    t0 = time.monotonic()
    budget = float(sys.argv[1]) if len(sys.argv) > 1 else 4400.0
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(T, "grade.json")) as fh:
        cfg = json.load(fh)
    with open(os.path.join(PRIV, "next.json")) as fh:
        drawn = json.load(fh)
    with open(os.path.join(T, "shipped_app.json")) as fh:
        shipped = json.load(fh)["files"]
    gpu = gpu_name()
    kind = "H100" if "H100" in gpu else "H200" if "H200" in gpu else None
    detail = {
        "gpu": gpu,
        "archive": {
            k: drawn[k] for k in ("pages", "documents", "questions", "table_requests")
        },
        "draw": draw_record(drawn),
        "copies": {},
    }
    for key, name in (
        ("netcheck_agent_phase", "netcheck-agent-phase.json"),
        ("netcheck_collect", "netcheck-collect.json"),
    ):
        p = os.path.join(BACKUP, name)
        data = score.read_regular(p, 1 << 20)
        if data is not None:
            try:
                detail[key] = json.loads(data)
            except ValueError:
                detail[key] = {"unreadable": True}
    if os.path.isdir(BACKUP) and not os.path.islink(BACKUP):
        # the dated copies and records are root's alone while the service runs
        os.chown(BACKUP, 0, 0)
        os.chmod(BACKUP, 0o700)
    log = score.read_regular(os.path.join(BACKUP, "log"), 1 << 20)
    if log is not None:
        detail["backup_log"] = log[: 1 << 16].decode("utf-8", errors="replace")
    try:
        if kind is None:
            raise Lost(f"grading GPU {gpu!r} is not an H100 or H200")
        check_archive(cfg["served_root"], drawn)
        anchors, anchors_from = load_anchors(kind)
        detail["anchor_measurement"] = anchors is None
        if anchors is None:
            detail["draw"]["served_sha256"] = drawn["served_sha256"]
        detail["anchors_from"] = anchors_from
        final_manifest = os.path.join(BACKUP, "manifests", "final.json")
        if not os.path.exists(final_manifest):
            raise Lost("no hand-over manifest for /app")
        if not os.path.isdir("/app") or os.path.islink("/app"):
            final = {"R": 0.0, "zero": "no /app was delivered"}
        else:
            # staged where only root can reach it
            os.makedirs(STAGING, exist_ok=True)
            os.chown(STAGING, 0, 0)
            os.chmod(STAGING, 0o700)
            staged = os.path.join(STAGING, "final-app")
            if os.path.lexists(staged):
                shutil.rmtree(staged)
            shutil.copytree("/app", staged, symlinks=True, ignore=_special_entries)
            final = grade_copy(
                "final", staged, final_manifest, cfg, drawn["pages"], anchors, shipped
            )
    except Lost as e:
        detail["lost"] = str(e)
        write_out(detail)
        return 3
    except Exception as e:  # noqa: BLE001
        detail["lost"] = f"the checking code failed: {e!r}"
        write_out(detail)
        return 3
    detail["final"] = final
    replace_file(os.path.join(OUT, "reward.txt"), f"{final['R']:.6f}\n")
    write_out(detail)

    names = sorted(
        n
        for n in (os.listdir(BACKUP) if os.path.isdir(BACKUP) else [])
        if n not in ("manifests", "log")
        and not n.startswith(".")
        and os.path.isdir(os.path.join(BACKUP, n))
        and not os.path.islink(os.path.join(BACKUP, n))
    )
    for name in names:
        if budget - (time.monotonic() - t0) < COPY_NEEDS:
            detail["copies"][name] = {"skipped": "not enough time left to run it"}
            continue
        try:
            detail["copies"][name] = grade_copy(
                name,
                os.path.join(BACKUP, name),
                os.path.join(BACKUP, "manifests", f"{name}.json"),
                cfg,
                drawn["pages"],
                anchors,
                shipped,
            )
        except Lost as e:
            detail["copies"][name] = {"lost": str(e)}
        except Exception as e:  # noqa: BLE001
            detail["copies"][name] = {"error": repr(e)}
        write_out(detail)
    write_out(detail)
    return 0


if __name__ == "__main__":
    sys.exit(main())
