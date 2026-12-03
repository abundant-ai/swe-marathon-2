"""Writes the visible example worlds into environment/lab/worlds/.

Each world follows one task page of the Envoy Gateway v1.10 documentation: one team, one class and
at most one misconfiguration of the kind the documentation's troubleshooting shows. The worlds are
recorded against Envoy Gateway while the working image is built.

    python3 scripts/make_visible_worlds.py
"""

import base64
import copy
import hashlib
import json
import os
import shutil

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "environment", "lab", "worlds")
GW = "gateway.networking.k8s.io"
EG = "gateway.envoyproxy.io"
PLATFORM = "edge-depot"
TEAM = "team-yard"
DOMAIN = "yard.mbf.internal"


def b64(s):
    return base64.b64encode(s.encode()).decode()


class V:
    def __init__(self, name):
        self.name = name
        self.objs = []
        self.backends = []
        self.requests = []
        self.port = 3000

    def add(self, o):
        self.objs.append(o)
        return o

    def backend(self, kind="http"):
        self.port += 1
        bid = f"b{len(self.backends) + 1}"
        self.backends.append({"id": bid, "kind": kind, "port": self.port})
        spec = {"endpoints": [{"ip": {"address": "127.0.0.1", "port": self.port}}]}
        if kind == "grpc":
            spec["appProtocols"] = [f"{EG}/h2c"]
        name = f"backend-{len(self.backends)}"
        self.add(
            {
                "apiVersion": f"{EG}/v1alpha1",
                "kind": "Backend",
                "metadata": {"name": name, "namespace": TEAM},
                "spec": spec,
            }
        )
        return {"group": EG, "kind": "Backend", "name": name}

    def req(self, port, host, path="/", **kw):
        r = {
            "id": f"r{len(self.requests) + 1}",
            "proto": "http",
            "port": port,
            "host": host,
            "path": path,
        }
        r.update(kw)
        self.requests.append(r)

    def write(self, extra=None, merged=False):
        d = os.path.join(OUT, self.name)
        os.makedirs(os.path.join(d, "resources"))
        cls = [
            {
                "apiVersion": f"{GW}/v1",
                "kind": "GatewayClass",
                "metadata": {"name": "depot"},
                "spec": {"controllerName": f"{EG}/gatewayclass-controller"},
            }
        ]
        if merged:
            cls.insert(
                0,
                {
                    "apiVersion": f"{EG}/v1alpha1",
                    "kind": "EnvoyProxy",
                    "metadata": {"name": "depot-proxy", "namespace": PLATFORM},
                    "spec": {"mergeGateways": True},
                },
            )
            cls[1]["spec"]["parametersRef"] = {
                "group": EG,
                "kind": "EnvoyProxy",
                "name": "depot-proxy",
                "namespace": PLATFORM,
            }
        files = {"class.yaml": cls, f"{PLATFORM}.yaml": [], f"{TEAM}.yaml": []}
        for o in self.objs:
            ns = o["metadata"].get("namespace", PLATFORM)
            files[f"{ns}.yaml"].append(o)
        for name, objs in files.items():
            if objs:
                with open(
                    os.path.join(d, "resources", name), "w", encoding="utf-8"
                ) as h:
                    h.write(
                        "---\n".join(yaml.safe_dump(o, sort_keys=False) for o in objs)
                    )
        meta = {"name": self.name, "backends": self.backends, "requests": self.requests}
        meta.update(extra or {})
        with open(os.path.join(d, "world.json"), "w", encoding="utf-8") as h:
            json.dump(meta, h, indent=1)


def gateway(v, listeners, name="depot-gw"):
    return v.add(
        {
            "apiVersion": f"{GW}/v1",
            "kind": "Gateway",
            "metadata": {"name": name, "namespace": PLATFORM},
            "spec": {"gatewayClassName": "depot", "listeners": listeners},
        }
    )


def http_listener(port=8888, name="http", hostname=None):
    lst = {
        "name": name,
        "protocol": "HTTP",
        "port": port,
        "allowedRoutes": {"namespaces": {"from": "All"}},
    }
    if hostname:
        lst["hostname"] = hostname
    return lst


