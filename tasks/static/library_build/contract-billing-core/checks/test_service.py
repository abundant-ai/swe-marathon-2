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
    svc.busy = svc.slowest = 0.0
    svc.lock = threading.Lock()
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


def wrong_type(conn):
    conn.recv(65536)
    conn.sendall(
        b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 12\r\n\r\n{"ok": true}'
    )
    conn.close()


def flood(conn):
    conn.recv(65536)
    size = service.ANSWER_LIMIT + 10
    conn.sendall(
        f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {size}\r\n\r\n".encode()
    )
    try:
        conn.sendall(b" " * size)
    except OSError:
        pass
    conn.close()


def test_a_prompt_answer_is_read_and_its_time_counted():
    listener, port = serve(prompt)
    svc = client(port, time.monotonic() + 60)
    assert svc.request("GET", "/x") == (200, {"ok": True})
    assert svc.busy > 0
    listener.close()


def test_an_answer_that_is_not_json_reads_as_nothing():
    listener, port = serve(wrong_type)
    svc = client(port, time.monotonic() + 60)
    assert svc.request("GET", "/x") == (200, None)
    listener.close()


def test_an_answer_past_the_size_limit_reads_as_nothing():
    listener, port = serve(flood)
    svc = client(port, time.monotonic() + 60)
    assert svc.request("GET", "/x") == (200, None)
    assert service.BUDGET.used == 0
    listener.close()


def test_the_copy_keeps_hard_links_and_leaves_out_pipes(tmp_path):
    import os

    source = tmp_path / "src"
    (source / "pkg").mkdir(parents=True)
    (source / "pkg" / "a.py").write_text("x = 1\n")
    os.link(source / "pkg" / "a.py", source / "pkg" / "b.py")
    os.symlink("a.py", source / "pkg" / "c.py")
    os.mkfifo(source / "pipe")
    left = service.copy_tree(source, tmp_path / "dst")
    a, b = tmp_path / "dst" / "pkg" / "a.py", tmp_path / "dst" / "pkg" / "b.py"
    assert os.stat(a).st_ino == os.stat(b).st_ino
    assert os.readlink(tmp_path / "dst" / "pkg" / "c.py") == "a.py"
    assert left == ["pipe"]
