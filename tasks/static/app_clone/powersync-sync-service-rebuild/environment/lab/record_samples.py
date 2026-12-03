"""Record PowerSync's answers for the sample apps: validation of every config and draft, and the
lab recordings of the apps that have a session. Run once, as root, while the image is built.

usage: record_samples.py SAMPLES_DIR
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pslabd
from harness import driver, families, lanes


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
            for name in sorted(os.listdir(os.path.join(d, "drafts"))):
                docs.append((name[:-5], read(os.path.join(d, "drafts", name))))
            got = families.validate_group(
                lane, pslabd.PROBE_SCHEMA + schema, docs, pslabd.PROBE_CONFIG, raw=True
            )
            os.makedirs(os.path.join(d, "answers"), exist_ok=True)
            for key, _ in docs:
                res = got.get(key)
                if not isinstance(res, dict) or "error" in res:
                    failed.append(f"{app}/{key}")
                    continue
                write(
                    os.path.join(d, "answers", key + ".json"),
                    pslabd.clean_validate(res),
                )
            sp = os.path.join(d, "session.json")
            if os.path.exists(sp):
                sess = json.loads(read(sp))
                full = {
                    "schema": schema,
                    "rows": rows,
                    "config": docs[0][1],
                    "identities": sess["identities"],
                    "checkpoints": sess.get("checkpoints", "write-checkpoint2"),
                    "timeline": sess["timeline"],
                }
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
                rec = families.session(
                    lane, case, mode="plain", keep_raw=True, caps=caps
                )
                if not isinstance(rec, dict) or "conns" not in rec or rec.get("error"):
                    failed.append(
                        "{}/session: {}".format(app, (rec or {}).get("error"))
                    )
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
        print("could not record: " + ", ".join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
