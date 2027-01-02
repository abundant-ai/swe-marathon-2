"""Record PowerSync's answers for the sample apps: validation of every config and draft, and the
lab recordings of the apps that have a session. Run once, as root, while the image is built.

The build stops unless every app's `sync.yaml` validates with no fatal diagnostic, every draft has
an answer, and every session ran to its end.

usage: record_samples.py SAMPLES_DIR
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pslabd
from harness import driver, lanes, runs


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


def main(root):
    lane = lanes.Lane(
        0, "/var/lib/flsamples", pslabd.LAUNCH, user="psref", extra_env=pslabd.ENV
    )
    lane.setup()
    failed = []
    try:
        for app in sorted(os.listdir(root)):
            d = os.path.join(root, app)
            if not os.path.isdir(d):
                continue
            schema = read(os.path.join(d, "schema.sql"))
            rows = (
                read(os.path.join(d, "rows.sql"))
                if os.path.exists(os.path.join(d, "rows.sql"))
                else ""
            )
            docs = [("sync", read(os.path.join(d, "sync.yaml")))]
            drafts = os.path.join(d, "drafts")
            if os.path.isdir(drafts):
                for name in sorted(os.listdir(drafts)):
                    docs.append(
                        (name[: -len(".yaml")], read(os.path.join(drafts, name)))
                    )
            got = runs.validate_group(
                lane, pslabd.PROBE_SCHEMA + schema, docs, pslabd.PROBE_CONFIG
            )
            os.makedirs(os.path.join(d, "answers"), exist_ok=True)
            for key, _ in docs:
                res = got.get(key)
                if not isinstance(res, dict) or "error" in res:
                    failed.append(f"{app}/{key}: {(res or {}).get('error')}")
                    continue
                answer = pslabd.clean_validate(res)
                if key == "sync" and any(
                    e.get("level") == "fatal" for e in answer["errors"]
                ):
                    failed.append(f"{app}/sync.yaml has a fatal diagnostic")
                write(os.path.join(d, "answers", key + ".json"), answer)
            sp = os.path.join(d, "session.json")
            if not os.path.exists(sp):
                continue
            sess = json.loads(read(sp))
            full = {
                "schema": schema,
                "rows": rows,
                "config": docs[0][1],
                "identities": sess["identities"],
                "checkpoints": sess.get("checkpoints", "write-checkpoint2"),
                "timeline": sess["timeline"],
            }
            why = pslabd.check_episode(full)
            if why:
                failed.append(f"{app}/session.json: {why}")
                continue
            write(os.path.join(d, "lab-session.json"), full)
            case = {
                "schema": schema,
                "seed": rows,
                "config": docs[0][1],
                "identities": sess["identities"],
                "timeline": sess["timeline"],
            }
            if full["checkpoints"] == "checkpoint-request":
                case["barrier_route"] = "checkpoint-request"
            caps = driver.Caps(
                connect=60.0, barrier=30.0, compact=60.0, episode=120.0, idle=120.0
            )
            rec = runs.session(lane, case, mode="plain", keep_raw=True, caps=caps)
            if not isinstance(rec, dict) or "conns" not in rec or rec.get("error"):
                failed.append("{}/session: {}".format(app, (rec or {}).get("error")))
                continue
            write(
                os.path.join(d, "recording.json"),
                {
                    "ok": True,
                    "stopped_at_step": rec.get("failed_at"),
                    "stop_reason": rec.get("error"),
                    "connections": {
                        n: {"lines": c["raw"], "reconnects": c.get("reopened", 0)}
                        for n, c in rec["conns"].items()
                    },
                    "uploads": rec.get("uploads"),
                    "notes": rec.get("notes"),
                },
            )
    finally:
        lane.teardown()
    if failed:
        print("could not record: " + "; ".join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
