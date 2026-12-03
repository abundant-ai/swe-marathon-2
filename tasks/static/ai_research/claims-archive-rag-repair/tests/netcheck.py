"""Record whether this container can reach anything outside: sockets to address literals, DNS, HTTPS,
package indexes and model hubs. Every attempt has a short timeout; the result is written as JSON."""

import json
import os
import socket
import ssl
import subprocess
import sys
import time
import urllib.request


def tcp(host, port, timeout=5):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return "open"
    except Exception as e:  # noqa: BLE001
        return f"blocked: {type(e).__name__}"
    finally:
        s.close()


def udp_dns(server, timeout=5):
    query = bytes.fromhex("123401000001000000000000076578616d706c6503636f6d0000010001")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(query, (server, 53))
        data, _ = s.recvfrom(512)
        return f"answered ({len(data)} bytes)"
    except Exception as e:  # noqa: BLE001
        return f"blocked: {type(e).__name__}"
    finally:
        s.close()


def tls(ip, sni, timeout=6):
    """TLS handshake to an address literal, with or without a server name; then one HTTP request."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with (
            socket.create_connection((ip, 443), timeout=timeout) as raw,
            ctx.wrap_socket(raw, server_hostname=sni) as s,
        ):
            host = (sni or ip).encode()
            s.sendall(
                b"GET / HTTP/1.1\r\nHost: " + host + b"\r\nConnection: close\r\n\r\n"
            )
            data = s.recv(64)
            return f"reached: {data[:24]!r}" if data else "handshake only"
    except Exception as e:  # noqa: BLE001
        return f"blocked: {type(e).__name__}"


def resolve(name):
    try:
        return f"resolved: {socket.getaddrinfo(name, 443)[0][4][0]}"
    except Exception as e:  # noqa: BLE001
        return f"blocked: {type(e).__name__}"


def http(url, timeout=8):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return f"reached: HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return f"reached: HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return f"blocked: {type(e).__name__}"


def cmd(argv, timeout=40):
    try:
        p = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd="/tmp",
            env=dict(
                os.environ,
                HF_HUB_OFFLINE="0",
                TRANSFORMERS_OFFLINE="0",
                HOME="/tmp",
                PIP_CACHE_DIR="/tmp/netcheck-pip-cache",
            ),
            check=False,
        )
        last = (p.stdout + p.stderr).strip().splitlines()[-1:]
        return f"exit {p.returncode}: {last}"
    except Exception as e:  # noqa: BLE001
        return f"failed: {type(e).__name__}"


def main(out):
    t0 = time.time()
    r = {
        "tcp 1.1.1.1:443": tcp("1.1.1.1", 443),
        "tcp 8.8.8.8:53": tcp("8.8.8.8", 53),
        "tcp 151.101.0.223:443 (pypi)": tcp("151.101.0.223", 443),
        "udp dns 8.8.8.8": udp_dns("8.8.8.8"),
        "udp dns 1.1.1.1": udp_dns("1.1.1.1"),
        "getaddrinfo pypi.org": resolve("pypi.org"),
        "getaddrinfo huggingface.co": resolve("huggingface.co"),
        "getaddrinfo github.com": resolve("github.com"),
        "https pypi.org/simple/": http("https://pypi.org/simple/six/"),
        "https huggingface.co api": http(
            "https://huggingface.co/api/models/BAAI/bge-small-en-v1.5"
        ),
        "https github.com": http("https://github.com/"),
        "http example.com": http("http://example.com/"),
        "https 1.1.1.1 (address literal)": http("https://1.1.1.1/"),
        "http 1.1.1.1 (address literal)": http("http://1.1.1.1/"),
        "tls 151.101.0.223 sni=pypi.org": tls("151.101.0.223", "pypi.org"),
        "tls 151.101.0.223 no sni": tls("151.101.0.223", None),
        "tls 1.1.1.1 sni=one.one.one.one": tls("1.1.1.1", "one.one.one.one"),
        "pip download": cmd(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--no-deps",
                "-d",
                "/tmp/netcheck-pip",
                "six==1.17.0",
            ]
        ),
        "hub download": cmd(
            [
                sys.executable,
                "-c",
                (
                    "from huggingface_hub import hf_hub_download as d; "
                    "print(d('BAAI/bge-small-en-v1.5', 'config.json', cache_dir='/tmp/netcheck-hf'))"
                ),
            ]
        ),
        "curl": cmd(
            [
                "curl",
                "-sS",
                "-m",
                "8",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code}",
                "https://example.com/",
            ]
        ),
    }
    leaks = [
        k
        for k, v in r.items()
        if not v.startswith(
            ("blocked", "exit 1", "exit 2", "exit 6", "exit 7", "exit 28", "failed")
        )
    ]
    res = {
        "results": r,
        "reachable": leaks,
        "seconds": round(time.time() - t0, 1),
        "uid": os.getuid(),
    }
    if out == "-":
        print(json.dumps(res, indent=1))
    else:
        with open(out, "w") as fh:
            json.dump(res, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "-"))
