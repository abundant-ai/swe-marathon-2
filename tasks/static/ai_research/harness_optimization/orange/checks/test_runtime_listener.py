"""Exercise the actual Unix listen backlog used by the protected broker."""

from __future__ import annotations

import socket
import socketserver
import sys
import tempfile
from pathlib import Path

import pytest
from orange_broker.service import create_listener


@pytest.mark.skipif(
    sys.platform != "linux", reason="Linux Unix-socket backlog behavior"
)
def test_question_burst_connects_before_accepting() -> None:
    """Queue all 50 question connections while the server cannot accept yet.

    A timeout-enabled Unix connect fails immediately with EAGAIN when Linux's
    pending queue fills. The former five-request backlog fails this test at
    connection seven. Keeping sockets open prevents accidental queue reuse.
    """
    with tempfile.TemporaryDirectory(prefix="orange-listener-") as directory:
        server = create_listener(
            Path(directory) / "broker.sock", socketserver.BaseRequestHandler, 50
        )
        clients: list[socket.socket] = []
        try:
            for _ in range(50):
                connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                clients.append(connection)
                connection.settimeout(1)
                connection.connect(str(Path(directory) / "broker.sock"))
        finally:
            for connection in clients:
                connection.close()
            server.server_close()


def test_listener_rejects_zero_concurrency(tmp_path: Path) -> None:
    """Reject a nonsensical capacity before binding any socket.

    Args:
        tmp_path: Isolated unused socket location.
    """
    path = tmp_path / "broker.sock"
    with pytest.raises(ValueError, match="positive"):
        create_listener(path, socketserver.BaseRequestHandler, 0)
    assert not path.exists()
