"""The checker's HTTP client against misbehaving local servers: every request ends by its own bound and by the
check's end, however the server answers."""

from __future__ import annotations

import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from verifier import service


def serve(behaviour):
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    port = listener.getsockname()[1]

    def run():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=behaviour, args=(conn,), daemon=True).start()

    threading.Thread(target=run, daemon=True).start()
    return listener, port


def client(port: int, until: float):
    svc = service.Service.__new__(service.Service)
    svc.until = until
    service.PORT = port
    return svc


def silent(conn):
    time.sleep(30)
    conn.close()


def drip(conn):
    conn.recv(65536)
    for byte in b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}":
        try:
            conn.sendall(bytes([byte]))
        except OSError:
            return
        time.sleep(0.2)


def prompt(conn):
    conn.recv(65536)
    conn.sendall(
        b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 12\r\n\r\n{"ok": true}'
    )
    conn.close()


@pytest.mark.parametrize("behaviour", [silent, drip])
def test_a_stalling_server_is_cut_off_at_the_request_bound(behaviour):
    listener, port = serve(behaviour)
    svc = client(port, time.monotonic() + 600)
    began = time.monotonic()
    with pytest.raises(service.NoAnswer):
        svc.request("GET", "/x", timeout=1.0)
    assert time.monotonic() - began < 2.0
    listener.close()


def test_the_checks_end_bounds_every_request():
    listener, port = serve(silent)
    svc = client(port, time.monotonic() + 0.5)
    began = time.monotonic()
    with pytest.raises(service.NoAnswer):
        svc.request("GET", "/x")
    assert time.monotonic() - began < 1.5
    with pytest.raises(service.NoAnswer):
        svc.request("GET", "/x")
    listener.close()


def test_a_prompt_answer_is_read():
    listener, port = serve(prompt)
    svc = client(port, time.monotonic() + 60)
    assert svc.request("GET", "/x") == (200, {"ok": True})
    listener.close()
