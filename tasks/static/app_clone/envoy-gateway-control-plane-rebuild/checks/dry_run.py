"""Dry run of the lab and checking logic on small fixtures written by hand from the stated rules.

No fixture is taken from a run of the reference: every expected value below follows from the rule
quoted beside it. Runs without Docker, Envoy or Envoy Gateway.

    python3 checks/dry_run.py
"""

import hashlib
import hmac
import json
import os
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "environment", "lab"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, os.path.join(ROOT, "solution", "adapter"))

from portlab import catalogue, client, echo, outcome, proxies, recorder, statuses, world  # noqa
import score

RESULTS = []


def check(name, cond):
    RESULTS.append((name, bool(cond)))


def cond(t, s, r, m=""):
    return {
        "type": t,
        "status": s,
        "reason": r,
        "message": m,
        "lastTransitionTime": "2026-12-01T00:00:00Z",
        "observedGeneration": 7,
    }


def doc(resources):
    return {"revision": 1, "resources": resources}


# --- statuses: keys, defaults, volatile fields -------------------------------------------------
gw_status = {
    "conditions": [cond("Accepted", "True", "Accepted", "x")],
    "listeners": [
        {
            "name": "web",
            "attachedRoutes": 2,
            "supportedKinds": [
                {"kind": "HTTPRoute"},
                {"group": "gateway.networking.k8s.io", "kind": "GRPCRoute"},
            ],
            "conditions": [cond("Programmed", "True", "Programmed")],
        }
    ],
}
route_status = {
    "parents": [
        {
            "parentRef": {"name": "gw", "namespace": "edge", "sectionName": "web"},
            "controllerName": "c",
            "conditions": [cond("Accepted", "True", "Accepted", "Route is accepted")],
        }
    ]
}
pol_status = {
    "ancestors": [
        {
            "ancestorRef": {
                "group": "gateway.networking.k8s.io",
                "kind": "Gateway",
                "name": "gw",
            },
            "controllerName": "c",
            "conditions": [cond("Accepted", "False", "Conflicted", "zz")],
        }
    ]
}
ents = statuses.entries_of(
    doc(
        [
            {"kind": "Gateway", "namespace": "edge", "name": "gw", "status": gw_status},
            {
                "kind": "HTTPRoute",
                "namespace": "team",
                "name": "r1",
                "status": route_status,
            },
            {
                "kind": "SecurityPolicy",
                "namespace": "edge",
                "name": "p1",
                "status": pol_status,
            },
            {"kind": "Backend", "namespace": "team", "name": "b", "status": {}},
        ]
    )
)
check("gateway entry", "Gateway/edge/gw" in ents)
check(
    "listener entry with kinds as a set of group/kind",
    ents["Gateway/edge/gw#listener=web"]["kinds"]
    == ["gateway.networking.k8s.io/GRPCRoute", "gateway.networking.k8s.io/HTTPRoute"],
)
check("listener attachedRoutes", ents["Gateway/edge/gw#listener=web"]["attached"] == 2)
check(
    "parent key fills group, kind; keeps given namespace; empty port",
    "HTTPRoute/team/r1#parent=gateway.networking.k8s.io/Gateway/edge/gw/web/" in ents,
)
check(
    "ancestor key fills the policy's own namespace",
    "SecurityPolicy/edge/p1#ancestor=gateway.networking.k8s.io/Gateway/edge/gw/"
    in ents,
)
check("an empty status gives no entry", not any(k.startswith("Backend/") for k in ents))
check(
    "conditions keep type, status, reason only",
    ents["Gateway/edge/gw"]["conditions"] == [["Accepted", "True", "Accepted"]],
)
try:
    statuses.entries_of({"resources": "nope"})
    check("a malformed document is refused", False)
except statuses.StatusError:
    check("a malformed document is refused", True)

