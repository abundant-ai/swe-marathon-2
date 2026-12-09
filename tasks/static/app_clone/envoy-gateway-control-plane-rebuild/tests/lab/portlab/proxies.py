"""The proxy set the platform starts for a file set.

One proxy per Gateway whose GatewayClass names Portreeve's controller, except that all Gateways of
a class whose EnvoyProxy sets `mergeGateways: true` share one proxy. A proxy's `node.cluster` is
`<namespace>/<name>` of its Gateway, or the class name for a merged class.
"""

CONTROLLER = "gateway.envoyproxy.io/gatewayclass-controller"
DEFAULT_NAMESPACE = "envoy-gateway-system"
EG_GROUP = "gateway.envoyproxy.io"


def _ns(obj):
    return (obj.get("metadata") or {}).get("namespace") or DEFAULT_NAMESPACE


def _name(obj):
    return (obj.get("metadata") or {}).get("name") or ""


def proxy_set(objects):
    """objects: iterable of (file, object). Returns a sorted list of
    {"cluster": ..., "gateways": ["ns/name", ...], "merged": bool}."""
    objs = [o for _, o in objects]
    envoy_proxies = {}
    for o in objs:
        if o.get("kind") == "EnvoyProxy":
            envoy_proxies[(_ns(o), _name(o))] = o
    managed = {}
    for o in objs:
        if o.get("kind") != "GatewayClass":
            continue
        spec = o.get("spec") or {}
        if spec.get("controllerName") != CONTROLLER:
            continue
        merged = False
        ref = spec.get("parametersRef") or {}
        if ref.get("kind") == "EnvoyProxy" and ref.get("group") == EG_GROUP:
            ep = envoy_proxies.get(
                (ref.get("namespace") or DEFAULT_NAMESPACE, ref.get("name"))
            )
            if ep is not None and ((ep.get("spec") or {}).get("mergeGateways") is True):
                merged = True
        managed[_name(o)] = merged
    proxies = {}
    for o in objs:
        if o.get("kind") != "Gateway":
            continue
        cls = (o.get("spec") or {}).get("gatewayClassName")
        if cls not in managed:
            continue
        key = f"{_ns(o)}/{_name(o)}"
        cluster = cls if managed[cls] else key
        p = proxies.setdefault(
            cluster, {"cluster": cluster, "gateways": [], "merged": managed[cls]}
        )
        p["gateways"].append(key)
    out = sorted(proxies.values(), key=lambda p: p["cluster"])
    for p in out:
        p["gateways"].sort()
    return out
