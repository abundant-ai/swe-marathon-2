"""Root-owned Linux egress rules for unprivileged submitted application code."""

from __future__ import annotations

import socket
import subprocess

from verifier.contracts import EvaluationError


def restrict_candidate_network(uid: int, chroma_host: str, chroma_port: int) -> None:
    """Allow the candidate only loopback services and its private Chroma endpoint.

    The fresh verifier grants NET_ADMIN only to root. UID 10001 cannot edit these
    rules. Trusted judge/gateway traffic remains subject to Harbor's outer
    allowlist. Both address families fail closed before candidate execution.

    Args:
        uid: Submitted application's unprivileged operating-system identity.
        chroma_host: Trusted service hostname resolved before installing rules.
        chroma_port: Sole permitted destination port on that service.

    Raises:
        EvaluationError: Endpoint resolution or either firewall installation fails.
    """
    try:
        addresses = socket.getaddrinfo(
            chroma_host, chroma_port, type=socket.SOCK_STREAM
        )
        for command, family, loopback in (
            ("/usr/sbin/iptables", socket.AF_INET, "127.0.0.0/8"),
            ("/usr/sbin/ip6tables", socket.AF_INET6, "::1/128"),
        ):
            chain = "ORANGE_CANDIDATE"
            rules = [["-N", chain], ["-A", chain, "-d", loopback, "-j", "ACCEPT"]]
            for address in sorted({row[4][0] for row in addresses if row[0] == family}):
                rules.append(
                    [
                        "-A",
                        chain,
                        "-d",
                        address,
                        "-p",
                        "tcp",
                        "--dport",
                        str(chroma_port),
                        "-j",
                        "ACCEPT",
                    ]
                )
            rules += [
                ["-A", chain, "-j", "REJECT"],
                [
                    "-I",
                    "OUTPUT",
                    "1",
                    "-m",
                    "owner",
                    "--uid-owner",
                    str(uid),
                    "-j",
                    chain,
                ],
            ]
            for arguments in rules:
                subprocess.run(
                    [command, "-w", "5", *arguments], check=True, capture_output=True
                )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise EvaluationError(
            "Cannot enforce candidate model-network isolation"
        ) from exc