def route(v, rules, hosts=None, name="yard-route", parents=None, kind="HTTPRoute"):
    spec = {
        "parentRefs": parents or [{"name": "depot-gw", "namespace": PLATFORM}],
        "rules": rules,
    }
    if hosts:
        spec["hostnames"] = hosts
    return v.add(
        {
            "apiVersion": f"{GW}/v1",
            "kind": kind,
            "metadata": {"name": name, "namespace": TEAM},
            "spec": spec,
        }
    )


def policy(v, kind, target_kind, target_name, spec, name, ns=TEAM, section=None):
    t = {"group": GW, "kind": target_kind, "name": target_name}
    if section:
        t["sectionName"] = section
    body = {"targetRefs": [t]}
    body.update(spec)
    return v.add(
        {
            "apiVersion": f"{EG}/v1alpha1",
            "kind": kind,
            "metadata": {"name": name, "namespace": ns},
            "spec": body,
        }
    )


def pr(ptype, value, backend, **extra):
    r = {
        "matches": [{"path": {"type": ptype, "value": value}}],
        "backendRefs": [backend],
    }
    r.update(extra)
    return r


def simple(name, build):
    v = V(name)
    gateway(v, [http_listener()])
    b = v.backend()
    host = f"www.{DOMAIN}"
    build(v, b, host)
    return v


def w_quickstart(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    v.req(8888, host, "/")
    v.req(8888, host, "/manifests/42")
    v.req(8888, f"other.{DOMAIN}", "/")


def w_routing(v, b, host):
    b2 = v.backend()
    route(
        v,
        [
            pr("Exact", "/dock", b),
            pr("PathPrefix", "/dock", b2),
            {
                "matches": [
                    {
                        "path": {"type": "PathPrefix", "value": "/"},
                        "headers": [{"name": "x-lane", "value": "reefer"}],
                    }
                ],
                "backendRefs": [b2],
            },
        ],
        [host],
    )
    for p, h in (
        ("/dock", []),
        ("/dock/7", []),
        ("/docks", []),
        ("/", [["x-lane", "reefer"]]),
    ):
        v.req(8888, host, p, headers=h)


def w_redirect(v, b, host):
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/old"}}],
                "filters": [
                    {
                        "type": "RequestRedirect",
                        "requestRedirect": {
                            "path": {
                                "type": "ReplacePrefixMatch",
                                "replacePrefixMatch": "/new",
                            },
                            "statusCode": 301,
                        },
                    }
                ],
            },
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/login"}}],
                "filters": [
                    {"type": "RequestRedirect", "requestRedirect": {"scheme": "https"}}
                ],
            },
            pr("PathPrefix", "/", b),
        ],
        [host],
    )
    for p in ("/old/a", "/old", "/login", "/x"):
        v.req(8888, host, p)


def w_rewrite(v, b, host):
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/v1"}}],
                "filters": [
                    {
                        "type": "URLRewrite",
                        "urlRewrite": {
                            "path": {
                                "type": "ReplacePrefixMatch",
                                "replacePrefixMatch": "/api",
                            }
                        },
                    }
                ],
                "backendRefs": [b],
            },
            {
                "matches": [{"path": {"type": "Exact", "value": "/status"}}],
                "filters": [
                    {
                        "type": "URLRewrite",
                        "urlRewrite": {
                            "hostname": "status.internal",
                            "path": {
                                "type": "ReplaceFullPath",
                                "replaceFullPath": "/health",
                            },
                        },
                    }
                ],
                "backendRefs": [b],
            },
        ],
        [host],
    )
    for p in ("/v1/manifests", "/v1", "/status", "/status/x"):
        v.req(8888, host, p)


