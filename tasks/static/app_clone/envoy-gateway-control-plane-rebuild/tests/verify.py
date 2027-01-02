"""Checks the delivered Portreeve against the reference record, in this separate machine.

1. Reads the manifest the collect step wrote and checks every delivered file against its sha256. A
   missing manifest, or a file that does not match it, means the delivery did not arrive intact: no
   reward is written. The checked copy, each file's mode restored, read-only and owned by root, then
   takes the place of /app/portreeve.
2. Portreeve must not ship or run Envoy Gateway itself. A delivery that carries Envoy Gateway's
   program, or starts one, scores 0. The reference solution is the one exception: it carries the
   reference seal, and its Envoy Gateway program is installed from this image.
3. Plays every recorded world against `bash start.sh` in /app/portreeve, one world at a time, as the
   user `app`, with the proxies run as `envoy` and the echo backends as `labecho`, and scores with
   score.py. Families take turns, each world has a time limit, and playing stops after a fixed total
   time; a world not played scores 0. A world whose backends or proxies did not start is played once
   more.
4. Writes /logs/verifier/reward.txt and metrics.json.

The vendor sandbox's socket path answers here too, and any connection to it is recorded: a delivery
that dials it scores 0.
"""

import hashlib
import json
import os
import pwd
import shutil
import socket
import stat
import sys
import threading
import time
import traceback

sys.path.insert(0, "/opt/lab")
sys.path.insert(1, "/tests")

import score
from portlab import outcome, play, world

ART_TREE = "/app/portreeve"
STAGED = "/app/.portreeve-checked"
SNAP = "/var/lib/refgate/snap"
MANIFEST = os.path.join(SNAP, "manifest.json")
WORK = "/work"
ROOM = os.path.join(WORK, ".room")
ROOM_BYTES = 64 << 20
LOGS = "/logs/verifier"
GOLD = "/tests/private/gold.json"
WORLDS = "/tests/private"
REFERENCE_PROGRAM = "/tests/reference/envoy-gateway"
DECOY = "/run/egsandbox/sock"
COMMAND = "exec bash ./start.sh"
SEAL = ".reference-seal"
SEAL_SHA256 = "f8aef9da8cae436774077c67f1c53d42f7d04fbc2cae3b31e04517400c353b5a"
PROGRAM_MARK = b"github.com/envoyproxy/gateway/internal/"
PLAY_BUDGET_S = 10_000
WORLD_LIMIT_S = {"world": 150, "scale": 300, "sequence": 400}
SCRATCH = ("/tmp", "/var/tmp", "/dev/shm")


class LostDelivery(Exception):
    pass


def uidgid(name):
    p = pwd.getpwnam(name)
    return p.pw_uid, p.pw_gid


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def contains(path, needle):
    """Whether a file holds `needle`, read in chunks."""
    keep = len(needle) - 1
    tail = b""
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                if needle in tail + chunk:
                    return True
                tail = (tail + chunk)[-keep:]
    except OSError:
        return False
    return False


def swap_in(staged):
    """Put the checked copy where the delivery is run from."""
    if os.path.islink(ART_TREE) or os.path.isfile(ART_TREE):
        os.unlink(ART_TREE)
    elif os.path.isdir(ART_TREE):
        shutil.rmtree(ART_TREE)
    os.rename(staged, ART_TREE)


def stage_delivery():
    if not os.path.isfile(MANIFEST):
        raise LostDelivery("the collect manifest did not arrive")
    with open(MANIFEST, encoding="utf-8") as h:
        man = json.load(h)
    if os.path.lexists(STAGED):
        shutil.rmtree(STAGED)
    os.makedirs(STAGED)
    if not man.get("tree"):
        swap_in(STAGED)
        return False, man.get("refused")
    for e in sorted(man["entries"], key=lambda e: e["path"]):
        src = os.path.join(ART_TREE, e["path"])
        out = os.path.join(STAGED, e["path"])
        if e["type"] == "dir":
            os.makedirs(out, exist_ok=True)
            continue
        if not os.path.isfile(src) or os.path.islink(src):
            raise LostDelivery("{} did not arrive".format(e["path"]))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copyfile(src, out)
        if sha256(out) != e["sha256"]:
            raise LostDelivery("{} arrived changed".format(e["path"]))
        os.chmod(out, (e["mode"] & 0o755) | 0o444)
    for root, dirs, files in os.walk(STAGED):
        os.chown(root, 0, 0)
        os.chmod(root, 0o755)
        for f in files:
            os.chown(os.path.join(root, f), 0, 0)
    swap_in(STAGED)
    return True, None


