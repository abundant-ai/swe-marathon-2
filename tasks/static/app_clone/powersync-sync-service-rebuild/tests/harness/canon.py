"""Canonical forms of what a sync service said, so that two services can be compared exactly.

Free in every comparison: bucket names (mapped through one bijection per session), op_id values,
subkeys, how data lines are chunked, how many checkpoint lines a change takes, keepalive lines,
write checkpoint numbers, `ts` and `slot_name`, JSON key order and string escaping inside row
data. Everything else is compared as sent.
"""

import json
import unicodedata

from . import witness as wmod


def norm_msg(text):
    if not isinstance(text, str):
        return None
    return " ".join(unicodedata.normalize("NFC", text).split())


def _int(v):
    return wmod.as_int(v)


# ----- validate responses ----------------------------------------------------------------------


def canon_table(t):
    if not isinstance(t, dict):
        return ["?"]
    errs = []
    for e in t.get("errors") or []:
        if isinstance(e, dict):
            errs.append([e.get("level"), norm_msg(e.get("message"))])
    errs.sort(key=lambda x: json.dumps(x))
    rid = t.get("replication_id")
    return [
        t.get("schema"),
        t.get("name"),
        t.get("pattern"),
        list(rid) if isinstance(rid, list) else rid,
        bool(t.get("data_queries")),
        bool(t.get("parameter_queries")),
        errs,
    ]


def canon_validate(resp):
    """{'errors': [[level, start, end, message]...], 'tables': [...]} (both sorted)."""
    if not isinstance(resp, dict):
        return None
    errors = []
    for e in resp.get("errors") or []:
        if not isinstance(e, dict):
            errors.append(["?", None, None, None])
            continue
        loc = e.get("location") if isinstance(e.get("location"), dict) else {}
        errors.append(
            [
                e.get("level"),
                _int(loc.get("start_offset")),
                _int(loc.get("end_offset")),
                norm_msg(e.get("message")),
            ]
        )
    errors.sort(key=lambda x: json.dumps(x))
    tables = []
    for c in resp.get("connections") or []:
        if isinstance(c, dict):
            for t in c.get("tables") or []:
                tables.append(canon_table(t))
    tables.sort(key=lambda x: json.dumps(x))
    return {"errors": errors, "tables": tables}


# ----- bucket bijection ------------------------------------------------------------------------


def _reason(sub, streams, req_subs):
    if not isinstance(sub, dict):
        return "?"
    if "default" in sub:
        i = _int(sub.get("default"))
        if i is not None and 0 <= i < len(streams) and isinstance(streams[i], dict):
            return "d:" + str(streams[i].get("name"))
        return "d:?"
    if "sub" in sub:
        i = _int(sub.get("sub"))
        if i is not None and 0 <= i < len(req_subs) and isinstance(req_subs[i], dict):
            s = req_subs[i]
            return "s:{}:{}".format(
                s.get("stream"), json.dumps(s.get("parameters"), sort_keys=True)
            )
        return "s:?"
    return "?"


def reasons_of(desc, streams, req_subs):
    subs = desc.get("subscriptions") if isinstance(desc, dict) else None
    if not isinstance(subs, list):
        return []
    return sorted({_reason(s, streams, req_subs) for s in subs})


def _walk(conn):
    """Yield (index, pos, line, streams, request subscriptions) over a connection's lines."""
    connects = sorted(conn.get("connects") or [], key=lambda c: c[1])
    ci = 0
    req_subs = []
    streams = []
    for idx, (pos, line) in enumerate(conn.get("lines") or []):
        while ci < len(connects) and connects[ci][1] <= idx:
            req = connects[ci][2] if len(connects[ci]) > 2 else {}
            req_subs = (req or {}).get("subscriptions") or []
            ci += 1
        if isinstance(line, dict) and isinstance(line.get("checkpoint"), dict):
            s = line["checkpoint"].get("streams")
            streams = s if isinstance(s, list) else []
        yield idx, pos, line, streams, req_subs


