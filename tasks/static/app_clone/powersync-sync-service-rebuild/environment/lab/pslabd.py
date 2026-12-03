"""The lab: runs PowerSync Service 1.29.1 for `pslab` calls under the project's fixed quota.

It listens on /run/pslab/sock. Each request is one JSON line; each answer is one JSON document.
Calls run one at a time, each on fresh databases and a freshly started service. The quota
(query units and sessions) is charged to the ledger, and the ledger written to disk, before a
call runs; a call the ledger cannot be written for is refused. Whatever PowerSync or Postgres
does with the caller's input is answered and stays charged; only a call the lab itself fails to
carry out is refunded.
"""

import ctypes
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import yaml
from harness import driver, lanes, runs

SOCK_DIR = "/run/pslab"
SOCK = os.path.join(SOCK_DIR, "sock")
STATE = "/var/lib/pslab"
LEDGER = os.path.join(STATE, "ledger.json")
LAUNCH = ["/opt/psref/fieldline-ref"]
ROOTFS = "/opt/psref/rootfs"
ENV = {"FIELDLINE_REF_ROOT": ROOTFS}
# The reference solution installs PowerSync itself; it asks for a readable copy with a key that
# only the solution holds (the lab keeps the key's SHA-256).
RELEASE_KEY = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "release-key.sha256"
)
RELEASE_DIR = "/var/lib/pslab-release"
SEAL_LINE = re.compile(rb"\n//# fl-seal [0-9a-f]{32}\n")
UNITS = 300
SESSIONS = 40
MAX_SCHEMA = 64 * 1024
MAX_CONFIG = 32 * 1024
MAX_REQUEST = 2 * 1024 * 1024
MAX_IDENTITIES = 6
MAX_TRANSACTIONS = 300
MAX_LINES = 20000
MAX_CONNECTS = 24
SESSION_SECONDS = 120
UNREADABLE_UNITS = 4
KEY_TEXT = re.compile(r"(?<![A-Za-z0-9_])[\"']?(query|queries|with)[\"']?[ \t]*:")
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
    """The larger of two counts, at least 1: queries counted on the parsed config (1 per stream
    query, per entry of a stream's queries, per common table expression, per event or
    bucket_definitions query) and `query`, `queries` and `with` keys counted in the text. A config
    whose YAML cannot be read costs at least UNREADABLE_UNITS."""
    in_text = len(KEY_TEXT.findall(config_text))
    try:
        doc = yaml.safe_load(config_text)
    except (yaml.YAMLError, ValueError, RecursionError):
        return max(UNREADABLE_UNITS, in_text)
    return max(1, in_text, _parsed_units(doc))


