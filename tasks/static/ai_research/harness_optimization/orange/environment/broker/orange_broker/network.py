"""Root-owned egress policy for generation, indexing, and command identities."""

from __future__ import annotations

import socket
import subprocess

from orange_runtime.errors import InfrastructureFailure

# Root runs these. Absolute paths keep the lookup independent of PATH.
IPTABLES = "/usr/sbin/iptables"
IP6TABLES = "/usr/sbin/ip6tables"


def restrict_role(
    identity: str, name: str, destinations: list[tuple[str, int]]
) -> None:
    """Replace one task-owned UID rule with an exact TCP destination allowlist.

    Args:
        identity: UID or inclusive UID range accepted by iptables owner matching.
        name: Short trusted chain suffix, never supplied by candidate code.
        destinations: Numeric IP addresses and TCP ports permitted to this role.

    Raises:
        InfrastructureFailure: Either address family cannot be restricted.
    """
    try:
        for binary, family in (
            (IPTABLES, socket.AF_INET),
            (IP6TABLES, socket.AF_INET6),
        ):
            chain = f"ORANGE_{name}"
            subprocess.run(
                [binary, "-w", "5", "-N", chain], check=False, capture_output=True
            )
            subprocess.run(
                [binary, "-w", "5", "-F", chain], check=True, capture_output=True
            )
            for address, port in destinations:
                if (":" in address) != (family == socket.AF_INET6):
                    continue
                subprocess.run(
                    [
                        binary,
                        "-w",
                        "5",
                        "-A",
                        chain,
                        "-d",
                        address,
                        "-p",
                        "tcp",
                        "--dport",
                        str(port),
                        "-j",
                        "ACCEPT",
                    ],
                    check=True,
                    capture_output=True,
                )
            subprocess.run(
                [binary, "-w", "5", "-A", chain, "-j", "REJECT"],
                check=True,
                capture_output=True,
            )
            rule = ["OUTPUT", "-m", "owner", "--uid-owner", identity, "-j", chain]
            exists = subprocess.run(
                [binary, "-w", "5", "-C", *rule], check=False, capture_output=True
            )
            if exists.returncode:
                subprocess.run(
                    [binary, "-w", "5", "-I", *rule], check=True, capture_output=True
                )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise InfrastructureFailure(
            f"Cannot install {name} worker network policy"
        ) from exc


def install_roles(
    concurrency: int, gateway_port: int, chroma_host: str, chroma_port: int
) -> str:
    """Install distinct generation/index/CLI routes and resolve Chroma once.

    Args:
        concurrency: Trusted count of leased CLI and generation identities.
        gateway_port: Loopback Terra gateway port; generation gets no other route.
        chroma_host: Private sidecar DNS name, resolved by the trusted parent.
        chroma_port: Private sidecar's HTTP port.

    Returns:
        A numeric IPv4 Chroma address so sandbox workers need no UDP DNS access.
    """
    addresses = socket.getaddrinfo(
        chroma_host, chroma_port, socket.AF_INET, socket.SOCK_STREAM
    )
    address = addresses[0][4][0]
    restrict_role(
        f"20000-{19999 + concurrency}", "GENERATE", [("127.0.0.1", gateway_port)]
    )
    restrict_role(f"30000-{29999 + concurrency}", "CLI", [])
    restrict_role("10002", "INDEX", [(address, chroma_port), ("127.0.0.1", 30000)])
    return address
