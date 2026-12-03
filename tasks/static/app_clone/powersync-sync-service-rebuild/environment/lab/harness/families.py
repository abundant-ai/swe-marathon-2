"""The ways a lane exercises a service: validate calls, sessions, and the scale runs."""

import statistics
import threading
import time

from . import driver, pgadmin


def validate_group(lane, schema_sql, docs, deploy_config, deadline=None, raw=False):
    """Validate each (doc_id, text) against one schema, with the service started on
    `deploy_config`; {doc_id: canonical response | {'error': ...}}."""
    out = {}

    def work(ctx):
        ep = ctx["endpoint"]
        for doc_id, text in docs:
            if deadline is not None and time.monotonic() > deadline:
                out[doc_id] = {"error": "not reached"}
                continue
            resp, err = ep.validate(text)
            if resp is None:
                out[doc_id] = {"error": err}
            elif raw:
                out[doc_id] = resp
            else:
                from . import canon

                out[doc_id] = canon.canon_validate(resp)
        return out

    res = lane.run(schema_sql, "", deploy_config, work)
    if isinstance(res, dict) and "error" in res and res is not out:
        return {doc_id: {"error": res["error"]} for doc_id, _ in docs}
    return out


def session(
    lane, case, mode="plain", capture=False, keep_raw=False, caps=None, max_lines=200000
):
    """Run one episode on a fresh service. The record carries the driver's output."""

    def work(ctx):
        svc = ctx["service"]
        drv = driver.Driver(
            ctx["endpoint"],
            case,
            caps=caps,
            compact=svc.compact,
            mode=mode,
            keep_raw=keep_raw,
            barrier_route=case.get("barrier_route", "write-checkpoint2"),
            capture=capture,
            max_lines=max_lines,
        )
        rec = drv.run(lambda: pgadmin.Writer(ctx["cluster"], ctx["db"]))
        rec["ready_s"] = ctx["ready_s"]
        return rec

    return lane.run(case.get("schema", ""), case.get("seed", ""), case["config"], work)


def scale(lane, case, initial_limit, lag_limit, rss_limit):
    """The two scale targets: first complete checkpoint after an initial load, and commit lag."""
    result = {
        "initial_s": None,
        "lag_p95_s": None,
        "rss_max": 0,
        "rows": 0,
        "notes": [],
    }

    def work(ctx):
        svc = ctx["service"]
        ep = ctx["endpoint"]
        stop = threading.Event()

        def sample():
            while not stop.is_set():
                result["rss_max"] = max(result["rss_max"], svc.rss_bytes())
                stop.wait(1.0)

        sampler = threading.Thread(target=sample, daemon=True)
        sampler.start()
        try:
            ident = case["identity"]
            ep_case = {"identities": {"u": ident}, "timeline": []}
            drv = driver.Driver(
                ep,
                ep_case,
                caps=driver.Caps(connect=initial_limit, barrier=lag_limit * 4),
                store_lines=False,
            )
            drv.writer_factory = lambda: pgadmin.Writer(ctx["cluster"], ctx["db"])
            drv.pos = 0
            try:
                drv.op_connect(
                    {"conn": "a", "identity": "u", "streams": case.get("streams")}
                )
            except driver.StepFailure as e:
                result["notes"].append(str(e))
                return result
            conn = drv.conns["a"]
            expected = int(case["expected_rows"])
            deadline = ctx["started"] + initial_limit
            with conn.cond:
                while True:
                    held = sum(len(b.rows) for b in conn.witness.buckets.values())
                    if conn.witness.completes > 0 and held >= expected:
                        break
                    if not conn.alive or time.monotonic() > deadline:
                        break
                    conn.cond.wait(0.5)
                held = sum(len(b.rows) for b in conn.witness.buckets.values())
            result["rows"] = held
            if conn.witness.completes > 0 and held == expected:
                result["initial_s"] = round(time.monotonic() - ctx["started"], 3)
            else:
                result["notes"].append(f"initial load: {held} of {expected} rows")
                drv._close(conn)
                return result
            # Commit lag: batches of marked rows at a fixed rate; the lag of a batch is the time from
            # its commit to the first complete checkpoint that holds it.
            load = case["load"]
            seen = {}
            commits = {}
            marker_type = load["table"]

            def watch():
                last = 0
                while not stop.is_set():
                    with conn.cond:
                        conn.cond.wait(0.2)
                        if conn.witness.completes == last:
                            continue
                        last = conn.witness.completes
                        now = time.monotonic()
                        for b in conn.witness.buckets.values():
                            for otype, oid, _ in b.rows:
                                if otype == marker_type and oid not in seen:
                                    seen[oid] = now

            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            writer = pgadmin.Writer(ctx["cluster"], ctx["db"])
            try:
                interval = 1.0 / float(load["commits_per_s"])
                t_next = time.monotonic()
                for i in range(int(load["commits"])):
                    ids = [
                        "{}-{}".format(load["prefix"], i * load["rows_per_commit"] + j)
                        for j in range(load["rows_per_commit"])
                    ]
                    writer.run(
                        [load["insert"].format(batch=i, ids="', '".join(ids))],
                        commit=True,
                    )
                    commits[i] = (time.monotonic(), ids)
                    t_next += interval
                    time.sleep(max(0.0, t_next - time.monotonic()))
            finally:
                writer.close()
            settle = time.monotonic() + lag_limit * 4
            while time.monotonic() < settle:
                if all(all(x in seen for x in ids) for _, ids in commits.values()):
                    break
                time.sleep(0.2)
            lags = []
            for _, (t_commit, ids) in sorted(commits.items()):
                if all(x in seen for x in ids):
                    lags.append(max(seen[x] for x in ids) - t_commit)
                else:
                    lags.append(float("inf"))
            if lags:
                ordered = sorted(lags)
                result["lag_p95_s"] = ordered[
                    min(len(ordered) - 1, int(0.95 * len(ordered)))
                ]
                if all(x != float("inf") for x in lags):
                    result["lag_median_s"] = round(statistics.median(lags), 3)
            drv._close(conn)
            return result
        finally:
            stop.set()
            sampler.join(3)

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
    """{conn: {pos: [state keys]}} from a session run with a barrier after every change."""
    out = {}
    for name, entries in (rec.get("truth") or {}).items():
        d = out.setdefault(name, {})
        for pos, key in entries:
            d.setdefault(int(pos), [])
            if key not in d[int(pos)]:
                d[int(pos)].append(key)
    return out