# --- catalogue: messages compared only for listed templates -----------------------------------
g = {
    "conditions": [["Accepted", "True", "Accepted"]],
    "messages": {"Accepted": "Route is accepted"},
}
check(
    "listed message must match",
    not catalogue.entries_match(
        g, {"conditions": g["conditions"], "messages": {"Accepted": "route accepted"}}
    ),
)
g2 = {
    "conditions": [["Accepted", "True", "Accepted"]],
    "messages": {"Accepted": "free text"},
}
check(
    "unlisted message is not compared",
    catalogue.entries_match(
        g2, {"conditions": g2["conditions"], "messages": {"Accepted": "other"}}
    ),
)
check(
    "overlap template matches dynamic text",
    catalogue.message_is_compared(
        "Overlapping match conditions with route(s): HTTPRoute a/b, HTTPRoute c/d"
    ),
)
check(
    "conflict template matches section form",
    catalogue.message_is_compared(
        "Unable to target section of gw-2, another ClientTrafficPolicy has already attached to it"
    ),
)
check(
    "an unknown reason makes an entry ungraded",
    not catalogue.entry_in_tables(
        {"conditions": [["Accepted", "False", "SomethingNew"]]}
    ),
)
check(
    "listener kinds compared",
    not catalogue.entries_match(
        {"conditions": [], "messages": {}, "kinds": ["a/B"], "attached": 1},
        {"conditions": [], "messages": {}, "kinds": ["a/C"], "attached": 1},
    ),
)

# --- outcome normal form ------------------------------------------------------------------------
raw = {
    "id": "r1",
    "code": 429,
    "backend": None,
    "seen": None,
    "body": "local_rate_limited",
    "cert": None,
    "resp": [
        ("date", "x"),
        ("retry-after", "3412"),
        ("x-request-id", "y"),
        ("set-cookie", "s=abc; Path=/; Max-Age=60; HttpOnly"),
        ("x-envoy-upstream-service-time", "3"),
    ],
}
n = outcome.normal(raw, {"b1": 1})
check(
    "dropped response headers",
    [h for h, _ in n["resp"]] == ["retry-after", "set-cookie"],
)
check("retry-after reduced", ["retry-after", "<seconds>"] in n["resp"])
check(
    "set-cookie keeps name, value, path, flags; drops max-age",
    ["set-cookie", "s=abc; Path=/; HttpOnly"] in n["resp"],
)
seen = {
    "method": "GET",
    "path": "/a",
    "host": "h",
    "headers": {"x-request-id": "1", "x-lab-rid": "r1.try2", "x-team": "yard"},
}
n2 = outcome.normal(
    {"code": 200, "backend": "b1", "seen": seen, "resp": [], "body": None, "cert": None}
)
check("seen headers drop request ids", n2["seen"]["headers"] == [["x-team", "yard"]])
check("differences lists fields", outcome.differences(n, dict(n, code=200)) == ["code"])

# --- echo signature and client parsing ----------------------------------------------------------
key = b"k" * 32
hdrs = {"host": "h", "x-a": "1"}
sig = echo.signature(key, "b7", "GET", "/p", "h", hdrs)
expect = hmac.new(
    key,
    json.dumps(
        ["b7", "GET", "/p", "h", sorted(hdrs.items())], separators=(",", ":")
    ).encode(),
    hashlib.sha256,
).hexdigest()
check("signature is HMAC-SHA256 over the stated material", sig == expect)
body = json.dumps(
    {
        "backend": "b7",
        "method": "GET",
        "path": "/p",
        "host": "h",
        "headers": hdrs,
        "sig": sig,
    }
).encode()
resp = b"HTTP/1.1 200 OK\r\ncontent-length: %d\r\n\r\n" % len(body) + body
o = client._outcome("r1", None, key, raw_http=resp)
check(
    "signed echo is attributed to its backend",
    o["backend"] == "b7" and o["body"] is None,
)
forged = body.replace(sig.encode(), b"0" * 64)
resp2 = b"HTTP/1.1 200 OK\r\ncontent-length: %d\r\n\r\n" % len(forged) + forged
o2 = client._outcome("r1", None, key, raw_http=resp2)
check(
    "forged echo counts as a plain body",
    o2["backend"] is None and o2["body"] is not None,
)
chunked = (
    b"HTTP/1.1 404 Not Found\r\ntransfer-encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n"
)
check(
    "chunked body", client._outcome("r", None, key, raw_http=chunked)["body"] == "abc"
)
req_bytes = client._http_request_bytes(
    {"method": "GET", "path": "//a/%2Fb", "host": "h", "lab": {"fail": "503x2"}}, "r9"
)
check(
    "request line sent as written", req_bytes.startswith(b"GET //a/%2Fb HTTP/1.1\r\n")
)
check(
    "lab controls sent",
    b"x-lab-fail: 503x2\r\n" in req_bytes and b"x-lab-rid: r9" in req_bytes,
)

