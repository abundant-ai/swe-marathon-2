"""The lab: runs PowerSync Service 1.29.1 for `pslab` calls under the licence's call allowance.

It listens on /run/pslab/sock. Each request is one JSON line; each answer is one JSON document.
Calls run one at a time, each on fresh databases and a freshly started service. The allowance
(query units and sessions) is charged to the ledger, and the ledger written to disk, before a
call runs; a call the ledger cannot be written for is refused.
"""

import ctypes
import json
import os
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import yaml
from harness import driver, families, lanes

SOCK_DIR = "/run/pslab"
SOCK = os.path.join(SOCK_DIR, "sock")
STATE = "/var/lib/pslab"
LEDGER = os.path.join(STATE, "ledger.json")
LAUNCH = ["/opt/psref/fieldline-ref"]
ENV = {"FIELDLINE_REF_ROOT": "/opt/psref/rootfs"}
UNITS = 300
SESSIONS = 40
MAX_SCHEMA = 64 * 1024
MAX_CONFIG = 16 * 1024
MAX_REQUEST = 2 * 1024 * 1024
MAX_IDENTITIES = 6
MAX_TRANSACTIONS = 300
MAX_LINES = 20000
SESSION_SECONDS = 120
# Validation calls start the service on a config of their own, over one table kept apart from yours.
PROBE_SCHEMA = "CREATE SCHEMA fieldline_lab;\nCREATE TABLE fieldline_lab.probe (id text PRIMARY KEY);\n"
PROBE_CONFIG = "config:\n  edition: 3\n\nstreams:\n  lab_probe:\n    query: SELECT id FROM fieldline_lab.probe\n"
OPS = {
    "connect",
    "disconnect",
    "token",
    "sql",
    "begin",
    "commit",
    "upload",
    "barrier",
    "compact",
    "pause",
}


def no_dumps():
    try:
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
    except (OSError, AttributeError):
        pass


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def query_units(config_text):
    """1 per stream query, per common table expression and per event query; at least 1."""
    try:
        doc = yaml.safe_load(config_text)
    except yaml.YAMLError:
        return 1
    if not isinstance(doc, dict):
        return 1
    n = 0
    if isinstance(doc.get("with"), dict):
        n += len(doc["with"])
    for st in (
        (doc.get("streams") or {}).values()
        if isinstance(doc.get("streams"), dict)
        else []
    ):
        if not isinstance(st, dict):
            continue
        if "query" in st:
            n += 1
        if isinstance(st.get("queries"), list):
            n += len(st["queries"])
        if isinstance(st.get("with"), dict):
            n += len(st["with"])
    for ev in (
        (doc.get("event_definitions") or {}).values()
        if isinstance(doc.get("event_definitions"), dict)
        else []
    ):
        if isinstance(ev, dict) and isinstance(ev.get("payloads"), list):
            n += len(ev["payloads"])
    for b in (
        (doc.get("bucket_definitions") or {}).values()
        if isinstance(doc.get("bucket_definitions"), dict)
        else []
    ):
        if isinstance(b, dict):
            for key in ("data", "parameters"):
                v = b.get(key)
                n += len(v) if isinstance(v, list) else (1 if v else 0)
    return max(1, n)