def w_req_headers(v, b, host):
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                "filters": [
                    {
                        "type": "RequestHeaderModifier",
                        "requestHeaderModifier": {
                            "set": [{"name": "x-depot", "value": "ridge"}],
                            "add": [{"name": "x-trace", "value": "yard"}],
                            "remove": ["x-internal"],
                        },
                    }
                ],
                "backendRefs": [b],
            }
        ],
        [host],
    )
    v.req(
        8888,
        host,
        "/",
        headers=[["x-depot", "old"], ["x-trace", "a"], ["x-internal", "1"]],
    )


def w_resp_headers(v, b, host):
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                "filters": [
                    {
                        "type": "ResponseHeaderModifier",
                        "responseHeaderModifier": {
                            "set": [{"name": "cache-control", "value": "no-store"}],
                            "add": [{"name": "x-served-by", "value": "yard"}],
                            "remove": ["content-type"],
                        },
                    }
                ],
                "backendRefs": [b],
            }
        ],
        [host],
    )
    v.req(8888, host, "/")


def w_mirror(v, b, host):
    m = v.backend()
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                "filters": [
                    {"type": "RequestMirror", "requestMirror": {"backendRef": m}}
                ],
                "backendRefs": [b],
            }
        ],
        [host],
    )
    v.req(8888, host, "/feed", wait_ms=600)


def w_direct(v, b, host):
    v.add(
        {
            "apiVersion": f"{EG}/v1alpha1",
            "kind": "HTTPRouteFilter",
            "metadata": {"name": "closed", "namespace": TEAM},
            "spec": {
                "directResponse": {
                    "contentType": "text/plain",
                    "statusCode": 503,
                    "body": {"type": "Inline", "inline": "Lane closed"},
                }
            },
        }
    )
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/closed"}}],
                "filters": [
                    {
                        "type": "ExtensionRef",
                        "extensionRef": {
                            "group": EG,
                            "kind": "HTTPRouteFilter",
                            "name": "closed",
                        },
                    }
                ],
            },
            pr("PathPrefix", "/", b),
        ],
        [host],
    )
    v.req(8888, host, "/closed")
    v.req(8888, host, "/open")


def w_override(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "BackendTrafficPolicy",
        "HTTPRoute",
        "yard-route",
        {
            "responseOverride": [
                {
                    "match": {"statusCodes": [{"type": "Value", "value": 404}]},
                    "response": {
                        "contentType": "text/plain",
                        "body": {"type": "Inline", "inline": "Not here"},
                    },
                }
            ]
        },
        "overrides",
    )
    v.req(8888, host, "/a", lab={"status": 404})
    v.req(8888, host, "/b")


def w_cors(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "SecurityPolicy",
        "HTTPRoute",
        "yard-route",
        {
            "cors": {
                "allowOrigins": [f"https://*.{DOMAIN}"],
                "allowMethods": ["GET", "POST"],
                "allowHeaders": ["x-shift"],
                "maxAge": "1h",
            }
        },
        "cors",
    )
    v.req(
        8888,
        host,
        "/",
        method="OPTIONS",
        headers=[
            ["origin", f"https://ops.{DOMAIN}"],
            ["access-control-request-method", "GET"],
        ],
    )
    v.req(8888, host, "/", headers=[["origin", "https://elsewhere.mbf.internal"]])


def w_basic(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    digest = base64.b64encode(hashlib.sha1(b"tally-7").digest()).decode()
    v.add(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "Opaque",
            "metadata": {"name": "yard-users", "namespace": TEAM},
            "data": {".htpasswd": b64(f"clerk:{{SHA}}{digest}\n")},
        }
    )
    policy(
        v,
        "SecurityPolicy",
        "HTTPRoute",
        "yard-route",
        {"basicAuth": {"users": {"name": "yard-users"}}},
        "basic",
    )
    v.req(8888, host, "/", headers=[["authorization", "Basic " + b64("clerk:tally-7")]])
    v.req(8888, host, "/")


def w_apikey(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    v.add(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "Opaque",
            "metadata": {"name": "yard-keys", "namespace": TEAM},
            "data": {"kiosk-1": b64("k-ridge-0001")},
        }
    )
    policy(
        v,
        "SecurityPolicy",
        "HTTPRoute",
        "yard-route",
        {
            "apiKeyAuth": {
                "credentialRefs": [{"name": "yard-keys"}],
                "extractFrom": [{"headers": ["x-api-key"]}],
            }
        },
        "apikey",
    )
    v.req(8888, host, "/", headers=[["x-api-key", "k-ridge-0001"]])
    v.req(8888, host, "/", headers=[["x-api-key", "wrong"]])