# --- proxy set ----------------------------------------------------------------------------------
objs = [
    (
        "a",
        {
            "kind": "GatewayClass",
            "metadata": {"name": "m"},
            "spec": {
                "controllerName": proxies.CONTROLLER,
                "parametersRef": {
                    "group": "gateway.envoyproxy.io",
                    "kind": "EnvoyProxy",
                    "name": "ep",
                    "namespace": "edge",
                },
            },
        },
    ),
    (
        "a",
        {
            "kind": "EnvoyProxy",
            "metadata": {"name": "ep", "namespace": "edge"},
            "spec": {"mergeGateways": True},
        },
    ),
    (
        "b",
        {
            "kind": "GatewayClass",
            "metadata": {"name": "u"},
            "spec": {"controllerName": proxies.CONTROLLER},
        },
    ),
    (
        "b",
        {
            "kind": "GatewayClass",
            "metadata": {"name": "f"},
            "spec": {"controllerName": "other/controller"},
        },
    ),
    (
        "c",
        {
            "kind": "Gateway",
            "metadata": {"name": "g1", "namespace": "edge"},
            "spec": {"gatewayClassName": "m"},
        },
    ),
    (
        "c",
        {
            "kind": "Gateway",
            "metadata": {"name": "g2", "namespace": "edge"},
            "spec": {"gatewayClassName": "m"},
        },
    ),
    (
        "c",
        {
            "kind": "Gateway",
            "metadata": {"name": "g3", "namespace": "edge"},
            "spec": {"gatewayClassName": "u"},
        },
    ),
    (
        "c",
        {
            "kind": "Gateway",
            "metadata": {"name": "g4", "namespace": "edge"},
            "spec": {"gatewayClassName": "f"},
        },
    ),
]
ps = proxies.proxy_set(objs)
check(
    "merged class is one proxy named after the class; foreign class none",
    [p["cluster"] for p in ps] == ["edge/g3", "m"]
    and ps[1]["gateways"] == ["edge/g1", "edge/g2"],
)

# --- scoring ------------------------------------------------------------------------------------
ACC = [["Accepted", "True", "Accepted"]]
gold_entries = {
    "HTTPRoute/t/r1#parent=g/Gateway/e/gw//": {
        "conditions": ACC,
        "messages": {},
        "controller": "c",
    },
    "HTTPRoute/t/r1#parent=g/Gateway/e/gw2//": {
        "conditions": [["Accepted", "False", "NotAllowedByListeners"]],
        "messages": {},
        "controller": "c",
    },
    "HTTPRoute/t/r5#parent=g/Gateway/e/gw//": {
        "conditions": ACC,
        "messages": {},
        "controller": "c",
    },
    "Gateway/e/gw": {"conditions": ACC, "messages": {}},
    "Backend/t/b1": {"conditions": ACC, "messages": {}},
}
got = dict(gold_entries)
units = score.status_units(gold_entries, ["HTTPRoute/t/r9"], got)
check("all match, silent kept silent", all(f for _, f in units) and len(units) == 6)
got_extra = dict(got)
got_extra["HTTPRoute/t/r1#parent=g/Gateway/e/gw3//"] = {
    "conditions": [],
    "messages": {},
}
units = score.status_units(gold_entries, [], got_extra)
check(
    "an extra parent cancels one matched entry of its route",
    sum(1 for _, f in units if f) == 4 and len(units) == 5,
)
got_silent = dict(got)
got_silent["HTTPRoute/t/r9#parent=g/Gateway/e/gw//"] = {
    "conditions": [],
    "messages": {},
}
units = score.status_units(gold_entries, ["HTTPRoute/t/r9"], got_silent)
check(
    "publishing for a silent resource fails its unit",
    sum(1 for _, f in units if not f) == 1,
)


def out(rid, code, backend=None, body=None):
    raw = {"code": code, "backend": backend, "seen": None, "resp": [], "body": body}
    return dict(outcome.normal(dict(raw, cert=None)), id=rid)