class Ledger:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {"units_used": 0, "sessions_used": 0, "calls": 0}

    def _write(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        fd = os.open(os.path.dirname(self.path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def charge(self, units, sessions):
        """True when the charge fits and is on disk."""
        with self.lock:
            if (
                self.data["units_used"] + units > UNITS
                or self.data["sessions_used"] + sessions > SESSIONS
            ):
                return (
                    False,
                    "this call needs {} query units and {} sessions; {} units and {} sessions are left".format(
                        units,
                        sessions,
                        UNITS - self.data["units_used"],
                        SESSIONS - self.data["sessions_used"],
                    ),
                )
            before = dict(self.data)
            self.data["units_used"] += units
            self.data["sessions_used"] += sessions
            self.data["calls"] += 1
            try:
                self._write()
            except OSError:
                self.data = before
                return False, "the lab could not record this call, so it was not run"
            return True, ""

    def refund(self, units, sessions):
        with self.lock:
            self.data["units_used"] = max(0, self.data["units_used"] - units)
            self.data["sessions_used"] = max(0, self.data["sessions_used"] - sessions)
            try:
                self._write()
            except OSError:
                pass

    def left(self):
        with self.lock:
            return {
                "query_units_left": UNITS - self.data["units_used"],
                "sessions_left": SESSIONS - self.data["sessions_used"],
                "query_units": UNITS,
                "sessions": SESSIONS,
            }


def clean_validate(resp):
    out = {"errors": [], "connections": []}
    for e in resp.get("errors") or []:
        if isinstance(e, dict):
            out["errors"].append({k: v for k, v in e.items() if k != "ts"})
    for c in resp.get("connections") or []:
        if isinstance(c, dict):
            tables = []
            for t in c.get("tables") or []:
                if isinstance(t, dict):
                    t = dict(t)
                    t["errors"] = [
                        {k: v for k, v in e.items() if k != "ts"}
                        for e in t.get("errors") or []
                        if isinstance(e, dict)
                    ]
                    tables.append(t)
            out["connections"].append(
                {"id": c.get("id"), "tag": c.get("tag"), "tables": tables}
            )
    return out


def check_episode(ep):
    if not isinstance(ep, dict):
        return "the session file must hold a JSON object"
    for key in ("schema", "rows", "config"):
        if key in ep and not isinstance(ep[key], str):
            return f"'{key}' must be a string"
    if not isinstance(ep.get("config"), str):
        return "'config' (the sync config text) is required"
    if (
        len(ep.get("schema", "").encode()) > MAX_SCHEMA
        or len(ep.get("rows", "").encode()) > MAX_SCHEMA
    ):
        return "schema and rows must each be at most 64 KB"
    if len(ep["config"].encode()) > MAX_CONFIG:
        return "the sync config must be at most 16 KB"
    idents = ep.get("identities") or {}
    if not isinstance(idents, dict) or len(idents) > MAX_IDENTITIES:
        return f"at most {MAX_IDENTITIES} identities"
    for name, ident in idents.items():
        if not isinstance(ident, dict) or not isinstance(ident.get("claims", {}), dict):
            return (
                f"identity {name!r} must be an object with optional 'sub' and 'claims'"
            )
    tl = ep.get("timeline")
    if not isinstance(tl, list):
        return "'timeline' must be a list of steps"
    tx = 0
    for i, op in enumerate(tl):
        if not isinstance(op, dict) or op.get("op") not in OPS:
            return f"step {i}: unknown step"
        kind = op["op"]
        if kind in ("sql", "begin", "upload"):
            if not isinstance(op.get("statements"), list) or not all(
                isinstance(x, str) for x in op["statements"]
            ):
                return f"step {i}: 'statements' must be a list of strings"
            tx += 1
        if kind in ("connect", "disconnect", "upload") and not isinstance(
            op.get("conn"), str
        ):
            return f"step {i}: 'conn' is required"
        if kind == "connect":
            ident = op.get("identity", op.get("conn"))
            if ident not in idents and len(set(idents) | {ident}) > MAX_IDENTITIES:
                return f"step {i}: at most {MAX_IDENTITIES} identities"
        if kind == "token" and op.get("identity") not in idents:
            return f"step {i}: unknown identity"
    if tx > MAX_TRANSACTIONS:
        return f"at most {MAX_TRANSACTIONS} transactions"
    return None


class Lab:
    def __init__(self):
        self.ledger = Ledger(LEDGER)
        self.lane = lanes.Lane(
            0,
            os.path.join(STATE, "work"),
            LAUNCH,
            user=None,
            pg_owner="psref",
            pg_port=free_port(),
            svc_port=free_port(),
            extra_env=ENV,
        )
        self.call_lock = threading.Lock()

    def start(self):
        self.lane.setup()

    def validate(self, req):
        schema = req.get("schema", "")
        config = req.get("config")
        if not isinstance(schema, str) or not isinstance(config, str):
            return {"ok": False, "error": "schema and config text are required"}
        if len(schema.encode()) > MAX_SCHEMA:
            return {"ok": False, "error": "the schema must be at most 64 KB"}
        if len(config.encode()) > MAX_CONFIG:
            return {"ok": False, "error": "the sync config must be at most 16 KB"}
        units = query_units(config)
        ok, why = self.ledger.charge(units, 0)
        if not ok:
            return {"ok": False, "error": why, "allowance": self.ledger.left()}
        self.lane.port = free_port()
        self.lane.endpoint.port = self.lane.port
        try:
            got = families.validate_group(
                self.lane,
                PROBE_SCHEMA + schema,
                [("doc", config)],
                PROBE_CONFIG,
                raw=True,
            )
        except Exception as e:  # noqa: BLE001 - the schema did not load: report Postgres's own message
            return {
                "ok": False,
                "error": f"the schema could not be loaded: {str(e)[:2000]}",
                "charged_units": units,
                "allowance": self.ledger.left(),
            }
        res = got.get("doc")
        if not isinstance(res, dict) or "error" in res:
            self.ledger.refund(units, 0)
            return {
                "ok": False,
                "error": "the lab could not complete this call; nothing was charged",
                "allowance": self.ledger.left(),
            }
        return {
            "ok": True,
            "response": clean_validate(res),
            "charged_units": units,
            "allowance": self.ledger.left(),
        }

    def run(self, req):
        ep = req.get("episode")
        why = check_episode(ep)
        if why:
            return {"ok": False, "error": why}
        units = query_units(ep["config"])
        ok, why = self.ledger.charge(units, 1)
        if not ok:
            return {"ok": False, "error": why, "allowance": self.ledger.left()}
        self.lane.port = free_port()
        self.lane.endpoint.port = self.lane.port
        caps = driver.Caps(
            connect=60.0,
            barrier=30.0,
            compact=60.0,
            episode=SESSION_SECONDS,
            idle=120.0,
        )
        case = {
            "schema": ep.get("schema", ""),
            "seed": ep.get("rows", ""),
            "config": ep["config"],
            "identities": ep.get("identities") or {},
            "timeline": ep["timeline"],
        }
        if ep.get("checkpoints") == "checkpoint-request":
            case["barrier_route"] = "checkpoint-request"
        try:
            rec = families.session(
                self.lane,
                case,
                mode="plain",
                keep_raw=True,
                caps=caps,
                max_lines=MAX_LINES,
            )
        except Exception as e:  # noqa: BLE001 - the schema or rows did not load
            return {
                "ok": False,
                "error": f"the schema or rows could not be loaded: {str(e)[:2000]}",
                "charged_units": units,
                "charged_sessions": 1,
                "allowance": self.ledger.left(),
            }
        if not isinstance(rec, dict) or "conns" not in rec:
            self.ledger.refund(units, 1)
            return {
                "ok": False,
                "error": "the lab could not complete this call; nothing was charged",
                "allowance": self.ledger.left(),
            }
        conns = {}
        for name, c in rec["conns"].items():
            conns[name] = {"lines": c["raw"], "reconnects": c.get("reopened", 0)}
        return {
            "ok": True,
            "stopped_at_step": rec.get("failed_at"),
            "stop_reason": rec.get("error"),
            "connections": conns,
            "uploads": rec.get("uploads"),
            "notes": rec.get("notes"),
            "charged_units": units,
            "charged_sessions": 1,
            "allowance": self.ledger.left(),
        }

    def handle(self, req):
        call = req.get("call") if isinstance(req, dict) else None
        if call == "allowance":
            return {"ok": True, "allowance": self.ledger.left()}
        if call not in ("validate", "run"):
            return {"ok": False, "error": "calls are: validate, run, allowance"}
        with self.call_lock:
            return self.validate(req) if call == "validate" else self.run(req)


def serve(lab):
    os.makedirs(SOCK_DIR, exist_ok=True)
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o666)
    srv.listen(8)

    def client(conn):
        try:
            conn.settimeout(30)
            buf = b""
            while b"\n" not in buf and len(buf) <= MAX_REQUEST:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
            if len(buf) > MAX_REQUEST:
                answer = {"ok": False, "error": "request larger than 2 MB"}
            else:
                try:
                    req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    req = None
                conn.settimeout(None)
                answer = (
                    lab.handle(req)
                    if req is not None
                    else {"ok": False, "error": "unreadable request"}
                )
            conn.sendall(json.dumps(answer, ensure_ascii=False).encode("utf-8") + b"\n")
        except OSError:
            pass
        finally:
            conn.close()

    while True:
        conn, _ = srv.accept()
        threading.Thread(target=client, args=(conn,), daemon=True).start()


def main():
    no_dumps()
    os.umask(0o077)
    lab = Lab()
    for attempt in range(5):
        try:
            lab.start()
            break
        except Exception:  # noqa: BLE001 - retried a few times, then the supervisor restarts the lab
            time.sleep(2 + attempt * 2)
    else:
        return 1
    serve(lab)
    return 0


if __name__ == "__main__":
    sys.exit(main())
