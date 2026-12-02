"""Attribute loopback gameplay endpoints to independent client launches on Linux."""

from __future__ import annotations

import ipaddress
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


def loopback_only() -> bool:
    """Check Linux link flags and addresses in the caller's current network namespace.

    Returns:
        True when loopback exists and no other link is up or has an address.
        Unconfigured kernel tunnel devices can exist in a fresh private namespace.
    """
    rows = json.loads(
        subprocess.check_output(["ip", "-j", "address", "show"], text=True)
    )
    return any(r["ifname"] == "lo" for r in rows) and all(
        r["ifname"] == "lo" or ("UP" not in r["flags"] and not r["addr_info"])
        for r in rows
    )


@dataclass(frozen=True)
class SocketOwner:
    """Supervisor-observed process lifetime and source endpoint, scoped to one network namespace."""

    pid: int
    started_ticks: int
    namespace: str
    inode: int
    address: str
    port: int


def udp_sockets(pid: int, proc: Path = Path("/proc")) -> tuple[SocketOwner, ...]:
    """Inspect bound UDP sockets held by one of the supervisor's own client processes.

    Args:
        pid: Known Linux process ID collected by the trusted launcher.
        proc: Proc filesystem exposed to the supervisor, outside submitted game storage.

    Returns:
        Actual process-held IPv4/IPv6 sockets. A missing process has no evidence.
        Connected and unconnected UDP sockets are supported by matching the socket inode.

    Raises:
        PermissionError: The supervisor cannot inspect its child. This is a runner error.
        ValueError: Proc returned inconsistent or unsupported values.
    """
    if pid <= 0:
        raise ValueError("Expected a launched positive PID")
    process = proc / str(pid)
    try:
        # The comm field can contain spaces and parentheses. utime et al start after it.
        fields = (process / "stat").read_text().rsplit(")", 1)[1].split()
        started = int(fields[19])
        namespace = str((process / "ns/net").readlink())
        inodes = set()
        for fd in (process / "fd").iterdir():
            try:
                target = str(fd.readlink())
            except FileNotFoundError:
                continue
            if target.startswith("socket:[") and target.endswith("]"):
                inodes.add(int(target[8:-1]))
        observations: list[SocketOwner] = []
        for family in ("udp", "udp6"):
            table = process / "net" / family
            if not table.exists():
                continue
            for line in table.read_text().splitlines()[1:]:
                cells = line.split()
                inode = int(cells[9])
                if inode not in inodes:
                    continue
                host, port = cells[1].split(":")
                # Linux exposes each 32-bit word in native byte order in the proc table.
                packed = b"".join(
                    int(host[i : i + 8], 16).to_bytes(4, sys.byteorder)
                    for i in range(0, len(host), 8)
                )
                observations.append(
                    SocketOwner(
                        pid,
                        started,
                        namespace,
                        inode,
                        str(ipaddress.ip_address(packed)),
                        int(port, 16),
                    )
                )
        # Discard the sample if this PID was recycled while its descriptors were read.
        lifetime = int((process / "stat").read_text().rsplit(")", 1)[1].split()[19])
        return tuple(observations) if lifetime == started else ()
    except FileNotFoundError:
        return ()


def peer_endpoints(
    owners: tuple[SocketOwner, ...], server_port: int
) -> frozenset[tuple[int, str, int]]:
    """Summarize unique client endpoints, excluding the server's own loopback port.

    Args:
        owners: Kernel observations for a single already isolated room.
        server_port: Known listening UDP port of the match server.

    Returns:
        Distinct socket identities and endpoint addresses useful for capacity corroboration.
    """
    return frozenset(
        (s.inode, s.address, s.port) for s in owners if s.port and s.port != server_port
    )
