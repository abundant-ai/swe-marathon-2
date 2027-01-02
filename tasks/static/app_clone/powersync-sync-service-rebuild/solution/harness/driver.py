"""Run one session (an episode's timeline) against a running sync service.

Each connection is a raw client: one /sync/stream request read line by line on its own thread,
with a Witness keeping its buckets. The timeline's ops run in order on the calling thread:

  connect     open (or reopen, resuming from the client's buckets) a connection
  disconnect  close it; the client keeps its buckets
  token       new claims for an identity; its open connections reconnect with a new token
  sql         one transaction on a writer session, committed
  begin       statements on a writer session, left uncommitted
  commit      commit a writer session's open transaction
  upload      one transaction, then a checkpoint request for the connection's user and client
  barrier     a checkpoint request for every open connection, then a wait until each has
              completed a checkpoint carrying it (quiescence)
  compact     run the service's compaction command to the end
  pause       wait a few milliseconds

A line is stamped with the index of the op running (or last run) when it arrived. In "every"
mode a barrier follows every op that can change what a client holds. A line is at most 4 MiB, and
all the connections of a session together read at most `byte_budget` bytes; a connection past
either limit is closed. With `soft_connect`, a connection that never gets a checkpoint is noted
and left closed instead of ending the session.
"""

import json
import socket
import threading
import time

from . import witness as wmod

MAX_LINE = 4 << 20
BYTE_BUDGET = 96 << 20
CHANGING = ("connect", "token", "sql", "commit", "upload")


class StepFailure(Exception):
    pass


class Caps:
    def __init__(
        self, connect=180.0, barrier=60.0, compact=180.0, episode=900.0, idle=300.0
    ):
        self.connect = connect
        self.barrier = barrier
        self.compact = compact
        self.episode = episode
        self.idle = idle


class Conn:
    def __init__(self, name, identity, client_id):
        self.name = name
        self.identity = identity
        self.client_id = client_id
        self.witness = wmod.Witness()
        self.lines = []
        self.raw = []
        self.marks = []
        self.connects = []
        self.captures = []
        self.cond = threading.Condition()
        self.gen = 0
        self.alive = False
        self.ended = None
        self.http = None
        self.request = None
        self.last_complete_idx = 0
        self.snap_index = []
        self.seen_checkpoint = False
        self.expected = False
        self.reopened = 0
        self.next_request_id = 0
        self.connect_failed = None


