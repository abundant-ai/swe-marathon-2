"""Exercise client identity attribution against real independent Linux processes."""

import socket
import subprocess
import sys
from contextlib import ExitStack

import pytest
from verifier.application.transport import peer_endpoints, udp_sockets

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="Linux proc endpoint attribution"
)


def test_independent_client_endpoints() -> None:
    """Forty clients and one overflow attempt each bind and use their own real UDP socket.

    This tests OS attribution using a controlled echo endpoint. It does not establish
    that an Unreal client was admitted, the room started, or the overflow was refused.
    """
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as endpoint,
        ExitStack() as stack,
    ):
        endpoint.bind(("127.0.0.1", 0))
        endpoint.settimeout(15)
        port = endpoint.getsockname()[1]
        client = (
            "import socket,sys; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); "
            "s.connect(('127.0.0.1',int(sys.argv[1]))); s.send(sys.argv[2].encode()); sys.stdin.read()"
        )
        children = []
        for index in range(41):
            proc = stack.enter_context(
                subprocess.Popen(
                    [sys.executable, "-I", "-c", client, str(port), str(index)],
                    stdin=subprocess.PIPE,
                )
            )
            stack.callback(proc.kill)
            children.append(proc)
        observed = {}
        for _ in children:
            payload, address = endpoint.recvfrom(32)
            observed[int(payload)] = address
        sockets = []
        for index, proc in enumerate(children):
            rows = udp_sockets(proc.pid)
            assert len(rows) == 1
            assert (rows[0].address, rows[0].port) == observed[index]
            sockets.extend(rows)
        assert len({s.pid for s in sockets}) == 41
        assert len(peer_endpoints(tuple(sockets), port)) == 41