def profile(record):
    prof = {}
    for cname, conn in (record.get("conns") or {}).items():
        for _, _, line, streams, req_subs in _walk(conn):
            if not isinstance(line, dict):
                continue
            descs = []
            if isinstance(line.get("checkpoint"), dict):
                descs = line["checkpoint"].get("buckets") or []
            elif isinstance(line.get("checkpoint_diff"), dict):
                descs = line["checkpoint_diff"].get("updated_buckets") or []
            for d in descs:
                if not isinstance(d, dict) or not isinstance(d.get("bucket"), str):
                    continue
                p = prof.setdefault(
                    d["bucket"],
                    {"receivers": set(), "reasons": set(), "objects": set()},
                )
                p["receivers"].add(cname)
                p["reasons"].update(reasons_of(d, streams, req_subs))
            if isinstance(line.get("data"), dict) and isinstance(
                line["data"].get("bucket"), str
            ):
                p = prof.setdefault(
                    line["data"]["bucket"],
                    {"receivers": set(), "reasons": set(), "objects": set()},
                )
                for op in line["data"].get("data") or []:
                    if isinstance(op, dict) and op.get("op") == "PUT":
                        p["objects"].add(
                            (str(op.get("object_type")), str(op.get("object_id")))
                        )
        for cap in conn.get("captures") or []:
            for name in cap.get("target") or {}:
                p = prof.setdefault(
                    name, {"receivers": set(), "reasons": set(), "objects": set()}
                )
                p["receivers"].add(cname)
            for name, rows in (cap.get("rows") or {}).items():
                p = prof.setdefault(
                    name, {"receivers": set(), "reasons": set(), "objects": set()}
                )
                for r in rows:
                    p["objects"].add((r[0], r[1]))
    return prof


def _key(p):
    return json.dumps([sorted(p["receivers"]), sorted(p["reasons"])])


def labels(truth_prof, cand_prof):
    """(truth name -> label, candidate name -> label); unmatched candidate buckets get 'X…' labels."""
    order = sorted(
        truth_prof,
        key=lambda n: (_key(truth_prof[n]), sorted(truth_prof[n]["objects"]), n),
    )
    tlab = {n: f"B{i}" for i, n in enumerate(order)}
    groups = {}
    for n, p in truth_prof.items():
        groups.setdefault(_key(p), ([], []))[0].append(n)
    for n, p in cand_prof.items():
        groups.setdefault(_key(p), ([], []))[1].append(n)
    clab = {}
    for key in sorted(groups):
        tnames, cnames = groups[key]
        pairs = []
        for t in tnames:
            for c in cnames:
                ov = len(truth_prof[t]["objects"] & cand_prof[c]["objects"])
                pairs.append((-ov, tlab[t], c, t))
        pairs.sort()
        used_t, used_c = set(), set()
        for _, _, c, t in pairs:
            if t in used_t or c in used_c:
                continue
            used_t.add(t)
            used_c.add(c)
            clab[c] = tlab[t]
    for c in cand_prof:
        clab.setdefault(c, "X:" + c)
    return tlab, clab


# ----- operation windows -----------------------------------------------------------------------


def _op(op):
    if not isinstance(op, dict):
        return ["?"]
    kind = op.get("op")
    if kind == "PUT":
        return [
            "PUT",
            str(op.get("object_type")),
            str(op.get("object_id")),
            wmod.canon_json(op.get("data")),
            wmod.as_u32(op.get("checksum")),
        ]
    if kind == "REMOVE":
        return ["REMOVE", str(op.get("object_type")), str(op.get("object_id"))]
    if kind in ("MOVE", "CLEAR"):
        return [kind]
    return ["?", str(kind)]


