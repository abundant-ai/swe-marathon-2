"""Reading Portreeve's `/v1/statuses` document into status entries.

An entry is one of: a resource's own conditions (GatewayClass, Gateway, Backend, ...), one Gateway
listener, one parent of a route, or one ancestor of a policy. Each entry is keyed so that the same
entry from two documents can be paired:

    Gateway/<ns>/<name>
    Gateway/<ns>/<name>#listener=<listener name>
    HTTPRoute/<ns>/<name>#parent=<group>/<kind>/<ns>/<name>/<sectionName>/<port>
    SecurityPolicy/<ns>/<name>#ancestor=<group>/<kind>/<ns>/<name>/<sectionName>

Omitted parentRef and ancestorRef fields take their Gateway API defaults (group
gateway.networking.k8s.io, kind Gateway, the resource's own namespace). `lastTransitionTime` and
`observedGeneration` are ignored.
"""

GW_GROUP = "gateway.networking.k8s.io"


class StatusError(Exception):
    pass


def _list_of_objects(raw, what):
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise StatusError(f"{what} is not a list of objects")
    return raw


def _int(raw, what):
    if raw is None or raw == "":
        return 0
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        raise StatusError(f"{what} is not a number")
    try:
        return int(raw)
    except ValueError as e:
        raise StatusError(f"{what} is not a number") from e


def _cond_list(raw):
    conds, messages = [], {}
    if raw is not None and not isinstance(raw, list):
        raise StatusError("conditions is not a list")
    for c in raw or []:
        if not isinstance(c, dict):
            raise StatusError("a condition is not an object")
        t = str(c.get("type", ""))
        conds.append([t, str(c.get("status", "")), str(c.get("reason", ""))])
        messages[t] = str(c.get("message", ""))
    return sorted(conds), messages


def _ref_key(ref, own_ns, with_port):
    if not isinstance(ref, dict):
        raise StatusError("a parentRef or ancestorRef is not an object")
    parts = [
        ref.get("group") or GW_GROUP,
        ref.get("kind") or "Gateway",
        ref.get("namespace") or own_ns,
        ref.get("name") or "",
        ref.get("sectionName") or "",
    ]
    if with_port:
        port = ref.get("port")
        parts.append("" if port in (None, "") else str(port))
    return "/".join(str(p) for p in parts)


def entries_of(doc):
    """doc: the parsed /v1/statuses body. Returns {key: entry}."""
    if not isinstance(doc, dict) or not isinstance(doc.get("resources"), list):
        raise StatusError("the document has no resources list")
    out = {}
    for res in doc["resources"]:
        if not isinstance(res, dict):
            raise StatusError("a resource is not an object")
        kind = str(res.get("kind", ""))
        ns = str(res.get("namespace") or "")
        name = str(res.get("name", ""))
        status = res.get("status") or {}
        if not isinstance(status, dict):
            raise StatusError("a status is not an object")
        base = f"{kind}/{ns}/{name}"
        if status.get("conditions"):
            conds, msgs = _cond_list(status["conditions"])
            out[base] = {"conditions": conds, "messages": msgs}
        for lst in _list_of_objects(status.get("listeners"), "listeners"):
            conds, msgs = _cond_list(lst.get("conditions"))
            kinds = sorted(
                "{}/{}".format(k.get("group") or GW_GROUP, k.get("kind", ""))
                for k in _list_of_objects(lst.get("supportedKinds"), "supportedKinds")
            )
            out["{}#listener={}".format(base, lst.get("name", ""))] = {
                "conditions": conds,
                "messages": msgs,
                "kinds": kinds,
                "attached": _int(lst.get("attachedRoutes"), "attachedRoutes"),
            }
        for par in _list_of_objects(status.get("parents"), "parents"):
            conds, msgs = _cond_list(par.get("conditions"))
            key = "{}#parent={}".format(base, _ref_key(par.get("parentRef"), ns, True))
            out[key] = {
                "conditions": conds,
                "messages": msgs,
                "controller": str(par.get("controllerName", "")),
            }
        for anc in _list_of_objects(status.get("ancestors"), "ancestors"):
            conds, msgs = _cond_list(anc.get("conditions"))
            key = "{}#ancestor={}".format(
                base, _ref_key(anc.get("ancestorRef"), ns, False)
            )
            out[key] = {
                "conditions": conds,
                "messages": msgs,
                "controller": str(anc.get("controllerName", "")),
            }
    return out


def resource_of(key):
    return key.split("#", 1)[0]
