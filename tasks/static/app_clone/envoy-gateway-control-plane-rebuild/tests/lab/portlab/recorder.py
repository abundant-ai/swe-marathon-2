"""Recording a world from the reference: play it several times, each from a fresh start, and keep it
only when every run agrees, every status record was read, and the record holds every entry Envoy
Gateway always publishes (see record_gaps).

    python3 -m portlab.recorder SRC_WORLDS OUT_DIR [--replays N]

writes OUT_DIR/<world>/ (the world's files) and OUT_DIR/<world>/recording.json for every world of
SRC_WORLDS that records cleanly.
"""

import argparse
import json
import os
import shutil
import sys

from . import catalogue, play, proxies, statuses, world

REFERENCE = "exec /usr/local/bin/python3 -I -B %s"
STATUS_KINDS = (
    "GatewayClass",
    "Gateway",
    "HTTPRoute",
    "GRPCRoute",
    "TLSRoute",
    "TCPRoute",
    "BackendTrafficPolicy",
    "ClientTrafficPolicy",
    "SecurityPolicy",
    "Backend",
)
BAD_CODES = ("timeout", "bad-response")
ROUTE_KINDS = ("HTTPRoute", "GRPCRoute", "TLSRoute", "TCPRoute")
GW_GROUP = "gateway.networking.k8s.io"


