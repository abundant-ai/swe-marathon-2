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
gold_entries = {
    "HTTPRoute/t/r1#parent=g/Gateway/e/gw//": {
        "conditions": [["Accepted", "True", "Accepted"]],
        "messages": {},
        "controller": "c",
    },
    "HTTPRoute/t/r1#parent=g/Gateway/e/gw2//": {
        "conditions": [["Accepted", "False", "NotAllowedByListeners"]],
        "messages": {},
        "controller": "c",
    },
    "Gateway/e/gw": {"conditions": [["Accepted", "True", "Accepted"]], "messages": {}},
}
got = dict(gold_entries)
units = score.status_units(gold_entries, ["HTTPRoute/t/r9"], got)
check("all match, silent kept silent", all(f for _, f in units) and len(units) == 4)
got_extra = dict(got)
got_extra["HTTPRoute/t/r1#parent=g/Gateway/e/gw3//"] = {
    "conditions": [],
    "messages": {},
}
units = score.status_units(gold_entries, [], got_extra)
check(
    "an extra parent cancels one matched entry of its route",
    sum(1 for _, f in units if f) == 2 and len(units) == 3,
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

g_out = [
    dict(
        outcome.normal(
            {
                "code": 200,
                "backend": "b1",
                "seen": None,
                "resp": [],
                "body": None,
                "cert": None,
            }
        ),
        id="r1",
    ),
    dict(
        outcome.normal(
            {
                "code": 404,
                "backend": None,
                "seen": None,
                "resp": [],
                "body": "",
                "cert": None,
            }
        ),
        id="r2",
    ),
]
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
}
res_ok = {"synced": True, "statuses": got, "outcomes": g_out}
s, d = score.world_score(gold_world, res_ok)
check("a perfect run scores 1", abs(s - 1.0) < 1e-9)
res_bad_live = dict(res_ok, outcomes=[dict(g_out[0], code=503), g_out[1]])
check(
    "no matching liveness request scores 0",
    score.world_score(gold_world, res_bad_live)[0] == 0,
)
res_unsynced = dict(res_ok, synced=False)
check("an unsynced run scores 0", score.world_score(gold_world, res_unsynced)[0] == 0)
res_focus_miss = dict(res_ok, outcomes=[g_out[0], dict(g_out[1], code=500)])
s2, d2 = score.world_score(gold_world, res_focus_miss)
# focus: 2 status units (both match) and 1 request (miss) -> 0.5*1 + 0.5*0 = 0.5
# rest: 1 status unit (match) and 1 request (match) -> 1.0; world = 0.75*0.5 + 0.25*1 = 0.625
check("focus and rest weighting", abs(s2 - 0.625) < 1e-9)
gold_b = dict(gold_world, family="B", all_focus=True)
s3, _ = score.world_score(gold_b, res_focus_miss)
# all focus: 3/3 statuses, 1/2 requests -> 0.5 + 0.25 = 0.75
check("B worlds weight every unit as focus", abs(s3 - 0.75) < 1e-9)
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

failed = [n for n, ok in RESULTS if not ok]
for name, ok in RESULTS:
    print("{}  {}".format("ok  " if ok else "FAIL", name))
print(f"{len(RESULTS) - len(failed)} of {len(RESULTS)} checks pass")
sys.exit(1 if failed else 0)