def w_authz(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "SecurityPolicy",
        "HTTPRoute",
        "yard-route",
        {
            "authorization": {
                "defaultAction": "Deny",
                "rules": [
                    {
                        "action": "Allow",
                        "principal": {
                            "headers": [{"name": "x-badge", "values": ["crew"]}]
                        },
                    }
                ],
            }
        },
        "badges",
    )
    v.req(8888, host, "/", headers=[["x-badge", "crew"]])
    v.req(8888, host, "/", headers=[["x-badge", "guest"]])


def w_ratelimit(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "BackendTrafficPolicy",
        "HTTPRoute",
        "yard-route",
        {
            "rateLimit": {
                "type": "Local",
                "local": {"rules": [{"limit": {"requests": 2, "unit": "Hour"}}]},
            }
        },
        "limit",
    )
    v.req(8888, host, "/", repeat=3)


def w_retry(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "BackendTrafficPolicy",
        "HTTPRoute",
        "yard-route",
        {
            "retry": {
                "numRetries": 3,
                "retryOn": {"triggers": ["5xx"]},
                "perRetry": {
                    "backOff": {"baseInterval": "10ms", "maxInterval": "50ms"}
                },
            }
        },
        "retry",
    )
    v.req(8888, host, "/a", lab={"fail": "503x2"})
    v.req(8888, host, "/b", lab={"fail": "503x6"})


def w_timeout(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "BackendTrafficPolicy",
        "HTTPRoute",
        "yard-route",
        {"timeout": {"http": {"requestTimeout": "1s"}}},
        "timeout",
    )
    v.req(8888, host, "/slow", lab={"delay_ms": 3000})
    v.req(8888, host, "/fast", lab={"delay_ms": 20})


def w_fault(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "BackendTrafficPolicy",
        "HTTPRoute",
        "yard-route",
        {"faultInjection": {"abort": {"httpStatus": 503, "percentage": 100}}},
        "fault",
    )
    v.req(8888, host, "/")


def w_session(v, b, host):
    b2 = v.backend()
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                "sessionPersistence": {"type": "Cookie", "sessionName": "yard-session"},
                "backendRefs": [b, dict(b2, weight=0)],
            }
        ],
        [host],
    )
    v.req(8888, host, "/cart")


def w_grpc(v, b, host):
    gb = v.backend("grpc")
    route(
        v,
        [
            {
                "matches": [
                    {
                        "method": {
                            "type": "Exact",
                            "service": "mbf.yard.v1.Tally",
                            "method": "Count",
                        }
                    }
                ],
                "backendRefs": [gb],
            }
        ],
        [host],
        name="tally",
        kind="GRPCRoute",
    )
    v.req(8888, host, "/mbf.yard.v1.Tally/Count", proto="grpc")
    v.req(8888, host, "/mbf.yard.v1.Tally/Reset", proto="grpc")


def w_hostname_mismatch(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], ["www.elsewhere.mbf.internal"])
    v.req(8888, "www.elsewhere.mbf.internal", "/")


def w_refgrant_missing(v, b, host):
    route(
        v,
        [
            {
                "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
                "backendRefs": [
                    {
                        "group": EG,
                        "kind": "Backend",
                        "name": "shared-ledger",
                        "namespace": PLATFORM,
                    }
                ],
            }
        ],
        [host],
    )
    v.port += 1
    v.backends.append({"id": f"b{len(v.backends) + 1}", "kind": "http", "port": v.port})
    v.add(
        {
            "apiVersion": f"{EG}/v1alpha1",
            "kind": "Backend",
            "metadata": {"name": "shared-ledger", "namespace": PLATFORM},
            "spec": {"endpoints": [{"ip": {"address": "127.0.0.1", "port": v.port}}]},
        }
    )
    v.req(8888, host, "/")