def parse_errors(workdir):
    try:
        with open(
            os.path.join(workdir, "data", "eg", "parse-errors"), encoding="utf-8"
        ) as h:
            return int(h.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def fingerprint(res):
    return json.dumps(
        {
            "statuses": res["statuses"],
            "outcomes": res["outcomes"],
            "steps": [
                {
                    "synced": s["synced"],
                    "statuses": s["statuses"],
                    "checks": s["checks"],
                }
                for s in res["steps"]
            ],
        },
        sort_keys=True,
    )


def silent_resources(objs, entries):
    published = {k.split("#", 1)[0] for k in entries}
    out = []
    for _, o in objs:
        kind = o.get("kind")
        if kind not in STATUS_KINDS:
            continue
        meta = o.get("metadata") or {}
        ns = (
            ""
            if kind == "GatewayClass"
            else (meta.get("namespace") or proxies.DEFAULT_NAMESPACE)
        )
        key = "{}/{}/{}".format(kind, ns, meta.get("name", ""))
        if key not in published:
            out.append(key)
    return sorted(set(out))


def _accepted(entry):
    return entry is not None and ["Accepted", "True", "Accepted"] in entry["conditions"]


def record_gaps(objs, entries):
    """Entries Envoy Gateway always publishes that a record lacks. Every Gateway of an accepted
    class of this controller has its own conditions and one entry per listener, and every route has
    one parent entry for each parentRef that names such a Gateway."""
    classes = set()
    for _, o in objs:
        meta = o.get("metadata") or {}
        if (
            o.get("kind") == "GatewayClass"
            and (o.get("spec") or {}).get("controllerName") == proxies.CONTROLLER
            and _accepted(entries.get("GatewayClass//{}".format(meta.get("name", ""))))
        ):
            classes.add(meta.get("name"))
    gateways = {}
    for _, o in objs:
        spec = o.get("spec") or {}
        meta = o.get("metadata") or {}
        if o.get("kind") == "Gateway" and spec.get("gatewayClassName") in classes:
            ns = meta.get("namespace") or proxies.DEFAULT_NAMESPACE
            gateways[(ns, meta.get("name", ""))] = [
                lst.get("name", "") for lst in spec.get("listeners") or []
            ]
    gaps = []
    for (ns, name), listeners in sorted(gateways.items()):
        base = f"Gateway/{ns}/{name}"
        if base not in entries:
            gaps.append(base)
        gaps.extend(
            f"{base}#listener={lst}"
            for lst in listeners
            if f"{base}#listener={lst}" not in entries
        )
    for _, o in objs:
        if o.get("kind") not in ROUTE_KINDS:
            continue
        meta = o.get("metadata") or {}
        ns = meta.get("namespace") or proxies.DEFAULT_NAMESPACE
        for ref in (o.get("spec") or {}).get("parentRefs") or []:
            if (ref.get("group") or GW_GROUP) != GW_GROUP:
                continue
            if (ref.get("kind") or "Gateway") != "Gateway":
                continue
            if ((ref.get("namespace") or ns), ref.get("name", "")) not in gateways:
                continue
            key = "{}/{}/{}#parent={}".format(
                o["kind"], ns, meta.get("name", ""), statuses._ref_key(ref, ns, True)
            )
            if key not in entries:
                gaps.append(key)
    return gaps


def problems(w, res, workdir):
    """Why a single run cannot serve as a record, or None."""
    if res.get("error"):
        return "the lab could not run the world"
    if not res["synced"]:
        return "not synced"
    if res["statuses"] is None:
        return "statuses unreadable"
    if parse_errors(workdir):
        return "a status record could not be read"
    if not res["statuses"]:
        return "no status was published"
    if record_gaps(w.objects(1), res["statuses"]):
        return "the record lacks an entry Envoy Gateway always publishes"
    for o in res["outcomes"]:
        if o["code"] in BAD_CODES:
            return "a request had no definite outcome"
    if len(res["steps"]) != len(w.steps):
        return "a step did not run"
    for i, s in enumerate(res["steps"]):
        if not s["synced"] or s["statuses"] is None:
            return "a step did not sync"
        if record_gaps(w.objects(i + 2), s["statuses"]):
            return "the record lacks an entry Envoy Gateway always publishes"
        for o in s["checks"]:
            if o["code"] in BAD_CODES:
                return "a check had no definite outcome"
    return None


EXPLAIN_LIMIT = 2
_explained = {}


def _explain_turn(why, w):
    """True for the first EXPLAIN_LIMIT runs left out for each reason in each family (the part of
    the world's name before its first dash)."""
    key = (why, w.name.split("-", 1)[0])
    n = _explained.get(key, 0)
    _explained[key] = n + 1
    return n < EXPLAIN_LIMIT


def explain(w, res, workdir, why):
    """Prints, for the first few left-out runs of each reason and family only, what the run saw: the missing
    entries, the entries published, why the reference had not reported the revision, and the end of
    Envoy Gateway's log. Bounded, so a build log stays short."""
    if not _explain_turn(why, w):
        return
    lines = [
        f"  [{w.name}] {why}; error={res.get('error')!r} sync_s={res.get('sync_s')}"
    ]
    entries = res.get("statuses") or {}
    if entries:
        gaps = record_gaps(w.objects(1), entries)
        lines.append(f"  missing {len(gaps)}: {gaps[:4]}")
        lines.append(f"  published {len(entries)}: {sorted(entries)[:6]}")
    try:
        with open(
            os.path.join(workdir, "data", "eg", "sync-wait"), encoding="utf-8"
        ) as h:
            lines.append(f"  reference waiting on: {h.read().strip()!r}")
    except OSError:
        pass
    log = os.path.join(workdir, "data", "eg", "envoy-gateway.log")
    try:
        with open(log, encoding="utf-8", errors="replace") as h:
            text = h.read().splitlines()
    except OSError:
        text = []
    kinds = {}
    for t in text:
        if "Got new status for " in t:
            k = t.split("Got new status for ", 1)[1].split("\\n", 1)[0][:40]
            kinds[k] = kinds.get(k, 0) + 1
    lines.append(f"  status records by kind: {kinds}; log lines {len(text)}")
    for t in [t for t in text if '"error"' in t][-6:] + text[-4:]:
        lines.append("  | " + t[:400])
    print("\n".join(lines), flush=True)


def record_world(w, adapter, eg_bin, workdir, replays):
    """Returns (runs, reason): the list of agreeing runs, or the reason the world was discarded."""
    runs = []
    for i in range(replays):
        wd = os.path.join(workdir, f"rep-{i}")
        try:
            res = play.play(
                w,
                REFERENCE % adapter,
                wd,
                os.path.dirname(adapter),
                extra_env={"PORTREEVE_EG_BIN": eg_bin},
            )
        except Exception as e:  # noqa: BLE001 - any failure leaves the world out
            shutil.rmtree(wd, ignore_errors=True)
            return None, f"the lab could not run the world ({type(e).__name__})"
        why = problems(w, res, wd)
        if why:
            try:
                explain(w, res, wd, why)
            except Exception as e:  # noqa: BLE001 - the explanation is best effort
                print(f"  (no explanation: {type(e).__name__})", flush=True)
        shutil.rmtree(wd, ignore_errors=True)
        if why:
            return None, why
        if runs and fingerprint(res) != fingerprint(runs[0]):
            if _explain_turn("runs disagree", w):
                a, b = runs[0], res
                keys = sorted(
                    k
                    for k in set(a["statuses"]) | set(b["statuses"])
                    if a["statuses"].get(k) != b["statuses"].get(k)
                )
                n = sum(1 for x, y in zip(a["outcomes"], b["outcomes"]) if x != y)
                print(
                    f"  [{w.name}] runs disagree: statuses {keys[:4]}, outcomes {n}, "
                    f"steps {[s['synced'] for s in a['steps']]} vs "
                    f"{[s['synced'] for s in b['steps']]}",
                    flush=True,
                )
            return None, "runs disagree"
        runs.append(res)
    return runs, None


def reduce_messages(entries):
    out = {}
    for key, ent in entries.items():
        e = dict(ent)
        e["messages"] = {
            t: m
            for t, m in ent.get("messages", {}).items()
            if catalogue.message_is_compared(m)
        }
        out[key] = e
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--replays", type=int, default=3)
    ap.add_argument("--adapter", default="/opt/egref/adapter/portreeve_eg.py")
    ap.add_argument("--eg-bin", default="/opt/egref/bin/envoy-gateway")
    ap.add_argument("--workdir", default="/tmp/recording")
    args = ap.parse_args(argv)
    kept = 0
    for name in sorted(os.listdir(args.src)):
        src = os.path.join(args.src, name)
        if not os.path.isdir(src):
            continue
        w = world.World(src)
        runs, why = record_world(
            w, args.adapter, args.eg_bin, os.path.join(args.workdir, name), args.replays
        )
        if runs is None:
            print(f"left out {name}: {why}", flush=True)
            continue
        dst = os.path.join(args.out, name)
        shutil.copytree(src, dst)
        r = runs[0]
        rec = {
            "statuses": reduce_messages(r["statuses"]),
            "outcomes": r["outcomes"],
            "steps": [
                {"statuses": reduce_messages(s["statuses"]), "checks": s["checks"]}
                for s in r["steps"]
            ],
        }
        with open(os.path.join(dst, "recording.json"), "w", encoding="utf-8") as h:
            json.dump(rec, h, indent=1, sort_keys=True)
        kept += 1
        print(f"recorded {name}", flush=True)
    print(f"{kept} world(s) recorded")
    return 0 if kept else 1


if __name__ == "__main__":
    sys.exit(main())