g_out = [out("r1", 200, "b1"), out("r2", 404, body=""), out("r3", 200, "b1")]
gold_world = {
    "id": "A-1",
    "family": "A",
    "kind": "world",
    "statuses": gold_entries,
    "silent": [],
    "outcomes": g_out,
    "liveness": ["r1"],
    "focus_resources": ["HTTPRoute/t/r1"],
    "focus_requests": ["r2"],
    "focus_groups": [{"op": "x", "resources": ["HTTPRoute/t/r1"], "requests": ["r2"]}],
}
res_ok = {"synced": True, "statuses": got, "outcomes": g_out}
s, d = score.world_score(gold_world, res_ok)
check("a perfect run scores 1", abs(s - 1.0) < 1e-9)
res_bad_live = dict(res_ok, outcomes=[dict(g_out[0], code=503), g_out[1], g_out[2]])
check(
    "no matching liveness request scores 0",
    score.world_score(gold_world, res_bad_live)[0] == 0,
)
res_unsynced = dict(res_ok, synced=False)
check("an unsynced run scores 0", score.world_score(gold_world, res_unsynced)[0] == 0)
res_focus_miss = dict(res_ok, outcomes=[g_out[0], dict(g_out[1], code=500), g_out[2]])
s2, d2 = score.world_score(gold_world, res_focus_miss)
# the variation: status gate passes (both parents match), request gate fails -> 0.5
# rest: route r5's parent (1/1) and r3 (1/1) -> 1.0; Gateway, Backend and liveness r1 left out
# world = 0.9 * 0.5 + 0.1 * 1.0 = 0.55
check("variation gates and 0.9/0.1 weighting", abs(s2 - 0.55) < 1e-9)
got_one_parent_wrong = dict(got)
got_one_parent_wrong["HTTPRoute/t/r1#parent=g/Gateway/e/gw2//"] = {
    "conditions": ACC,
    "messages": {},
    "controller": "c",
}
s3, _ = score.world_score(gold_world, dict(res_ok, statuses=got_one_parent_wrong))
check(
    "one wrong entry of a variation fails its whole status gate",
    abs(s3 - (0.9 * 0.5 + 0.1 * 1.0)) < 1e-9,
)
got_trivial_wrong = {
    k: v for k, v in got.items() if not k.startswith(("Gateway/", "Backend/"))
}
s4, d4 = score.world_score(gold_world, dict(res_ok, statuses=got_trivial_wrong))
check(
    "Backends and Gateways no variation touches are left out of the rest",
    abs(s4 - 1.0) < 1e-9 and d4["units"] == [1, 1, 1],
)
gold_b = dict(gold_world, family="B", all_focus=True)
s5, _ = score.world_score(gold_b, res_focus_miss)
# all focus, unit by unit: 5/5 statuses, 2/3 requests -> 0.5 + 0.5 * 2/3
check("B worlds count every unit on its own", abs(s5 - (0.5 + 1 / 3)) < 1e-9)
gold_old = {k: v for k, v in gold_world.items() if k != "focus_groups"}
s6, _ = score.world_score(gold_old, res_focus_miss)
# without groups: focus units 2 statuses (match) + r2 (miss) -> 0.5; rest 1.0
check("a record without groups scores focus unit by unit", abs(s6 - 0.55) < 1e-9)
gold_s = dict(gold_world, kind="scale", sync_limit_s=120)
check(
    "scale world over memory scores 0",
    score.world_score(gold_s, dict(res_ok, sync_s=10, peak_rss=3 << 30))[0] == 0,
)
check(
    "scale world over time scores 0",
    score.world_score(gold_s, dict(res_ok, sync_s=121, peak_rss=1 << 30))[0] == 0,
)
check(
    "request ids with repeat and retry suffixes map to their request",
    score._request_base("r12.3") == "r12"
    and score._request_base("s2-c1.try4") == "s2-c1",
)
check(
    "a run that stopped early with nothing synced scores 0",
    score.world_score(gold_world, {"synced": False, "error": "x", "steps": []})[0] == 0,
)

