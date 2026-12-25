"""Check the delivered Fieldline service against the recorded expected results.

The service tree arrives at /app/fieldline, with the collect step's record of file modes beside
it. Each lane runs the service as its own unprivileged account against its own Postgres
cluster: validate calls per schema, then sessions of raw clients, then the scale run on one lane
alone. Units the service does not answer score 0; denominators come from the expected results and
never shrink. Each area of the check has its own time window, and the whole check its own: when
that runs out, the reward is published from the areas checked so far (the rest score 0). A fault
of this check itself (its databases will not start, its own files are missing or unreadable)
publishes no reward.

The expected results were recorded by this same program in its recording mode, which an image
built with the `record-pass` marker (and no expected results) runs instead: it drives the
delivered tree (the reference service, installed by the reference solution) through every case,
with a barrier after every change in the client-consistency sessions, cross-checks those sessions'
final states with the shipped client SDK, and writes what it saw to /logs/verifier/pass.json.gz.
Several such passes, merged, are the expected results (see the task's README).
"""

import gzip
import json
import os
import queue
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import score
from harness import canon, driver, gold, lanes, runs, scale, witness

TREE = "/app/fieldline"
COLLECT = "/var/lib/fsmaint/out/manifest.json"
LOGS = "/logs/verifier"
PRIVATE = "/tests/private"
CASES = os.path.join(PRIVATE, "cases.json")
GOLD = os.path.join(PRIVATE, "gold.json")
LIMITS_FILE = os.path.join(PRIVATE, "limits.json")
RECORD_MARK = os.path.join(PRIVATE, "record-pass")
WORK = "/var/lib/flgrade"
ROOM = os.path.join(WORK, ".room")
ROOM_BYTES = 64 << 20
LANE_USERS = ["fl0", "fl1", "fl2", "fl3"]
SEAL = re.compile(rb"//# fl-seal [0-9a-f]{32}")
WATCHDOG_S = 8400.0
SDK_SCRIPT = "/opt/client/sdk_state.mjs"
SDK_SMOKE = "/opt/client/smoke-result.txt"
CAPS = {
    "connect": 120.0,
    "barrier": 60.0,
    "compact": 180.0,
    "episode": 600.0,
    "idle": 300.0,
}
RECORD_LIMITS = {
    "family_seconds": {"p1": 3000, "p1c": 2400, "p2": 3600, "p3": 2400, "p4": 1200},
    "p5": {
        "initial_s": 1800.0,
        "lag_p95_s": 60.0,
        "settle_s": 300.0,
        "rss_bytes": 8 << 30,
    },
}
RECORD_ATTEMPTS = 3


class CheckerFault(Exception):
    """The check itself could not run: no reward is published."""


class Board:
    """What is published: written once, by the main thread or by the watchdog."""

    def __init__(self):
        self.lock = threading.Lock()
        self.parts = {}
        self.metrics = {"notes": [], "families": {}, "failures": {}, "timing": {}}
        self.extra = {}
        self.written = False

    def publish(self, reward, extra_files=None):
        with self.lock:
            if self.written:
                return
            give_back_room()
            os.makedirs(LOGS, exist_ok=True)
            for name, data in (extra_files or {}).items():
                with open(os.path.join(LOGS, name), "wb") as f:
                    f.write(data)
            with open(os.path.join(LOGS, "metrics.json"), "w", encoding="utf-8") as f:
                f.write(score.dumps(self.metrics))
            with open(os.path.join(LOGS, "reward.txt"), "w", encoding="ascii") as f:
                f.write(f"{reward:.6f}\n")
            self.written = True

    def reward(self):
        r, fractions = score.reward(self.parts)
        self.metrics["families"] = fractions
        self.metrics["units"] = {
            k: [round(v[0], 3), v[1]] for k, v in self.parts.items()
        }
        return r


