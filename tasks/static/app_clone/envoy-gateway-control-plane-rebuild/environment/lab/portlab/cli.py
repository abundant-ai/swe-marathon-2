"""lab: run a world against /app/portreeve, or compare a run with one of the shipped recordings.

lab run WORLD [--out FILE]     start Portreeve, the proxies and the backends; print what happened
lab diff RECORDING             run a shipped recording's world and list every difference
lab proxies WORLD              print the proxy set the platform would start
lab bootstrap                  print the proxies' bootstrap with placeholder values
"""

import argparse
import json
import os
import sys
import tempfile

from . import catalogue, envoy, outcome, play, proxies, world

PORTREEVE_DIR = os.environ.get("PORTLAB_PORTREEVE", "/app/portreeve")


def _run(path):
    w = world.World(path)
    workdir = tempfile.mkdtemp(prefix="lab-run-")
    return w, play.play(
        w, "exec bash ./start.sh", os.path.join(workdir, "run"), PORTREEVE_DIR
    )


def _print_result(res):
    print(
        "world {}: synced={} after {}s, Portreeve exited={}, peak memory {:.1f} MiB".format(
            res["world"],
            res["synced"],
            res["sync_s"],
            res["exited"],
            res["peak_rss"] / 1048576.0,
        )
    )
    if res.get("error"):
        print("the run stopped early: {}".format(res["error"]))
    if res["status_error"]:
        print("statuses: unreadable ({})".format(res["status_error"]))
    for key, ent in sorted((res["statuses"] or {}).items()):
        print(f"  {key}")
        for t, s, r in ent["conditions"]:
            print("      {}={} {}: {}".format(t, s, r, ent["messages"].get(t, "")))
        if "kinds" in ent:
            print(
                f"      supportedKinds={ent['kinds']} attachedRoutes={ent['attached']}"
            )
    for o in res["outcomes"]:
        print(json.dumps(o, sort_keys=True))
    for i, s in enumerate(res["steps"]):
        print(
            f"step {i + 2}: synced={s['synced']} served in {s['served_s']}s, "
            f"load failures={s['load_failures']}, rejected updates={s['rejected']}"
        )
        for o in s["checks"]:
            print("    " + json.dumps(o, sort_keys=True))


def cmd_run(args):
    _, res = _run(args.world)
    _print_result(res)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as h:
            json.dump(res, h, indent=1, sort_keys=True)
    return 0


def diff_entries(gold, got, out):
    n = 0
    for key, ent in sorted(gold.items()):
        if not catalogue.entry_in_tables(ent):
            continue
        if not catalogue.entries_match(ent, got.get(key)):
            n += 1
            out.append(
                f"status {key}\n    recorded: {json.dumps(ent, sort_keys=True)}\n    yours:    {json.dumps(got.get(key), sort_keys=True)}"
            )
    for key in sorted(set(got) - set(gold)):
        n += 1
        out.append(f"status {key}: published, but the recording has no such entry")
    return n


def diff_outcomes(gold, got, out, label="request"):
    n = 0
    for i, g in enumerate(gold):
        o = got[i] if i < len(got) else None
        d = outcome.differences(g, o or {})
        if d:
            n += 1
            out.append(
                f"{label} {i + 1} differs in {', '.join(d)}\n"
                f"    recorded: {json.dumps(g, sort_keys=True)}\n"
                f"    yours:    {json.dumps(o, sort_keys=True)}"
            )
    return n


def cmd_diff(args):
    with open(os.path.join(args.recording, "recording.json"), encoding="utf-8") as h:
        rec = json.load(h)
    _, res = _run(args.recording)
    lines = []
    n = diff_entries(rec["statuses"], res["statuses"] or {}, lines)
    n += diff_outcomes(rec["outcomes"], res["outcomes"], lines)
    for i, s in enumerate(rec.get("steps", [])):
        mine = (
            res["steps"][i] if i < len(res["steps"]) else {"statuses": {}, "checks": []}
        )
        n += diff_entries(s["statuses"], mine.get("statuses") or {}, lines)
        n += diff_outcomes(
            s["checks"], mine.get("checks", []), lines, f"step {i + 2} check"
        )
    if not res["synced"]:
        lines.insert(0, "Portreeve never reported the revision on /v1/sync")
    print("\n".join(lines) if lines else "no differences")
    print(f"{n} difference(s)")
    return 0 if n == 0 and res["synced"] else 1


def cmd_proxies(args):
    w = world.World(args.world)
    for i, p in enumerate(proxies.proxy_set(w.objects(1))):
        print(
            "{}  node.cluster={}  gateways={}".format(
                envoy.node_id_for(i, p["cluster"]),
                p["cluster"],
                ",".join(p["gateways"]),
            )
        )
    return 0


def cmd_bootstrap(_):
    print(
        envoy.render_bootstrap(
            "proxy-0-<cluster>", "<cluster>", "<admin socket>", play.XDS_ADDR
        ),
        end="",
    )
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="lab",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("world")
    r.add_argument("--out")
    d = sub.add_parser("diff")
    d.add_argument("recording")
    p = sub.add_parser("proxies")
    p.add_argument("world")
    sub.add_parser("bootstrap")
    args = ap.parse_args(argv)
    try:
        return {
            "run": cmd_run,
            "diff": cmd_diff,
            "proxies": cmd_proxies,
            "bootstrap": cmd_bootstrap,
        }[args.cmd](args)
    except world.WorldError as e:
        print(f"lab: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
