"""Builds the reference record from the private worlds, while this image is built.

Every candidate world is played five times against Envoy Gateway v1.10.0, each time from a fresh start
(portlab.recorder). A world is kept only when all five runs agree and every status record was read;
candidates are taken in plan order until each family has its fixed number of worlds, and the build
stops if a family falls short. A sequence step counts only where all five runs reported the revision
within the step window with no failed steady-load request and no rejected update.

    python3 record.py PLAN ADAPTER EG_BIN OUT_GOLD OUT_META
"""

import json
import os
import secrets
import sys
import time

sys.path.insert(0, "/opt/lab")

from portlab import catalogue, recorder, world

REPLAYS = 5


def step_ok(s):
    return s["synced"] and s["load_failures"] == 0 and s["rejected"] == 0


def build(plan_path, adapter, eg_bin, out_gold, out_meta):
    with open(plan_path, encoding="utf-8") as h:
        plan = json.load(h)
    root = os.path.dirname(plan_path)
    worlds, meta = (
        [],
        {
            "families": {},
            "operators": {},
            "ungraded_entries": 0,
            "oracle_sync_s_max": {},
            "started": time.time(),
        },
    )
    for fam, spec in plan["families"].items():
        kept = 0
        fmeta = {"tried": 0, "kept": 0, "discarded": {}}
        for cand in [c for c in plan["candidates"] if c["family"] == fam]:
            if kept >= int(spec["n"]):
                break
            fmeta["tried"] += 1
            w = world.World(os.path.join(root, cand["dir"]))
            t0 = time.monotonic()
            runs, why = recorder.record_world(
                w, adapter, eg_bin, "/tmp/record-" + cand["id"], REPLAYS
            )
            for op in cand.get("operators", []):
                o = meta["operators"].setdefault(op, {"kept": 0, "discarded": 0})
                o["kept" if runs else "discarded"] += 1
            if runs is None:
                fmeta["discarded"][why] = fmeta["discarded"].get(why, 0) + 1
                print("{}: left out ({})".format(cand["id"], why), flush=True)
                continue
            r = runs[0]
            meta["ungraded_entries"] += sum(
                1 for e in r["statuses"].values() if not catalogue.entry_in_tables(e)
            )
            meta["oracle_sync_s_max"][cand["id"]] = max(x["sync_s"] or 0 for x in runs)
            rec = {
                "id": cand["id"],
                "family": fam,
                "kind": cand["kind"],
                "dir": cand["dir"],
                "statuses": r["statuses"],
                "silent": recorder.silent_resources(w.objects(1), r["statuses"]),
                "outcomes": r["outcomes"],
                "liveness": cand.get("liveness", []),
                "focus_resources": cand.get("focus_resources", []),
                "focus_requests": cand.get("focus_requests", []),
                "all_focus": bool(cand.get("all_focus")),
                "sync_limit_s": float(w.meta.get("sync_limit_s", 45)),
                "steps": [],
            }
            for i, s in enumerate(r["steps"]):
                rec["steps"].append(
                    {
                        "graded": all(step_ok(x["steps"][i]) for x in runs),
                        "statuses": s["statuses"],
                        "silent": recorder.silent_resources(
                            w.objects(i + 2), s["statuses"]
                        ),
                        "touched": cand.get("touched", [[]] * len(r["steps"]))[i],
                        "checks": s["checks"],
                    }
                )
            worlds.append(rec)
            kept += 1
            print(
                "{}: kept in {:.0f} s".format(cand["id"], time.monotonic() - t0),
                flush=True,
            )
        fmeta["kept"] = kept
        meta["families"][fam] = fmeta
        if kept < int(spec["n"]):
            print(
                f"family {fam} has {kept} of {int(spec['n'])} worlds",
                flush=True,
            )
            with open(out_meta, "w", encoding="utf-8") as h:
                json.dump(meta, h, indent=1, sort_keys=True)
            return 1
    ids = [w["id"] for w in worlds if w["kind"] == "world"]
    step = max(1, len(ids) // int(plan.get("snapshot_subsample", 12)))
    gold = {
        "families": plan["families"],
        "worlds": worlds,
        "snapshot_subsample": ids[::step][: int(plan.get("snapshot_subsample", 12))],
        "canary": "pr-" + secrets.token_hex(16),
    }
    with open(out_gold, "w", encoding="utf-8") as h:
        json.dump(gold, h, sort_keys=True)
    meta["finished"] = time.time()
    with open(out_meta, "w", encoding="utf-8") as h:
        json.dump(meta, h, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(build(*sys.argv[1:6]))