class Driver:
    def __init__(
        self,
        endpoint,
        episode,
        caps=None,
        compact=None,
        mode="plain",
        keep_raw=False,
        barrier_route="write-checkpoint2",
        capture=False,
        store_lines=True,
        max_lines=200000,
        byte_budget=BYTE_BUDGET,
        soft_connect=False,
    ):
        self.ep = endpoint
        self.episode = episode
        self.caps = caps or Caps()
        self.compact_fn = compact
        self.mode = mode
        self.keep_raw = keep_raw
        self.barrier_route = barrier_route
        self.capture = capture
        self.store_lines = store_lines
        self.max_lines = max_lines
        self.byte_budget = byte_budget
        self.bytes_read = 0
        self.bytes_lock = threading.Lock()
        self.soft_connect = soft_connect
        self.identities = {}
        for name, ident in (episode.get("identities") or {}).items():
            self.identities[name] = {
                "sub": str(ident.get("sub", name)),
                "claims": dict(ident.get("claims") or {}),
            }
        self.conns = {}
        self.writers = {}
        self.writer_factory = None
        self.pos = -1
        self.barriers = []
        self.truth = {}
        self.uploads = []
        self.notes = []
        self.started = None

    # ----- connections -----------------------------------------------------------------------

    def _token(self, conn):
        ident = self.identities[conn.identity]
        return self.ep.token(ident["sub"], ident["claims"])

    def _within_budget(self, n):
        with self.bytes_lock:
            self.bytes_read += n
            return self.bytes_read <= self.byte_budget

    def _reader(self, conn, resp, gen):
        reason = "closed by the service"
        try:
            while True:
                raw = resp.readline(MAX_LINE)
                if not raw:
                    break
                if len(raw) >= MAX_LINE and not raw.endswith(b"\n"):
                    reason = "line too long"
                    break
                if not self._within_budget(len(raw)):
                    reason = "the session's byte budget was exceeded"
                    break
                text = raw.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text.decode("utf-8"))
                except (ValueError, UnicodeDecodeError, RecursionError):
                    obj = None
                with conn.cond:
                    if conn.gen != gen:
                        return
                    pos = self.pos
                    if obj is None:
                        conn.witness._fail("unparseable line")
                        obj = {"unparseable": text[:200].decode("utf-8", "replace")}
                        done = False
                    else:
                        done = conn.witness.feed(obj, pos)
                    if self.store_lines and len(conn.lines) < self.max_lines:
                        conn.lines.append((pos, obj))
                        if self.keep_raw:
                            conn.raw.append(text.decode("utf-8", "replace"))
                    if isinstance(obj, dict) and "checkpoint" in obj:
                        conn.seen_checkpoint = True
                    if done:
                        conn.last_complete_idx = len(conn.lines)
                        conn.snap_index.append(len(conn.lines))
                    conn.cond.notify_all()
        except Exception as e:  # noqa: BLE001 - whatever the stream does, the connection just ends
            reason = "read failed: " + type(e).__name__
        finally:
            with conn.cond:
                if conn.gen == gen:
                    conn.alive = False
                    conn.ended = reason
                    conn.cond.notify_all()

    def _close(self, conn):
        with conn.cond:
            conn.gen += 1
            http = conn.http
            conn.http = None
            conn.alive = False
            conn.ended = "closed by the client"
        if http is not None:
            hconn, resp, sock = http
            try:
                if sock is not None:
                    sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                resp.close()
                hconn.close()
            except OSError:
                pass

    def _open(self, conn):
        deadline = time.monotonic() + self.caps.connect
        last = "no attempt"
        while time.monotonic() < deadline:
            body = dict(conn.request)
            body["buckets"] = conn.witness.resume_request()
            res, err = self.ep.open_stream(
                self._token(conn),
                body,
                timeout=max(1.0, min(self.caps.idle, deadline - time.monotonic())),
                read_timeout=self.caps.idle,
            )
            if res is None:
                last = err
                time.sleep(0.5)
                continue
            with conn.cond:
                conn.gen += 1
                gen = conn.gen
                conn.http = res
                conn.alive = True
                conn.ended = None
                conn.seen_checkpoint = False
            threading.Thread(
                target=self._reader, args=(conn, res[1], gen), daemon=True
            ).start()
            with conn.cond:
                while (
                    conn.alive
                    and not conn.seen_checkpoint
                    and time.monotonic() < deadline
                ):
                    conn.cond.wait(0.5)
                if conn.seen_checkpoint:
                    return
                last = conn.ended or "no checkpoint"
            self._close(conn)
            time.sleep(0.5)
        raise StepFailure(f"connect {conn.name}: {last}")

    def op_connect(self, op):
        name = op["conn"]
        conn = self.conns.get(name)
        if conn is None:
            conn = Conn(
                name,
                op.get("identity", name),
                op.get("client_id") or ("client-" + name),
            )
            self.conns[name] = conn
        if "identity" in op:
            conn.identity = op["identity"]
        if conn.identity not in self.identities:
            self.identities[conn.identity] = {"sub": conn.identity, "claims": {}}
        conn.request = {
            "include_checksum": True,
            "raw_data": True,
            "client_id": conn.client_id,
            "parameters": op.get("parameters") or {},
            "streams": op.get("streams")
            or {"include_defaults": True, "subscriptions": []},
        }
        if conn.alive:
            self._close(conn)
        with conn.cond:
            conn.connects.append(
                (
                    self.pos,
                    len(conn.lines),
                    json.loads(json.dumps(conn.request["streams"])),
                )
            )
        conn.expected = True
        try:
            self._open(conn)
        except StepFailure as e:
            if not self.soft_connect:
                raise
            conn.expected = False
            conn.connect_failed = str(e)
            self.notes.append(str(e))

    def op_disconnect(self, op):
        conn = self.conns.get(op["conn"])
        if conn is not None:
            conn.expected = False
            self._close(conn)

    def op_token(self, op):
        ident = self.identities.setdefault(
            op["identity"], {"sub": op["identity"], "claims": {}}
        )
        ident["claims"] = dict(op.get("claims") or {})
        for conn in self.conns.values():
            if conn.identity == op["identity"] and conn.expected:
                self._close(conn)
                with conn.cond:
                    conn.connects.append(
                        (
                            self.pos,
                            len(conn.lines),
                            json.loads(json.dumps(conn.request["streams"])),
                        )
                    )
                self._open(conn)

    # ----- writes ----------------------------------------------------------------------------

    def _writer(self, name):
        w = self.writers.get(name)
        if w is None:
            w = self.writer_factory()
            self.writers[name] = w
        return w

    def op_sql(self, op):
        self._writer(op.get("writer", "w")).run(op["statements"], commit=True)

    def op_begin(self, op):
        self._writer(op.get("writer", "w")).run(op["statements"], commit=False)

    def op_commit(self, op):
        self._writer(op.get("writer", "w")).commit()

    def _request_checkpoint(self, conn):
        token = self._token(conn)
        if self.barrier_route == "checkpoint-request":
            conn.next_request_id = max(
                conn.next_request_id + 1, (conn.witness.wc or 0) + 1
            )
            value, err = self.ep.checkpoint_request(
                token, conn.client_id, conn.next_request_id
            )
            if value is not None:
                conn.next_request_id = max(conn.next_request_id, value)
        else:
            value, err = self.ep.write_checkpoint(token, conn.client_id)
        if value is None:
            raise StepFailure(f"checkpoint request for {conn.name}: {err}")
        return value

    def op_upload(self, op):
        conn = self.conns[op["conn"]]
        self._writer("upload-" + conn.name).run(op["statements"], commit=True)
        value = self._request_checkpoint(conn)
        self.uploads.append({"conn": conn.name, "pos": self.pos, "wc": value})

    # ----- quiescence ------------------------------------------------------------------------

    def op_barrier(self, op=None):
        wanted = []
        for conn in self.conns.values():
            if conn.expected and not conn.alive:
                # The service ended a stream nobody closed: reconnect as the client would.
                conn.reopened += 1
                self.notes.append(
                    f"{conn.name} reconnected at op {self.pos} ({conn.ended})"
                )
                with conn.cond:
                    conn.connects.append(
                        (
                            self.pos,
                            len(conn.lines),
                            json.loads(json.dumps(conn.request["streams"])),
                        )
                    )
                self._open(conn)
            if conn.expected:
                wanted.append((conn, self._request_checkpoint(conn)))
        deadline = time.monotonic() + self.caps.barrier
        for conn, value in wanted:
            with conn.cond:
                while not (
                    conn.witness.complete_wc is not None
                    and conn.witness.complete_wc >= value
                ):
                    if not conn.alive:
                        raise StepFailure(f"barrier: {conn.name} ended ({conn.ended})")
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise StepFailure(
                            f"barrier: {conn.name} did not complete a checkpoint for {value}"
                        )
                    conn.cond.wait(min(left, 0.5))
                conn.marks.append((self.pos, conn.last_complete_idx))
                key = conn.witness.state_key()
                self.truth.setdefault(conn.name, []).append((self.pos, key))
                if self.capture:
                    conn.captures.append(self._capture(conn))
        self.barriers.append(self.pos)

    def _capture(self, conn):
        w = conn.witness
        target = {}
        for name, desc in (w.target or {}).items():
            target[name] = {
                "count": wmod.as_int(desc.get("count")),
                "priority": wmod.as_int(desc.get("priority")),
                "subscriptions": desc.get("subscriptions")
                if isinstance(desc.get("subscriptions"), list)
                else None,
            }
        rows = {}
        for name, b in w.buckets.items():
            rows[name] = sorted(
                [otype, oid, wmod.canon_json(data)]
                for (otype, oid, _), data in b.rows.items()
            )
        return {"pos": self.pos, "target": target, "streams": w.streams, "rows": rows}

    def op_compact(self, op):
        if self.compact_fn is None:
            return
        ok, note = self.compact_fn(self.caps.compact)
        if not ok:
            self.notes.append(f"compaction at op {self.pos}: {note}")

    def op_pause(self, op):
        time.sleep(max(0, min(int(op.get("ms", 100)), 5000)) / 1000.0)

    # ----- run -------------------------------------------------------------------------------

    def run(self, writer_factory):
        """Run the timeline; returns the session record. Never raises for service misbehaviour."""
        self.writer_factory = writer_factory
        self.started = time.monotonic()
        error = None
        failed_at = None
        ops = self.episode.get("timeline") or []
        try:
            for i, op in enumerate(ops):
                if time.monotonic() - self.started > self.caps.episode:
                    raise StepFailure("session took too long")
                self.pos = i
                kind = op.get("op")
                handler = getattr(self, "op_" + str(kind), None)
                if handler is None:
                    raise StepFailure("unknown op " + str(kind))
                handler(op)
                if self.mode == "every" and kind in CHANGING:
                    self.op_barrier()
        except StepFailure as e:
            error = str(e)
            failed_at = self.pos
        except Exception as e:  # noqa: BLE001 - any writer or transport fault ends the session
            error = f"{type(e).__name__}: {str(e)[:300]}"
            failed_at = self.pos
        finally:
            for conn in self.conns.values():
                self._close(conn)
            for w in self.writers.values():
                w.close()
        return self.record(error, failed_at)

    def record(self, error, failed_at):
        conns = {}
        for name, c in self.conns.items():
            conns[name] = {
                "identity": c.identity,
                "lines": c.lines,
                "raw": c.raw,
                "marks": c.marks,
                "connects": c.connects,
                "snapshots": [
                    list(x) + [c.snap_index[i] if i < len(c.snap_index) else None]
                    for i, x in enumerate(c.witness.snapshots)
                ],
                "failures": c.witness.failures,
                "captures": c.captures,
                "reopened": c.reopened,
                "connect_failed": c.connect_failed,
            }
        return {
            "error": error,
            "failed_at": failed_at,
            "conns": conns,
            "barriers": self.barriers,
            "truth": self.truth,
            "uploads": self.uploads,
            "notes": self.notes,
            "bytes_read": self.bytes_read,
            "seconds": round(time.monotonic() - self.started, 3),
        }