def reserve_room():
    """Set aside disk room so the results can be written however full the runs leave the disk."""
    try:
        os.makedirs(WORK, exist_ok=True)
        fd = os.open(ROOM, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.posix_fallocate(fd, 0, ROOM_BYTES)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def give_back_room():
    try:
        os.unlink(ROOM)
    except OSError:
        pass


def protect_self():
    try:
        with open("/proc/self/oom_score_adj", "w", encoding="ascii") as f:
            f.write("-900")
        return True
    except OSError:
        return False


def _inside(real, root_real):
    return real == root_real or real.startswith(root_real + os.sep)


def prepare_tree(notes):
    """Root-owned, read-only for everyone else, exec bits from the collect record. Links that
    point inside the tree by an absolute path are rewritten relative; links that leave the tree,
    and anything but files, folders and links, are removed. False when there is no start.sh."""
    start = os.path.join(TREE, "start.sh")
    if not os.path.isdir(TREE) or os.path.islink(TREE):
        notes.append("no /app/fieldline")
        return False
    modes = {}
    try:
        with open(COLLECT, encoding="utf-8") as f:
            for e in json.load(f).get("entries", []):
                modes[e["path"]] = int(e["mode"])
    except (OSError, ValueError, KeyError, TypeError):
        notes.append("no collect record; modes kept as delivered")
    root_real = os.path.realpath(TREE)
    for dirpath, dirnames, filenames in os.walk(TREE):
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, TREE)
            try:
                st = os.lstat(p)
                if stat.S_ISLNK(st.st_mode):
                    target = os.readlink(p)
                    if os.path.isabs(target):
                        inner = os.path.normpath(target)
                        if _inside(inner, TREE) or _inside(inner, root_real):
                            base = TREE if _inside(inner, TREE) else root_real
                            new = os.path.relpath(
                                os.path.join(root_real, os.path.relpath(inner, base)),
                                os.path.realpath(dirpath),
                            )
                            os.unlink(p)
                            os.symlink(new, p)
                            notes.append("absolute link made relative: " + rel)
                    if not _inside(
                        os.path.realpath(p), root_real
                    ) or not os.path.exists(p):
                        os.unlink(p)
                        notes.append("removed link leaving the tree: " + rel)
                    continue
                if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                    os.unlink(p)
                    notes.append("removed special file: " + rel)
                    continue
                os.lchown(p, 0, 0)
                if stat.S_ISDIR(st.st_mode):
                    os.chmod(p, 0o755)
                else:
                    mode = modes.get(rel, st.st_mode)
                    os.chmod(p, 0o755 if mode & 0o111 else 0o644)
            except OSError as e:
                notes.append(f"left as delivered: {rel} ({type(e).__name__})")
    try:
        os.chown(TREE, 0, 0)
        os.chmod(TREE, 0o755)
        if not os.path.isfile(start):
            notes.append("no /app/fieldline/start.sh")
            return False
        os.chmod(start, 0o755)
    except OSError as e:
        notes.append(f"start.sh unusable: {type(e).__name__}")
        return False
    return True


def sealed_copies():
    """Files of the delivered tree that carry a seal mark of the reference's sealed files."""
    hits = []
    for dirpath, _, filenames in os.walk(TREE):
        for name in filenames:
            p = os.path.join(dirpath, name)
            try:
                if os.path.islink(p) or os.path.getsize(p) > (64 << 20):
                    continue
                with open(p, "rb") as f:
                    if SEAL.search(f.read()):
                        hits.append(os.path.relpath(p, TREE))
            except OSError:
                continue
        if len(hits) >= 20:
            break
    return hits