step_gold = {
    "graded": True,
    "checks": [dict(g_out[0], id="s2-c1")],
    "statuses": gold_entries,
    "silent": [],
    "touched": ["HTTPRoute/t/r1"],
}
step_ok = {
    "synced": True,
    "load_failures": 0,
    "rejected": 0,
    "checks": [dict(g_out[0], id="s2-c1.try2")],
    "statuses": got,
}
check("a clean step passes", score.step_passes(step_gold, step_ok))
check(
    "a load failure fails the step",
    not score.step_passes(step_gold, dict(step_ok, load_failures=1)),
)
check(
    "a rejected update fails the step",
    not score.step_passes(step_gold, dict(step_ok, rejected=1)),
)

gold_doc = {
    "families": {
        "A": {"weight": 60, "n": 2, "kind": "worlds"},
        "T": {"weight": 40, "n": 1, "kind": "steps"},
    },
    "worlds": [
        gold_world,
        {
            "id": "T-1",
            "family": "T",
            "kind": "sequence",
            "steps": [step_gold, dict(step_gold, graded=False)],
        },
    ],
}
r, rep = score.reward(
    gold_doc, {"A-1": res_ok, "T-1": {"synced": True, "steps": [step_ok, step_ok]}}
)
# A: one world at 1.0 over a fixed denominator of 2 -> 0.5; T: 1 of 1 graded steps -> 1.0
check("fixed denominators and weights", abs(r - (60 * 0.5 + 40 * 1.0) / 100) < 1e-9)
r0, _ = score.reward(gold_doc, {})
check("nothing delivered scores 0", r0 == 0)

# --- world folders and the recorder helpers ---------------------------------------------------
tmp = tempfile.mkdtemp()
os.makedirs(os.path.join(tmp, "w", "resources"))
with open(os.path.join(tmp, "w", "resources", "a.yaml"), "w") as h:
    h.write(
        "kind: HTTPRoute\nmetadata: {name: r1, namespace: t}\n---\n"
        "kind: GatewayClass\nmetadata: {name: c}\nspec: {controllerName: x}\n"
    )
with open(os.path.join(tmp, "w", "world.json"), "w") as h:
    json.dump(
        {
            "backends": [{"id": "b1", "kind": "http", "port": 25001}],
            "requests": [{"id": "r1", "port": 1, "host": "h"}],
        },
        h,
    )
w = world.World(os.path.join(tmp, "w"))
check("world loads one revision", len(w.revisions) == 1 and len(w.objects(1)) == 2)
check(
    "silent resources are those the record leaves without entries",
    recorder.silent_resources(w.objects(1), {})
    == ["GatewayClass//c", "HTTPRoute/t/r1"],
)
with open(os.path.join(tmp, "w", "world.json"), "w") as h:
    json.dump({"backends": [{"id": "b1", "kind": "tls", "port": 25001}]}, h)
try:
    world.World(os.path.join(tmp, "w"))
    check("a tls backend without key material is refused", False)
except world.WorldError:
    check("a tls backend without key material is refused", True)

# --- the reference adapter's wire parsing -----------------------------------------------------
import portreeve_eg


def ld(num, payload):
    return bytes([num << 3 | 2, len(payload)]) + payload


node = ld(1, b"proxy-0") + ld(2, b"edge/gw")
req = (
    ld(1, node)
    + ld(2, b"type.googleapis.com/envoy.config.listener.v3.Listener")
    + ld(6, b"n7")
)
p = portreeve_eg.parse_request(req)
check(
    "delta request: node id, cluster, type, nonce",
    (p["node"], p["cluster"], p["nonce"], p["error"])
    == ("proxy-0", "edge/gw", "n7", False),
)
nack = req + ld(7, ld(2, b"bad"))
check(
    "delta request with error_detail is a NACK",
    portreeve_eg.parse_request(nack)["error"],
)
resp = ld(4, b"type.googleapis.com/envoy.config.cluster.v3.Cluster") + ld(5, b"n8")
check(
    "delta response: type and nonce", portreeve_eg.parse_response(resp)["nonce"] == "n8"
)
check(
    "volatile status fields removed",
    portreeve_eg.strip_volatile(
        {
            "conditions": [
                {"type": "A", "lastTransitionTime": "t", "observedGeneration": 0}
            ]
        }
    )
    == {"conditions": [{"type": "A"}]},
)

