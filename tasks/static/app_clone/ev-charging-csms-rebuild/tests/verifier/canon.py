"""Canonical forms of a lab transcript.

- message ids of Switchyard's own calls are dropped (station call ids are the station's own and fixed);
- ids Switchyard chooses (1.6 transactionId, session, command, CDR ids, 2.0.1 remoteStartId) are renamed by
  first appearance in a fixed traversal that never sorts on them (R0.1);
- JSON key order is ignored, and only the fields the rule book or the standard fix are kept (R0.2);
- times are compared as instants; money to the cent; energy and durations as exact decimals (R0.3);
- answers are matched to station calls by message id; Switchyard's calls are kept in order per station;
- API lists without a stated order are sorted on keys Switchyard does not choose.
"""

import json
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")


class Renamer:
    def __init__(self):
        self.spaces = {}

    def rn(self, space, raw):
        if raw is None:
            return None
        m = self.spaces.setdefault(space, {})
        k = json.dumps(raw, sort_keys=True)
        if k not in m:
            m[k] = f"{space}#{len(m) + 1}"
        return m[k]


def T(v, mask=False):
    if mask:
        return "*"
    if v is None:
        return None
    try:
        s = str(v).strip()
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            return "naive:" + str(v)
        return int(d.astimezone(UTC).timestamp())
    except (ValueError, TypeError):
        return "bad:" + str(v)