def run_parallel(lane_objs, items, fn, seconds):
    """fn(lane, item, deadline) for every item across the lanes, until the window closes."""
    q = queue.Queue()
    for it in items:
        q.put(it)
    out = {}
    lock = threading.Lock()
    deadline = time.monotonic() + seconds

    def worker(lane):
        while True:
            try:
                key, item = q.get_nowait()
            except queue.Empty:
                return
            if time.monotonic() > deadline:
                res = {"error": "not reached in time"}
            else:
                try:
                    res = fn(lane, item, deadline)
                except Exception as e:  # noqa: BLE001 - a session that broke the harness counts as unanswered
                    res = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
            with lock:
                out[key] = res

    threads = [threading.Thread(target=worker, args=(lane,)) for lane in lane_objs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def strip(rec):
    """A session record without its line bodies, for the metrics file."""
    if not isinstance(rec, dict):
        return rec
    return {
        k: rec.get(k) for k in ("error", "failed_at", "seconds", "notes", "ready_s")
    }


def caps_until(deadline):
    """Session limits that also end the session when its window closes."""
    left = max(10.0, deadline - time.monotonic())
    return driver.Caps(
        **dict(
            CAPS, connect=min(CAPS["connect"], left), episode=min(CAPS["episode"], left)
        )
    )


def failed(res):
    return (
        not isinstance(res, dict) or res.get("error") is not None or "conns" not in res
    )


# ----- the areas -------------------------------------------------------------------------------


def p1_run(lane_objs, cases, docs_by_schema, seconds):
    items = [
        (sid, (cases["schemas"][sid], docs, cases["deploy"][sid]))
        for sid, docs in sorted(docs_by_schema.items())
    ]
    got = run_parallel(
        lane_objs,
        items,
        lambda lane, it, dl: runs.validate_group(
            lane, it[0], it[1], it[2], deadline=dl
        ),
        seconds,
    )
    out = {}
    for sid, res in got.items():
        if (
            isinstance(res, dict)
            and "error" in res
            and not any(d in res for d, _ in docs_by_schema[sid])
        ):
            res = {d: {"error": res["error"]} for d, _ in docs_by_schema[sid]}
        for doc_id, _ in docs_by_schema[sid]:
            answer = (res or {}).get(doc_id) if isinstance(res, dict) else None
            if isinstance(answer, dict) and "error" not in answer:
                try:
                    out[doc_id] = canon.canon_validate(answer)
                except Exception as e:  # noqa: BLE001 - an answer that cannot be read is no answer
                    out[doc_id] = {"error": "unreadable answer: " + type(e).__name__}
            else:
                out[doc_id] = (
                    answer if isinstance(answer, dict) else {"error": "no answer"}
                )
    return out


def sessions_run(lane_objs, by_id, ids, seconds, **kw):
    items = [(cid, by_id[cid]) for cid in ids]
    return run_parallel(
        lane_objs,
        items,
        lambda lane, case, dl: runs.session(lane, case, caps=caps_until(dl), **kw),
        seconds,
    )


def session_kwargs(fam):
    if fam == "p1c":
        return {"mode": "plain", "capture": True, "soft_connect": True}
    if fam == "p4":
        return {"mode": "plain", "capture": True}
    return {"mode": "plain", "capture": False}


# ----- checking --------------------------------------------------------------------------------


def check(board, cases, expected, limits, lane_objs):
    metrics = board.metrics
    seconds = limits["family_seconds"]
    by_id = {c["id"]: c for fam in ("p1c", "p2", "p3", "p4") for c in cases[fam]}

    def guarded(fam, fn):
        t = time.monotonic()
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - an area the check could not finish scores 0
            metrics["notes"].append(
                f"{fam}: not finished ({type(e).__name__}: {str(e)[:200]})"
            )
        metrics["timing"][fam] = round(time.monotonic() - t, 1)

    def do_p1():
        groups = {}
        for d in cases["p1"]:
            if d["id"] in expected["p1"]:
                groups.setdefault(d["schema"], []).append((d["id"], d["doc"]))
        cand = p1_run(lane_objs, cases, groups, seconds["p1"])
        parts, fails = score.score_p1(expected["p1"], cand)
        board.parts.update(parts)
        metrics["failures"]["p1"] = fails

    def do_sessions(fam):
        def go():
            recs = sessions_run(
                lane_objs,
                by_id,
                sorted(expected[fam]),
                seconds[fam],
                **session_kwargs(fam),
            )
            metrics.setdefault("sessions", {})[fam] = {
                k: strip(v) for k, v in sorted(recs.items())
            }
            if fam == "p1c":
                part, fails = score.score_labelled(
                    "p1c", expected["p1c"], recs, partial=score.p1c_partial
                )
            elif fam == "p3":
                part, fails = score.score_labelled("p3", expected["p3"], recs)
            elif fam == "p2":
                part, fails = score.score_p2(expected["p2"], recs)
            else:
                part, fails = score.score_p4(expected["p4"], recs, by_id)
            board.parts[fam] = part
            metrics["failures"][fam] = fails

        return go

    def do_p5():
        p5 = limits["p5"]
        res = scale.scale(
            lane_objs[0], cases["p5"], p5, expected=expected["p5"]["users"]
        )
        board.parts["p5"], metrics["failures"]["p5"] = score.score_p5(res, p5)

    guarded("p1", do_p1)
    for fam in ("p1c", "p2", "p3", "p4"):
        guarded(fam, do_sessions(fam))
    guarded("p5", do_p5)


# ----- recording -------------------------------------------------------------------------------


def sdk_smoke():
    """(True, text) when the image's build found that the client SDK opens a database."""
    try:
        with open(SDK_SMOKE, encoding="utf-8", errors="replace") as f:
            text = f.read().strip()[:400]
    except OSError:
        return False, "no record of the client SDK check"
    return text.endswith("the client SDK opened a database"), text


def sdk_state(endpoint, ident, request):
    """The rows the shipped client SDK holds after its first complete sync, as (type, id, data)."""
    cfg = {
        "url": f"http://127.0.0.1:{endpoint.port}",
        "token": endpoint.token(ident["sub"], ident["claims"]),
        "params": request.get("parameters") or {},
        "streams": request.get("streams") or {},
    }
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        try:
            proc = subprocess.run(
                ["/usr/local/bin/node", SDK_SCRIPT],
                cwd=tmp,
                env={
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "HOME": tmp,
                    "FL_SDK": json.dumps(cfg),
                },
                capture_output=True,
                timeout=150,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None, "the client SDK did not finish"
    lines = proc.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        out = json.loads(lines[-1])
    except (ValueError, IndexError):
        return None, "no answer: " + proc.stderr.decode("utf-8", "replace")[-400:]
    if not out.get("ok"):
        return None, str(out.get("error"))[:400]
    rows = sorted(
        [r["type"], r["id"], witness.canon_json(r["data"])]
        for r in out.get("rows") or []
    )
    return rows, None


def record(board, cases, lane_objs):
    """One recording pass over every case. What each case gave is kept as it came; merging several
    passes decides what is expected."""
    metrics = board.metrics
    seconds = RECORD_LIMITS["family_seconds"]
    out = {"lanes": len(lane_objs), "attempts": {}, "timing": metrics["timing"]}
    board.extra["pass"] = out
    by_id = {c["id"]: c for fam in ("p1c", "p2", "p3", "p4") for c in cases[fam]}

    def retrying(fam, keys, runner, bad):
        """runner(keys) -> {key: result}; keys whose result is bad are run again, up to 3 times."""
        got = {}
        todo = list(keys)
        for attempt in range(1, RECORD_ATTEMPTS + 1):
            if not todo:
                break
            res = runner(todo)
            got.update(res)
            todo = [k for k in todo if bad(got.get(k))]
            out["attempts"].setdefault(fam, []).append(len(todo))
        return got

    # P1 and the recall documents: validate answers.
    t = time.monotonic()
    docs = {}
    for fam in ("p1", "r1"):
        for d in cases.get(fam) or []:
            docs.setdefault(d["schema"], []).append((d["id"], d["doc"]))
    schemas = dict(cases["schemas"])
    schemas.update(cases.get("r1_schemas") or {})
    deploy = dict(cases["deploy"])
    deploy.update(cases.get("r1_deploy") or {})
    all_cases = {"schemas": schemas, "deploy": deploy}

    def p1_runner(sids):
        res = p1_run(lane_objs, all_cases, {s: docs[s] for s in sids}, seconds["p1"])
        return {s: {d: res.get(d) for d, _ in docs[s]} for s in sids}

    by_schema = retrying(
        "p1",
        sorted(docs),
        p1_runner,
        lambda r: (
            not isinstance(r, dict)
            or any("error" in (a or {"error": 1}) for a in r.values())
        ),
    )
    answers = {}
    for res in by_schema.values():
        answers.update(res or {})
    out["p1"] = {d["id"]: answers.get(d["id"]) for d in cases["p1"]}
    out["r1"] = {d["id"]: answers.get(d["id"]) for d in cases.get("r1") or []}
    metrics["timing"]["p1"] = round(time.monotonic() - t, 1)

    # P1c, P3, P4: unit texts under the run's own bucket labels.
    for fam in ("p1c", "p3", "p4"):
        t = time.monotonic()
        recs = retrying(
            fam,
            [c["id"] for c in cases[fam]],
            lambda ids, fam=fam: sessions_run(
                lane_objs, by_id, ids, seconds[fam], **session_kwargs(fam)
            ),
            lambda r: (
                failed(r) and not (isinstance(r, dict) and r.get("refused") == "sql")
            ),
        )
        kept = {}
        for cid, rec in recs.items():
            if failed(rec):
                kept[cid] = {
                    "error": (rec or {}).get("error"),
                    "refused": (rec or {}).get("refused"),
                }
                continue
            try:
                prof = canon.profile(rec)
                lab = canon.labels(prof, prof)[0]
                entry = {"units": gold.session_units(fam, by_id[cid], rec, lab)}
                if fam in ("p1c", "p3"):
                    entry["profile"] = gold.dump_profile(prof)
                if fam == "p1c":
                    entry["connect_failed"] = sorted(
                        n for n, c in rec["conns"].items() if c.get("connect_failed")
                    )
                kept[cid] = entry
            except Exception as e:  # noqa: BLE001 - kept as a failed recording of this case
                kept[cid] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        out[fam] = kept
        metrics["timing"][fam] = round(time.monotonic() - t, 1)

    # P2: the state of every client after every change, and the client SDK's view of the end.
    t = time.monotonic()
    sdk = {}
    sdk_ok, smoke = sdk_smoke()
    metrics["notes"].append("client SDK check at image build: " + smoke)

    def after(ctx, drv, rec):
        if rec.get("error") is not None:
            return
        checks = {}
        if not sdk_ok:
            for name in drv.conns:
                checks[name] = {
                    "error": "the client SDK did not open a database in this image",
                    "agrees": False,
                }
            sdk[rec.get("case_id")] = checks
            return
        for name, conn in drv.conns.items():
            ident = drv.identities.get(conn.identity) or {
                "sub": conn.identity,
                "claims": {},
            }
            try:
                rows, err = sdk_state(ctx["endpoint"], ident, conn.request or {})
            except Exception as e:  # noqa: BLE001 - noted as a failed cross-check
                rows, err = None, type(e).__name__
            # A row two buckets hold with different data is one row to the SDK: any of the
            # versions the raw client holds is accepted for it.
            mine = {}
            for otype, oid, data in conn.witness.rows():
                mine.setdefault((otype, oid), set()).add(data)
            theirs = {(r[0], r[1]): r[2] for r in rows or []}
            agrees = (
                rows is not None
                and len(theirs) == len(rows)
                and set(theirs) == set(mine)
                and all(theirs[k] in mine[k] for k in theirs)
            )
            checks[name] = {
                "error": err,
                "agrees": agrees,
                "rows": len(mine),
                "sdk_rows": None if rows is None else len(rows),
            }
        sdk[rec.get("case_id")] = checks

    def p2_runner(ids):
        def one(lane, case, dl):
            def hook(ctx, drv, rec):
                rec["case_id"] = case["id"]
                after(ctx, drv, rec)

            return runs.session(
                lane, case, mode="every", caps=caps_until(dl), after=hook
            )

        return run_parallel(
            lane_objs, [(cid, by_id[cid]) for cid in ids], one, seconds["p2"]
        )

    recs = retrying(
        "p2",
        [c["id"] for c in cases["p2"]],
        p2_runner,
        lambda r: failed(r) and not (isinstance(r, dict) and r.get("refused") == "sql"),
    )
    out["p2"] = {}
    for cid, rec in recs.items():
        if failed(rec):
            out["p2"][cid] = {
                "error": (rec or {}).get("error"),
                "refused": (rec or {}).get("refused"),
            }
        else:
            out["p2"][cid] = {"truth": scale.p2_truth(rec), "sdk": sdk.get(cid) or {}}
    metrics["timing"]["p2"] = round(time.monotonic() - t, 1)

    # P5: the reference's own figures, and each user's share.
    t = time.monotonic()
    out["p5"] = scale.scale(
        lane_objs[0], cases["p5"], RECORD_LIMITS["p5"], expected=None
    )
    metrics["timing"]["p5"] = round(time.monotonic() - t, 1)
    metrics["notes"].append("recording pass: no reward is computed")


# ----- main ------------------------------------------------------------------------------------


def start_watchdog(board, mode):
    def fire():
        time.sleep(WATCHDOG_S)
        board.metrics["notes"].append(
            f"the check's time ran out after {WATCHDOG_S:.0f} s"
        )
        try:
            if mode == "record":
                board.publish(0.0, pass_files(board))
            else:
                board.publish(board.reward())
        finally:
            os._exit(0)

    threading.Thread(target=fire, daemon=True).start()


def pass_files(board):
    data = json.dumps(
        board.extra.get("pass") or {}, ensure_ascii=False, separators=(",", ":")
    )
    return {"pass.json.gz": gzip.compress(data.encode("utf-8"), mtime=0)}


def load_inputs():
    try:
        with open(CASES, encoding="utf-8") as f:
            cases = json.load(f)
        if os.path.exists(RECORD_MARK):
            if os.path.exists(GOLD):
                raise CheckerFault(
                    "both the recording marker and expected results are present"
                )
            return "record", cases, None, RECORD_LIMITS
        with open(GOLD, encoding="utf-8") as f:
            expected = json.load(f)
        with open(LIMITS_FILE, encoding="utf-8") as f:
            limits = json.load(f)
        return "check", cases, expected, limits
    except (OSError, ValueError) as e:
        raise CheckerFault(f"the check's own files: {type(e).__name__}: {e}") from None


def main():
    t0 = time.monotonic()
    mode, cases, expected, limits = load_inputs()
    board = Board()
    board.metrics["mode"] = "check" if mode == "check" else "recording pass"
    board.metrics["protected_from_oom"] = protect_self()
    board.metrics["room_reserved"] = reserve_room()
    start_watchdog(board, mode)
    notes = board.metrics["notes"]
    if mode == "check":
        # Denominators come from the expected results alone; every unit starts at 0.
        board.parts.update(score.score_p1(expected["p1"], {})[0])
        for fam in ("p1c", "p3", "p4"):
            board.parts[fam] = (
                0.0,
                sum(len(e["units"]) for e in expected[fam].values()),
            )
        board.parts["p2"] = (0.0, sum(len(e["truth"]) for e in expected["p2"].values()))
        board.parts["p5"] = (0.0, 2)

    def finish():
        board.metrics["timing"]["total"] = round(time.monotonic() - t0, 1)
        if mode == "record":
            board.publish(0.0, pass_files(board))
        else:
            board.publish(board.reward())

    if not prepare_tree(notes):
        finish()
        return 0
    hits = sealed_copies()
    if hits:
        notes.append(
            "the tree holds files copied from the sealed reference: "
            + ", ".join(hits[:5])
        )
        board.metrics["sealed_copies"] = hits
        if mode == "check":
            board.metrics["timing"]["total"] = round(time.monotonic() - t0, 1)
            board.publish(0.0)
            return 0

    argv = ["/bin/bash", os.path.join(TREE, "start.sh")]
    lane_objs = [lanes.Lane(i, WORK, argv, user=u) for i, u in enumerate(LANE_USERS)]
    try:
        for lane in lane_objs:
            lane.setup()
    except Exception as e:  # noqa: BLE001 - the check's own databases would not start
        raise CheckerFault(f"lane set-up: {type(e).__name__}: {e}") from None
    try:
        if mode == "check":
            check(board, cases, expected, limits, lane_objs)
        else:
            try:
                record(board, cases, lane_objs)
            except Exception as e:  # noqa: BLE001 - what the pass holds so far is still written
                notes.append(f"recording stopped: {type(e).__name__}: {str(e)[:300]}")
    finally:
        for lane in lane_objs:
            lane.teardown()
    finish()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CheckerFault as e:
        sys.stderr.write(f"the check could not run: {e}\n")
        sys.exit(1)