def _parsed_units(doc):
    if not isinstance(doc, dict):
        return 0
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
    return n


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
        return "the sync config must be at most 32 KB"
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
    connects = 0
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
        if kind in ("connect", "token"):
            connects += 1
    if tx > MAX_TRANSACTIONS:
        return f"at most {MAX_TRANSACTIONS} transactions"
    if connects > MAX_CONNECTS:
        return f"at most {MAX_CONNECTS} connect and token steps"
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

    def _fresh_port(self):
        self.lane.port = free_port()
        self.lane.endpoint.port = self.lane.port

    def validate(self, req):
        schema = req.get("schema", "")
        config = req.get("config")
        if not isinstance(schema, str) or not isinstance(config, str):
            return {"ok": False, "error": "schema and config text are required"}
        if len(schema.encode()) > MAX_SCHEMA:
            return {"ok": False, "error": "the schema must be at most 64 KB"}
        if len(config.encode()) > MAX_CONFIG:
            return {"ok": False, "error": "the sync config must be at most 32 KB"}
        units = query_units(config)
        ok, why = self.ledger.charge(units, 0)
        if not ok:
            return {"ok": False, "error": why, "allowance": self.ledger.left()}
        res = None
        for _attempt in range(2):
            self._fresh_port()
            try:
                got = runs.validate_group(
                    self.lane, PROBE_SCHEMA + schema, [("doc", config)], PROBE_CONFIG
                )
                res = got.get("doc")
            except Exception:  # noqa: BLE001 - the lab's own fault: tried once more, then refunded
                res = None
            if isinstance(res, dict) and res.get("refused") == "start":
                res = None
            if res is not None:
                break
        charged = {"charged_units": units, "allowance": None}
        if res is None:
            self.ledger.refund(units, 0)
            return {
                "ok": False,
                "error": "the lab could not complete this call; nothing was charged",
                "allowance": self.ledger.left(),
            }
        charged["allowance"] = self.ledger.left()
        if res.get("refused") == "sql":
            return {"ok": False, "error": res["error"], **charged}
        if "error" in res:
            text = str(res["error"])
            if text.startswith("status 0:"):
                text = "PowerSync closed the connection without an answer"
            else:
                text = "PowerSync answered with " + text
            return {"ok": False, "error": text, **charged}
        return {"ok": True, "response": clean_validate(res), **charged}

    def run(self, req):
        ep = req.get("episode")
        why = check_episode(ep)
        if why:
            return {"ok": False, "error": why}
        units = query_units(ep["config"])
        ok, why = self.ledger.charge(units, 1)
        if not ok:
            return {"ok": False, "error": why, "allowance": self.ledger.left()}
        self._fresh_port()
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
            rec = runs.session(
                self.lane,
                case,
                mode="plain",
                keep_raw=True,
                caps=caps,
                max_lines=MAX_LINES,
            )
        except Exception:  # noqa: BLE001 - the lab's own fault: refunded
            rec = None
        if not isinstance(rec, dict) or ("conns" not in rec and not rec.get("refused")):
            self.ledger.refund(units, 1)
            return {
                "ok": False,
                "error": "the lab could not complete this call; nothing was charged",
                "allowance": self.ledger.left(),
            }
        charged = {
            "charged_units": units,
            "charged_sessions": 1,
            "allowance": self.ledger.left(),
        }
        if rec.get("refused") == "sql":
            return {"ok": False, "error": rec["error"], **charged}
        if rec.get("refused") == "start":
            return {
                "ok": False,
                "error": "PowerSync did not start with this config and schema",
                **charged,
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
            **charged,
        }

    def handle(self, req):
        call = req.get("call") if isinstance(req, dict) else None
        if call == "allowance":
            return {"ok": True, "allowance": self.ledger.left()}
        if call == "release" and release_allowed(req.get("key")):
            with self.call_lock:
                try:
                    return {"ok": True, "path": release()}
                except OSError as e:
                    return {"ok": False, "error": f"the copy failed: {e.strerror or e}"}
        if call not in ("validate", "run"):
            return {"ok": False, "error": "calls are: validate, run, allowance"}
        with self.call_lock:
            return self.validate(req) if call == "validate" else self.run(req)


def release_allowed(key):
    """True only for the release key, whose SHA-256 the lab keeps."""
    if not isinstance(key, str) or len(key) > 256:
        return False
    try:
        with open(RELEASE_KEY, encoding="ascii") as f:
            want = f.read().split()[0]
    except (OSError, IndexError, UnicodeDecodeError):
        return False
    got = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return hmac.compare_digest(got, want)


def release():
    """A copy of the service's runtime (the musl loader and libraries, Node, the service's /app),
    readable by every account and without the seal lines, in RELEASE_DIR/ref."""
    dst = os.path.join(RELEASE_DIR, "ref")
    if os.path.lexists(dst):
        shutil.rmtree(dst)
    os.makedirs(dst)
    for part in ("lib", "usr/lib", "usr/local/bin/node", "app"):
        src = os.path.join(ROOTFS, part)
        out = os.path.join(dst, part)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, out, symlinks=True)
        else:
            shutil.copy2(src, out, follow_symlinks=False)
    for dirpath, _dirnames, filenames in os.walk(dst):
        os.chmod(dirpath, 0o755)
        for name in filenames:
            p = os.path.join(dirpath, name)
            if os.path.islink(p):
                continue
            if name.endswith(".js"):
                with open(p, "rb") as f:
                    data = f.read()
                if b"//# fl-seal " in data:
                    with open(p, "wb") as f:
                        f.write(SEAL_LINE.sub(b"", data))
            os.chmod(p, 0o755 if os.stat(p).st_mode & 0o111 else 0o644)
    return dst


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
