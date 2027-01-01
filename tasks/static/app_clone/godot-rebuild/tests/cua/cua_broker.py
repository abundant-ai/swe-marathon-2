#!/usr/bin/env python3
"""Minimal root-side CUA helper broker for unprivileged Explorer shell (--bash-user inspector).

Serves a Unix domain socket (/cua/broker/sock, mode 0660 root:inspector) verifying SO_PEERCRED
(uid in {0, 10002}) and dispatching only fixed, argument-validated helper operations stored in
root-only /cua/priv/.
"""
from __future__ import annotations

import json
import os
import re
import socket
import struct
import subprocess
import sys
from pathlib import Path

OBS_UID = 10002
ALLOWED_OPS = {"run-submission", "run-reference", "stop-all", "reset", "inspect", "drag"}
ALLOWED_PROJS = {"demo_2d", "demo_3d", "demo_anim", "demo_shader", "demo_empty"}
_REL_PATH_RE = re.compile(r"^[A-Za-z0-9_./-]+$")
_INT_RE = re.compile(r"^[0-9]{1,5}$")
PRIV_DIR = Path("/cua/priv")


def _validate_args(op: str, args: list[str]) -> str | None:
    if op not in ALLOWED_OPS:
        return f"disallowed op: {op}"
    if op in ("run-submission", "run-reference"):
        if len(args) > 1:
            return f"{op}: expected at most 1 project argument"
        if args and args[0] not in ALLOWED_PROJS:
            return f"{op}: unknown project {args[0]!r} (expected one of {sorted(ALLOWED_PROJS)})"
        return None
    if op in ("stop-all", "reset"):
        if args:
            return f"{op}: takes no arguments"
        return None
    if op == "inspect":
        if len(args) != 1 or not _REL_PATH_RE.fullmatch(args[0]) or args[0].startswith("/") or ".." in Path(args[0]).parts:
            return "inspect: expected one safe relative path"
        return None
    if op == "drag":
        if not (4 <= len(args) <= 5) or not all(_INT_RE.fullmatch(a) for a in args):
            return "drag: expected 4 or 5 non-negative integer coordinates"
        return None
    return "invalid op"


def _peer_uid(conn: socket.socket) -> int:
    creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", creds)
    return uid


def serve(sock_path: str) -> int:
    sp = Path(sock_path)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.unlink(missing_ok=True)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    os.chown(sock_path, 0, OBS_UID)
    os.chmod(sock_path, 0o660)
    srv.listen(16)
    while True:
        conn, _ = srv.accept()
        with conn:
            try:
                uid = _peer_uid(conn)
                if uid not in (0, OBS_UID):
                    conn.sendall(json.dumps({"rc": 126, "out": "refused: unauthorized caller\n"}).encode())
                    continue
                raw = b""
                while len(raw) < 16384:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    raw += chunk
                    if b"\n" in chunk:
                        break
                req = json.loads(raw.decode("utf-8", errors="replace").strip())
                op = str(req.get("op", ""))
                args = [str(a) for a in req.get("args", [])]
                err = _validate_args(op, args)
                if err is not None:
                    conn.sendall(json.dumps({"rc": 2, "out": f"refused: {err}\n"}).encode())
                    continue
                exe = PRIV_DIR / op
                if not exe.is_file():
                    conn.sendall(json.dumps({"rc": 127, "out": f"missing helper: {op}\n"}).encode())
                    continue
                r = subprocess.run(
                    [str(exe), *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=90,
                    check=False,
                )
                conn.sendall(json.dumps({"rc": r.returncode, "out": r.stdout}).encode())
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                try:
                    conn.sendall(json.dumps({"rc": 1, "out": f"broker error: {exc}\n"}).encode())
                except OSError:
                    pass


def call(sock_path: str, op: str, args: list[str]) -> int:
    cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    cli.settimeout(95.0)
    try:
        cli.connect(sock_path)
        cli.sendall((json.dumps({"op": op, "args": args}) + "\n").encode("utf-8"))
        cli.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        while True:
            b = cli.recv(65536)
            if not b:
                break
            chunks.append(b)
        resp = json.loads(b"".join(chunks).decode("utf-8", errors="replace"))
        sys.stdout.write(resp.get("out", ""))
        sys.stdout.flush()
        return int(resp.get("rc", 1))
    except OSError as exc:
        sys.stderr.write(f"broker unavailable: {exc}\n")
        return 1
    finally:
        cli.close()


def main() -> int:
    if len(sys.argv) < 3:
        sys.stderr.write("usage: cua_broker.py serve SOCK | call SOCK OP [ARGS...]\n")
        return 2
    mode = sys.argv[1]
    if mode == "serve":
        return serve(sys.argv[2])
    if mode == "call" and len(sys.argv) >= 4:
        return call(sys.argv[2], sys.argv[3], sys.argv[4:])
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