# --- malformed status documents are refused, not crashed on -------------------------------------
for bad in (
    {"resources": [{"kind": "Gateway", "name": "g", "status": {"listeners": [1]}}]},
    {"resources": [{"kind": "Gateway", "name": "g", "status": {"listeners": "x"}}]},
    {"resources": [{"kind": "HTTPRoute", "name": "r", "status": {"parents": [[]]}}]},
    {
        "resources": [
            {
                "kind": "Gateway",
                "name": "g",
                "status": {"listeners": [{"name": "a", "attachedRoutes": [1]}]},
            }
        ]
    },
    {"resources": [{"kind": "Gateway", "name": "g", "status": {"conditions": "x"}}]},
):
    try:
        statuses.entries_of(bad)
        check(f"a malformed status document is refused: {json.dumps(bad)}", False)
    except statuses.StatusError:
        check("a malformed status document is refused", True)

# --- the bootstrap over TCP and over a unix socket -------------------------------------------------
import yaml
from portlab import envoy

tcp = yaml.safe_load(envoy.render_bootstrap("n", "c", "/a.sock", "127.0.0.1:17000"))
ep = tcp["static_resources"]["clusters"][0]["load_assignment"]["endpoints"][0]
check(
    "bootstrap dials host:port",
    ep["lb_endpoints"][0]["endpoint"]["address"]
    == {"socket_address": {"address": "127.0.0.1", "port_value": 17000}},
)
uds = yaml.safe_load(envoy.render_bootstrap("n", "c", "/a.sock", "unix:/s/xds.sock"))
ep = uds["static_resources"]["clusters"][0]["load_assignment"]["endpoints"][0]
check(
    "bootstrap dials a unix socket",
    ep["lb_endpoints"][0]["endpoint"]["address"] == {"pipe": {"path": "/s/xds.sock"}},
)

# --- requests past the run's limit are recorded unsent ---------------------------------------------
import time

outs = client.send(
    {"id": "q", "port": 9, "repeat": 3}, b"k" * 32, deadline=time.monotonic() - 1
)
check(
    "past the deadline every repeat is a timeout, unsent",
    [o["code"] for o in outs] == ["timeout"] * 3
    and [o["id"] for o in outs][2] == "q.3",
)

# --- the record holds every entry Envoy Gateway always publishes ---------------------------------
objs = [
    (
        "a",
        {
            "kind": "GatewayClass",
            "metadata": {"name": "depot"},
            "spec": {"controllerName": proxies.CONTROLLER},
        },
    ),
    (
        "a",
        {
            "kind": "Gateway",
            "metadata": {"name": "gw", "namespace": "e"},
            "spec": {
                "gatewayClassName": "depot",
                "listeners": [{"name": "web"}, {"name": "api"}],
            },
        },
    ),
    (
        "b",
        {
            "kind": "HTTPRoute",
            "metadata": {"name": "r", "namespace": "t"},
            "spec": {
                "parentRefs": [{"name": "gw", "namespace": "e", "sectionName": "web"}]
            },
        },
    ),
]
full = {
    "GatewayClass//depot": {"conditions": ACC},
    "Gateway/e/gw": {"conditions": ACC},
    "Gateway/e/gw#listener=web": {"conditions": ACC},
    "Gateway/e/gw#listener=api": {"conditions": ACC},
    "HTTPRoute/t/r#parent=gateway.networking.k8s.io/Gateway/e/gw/web/": {
        "conditions": ACC
    },
}
check("a complete record has no gaps", recorder.record_gaps(objs, full) == [])
partial = {k: v for k, v in full.items() if "listener=api" not in k}
check(
    "a missing listener entry is a gap",
    recorder.record_gaps(objs, partial) == ["Gateway/e/gw#listener=api"],
)
no_parent = {k: v for k, v in full.items() if "#parent=" not in k}
check(
    "a missing route parent is a gap", len(recorder.record_gaps(objs, no_parent)) == 1
)
not_accepted = dict(
    full, **{"GatewayClass//depot": {"conditions": [["Accepted", "False", "Invalid"]]}}
)
check(
    "Gateways of a class that is not accepted are not required",
    recorder.record_gaps(
        objs, {"GatewayClass//depot": not_accepted["GatewayClass//depot"]}
    )
    == [],
)

# --- the record's family floors ---------------------------------------------------------------
import record

check(
    "family floors are half and at least two",
    [record.floor_of(n) for n in (3, 10, 12, 14, 22)] == [2, 5, 6, 7, 11],
)