def M(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "bad:" + str(v)
    try:
        return str(Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return "bad:" + str(v)


def DEC(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "bad:" + str(v)
    try:
        d = Decimal(str(v)).normalize()
        return "0" if d == 0 else str(d)
    except (InvalidOperation, ValueError):
        return "bad:" + str(v)


def g(d, *ks):
    for k in ks:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


# ----------------------------------------------------------------------------------------------- OCPP
def canon_answer(proto, action, ans, R, mask=False):
    if ans is None:
        return ["none"]
    if not isinstance(ans, list) or not ans:
        return ["malformed"]
    if ans[0] == 4:
        return ["E", ans[2] if len(ans) > 2 else None]
    p = ans[2] if len(ans) > 2 and isinstance(ans[2], dict) else {}
    if action == "BootNotification":
        return [p.get("status"), p.get("interval"), T(p.get("currentTime"), mask)]
    if action == "Heartbeat":
        return [T(p.get("currentTime"), mask)]
    if action == "Authorize":
        return [
            g(p, "idTagInfo", "status")
            if proto == "ocpp1.6"
            else g(p, "idTokenInfo", "status")
        ]
    if action == "StartTransaction":
        return [R.rn("tx16", p.get("transactionId")), g(p, "idTagInfo", "status")]
    if action == "StopTransaction":
        return [g(p, "idTagInfo", "status")]
    if action == "TransactionEvent":
        return [
            g(p, "idTokenInfo", "status"),
            M(p.get("totalCost")) if "totalCost" in p else None,
        ]
    if action == "DataTransfer":
        return [p.get("status")]
    return ["ok"]


def canon_call(proto, action, p, R):
    p = p if isinstance(p, dict) else {}
    if action == "ChangeConfiguration":
        return [action, p.get("key"), p.get("value")]
    if action == "SetVariables":
        items = [
            [
                g(i, "component", "name"),
                g(i, "variable", "name"),
                i.get("attributeValue"),
            ]
            for i in p.get("setVariableData") or []
            if isinstance(i, dict)
        ]
        return [action, sorted(items, key=json.dumps)]
    if action == "RemoteStartTransaction":
        return [action, p.get("connectorId"), p.get("idTag")]
    if action == "RemoteStopTransaction":
        return [action, R.rn("tx16", p.get("transactionId"))]
    if action == "RequestStartTransaction":
        return [
            action,
            g(p, "idToken", "idToken"),
            g(p, "idToken", "type"),
            p.get("evseId"),
            R.rn("remote", p.get("remoteStartId")),
        ]
    if action == "RequestStopTransaction":
        return [action, p.get("transactionId")]
    if action == "ChangeAvailability":
        if proto == "ocpp1.6":
            return [action, p.get("connectorId"), p.get("type")]
        return [action, p.get("operationalStatus"), g(p, "evse", "id") or 0]
    if action == "CostUpdated":
        return [action, M(p.get("totalCost")), p.get("transactionId")]
    return [action]


def canon_unmatched(f):
    """A CALLRESULT or CALLERROR from Switchyard that answers no call of the station (R10.1)."""
    if f[0] == 4:
        return ["E", f[1] if len(f) > 1 else None, f[2] if len(f) > 2 else None]
    return ["R", f[1] if len(f) > 1 else None]


# ----------------------------------------------------------------------------------------------- API
def station_c(x):
    if not isinstance(x, dict):
        return "malformed"
    cs = x.get("connectors") if isinstance(x.get("connectors"), list) else []
    return [
        x.get("id"),
        x.get("online"),
        x.get("admission"),
        x.get("last_boot"),
        T(x.get("last_seen")),
        x.get("protocol"),
        sorted(
            [
                [c.get("evse"), c.get("connector"), c.get("status")]
                for c in cs
                if isinstance(c, dict)
            ],
            key=json.dumps,
        ),
    ]


def sessions_c(xs, R, protos):
    if not isinstance(xs, list) or not all(isinstance(x, dict) for x in xs):
        return "malformed"

    def key(x):
        tx = x.get("transaction_id")
        return json.dumps(
            [
                x.get("station"),
                x.get("evse"),
                T(x.get("started_at")),
                x.get("token"),
                tx if isinstance(tx, str) else "",
            ],
            default=str,
        )

    return [session_c(x, R, protos) for x in sorted(xs, key=key)]


def session_c(x, R, protos):
    if not isinstance(x, dict):
        return "malformed"
    tx = x.get("transaction_id")
    if protos.get(x.get("station")) == "ocpp1.6" or not isinstance(tx, str):
        tx = R.rn("tx16", tx)
    c = x.get("cost")
    cc = (
        None
        if c is None
        else (
            [M(c.get("excl_vat")), M(c.get("incl_vat")), c.get("currency")]
            if isinstance(c, dict)
            else "malformed"
        )
    )
    return [
        R.rn("session", x.get("id")),
        x.get("station"),
        x.get("evse"),
        x.get("token"),
        tx,
        T(x.get("started_at")),
        T(x.get("ended_at")),
        x.get("status"),
        DEC(x.get("energy_wh")),
        cc,
    ]


def price_c(p):
    if not isinstance(p, dict):
        return "malformed"
    return [M(p.get("excl_vat")), M(p.get("incl_vat"))]


def period_c(p):
    if not isinstance(p, dict):
        return "malformed"
    dims = p.get("dimensions") if isinstance(p.get("dimensions"), list) else []
    return [
        T(p.get("start_date_time")),
        sorted(
            [
                [d.get("type"), DEC(d.get("volume"))]
                for d in dims
                if isinstance(d, dict)
            ],
            key=json.dumps,
        ),
    ]


def cdr_body(x):
    """A CDR without its own id and session link: the unit compared session by session."""
    if not isinstance(x, dict):
        return "malformed"
    ps = x.get("charging_periods")
    return [
        x.get("station"),
        x.get("token"),
        x.get("tariff"),
        T(x.get("start_date_time")),
        T(x.get("end_date_time")),
        x.get("currency"),
        DEC(x.get("total_energy_wh")),
        DEC(x.get("total_time_s")),
        DEC(x.get("total_parking_time_s")),
        price_c(x.get("total_cost")),
        price_c(x.get("total_energy_cost")),
        price_c(x.get("total_time_cost")),
        price_c(x.get("total_parking_cost")),
        price_c(x.get("total_fixed_cost")),
        [period_c(p) for p in ps] if isinstance(ps, list) else "malformed",
    ]


def cdrs_c(xs, R):
    if not isinstance(xs, list) or not all(isinstance(x, dict) for x in xs):
        return "malformed"
    xs = sorted(
        xs,
        key=lambda x: json.dumps(
            [
                x.get("station"),
                T(x.get("start_date_time")),
                T(x.get("end_date_time")),
                x.get("token"),
            ],
            default=str,
        ),
    )
    return [
        [R.rn("cdr", x.get("id")), R.rn("session", x.get("session"))] + cdr_body(x)
        for x in xs
    ]


def cmd_c(x, R):
    if not isinstance(x, dict):
        return "malformed"
    return [
        R.rn("command", x.get("id")),
        x.get("type"),
        x.get("status"),
        x.get("evse"),
        x.get("token"),
        R.rn("session", x.get("session")),
        x.get("operative"),
    ]


def num_tree(v):
    """A stored tariff, with every number as an exact decimal."""
    if isinstance(v, dict):
        return {k: num_tree(x) for k, x in v.items()}
    if isinstance(v, list):
        return [num_tree(x) for x in v]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return "n:" + DEC(v)
    return v


def canon_api(method, path, status, body, R, protos):
    base = path.split("?")[0].rstrip("/")
    parts = [p for p in base.split("/") if p]
    if len(parts) == 3 and parts[1] == "tariffs":
        if method == "PUT":
            if status == 400:
                return [400, g(body, "error", "code"), g(body, "error", "path")]
            return [status]
        if method == "GET" and status == 200 and isinstance(body, dict):
            return [200, num_tree({k: v for k, v in body.items() if k != "id"})]
        return [status]
    if method == "PUT" or base == "/lab/tick":
        return [status]
    if method == "POST" and len(parts) == 4 and parts[3] == "commands":
        return [status, cmd_c(body, R)] if status == 202 else [status]
    if method != "GET" or status != 200:
        return [status]
    if parts == ["api", "stations"]:
        return [
            200,
            sorted([station_c(x) for x in body], key=json.dumps)
            if isinstance(body, list)
            else "malformed",
        ]
    if len(parts) == 3 and parts[1] == "stations":
        return [200, station_c(body)]
    if len(parts) == 4 and parts[3] == "commands":
        return [
            200,
            [cmd_c(x, R) for x in body] if isinstance(body, list) else "malformed",
        ]
    if parts == ["api", "sessions"]:
        return [200, sessions_c(body, R, protos)]
    if len(parts) == 3 and parts[1] == "sessions":
        return [200, session_c(body, R, protos)]
    if parts == ["api", "cdrs"]:
        return [200, cdrs_c(body, R)]
    if parts == ["api", "alerts"]:
        if not isinstance(body, list):
            return [200, "malformed"]
        return [
            200,
            sorted(
                [
                    [a.get("station"), a.get("kind"), T(a.get("at"))]
                    for a in body
                    if isinstance(a, dict)
                ],
                key=json.dumps,
            ),
        ]
    return [status, body]


# ----------------------------------------------------------------------------------------------- transcript
def step_frames(rec):
    calls, answers, svc_calls, unmatched = [], {}, {}, {}
    frames = rec.get("frames", [])
    call_ids = {
        (fr["st"], fr["f"][1])
        for fr in frames
        if fr["d"] == "out"
        and isinstance(fr["f"], list)
        and len(fr["f"]) > 1
        and fr["f"][0] == 2
    }
    for fr in frames:
        f, st = fr["f"], fr["st"]
        if not isinstance(f, list) or not f:
            if fr["d"] == "in":
                svc_calls.setdefault(st, []).append(["unparsed"])
            continue
        if fr["d"] == "out" and f[0] == 2:
            calls.append((st, f[1], f[2]))
        elif fr["d"] == "in" and f[0] in (3, 4):
            key = (st, f[1] if len(f) > 1 else None)
            if key in call_ids and key not in answers:
                answers[key] = f
            else:
                unmatched.setdefault(st, []).append(canon_unmatched(f))
        elif fr["d"] == "in" and f[0] == 2:
            svc_calls.setdefault(st, []).append(f)
    return calls, answers, svc_calls, unmatched


def _idkey(c):
    try:
        return (c[0], int(c[1]))
    except (ValueError, TypeError):
        return (c[0], 1 << 40)


def protocols(steps):
    """Each station's OCPP version, from its successful connects, top-level or inside parallel lanes."""
    protos = {}
    for rec in steps:
        res = rec.get("result") or {}
        if rec.get("op") == "connect" and res.get("connected"):
            protos[rec["step"]["connect"]] = rec["step"]["protocol"]
        elif rec.get("op") == "parallel":
            for lane, outs in zip(
                rec["step"].get("parallel", []), res.get("parallel", [])
            ):
                for sub, out in zip(lane, outs):
                    if (
                        "connect" in sub
                        and isinstance(out, dict)
                        and out.get("connected")
                    ):
                        protos[sub["connect"]] = sub["protocol"]
    return protos


def canon_steps(steps, mask=False):
    """Returns (per-step canonical list, A0 answer list). An A0 row is [station, message id, action, answer]:
    the station's message ids are its own, so a missing or extra answer does not move the others."""
    R = Renamer()
    protos = {}
    out, a0 = [], []
    for rec in steps:
        step, op, res = rec.get("step", {}), rec.get("op"), rec.get("result") or {}
        if op == "connect" and res.get("connected"):
            protos[step["connect"]] = step["protocol"]
        if op == "parallel":
            protos.update(protocols([rec]))
        calls, answers, svc, unmatched = step_frames(rec)
        c = {"op": op}
        ans = []
        for st, mid, action in sorted(calls, key=_idkey):
            a = canon_answer(protos.get(st), action, answers.get((st, mid)), R, mask)
            ans.append([st, action, a])
            a0.append([st, mid, action, a])
        if ans:
            c["answers"] = ans
        if svc:
            c["calls"] = {
                st: [
                    canon_call(protos.get(st), f[2], f[3] if len(f) > 3 else {}, R)
                    if isinstance(f, list) and len(f) > 2
                    else ["unparsed"]
                    for f in fs
                ]
                for st, fs in sorted(svc.items())
            }
        if unmatched:
            c["other"] = {st: fs for st, fs in sorted(unmatched.items())}
        if op == "api":
            c["api"] = canon_api(
                step["api"], step["path"], res.get("status"), res.get("body"), R, protos
            )
        elif op == "snapshot":
            c["snapshot"] = [
                canon_api("GET", s["path"], s["status"], s["body"], R, protos)
                for s in res.get("snapshot", [])
            ]
        elif op == "connect":
            c["connect"] = [res.get("connected"), res.get("http_status")]
        elif op == "tick":
            c["tick"] = res.get("status")
        elif op == "aborted":
            c["aborted"] = True
        out.append(c)
    return out, a0


def money_of(c):
    """The money-bearing part of one canonical step (R5.11-R5.13): session costs, CDRs, CostUpdated calls and the
    totalCost of TransactionEvent answers. Anything else in the step is left out. None when there is nothing."""
    out = {}
    tx = [
        [st, a[1] if isinstance(a, list) and len(a) > 1 and a[0] != "E" else a]
        for st, action, a in c.get("answers", [])
        if action == "TransactionEvent"
    ]
    if tx:
        out["totalCost"] = tx
    cu = {
        st: [x for x in xs if isinstance(x, list) and x and x[0] == "CostUpdated"]
        for st, xs in (c.get("calls") or {}).items()
    }
    cu = {st: xs for st, xs in cu.items() if xs}
    if cu:
        out["CostUpdated"] = cu
    api = c.get("api")
    if c.get("op") == "api" and isinstance(api, list) and api:
        kind = c.get("path_kind")
        if kind in ("session", "sessions"):
            if api[0] != 200:
                out["sessions"] = [api[0]]
            else:
                rows = [api[1]] if kind == "session" else api[1]
                if not isinstance(rows, list):
                    out["sessions"] = [200, rows]
                else:
                    out["sessions"] = [
                        200,
                        sorted(
                            [
                                [x[1], x[2], x[5], x[9]] if isinstance(x, list) else x
                                for x in rows
                            ],
                            key=json.dumps,
                        ),
                    ]
        elif kind == "cdrs":
            if api[0] != 200 or not isinstance(api[1], list):
                out["cdrs"] = list(api)
            else:
                out["cdrs"] = [
                    200,
                    sorted(
                        [x[2:] if isinstance(x, list) else x for x in api[1]],
                        key=json.dumps,
                    ),
                ]
    return out or None


def money_trace(steps, skip=None):
    """T1: [step index, money] for every step but `skip` (the last CDR list, graded CDR by CDR)."""
    cs = canon_steps(steps)[0]
    out = []
    for i, (rec, c) in enumerate(zip(steps, cs)):
        if i == skip:
            continue
        st = rec.get("step", {})
        if rec.get("op") == "api" and st.get("api") == "GET":
            parts = [p for p in st.get("path", "").split("?")[0].split("/") if p]
            if parts == ["api", "sessions"]:
                c = dict(c, path_kind="sessions")
            elif parts[:2] == ["api", "sessions"] and len(parts) == 3:
                c = dict(c, path_kind="session")
            elif parts == ["api", "cdrs"]:
                c = dict(c, path_kind="cdrs")
        m = money_of(c)
        if m is not None:
            out.append([i, m])
    return out


def last_cdrs(steps):
    """The canonical bodies of the CDRs listed by the program's last GET /api/cdrs."""
    for rec in reversed(steps):
        st = rec.get("step", {})
        if (
            rec.get("op") == "api"
            and st.get("api") == "GET"
            and st.get("path") == "/api/cdrs"
        ):
            body = (rec.get("result") or {}).get("body")
            if (rec.get("result") or {}).get("status") != 200 or not isinstance(
                body, list
            ):
                return []
            return [cdr_body(x) for x in body]
    return []


def canon_final(steps, f2=False):
    """F families: the final snapshot only, renamed afresh. F2 compares commands as multisets."""
    protos = protocols(steps)
    snap = None
    for rec in steps:
        if rec.get("op") == "snapshot" and (rec.get("result") or {}).get("final"):
            snap = rec
    if snap is None:
        return None
    R = Renamer()
    out = []
    for s in snap["result"]["snapshot"]:
        c = canon_api("GET", s["path"], s["status"], s["body"], R, protos)
        if (
            f2
            and s["path"].endswith("/commands")
            and len(c) == 2
            and isinstance(c[1], list)
        ):
            rows = [x for x in c[1] if isinstance(x, list)]
            c = [
                c[0],
                {
                    "params": sorted(
                        [[x[1], x[3], x[4], x[6]] for x in rows], key=json.dumps
                    ),
                    "statuses": sorted([str(x[2]) for x in rows]),
                },
            ]
        out.append([s["path"], c])
    return out


def race_counts(steps):
    counts = {}
    for rec in steps:
        res = rec.get("result") or {}
        lanes = res.get("parallel") if rec.get("op") == "parallel" else None
        items = [r for lane in lanes for r in lane] if lanes else [res]
        for r in items:
            if isinstance(r, dict) and r.get("race"):
                a = r.get("answer")
                st = None
                if isinstance(a, list) and len(a) > 2 and isinstance(a[2], dict):
                    st = g(a[2], "idTagInfo", "status") or g(
                        a[2], "idTokenInfo", "status"
                    )
                counts.setdefault(r["race"], {}).setdefault(str(st), 0)
                counts[r["race"]][str(st)] += 1
    return counts


def obligations(steps, lost):
    """Every station call answered at some point; a lost StartTransaction answer equals its resend's."""
    problems = []
    sent, answered = [], set()
    for rec in steps:
        for fr in rec.get("frames", []):
            f = fr["f"]
            if not isinstance(f, list) or not f:
                continue
            if fr["d"] == "out" and f[0] == 2:
                sent.append(
                    (
                        fr["st"],
                        f[1],
                        f[2],
                        json.dumps(f[3], sort_keys=True) if len(f) > 3 else "",
                    )
                )
            elif fr["d"] == "in" and f[0] in (3, 4):
                answered.add((fr["st"], f[1]))
    for st, mid, action, _ in sent:
        if (st, mid) not in answered:
            problems.append(f"unanswered {st} {mid} {action}")
    for lo in lost:
        if lo["action"] != "StartTransaction":
            continue
        a = lo.get("answer")
        first = (
            g(a[2], "transactionId")
            if isinstance(a, list) and len(a) > 2 and isinstance(a[2], dict)
            else None
        )
        lost_payload = None
        for st, mid, action, pl in sent:
            if (
                st == lo["station"]
                and action == "StartTransaction"
                and isinstance(a, list)
                and mid == a[1]
            ):
                lost_payload = pl
        resend = None
        seen_lost = False
        for rec in steps:
            for fr in rec.get("frames", []):
                f = fr["f"]
                if fr["st"] != lo["station"] or not isinstance(f, list) or not f:
                    continue
                if (
                    fr["d"] == "out"
                    and f[0] == 2
                    and isinstance(a, list)
                    and f[1] == a[1]
                ):
                    seen_lost = True
                elif (
                    seen_lost
                    and fr["d"] == "out"
                    and f[0] == 2
                    and f[2] == "StartTransaction"
                    and json.dumps(f[3], sort_keys=True) == lost_payload
                    and resend is None
                ):
                    resend = f[1]
        got = None
        if resend is not None:
            for rec in steps:
                for fr in rec.get("frames", []):
                    f = fr["f"]
                    if (
                        fr["st"] == lo["station"]
                        and fr["d"] == "in"
                        and isinstance(f, list)
                        and f
                        and f[0] == 3
                        and f[1] == resend
                        and isinstance(f[2], dict)
                    ):
                        got = f[2].get("transactionId")
        if first is None or got != first:
            problems.append(
                f"repeated StartTransaction answered {got!r}, first answer {first!r}"
            )
    return problems


def command_order(steps):
    """F2: per station, the order of command calls on the wire matches the station's command list."""
    protos = protocols(steps)
    problems = []
    snap = None
    for rec in steps:
        if rec.get("op") == "snapshot" and (rec.get("result") or {}).get("final"):
            snap = rec
    if snap is None:
        return ["no final snapshot"]
    wire = {}
    for rec in steps:
        for fr in rec.get("frames", []):
            f = fr["f"]
            if fr["d"] != "in" or not isinstance(f, list) or len(f) < 4 or f[0] != 2:
                continue
            st, a, p = fr["st"], f[2], f[3] if isinstance(f[3], dict) else {}
            if a == "ChangeAvailability":
                if protos.get(st) == "ocpp1.6":
                    k = (
                        "availability",
                        p.get("connectorId"),
                        p.get("type") == "Operative",
                    )
                else:
                    k = (
                        "availability",
                        g(p, "evse", "id") or 0,
                        p.get("operationalStatus") == "Operative",
                    )
            elif a in ("RemoteStartTransaction", "RequestStartTransaction"):
                k = (
                    "remote_start",
                    p.get("connectorId", p.get("evseId")),
                    p.get("idTag") or g(p, "idToken", "idToken"),
                )
            else:
                continue
            lst = wire.setdefault(st, [])
            if k not in lst:
                lst.append(k)
    for s in snap["result"]["snapshot"]:
        parts = [p for p in s["path"].split("/") if p]
        if len(parts) == 4 and parts[3] == "commands" and isinstance(s["body"], list):
            st = parts[2]
            listed = []
            for c in s["body"]:
                if not isinstance(c, dict) or c.get("status") == "queued":
                    continue
                if c.get("type") == "availability":
                    listed.append(
                        ("availability", c.get("evse"), bool(c.get("operative")))
                    )
                elif c.get("type") == "remote_start":
                    listed.append(("remote_start", c.get("evse"), c.get("token")))
            if listed != wire.get(st, []):
                problems.append(
                    f"station {st}: wire order {wire.get(st)!r}, list order {listed!r}"
                )
    return problems


def first_diff(a, b, path="$"):
    if type(a) is not type(b):
        return f"{path}: {json.dumps(a, default=str)[:200]} != {json.dumps(b, default=str)[:200]}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}.{k} missing on one side"
            d = first_diff(a[k], b[k], path + "." + k)
            if d:
                return d
        return None
    if isinstance(a, list):
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        if len(a) != len(b):
            return f"{path}: length {len(a)} != {len(b)}"
        return None
    if a == b:
        return None
    return f"{path}: {json.dumps(a, default=str)[:200]} != {json.dumps(b, default=str)[:200]}"
