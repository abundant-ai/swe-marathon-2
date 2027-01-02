"""The two ways a lane exercises a service: validate calls against one schema, and sessions."""

import time

from . import driver, pgadmin


def validate_group(lane, schema_sql, docs, deploy_config, deadline=None):
    """Validate each (doc_id, text) against one schema, with the service started on
    `deploy_config`: {doc_id: the `data` of the answer | {'error': ...}}. When the service did
    not start, or Postgres refused the schema, every document gets that error (with `refused`)."""
    out = {}

    def work(ctx):
        ep = ctx["endpoint"]
        for doc_id, text in docs:
            if deadline is not None and time.monotonic() > deadline:
                out[doc_id] = {"error": "not reached"}
                continue
            resp, err = ep.validate(text)
            out[doc_id] = {"error": err} if resp is None else resp
        return out

    res = lane.run(schema_sql, "", deploy_config, work)
    if isinstance(res, dict) and "error" in res and res is not out:
        return {
            doc_id: {"error": res["error"], "refused": res.get("refused")}
            for doc_id, _ in docs
        }
    return out


def session(
    lane,
    case,
    mode="plain",
    capture=False,
    keep_raw=False,
    caps=None,
    max_lines=200000,
    byte_budget=driver.BYTE_BUDGET,
    soft_connect=False,
    after=None,
):
    """Run one episode on a fresh service. The record carries the driver's output, or
    {'error', 'refused'} when the service did not start or Postgres refused the SQL. `after`,
    when given, is called as after(ctx, driver, record) while the service still runs."""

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
            byte_budget=byte_budget,
            soft_connect=soft_connect,
        )
        rec = drv.run(lambda: pgadmin.Writer(ctx["cluster"], ctx["db"]))
        rec["ready_s"] = ctx["ready_s"]
        if after is not None:
            after(ctx, drv, rec)
        return rec

    return lane.run(case.get("schema", ""), case.get("seed", ""), case["config"], work)