# --- the sandbox's checks on a world ----------------------------------------------------------------
import importlib.machinery
import importlib.util


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


refgate = load("refgate", os.path.join(ROOT, "environment", "refgate", "refgate.py"))
GOOD = """\
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata: {name: gw, namespace: e}
spec:
  gatewayClassName: depot
  listeners: [{name: web, protocol: HTTP, port: 8888}]
---
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: Backend
metadata: {name: b, namespace: e}
spec:
  endpoints: [{ip: {address: 127.0.0.1, port: 3001}}]
"""


def apply_req(extra_yaml="", requests=None, steps=None, revisions=1):
    files = {"a.yaml": GOOD + extra_yaml}
    return {
        "op": "apply",
        "revisions": [files] * revisions,
        "world": {
            "backends": [{"id": "b1", "kind": "http", "port": 3001}],
            "requests": requests
            if requests is not None
            else [{"id": "r1", "port": 8888, "host": "h"}],
            "steps": steps if steps is not None else [],
        },
    }


def refused(req):
    try:
        refgate.check_request(req)
        return False
    except (refgate.Refused, world.WorldError):
        return True


check("the sandbox takes a world in scope", not refused(apply_req()))
for label, y in (
    (
        "an extension policy (Lua)",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: EnvoyExtensionPolicy\n"
            "metadata: {name: x, namespace: e}\nspec: {lua: [{type: Inline, inline: x}]}\n"
        ),
    ),
    (
        "a patch policy",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: EnvoyPatchPolicy\n"
            "metadata: {name: x, namespace: e}\nspec: {}\n"
        ),
    ),
    (
        "an EnvoyProxy bootstrap",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: EnvoyProxy\n"
            "metadata: {name: x, namespace: e}\nspec: {bootstrap: {value: x}}\n"
        ),
    ),
    (
        "a unix Backend endpoint",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: Backend\n"
            "metadata: {name: u, namespace: e}\nspec: {endpoints: [{unix: {path: /x}}]}\n"
        ),
    ),
    (
        "a Backend on the platform's port",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: Backend\n"
            "metadata: {name: u, namespace: e}\n"
            "spec: {endpoints: [{ip: {address: 127.0.0.1, port: 17001}}]}\n"
        ),
    ),
    (
        "a Backend off loopback",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: Backend\n"
            "metadata: {name: u, namespace: e}\n"
            "spec: {endpoints: [{ip: {address: 10.0.0.1, port: 3002}}]}\n"
        ),
    ),
    (
        "a remote JWKS",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: SecurityPolicy\n"
            "metadata: {name: s, namespace: e}\n"
            "spec: {jwt: {providers: [{name: p, remoteJWKS: {uri: 'http://x'}}]}}\n"
        ),
    ),
    (
        "an external authorization",
        (
            "---\napiVersion: gateway.envoyproxy.io/v1alpha1\nkind: SecurityPolicy\n"
            "metadata: {name: s, namespace: e}\nspec: {extAuth: {}}\n"
        ),
    ),
    (
        "a listener on the platform's port",
        (
            "---\napiVersion: gateway.networking.k8s.io/v1\nkind: Gateway\n"
            "metadata: {name: g2, namespace: e}\n"
            "spec: {gatewayClassName: depot, listeners: [{name: w, protocol: HTTP, port: 18000}]}\n"
        ),
    ),
):
    check("the sandbox refuses " + label, refused(apply_req(y)))
check(
    "the sandbox refuses a negative repeat",
    refused(
        apply_req(
            requests=[
                {"id": "a", "port": 8888, "repeat": 150},
                {"id": "b", "port": 8888, "repeat": -100},
            ]
        )
    ),
)
check(
    "the sandbox refuses more than 100 requests",
    refused(apply_req(requests=[{"id": "a", "port": 8888, "repeat": 101}])),
)
check(
    "the sandbox refuses a request to the platform's port",
    refused(apply_req(requests=[{"id": "a", "port": 17001}])),
)
check("the sandbox refuses a non-object request", refused(apply_req(requests=[1])))
check(
    "the sandbox caps the wait for a revision",
    refgate.check_request(apply_req())[1]["sync_limit_s"] == refgate.SYNC_LIMIT_S,
)