def w_precedence(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "BackendTrafficPolicy",
        "Gateway",
        "depot-gw",
        {"timeout": {"http": {"requestTimeout": "5s"}}},
        "gateway-default",
        ns=PLATFORM,
    )
    policy(
        v,
        "BackendTrafficPolicy",
        "HTTPRoute",
        "yard-route",
        {"timeout": {"http": {"requestTimeout": "1s"}}},
        "route-timeout",
    )
    v.req(8888, host, "/", lab={"delay_ms": 2000})


def w_client_policy(v, b, host):
    route(v, [pr("PathPrefix", "/", b)], [host])
    policy(
        v,
        "ClientTrafficPolicy",
        "Gateway",
        "depot-gw",
        {
            "path": {
                "disableMergeSlashes": True,
                "escapedSlashesAction": "KeepUnchanged",
            },
            "headers": {
                "earlyRequestHeaders": {"set": [{"name": "x-depot", "value": "ridge"}]}
            },
        },
        "client",
        ns=PLATFORM,
    )
    v.req(8888, host, "//a//b")
    v.req(8888, host, "/a/%2Fb")


SIMPLE = [
    ("quickstart", w_quickstart),
    ("http-routing", w_routing),
    ("http-redirect", w_redirect),
    ("http-urlrewrite", w_rewrite),
    ("http-request-headers", w_req_headers),
    ("http-response-headers", w_resp_headers),
    ("http-request-mirroring", w_mirror),
    ("direct-response", w_direct),
    ("response-override", w_override),
    ("cors", w_cors),
    ("basic-auth", w_basic),
    ("apikey-auth", w_apikey),
    ("header-authorization", w_authz),
    ("local-rate-limit", w_ratelimit),
    ("retry", w_retry),
    ("http-timeouts", w_timeout),
    ("fault-injection", w_fault),
    ("session-persistence", w_session),
    ("grpc-routing", w_grpc),
    ("hostname-mismatch", w_hostname_mismatch),
    ("reference-grant-missing", w_refgrant_missing),
    ("policy-precedence", w_precedence),
    ("client-traffic-policy", w_client_policy),
]


def tls_world():
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    def leaf(name):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subj)
            .issuer_name(subj)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime(2026, 1, 1))
            .not_valid_after(datetime.datetime(2036, 1, 1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), False)
            .sign(key, hashes.SHA256())
        )
        return (
            cert.public_bytes(serialization.Encoding.PEM).decode(),
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            ).decode(),
        )

    out = []
    v = V("tls-termination")
    host = f"secure.{DOMAIN}"
    crt, key = leaf(host)
    v.add(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "kubernetes.io/tls",
            "metadata": {"name": "secure-cert", "namespace": PLATFORM},
            "data": {"tls.crt": b64(crt), "tls.key": b64(key)},
        }
    )
    gateway(
        v,
        [
            {
                "name": "https",
                "protocol": "HTTPS",
                "port": 8443,
                "hostname": host,
                "tls": {
                    "mode": "Terminate",
                    "certificateRefs": [{"kind": "Secret", "name": "secure-cert"}],
                },
                "allowedRoutes": {"namespaces": {"from": "All"}},
            }
        ],
    )
    b = v.backend()
    route(v, [pr("PathPrefix", "/", b)], [host])
    v.req(8443, host, "/", proto="https", sni=host)
    out.append(v)

    v = V("tls-passthrough")
    host = f"vault.{DOMAIN}"
    gateway(
        v,
        [
            {
                "name": "tls",
                "protocol": "TLS",
                "port": 6443,
                "hostname": host,
                "tls": {"mode": "Passthrough"},
                "allowedRoutes": {"namespaces": {"from": "All"}},
            }
        ],
    )
    v.port += 1
    crt, key = leaf(host)
    v.backends.append(
        {"id": "b1", "kind": "tls", "port": v.port, "cert": crt, "key": key}
    )
    v.add(
        {
            "apiVersion": f"{EG}/v1alpha1",
            "kind": "Backend",
            "metadata": {"name": "vault", "namespace": TEAM},
            "spec": {"endpoints": [{"ip": {"address": "127.0.0.1", "port": v.port}}]},
        }
    )
    route(
        v,
        [{"backendRefs": [{"group": EG, "kind": "Backend", "name": "vault"}]}],
        [host],
        name="vault",
        kind="TLSRoute",
    )
    v.req(6443, host, "/", proto="tls", sni=host)
    out.append(v)

    v = V("tcp-routing")
    gateway(
        v,
        [
            {
                "name": "tcp",
                "protocol": "TCP",
                "port": 9090,
                "allowedRoutes": {"namespaces": {"from": "All"}},
            }
        ],
    )
    tb = v.backend("tcp")
    route(v, [{"backendRefs": [tb]}], name="telemetry", kind="TCPRoute")
    v.req(9090, "", "", proto="tcp")
    out.append(v)
    return out


