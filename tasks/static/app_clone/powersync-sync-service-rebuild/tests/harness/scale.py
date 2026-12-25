"""The scale run, and the per-step states of a session recorded with a barrier after every change.

The scale run starts the service on a large source, opens every connection of the case at once,
and times the first complete checkpoint holding each user's whole share. It then commits marked
rows at a fixed rate, for a fixed time, and measures, for every (commit, receiving user) pair, the
time from the commit to the first complete checkpoint that holds all of the commit's rows. The
memory of the service's process tree is sampled throughout.
"""

import statistics
import threading
import time

from . import driver, pgadmin

SCALE_BUDGET = 512 << 20


def _request(streams):
    return {
        "include_checksum": True,
        "raw_data": True,
        "client_id": None,
        "parameters": {},
        "streams": streams or {"include_defaults": True, "subscriptions": []},
    }


def scale(lane, case, limits, expected=None):
    """limits: initial_s, lag_p95_s, settle_s. expected: {sub: [objects, digest]} to check against,
    or None to record each user's share once the service is quiet."""
    result = {
        "initial_s": None,
        "initial_matched": 0,
        "users": {},
        "lag_p95_s": None,
        "lag_median_s": None,
        "pairs": 0,
        "rss_max": 0,
        "notes": [],
    }
    users = case["users"]
    load = case["load"]

    def work(ctx):
        svc = ctx["service"]
        started = ctx["started"]
        stop = threading.Event()

        def sample():
            while not stop.is_set():
                try:
                    used = svc.memory_bytes()
                except (OSError, ValueError, KeyError):
                    used = 0
                result["rss_max"] = max(result["rss_max"], used)
                stop.wait(1.0)

        sampler = threading.Thread(target=sample, daemon=True)
        sampler.start()
        try:
            return _run(ctx, started)
        finally:
            stop.set()
            sampler.join(3)

    def _run(ctx, started):
        identities = {
            f"u{i}": {"sub": u["sub"], "claims": u.get("claims") or {}}
            for i, u in enumerate(users)
        }
        left = max(5.0, limits["initial_s"] - (time.monotonic() - started))
        drv = driver.Driver(
            ctx["endpoint"],
            {"identities": identities, "timeline": []},
            caps=driver.Caps(connect=left, barrier=120.0, idle=300.0),
            store_lines=False,
            byte_budget=SCALE_BUDGET,
        )
        drv.pos = 0
        conns = []
        for name in identities:
            conn = driver.Conn(name, name, "client-" + name)
            req = _request(case.get("streams"))
            req["client_id"] = conn.client_id
            conn.request = req
            conn.witness.keep_snapshots = False
            conn.witness.watch_type = load["table"]
            conn.expected = True
            drv.conns[name] = conn
            conns.append(conn)
        failed = {}

        def opener(conn):
            try:
                drv._open(conn)
            except driver.StepFailure as e:
                failed[conn.name] = str(e)

        threads = [
            threading.Thread(target=opener, args=(c,), daemon=True) for c in conns
        ]
        for t in threads:
            t.start()
        initial_deadline = started + limits["initial_s"]
        matched = {}
        while True:
            now = time.monotonic()
            for i, conn in enumerate(conns):
                if conn.name in matched or conn.name in failed:
                    continue
                with conn.cond:
                    if conn.witness.completes == 0:
                        continue
                    digest = list(conn.witness.objects_digest())
                if expected is None or digest == list(
                    expected.get(users[i]["sub"]) or []
                ):
                    matched[conn.name] = now
            if len(matched) + len(failed) >= len(conns) or now > initial_deadline:
                break
            time.sleep(1.0)
        for t in threads:
            t.join(1.0)
        result["initial_matched"] = len(matched)
        if failed:
            first = next(iter(failed.values()))
            result["notes"].append(
                f"{len(failed)} connections got no checkpoint, first: {first}"
            )
        if expected is None:
            # Recording: quiesce every connection, then keep each user's share.
            try:
                drv.op_barrier()
            except driver.StepFailure as e:
                result["notes"].append("barrier after the initial load: " + str(e))
                return result
            for i, conn in enumerate(conns):
                with conn.cond:
                    result["users"][users[i]["sub"]] = list(
                        conn.witness.objects_digest()
                    )
            firsts = [c.witness.first_complete_at for c in conns]
            if all(x is not None for x in firsts):
                result["initial_s"] = round(max(firsts) - started, 3)
        elif len(matched) == len(conns):
            result["initial_s"] = round(max(matched.values()) - started, 3)
        else:
            result["notes"].append(
                f"initial load: {len(matched)} of {len(conns)} users held their share in time"
            )
            for conn in conns:
                drv._close(conn)
            return result

        # Commit lag.
        receivers = {}
        for i, u in enumerate(users):
            for team in u.get("teams") or []:
                receivers.setdefault(team, []).append(conns[i])
        commits = []
        writer = pgadmin.Writer(ctx["cluster"], ctx["db"])
        try:
            interval = 1.0 / float(load["commits_per_s"])
            t_next = time.monotonic()
            for i in range(int(load["commits"])):
                team = load["teams"][i % len(load["teams"])]
                ids = [
                    "{}-{}".format(load["prefix"], i * load["rows_per_commit"] + j)
                    for j in range(load["rows_per_commit"])
                ]
                writer.run(
                    [load["insert"].format(team=team, batch=i, ids="', '".join(ids))],
                    commit=True,
                )
                commits.append((time.monotonic(), team, ids))
                t_next += interval
                time.sleep(max(0.0, t_next - time.monotonic()))
        finally:
            writer.close()

        def arrived(conn, ids):
            got = conn.witness.arrived
            if all(x in got for x in ids):
                return max(got[x] for x in ids)
            return None

        settle = time.monotonic() + limits["settle_s"]
        while time.monotonic() < settle:
            if all(
                arrived(c, ids) is not None
                for _, team, ids in commits
                for c in receivers.get(team, [])
            ):
                break
            time.sleep(0.5)
        lags = []
        for t_commit, team, ids in commits:
            for c in receivers.get(team, []):
                with c.cond:
                    at = arrived(c, ids)
                lags.append(float("inf") if at is None else max(0.0, at - t_commit))
        result["pairs"] = len(lags)
        if lags:
            ordered = sorted(lags)
            p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
            result["lag_p95_s"] = None if p95 == float("inf") else round(p95, 3)
            if all(x != float("inf") for x in lags):
                result["lag_median_s"] = round(statistics.median(lags), 3)
        for conn in conns:
            drv._close(conn)
        return result

    res = lane.run(
        case.get("schema", ""),
        case.get("seed", ""),
        case["config"],
        work,
        ready_timeout=60.0,
    )
    if isinstance(res, dict) and "error" in res and res is not result:
        result["notes"].append(res["error"])
    return result


def p2_truth(rec):
    """{conn: {pos: state key}} from a session run with a barrier after every change."""
    out = {}
    for name, entries in (rec.get("truth") or {}).items():
        d = out.setdefault(name, {})
        for pos, key in entries:
            d[str(int(pos))] = key
    return out