# --- the root collect step ------------------------------------------------------------------------
import shutil
import stat

sweep = load("pr_sweep", os.path.join(ROOT, "environment", "collect", "pr-sweep"))


def read_text(path):
    with open(path, encoding="utf-8") as h:
        return h.read()


tree = os.path.realpath(tempfile.mkdtemp())
outside = os.path.realpath(tempfile.mkdtemp())
with open(os.path.join(outside, "secret"), "w") as h:
    h.write("outside")
os.makedirs(os.path.join(tree, "sub"))
with open(os.path.join(tree, "start.sh"), "w") as h:
    h.write("#!/bin/sh\n")
os.chmod(os.path.join(tree, "start.sh"), 0o755)
os.symlink("start.sh", os.path.join(tree, "inner-link"))
os.symlink("/", os.path.join(tree, "via"))
os.symlink(
    os.path.join(tree, "via") + os.path.join(outside, "secret"),
    os.path.join(tree, "through-via"),
)
os.symlink(os.path.join(outside, "secret"), os.path.join(tree, "out-link"))
os.symlink("sub", os.path.join(tree, "dir-link"))
os.symlink("nothing", os.path.join(tree, "dangling"))
os.mkfifo(os.path.join(tree, "pipe"))
os.link(os.path.join(tree, "start.sh"), os.path.join(tree, "sub", "hard"))
sweep.TREE = tree
removed, why = sweep.mutate()
names = sorted(os.listdir(tree))
check("the sweep refuses nothing here", why is None)
check(
    "only plain files and folders remain",
    names == ["inner-link", "start.sh", "sub"]
    and all(
        stat.S_ISREG(os.lstat(os.path.join(tree, n)).st_mode)
        or stat.S_ISDIR(os.lstat(os.path.join(tree, n)).st_mode)
        for n in names
    ),
)
with open(os.path.join(tree, "inner-link")) as h:
    check("a link to a file of the folder becomes its copy", h.read() == "#!/bin/sh\n")
check(
    "a hard link becomes a file of its own",
    os.lstat(os.path.join(tree, "sub", "hard")).st_nlink == 1
    and os.lstat(os.path.join(tree, "start.sh")).st_nlink == 1,
)
check(
    "nothing from outside the folder is copied in",
    not any(
        "outside" in read_text(os.path.join(r, f))
        for r, _, fs in os.walk(tree)
        for f in fs
    ),
)
entries, total = sweep.survey()
check(
    "the survey records sizes, modes and digests",
    {e["path"] for e in entries} == {"inner-link", "start.sh", "sub", "sub/hard"}
    and next(e for e in entries if e["path"] == "start.sh")["mode"] == 0o755,
)
os.mkfifo(os.path.join(tree, "late-pipe"))
try:
    sweep.survey()
    check("a pipe found by the survey refuses the folder", False)
except sweep.Refused:
    check("a pipe found by the survey refuses the folder", True)
shutil.rmtree(tree)
shutil.rmtree(outside)

# --- the checking machine's helpers ---------------------------------------------------------------
import verify

order = [
    w["id"]
    for w in verify.turns(
        [{"id": i, "family": i[0]} for i in ("A1", "A2", "A3", "B1", "T1", "T2")]
    )
]
check("families take turns", order == ["A1", "B1", "T1", "A2", "T2", "A3"])
scan = os.path.realpath(tempfile.mkdtemp())
with open(os.path.join(scan, "notes.txt"), "wb") as h:
    h.write(b"see " + verify.PROGRAM_MARK + b"gatewayapi")
check(
    "a text file naming the packages is not a program",
    verify.carries_program(scan) is None,
)
with open(os.path.join(scan, "pr"), "wb") as h:
    h.write(b"\x7fELF" + b"x" * ((1 << 20) - 10) + verify.PROGRAM_MARK + b"gatewayapi")
check(
    "a program built from those packages is found across a read boundary",
    verify.carries_program(scan) == "pr",
)
shutil.rmtree(scan)

failed = [n for n, ok in RESULTS if not ok]
for name, ok in RESULTS:
    print("{}  {}".format("ok  " if ok else "FAIL", name))
print(f"{len(RESULTS) - len(failed)} of {len(RESULTS)} checks pass")
sys.exit(1 if failed else 0)