def _streams(streams):
    out = []
    for s in streams or []:
        if not isinstance(s, dict):
            out.append("?")
            continue
        errs = sorted(
            json.dumps([e.get("subscription"), norm_msg(e.get("message"))])
            for e in (s.get("errors") or [])
            if isinstance(e, dict)
        )
        out.append([s.get("name"), bool(s.get("is_default")), errs])
    return out


def windows(conn, lab):
    """The canonical window ending at each barrier mark of one connection."""
    marks = [m[1] for m in (conn.get("marks") or [])]
    out = []
    target = {}
    start = 0
    lines = list(_walk(conn))
    for end in marks:
        full = False
        win_streams = None
        ops = {}
        removed = set()
        partials = set()
        for _idx, _, line, streams, req_subs in lines[start:end]:
            if not isinstance(line, dict) or len(line) != 1:
                ops.setdefault("?", []).append(["unparseable"])
                continue
            kind, body = next(iter(line.items()))
            if not isinstance(body, dict):
                continue
            if kind == "checkpoint":
                full = True
                win_streams = _streams(body.get("streams"))
                target = {}
                for d in body.get("buckets") or []:
                    if isinstance(d, dict):
                        target[lab.get(d.get("bucket"), "?")] = [
                            _int(d.get("count")),
                            _int(d.get("priority")),
                            reasons_of(d, streams, req_subs),
                        ]
            elif kind == "checkpoint_diff":
                for d in body.get("updated_buckets") or []:
                    if isinstance(d, dict):
                        target[lab.get(d.get("bucket"), "?")] = [
                            _int(d.get("count")),
                            _int(d.get("priority")),
                            reasons_of(d, streams, req_subs),
                        ]
                for name in body.get("removed_buckets") or []:
                    label = lab.get(name, "?")
                    target.pop(label, None)
                    removed.add(label)
            elif kind == "data":
                label = lab.get(body.get("bucket"), "?")
                ops.setdefault(label, []).extend(
                    _op(o) for o in (body.get("data") or [])
                )
            elif kind == "partial_checkpoint_complete":
                partials.add(_int(body.get("priority")))
        if full:
            ops = {k: sorted(v, key=lambda x: json.dumps(x)) for k, v in ops.items()}
        out.append(
            {
                "full": full,
                "streams": win_streams,
                "ops": ops,
                "end": {k: target[k] for k in sorted(target)},
                "removed": sorted(removed),
                "partials": sorted(p for p in partials if p is not None),
            }
        )
        start = end
    return out


def canon_window_text(w):
    return json.dumps(w, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# ----- states at a barrier ---------------------------------------------------------------------


def identity_state(conn, capture, lab):
    """A connection's buckets at one capture: label -> [count, priority, reasons, rows] plus streams."""
    req_subs = []
    for c in sorted(conn.get("connects") or [], key=lambda c: c[1]):
        req_subs = (c[2] if len(c) > 2 else {}).get("subscriptions") or []
    streams = capture.get("streams") or []
    buckets = {}
    for name, d in (capture.get("target") or {}).items():
        rows = (capture.get("rows") or {}).get(name) or []
        buckets[lab.get(name, "?")] = [
            d.get("count"),
            d.get("priority"),
            reasons_of(d, streams, req_subs),
            sorted(map(list, rows)),
        ]
    union = sorted(
        {tuple(r) for rows in (capture.get("rows") or {}).values() for r in rows}
    )
    return {
        "buckets": {k: buckets[k] for k in sorted(buckets)},
        "streams": _streams(streams),
        "union": [list(r) for r in union],
    }


def cell_tokens(capture, table):
    """{object_id: {column: token}} for the rows of one table held at a capture."""
    out = {}
    for rows in (capture.get("rows") or {}).values():
        for otype, oid, data in rows:
            if otype != table:
                continue
            try:
                obj = json.loads(data)
            except ValueError:
                obj = None
            if not isinstance(obj, dict):
                out[oid] = {}
                continue
            out[oid] = {
                k: json.dumps(v, sort_keys=True, ensure_ascii=False)
                for k, v in obj.items()
            }
    return out