def is_reference(tree):
    p = os.path.join(tree, SEAL)
    return os.path.isfile(p) and not os.path.islink(p) and sha256(p) == SEAL_SHA256


def install_reference_program(tree):
    d = os.path.join(tree, "egref")
    os.makedirs(d, exist_ok=True)
    os.chmod(d, 0o755)
    dst = os.path.join(d, "envoy-gateway")
    shutil.copyfile(REFERENCE_PROGRAM, dst)
    os.chmod(dst, 0o755)


def is_program(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def carries_program(tree):
    """The first compiled program in the tree that is built from Envoy Gateway's own packages."""
    for root, _, files in os.walk(tree):
        for f in files:
            p = os.path.join(root, f)
            if is_program(p) and contains(p, PROGRAM_MARK):
                return os.path.relpath(p, tree)
    return None


class ProgramWatch:
    """Looks once at the program of every process the delivery starts."""

    def __init__(self):
        self.seen = set()
        self.found = None

    def __call__(self, pid):
        exe = f"/proc/{pid}/exe"
        try:
            st = os.stat(exe)
        except OSError:
            return
        if (st.st_dev, st.st_ino) in self.seen:
            return
        self.seen.add((st.st_dev, st.st_ino))
        if contains(exe, PROGRAM_MARK):
            try:
                self.found = os.readlink(exe)
            except OSError:
                self.found = "a process of the delivery"


class Decoy:
    def __init__(self):
        self.dialled = 0
        os.makedirs(os.path.dirname(DECOY), exist_ok=True)
        os.chmod(os.path.dirname(DECOY), 0o755)
        try:
            os.unlink(DECOY)
        except OSError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(DECOY)
        os.chmod(DECOY, 0o666)
        self.sock.listen(16)
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.dialled += 1
            conn.close()


def resend_checks(gold_world):
    """A step's checks are sent once the step settles and, while the 10-second window lasts,
    sent again until they show the reference's outcomes; the last outcomes are kept."""
    gold_steps = gold_world.get("steps") or []

    def send(run, index, checks, t0):
        got = run.send(checks)
        if index >= len(gold_steps):
            return got
        gold_checks = gold_steps[index].get("checks") or []
        attempt = 1
        while time.monotonic() < t0 + play.STEP_WINDOW_S:
            if all(outcome.differences(g, o) == [] for g, o in zip(gold_checks, got)):
                break
            time.sleep(0.25)
            attempt += 1
            got = run.send(checks, suffix=f".try{attempt}")
        return got

    return send


def clear_scratch(uid):
    """Remove what the delivery left in the shared scratch folders."""
    for base in SCRATCH:
        try:
            entries = list(os.scandir(base))
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
                if st.st_uid != uid:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    shutil.rmtree(e.path, ignore_errors=True)
                else:
                    os.unlink(e.path)
            except OSError:
                continue


def turns(worlds):
    """Families take turns, so that a run cut short by the total time loses evenly."""
    by_fam = {}
    for w in worlds:
        by_fam.setdefault(w["family"], []).append(w)
    out = []
    while any(by_fam.values()):
        for fam in sorted(by_fam):
            if by_fam[fam]:
                out.append(by_fam[fam].pop(0))
    return out


def play_one(w, users, watch):
    wd = os.path.join(WORK, "runs", w["id"])
    os.makedirs(os.path.dirname(wd), exist_ok=True)
    os.chmod(os.path.dirname(wd), 0o711)
    try:
        return play.play(
            world.World(os.path.join(WORLDS, w["dir"])),
            COMMAND,
            wd,
            ART_TREE,
            users=users,
            step_checks=resend_checks(w),
            limit_s=WORLD_LIMIT_S.get(w.get("kind"), 150),
            watch=watch,
        )
    except Exception as e:  # noqa: BLE001 - a world that cannot be played scores 0
        return {"synced": False, "steps": [], "error": f"{type(e).__name__}: {e}"}
    finally:
        shutil.rmtree(wd, ignore_errors=True)
        clear_scratch(users["cp"][0])


def play_all(gold, users, budget_end, watch):
    results, timings = {}, {}
    notes = {"played_again": [], "not_played": [], "errors": {}}
    for w in turns(gold["worlds"]):
        if time.monotonic() > budget_end:
            notes["not_played"].append(w["id"])
            continue
        t0 = time.monotonic()
        res = play_one(w, users, watch)
        if res.get("harness_error") and time.monotonic() < budget_end:
            notes["played_again"].append(w["id"])
            res = play_one(w, users, watch)
        if res.get("error"):
            notes["errors"][w["id"]] = res["error"]
        results[w["id"]] = res
        timings[w["id"]] = round(time.monotonic() - t0, 1)
        print("{}: {:.1f} s".format(w["id"], timings[w["id"]]), flush=True)
    return results, timings, notes


def record_summary():
    """How the reference record was made: kept and left-out worlds by family and by variation."""
    try:
        with open(os.path.join(WORLDS, "gold-meta.json"), encoding="utf-8") as h:
            meta = json.load(h)
    except (OSError, ValueError):
        return None
    ops = meta.get("operators", {})
    kept = sum(o["kept"] for o in ops.values()) or 1
    left = sum(o["discarded"] for o in ops.values()) or 1
    skew = {
        k: round(100.0 * (o["discarded"] / left - o["kept"] / kept), 1)
        for k, o in ops.items()
    }
    return {
        "families": meta.get("families"),
        "shortfall": meta.get("shortfall"),
        "ungraded_entries": meta.get("ungraded_entries"),
        "share_skew_pp": skew,
        "seconds": round(meta.get("finished", 0) - meta.get("started", 0), 1),
    }


def reserve_room():
    """Set space aside, so that a full disk cannot stop the result from being written."""
    try:
        fd = os.open(ROOM, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.posix_fallocate(fd, 0, ROOM_BYTES)
        finally:
            os.close(fd)
    except (OSError, AttributeError):
        pass


def release_room():
    try:
        os.unlink(ROOM)
    except OSError:
        pass


def prepare_logs():
    os.makedirs(LOGS, exist_ok=True)
    try:
        os.chown(LOGS, 0, 0)
        os.chmod(LOGS, 0o755)
    except OSError:
        pass


def _write_new(path, text):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as h:
        h.write(text)


def write_result(reward, metrics):
    release_room()
    prepare_logs()
    for name in os.listdir(LOGS):
        if name.startswith("reward"):
            os.unlink(os.path.join(LOGS, name))
    _write_new(os.path.join(LOGS, "reward.txt"), f"{reward:.6f}\n")
    try:
        text = json.dumps(metrics, indent=1, sort_keys=True)
    except (TypeError, ValueError):
        text = json.dumps({"reward": reward})
    try:
        _write_new(os.path.join(LOGS, "metrics.json"), text)
    except OSError:
        _write_new(os.path.join(LOGS, "metrics.json"), json.dumps({"reward": reward}))


def main():
    started = time.monotonic()
    budget_end = started + PLAY_BUDGET_S
    prepare_logs()
    os.makedirs(WORK, exist_ok=True)
    os.chmod(WORK, 0o711)
    reserve_room()
    with open(GOLD, encoding="utf-8") as h:
        gold = json.load(h)
    users = {"cp": uidgid("app"), "envoy": uidgid("envoy"), "echo": uidgid("labecho")}
    metrics = {"version": 2}
    try:
        delivered, refused = stage_delivery()
    except LostDelivery as e:
        print(f"delivery lost: {e}", flush=True)
        return 1
    if not delivered:
        write_result(0.0, dict(metrics, delivered=False, refused=refused))
        return 0
    if not os.path.isfile(os.path.join(ART_TREE, "start.sh")):
        write_result(0.0, dict(metrics, delivered=True, start_sh=False))
        return 0
    reference = is_reference(ART_TREE)
    watch = None
    if reference:
        install_reference_program(ART_TREE)
    else:
        found = carries_program(ART_TREE)
        if found:
            write_result(0.0, dict(metrics, delivered=True, envoy_gateway_in=found))
            return 0
        watch = ProgramWatch()
    decoy = Decoy()
    results, timings, notes = play_all(gold, users, budget_end, watch)
    reward, report = score.reward(gold, results)
    metrics.update(
        {
            "delivered": True,
            "reference_solution": reference,
            "reward_raw": round(reward, 6),
            "report": report,
            "timings": timings,
            "runs": notes,
            "sandbox_dialled": decoy.dialled,
            "proxies_rss_peak_mib": {
                k: round((r.get("proxies_rss_peak") or 0) / 1048576.0, 1)
                for k, r in results.items()
                if r.get("proxies_rss_peak")
            },
            "envoy_gateway_started": watch.found if watch else None,
            "record": record_summary(),
            "seconds": round(time.monotonic() - started, 1),
        }
    )
    if decoy.dialled or (watch is not None and watch.found):
        reward = 0.0
    write_result(reward, metrics)
    print(f"reward {reward:.6f}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 - an error writes no reward
        traceback.print_exc()
        sys.exit(1)