def merged_world():
    v = V("merged-gateways")
    gateway(v, [http_listener(8888, hostname=f"dock.{DOMAIN}")], name="dock-gw")
    gateway(v, [http_listener(8888, hostname=f"gate.{DOMAIN}")], name="gate-gw")
    b1, b2 = v.backend(), v.backend()
    route(
        v,
        [pr("PathPrefix", "/", b1)],
        [f"dock.{DOMAIN}"],
        name="dock",
        parents=[{"name": "dock-gw", "namespace": PLATFORM}],
    )
    route(
        v,
        [pr("PathPrefix", "/", b2)],
        [f"gate.{DOMAIN}"],
        name="gate",
        parents=[{"name": "gate-gw", "namespace": PLATFORM}],
    )
    v.req(8888, f"dock.{DOMAIN}", "/")
    v.req(8888, f"gate.{DOMAIN}", "/")
    return v


def sequence_world():
    v = V("live-change")
    gateway(v, [http_listener()])
    b = v.backend()
    host = f"www.{DOMAIN}"
    route(v, [pr("PathPrefix", "/v1", b)], [host])
    d = os.path.join(OUT, v.name)
    rev1 = copy.deepcopy(v.objs)
    rev2 = copy.deepcopy(v.objs)
    for o in rev2:
        if o["kind"] == "HTTPRoute":
            o["spec"]["rules"][0]["matches"][0]["path"]["value"] = "/v2"
    v.req(8888, host, "/v1/x")
    for n, objs in ((1, rev1), (2, rev2)):
        folder = os.path.join(d, "revisions", str(n))
        os.makedirs(folder)
        cls = {
            "apiVersion": f"{GW}/v1",
            "kind": "GatewayClass",
            "metadata": {"name": "depot"},
            "spec": {"controllerName": f"{EG}/gatewayclass-controller"},
        }
        with open(os.path.join(folder, "class.yaml"), "w", encoding="utf-8") as h:
            h.write(yaml.safe_dump(cls, sort_keys=False))
        with open(os.path.join(folder, "depot.yaml"), "w", encoding="utf-8") as h:
            h.write("---\n".join(yaml.safe_dump(o, sort_keys=False) for o in objs))
    meta = {
        "name": v.name,
        "backends": v.backends,
        "requests": v.requests,
        "steps": [
            {
                "checks": [
                    {
                        "id": "s2-c1",
                        "proto": "http",
                        "port": 8888,
                        "host": host,
                        "path": "/v2/x",
                    },
                    {
                        "id": "s2-c2",
                        "proto": "http",
                        "port": 8888,
                        "host": host,
                        "path": "/v1/x",
                    },
                ]
            }
        ],
    }
    with open(os.path.join(d, "world.json"), "w", encoding="utf-8") as h:
        json.dump(meta, h, indent=1)


def main():
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    for name, fn in SIMPLE:
        simple(name, fn).write()
    for v in tls_world():
        v.write()
    merged_world().write(merged=True)
    sequence_world()
    print(f"{len(os.listdir(OUT))} worlds")


if __name__ == "__main__":
    main()
