"""Run the production UID/network boundary in a disposable Linux test container."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from verifier.application.model_gateway import ModelGateway
from verifier.application.network import restrict_candidate_network
from verifier.application.process import run_process


def main() -> None:
    """Probe real Linux restrictions using mock endpoints and an invented credential.

    Run as root in a fresh CPU container with NET_ADMIN. No GPU, private corpus,
    outside model service, or real credential is needed. Assertion failures fail
    the smoke test; success prints one JSON evidence record.
    """
    address = socket.gethostbyname(socket.gethostname())

    class Provider(BaseHTTPRequestHandler):
        """Act as an outside model endpoint on the container's non-loopback address."""

        def do_POST(self) -> None:
            """Return a response only for the trusted gateway's synthetic credential."""
            assert self.headers["Authorization"] == "Bearer fake-private-provider-key"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload["model"] == "gpt-6.1-terra"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"id":"trusted-response"}')

        def log_message(self, format: str, *args: object) -> None:
            """Suppress request logs.

            Args:
                format: Unused default format.
                args: Unused request fields.
            """

    server = ThreadingHTTPServer((address, 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    application = Path("/tmp/candidate")
    application.mkdir(mode=0o755)
    os.chown(application, 10001, 10001)
    secret = Path("/root/provider-secret")
    secret.write_text("fake-private-provider-key")
    secret.chmod(0o600)
    upstream = f"http://{address}:{server.server_port}/v1/responses"
    gateway = ModelGateway(
        "fake-private-provider-key", "gpt-6.1-terra", 3, 30000, upstream
    )
    # A separate port represents Chroma; the fake provider is intentionally not allowed.
    restrict_candidate_network(10001, address, 8000)
    script = r"""
import json, os, socket, subprocess, urllib.request, urllib.error
results = {}
def request(url, model):
    payload = json.dumps({"model": model, "input": "Hello"}).encode()
    outgoing = urllib.request.Request(url, payload, {"Authorization": "Bearer " + os.environ["APP_TOKEN"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(outgoing, timeout=2) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
assert request(os.environ["GATEWAY"] + "/responses", "gpt-6.1-terra") == 200
results["terra_request_succeeded"] = True
assert request(os.environ["GATEWAY"] + "/responses", "gpt-6.1-sol") == 400
results["forbidden_model_blocked"] = True
try:
    request(os.environ["UPSTREAM"], "gpt-6.1-terra")
    raise AssertionError("Direct provider route escaped firewall")
except (urllib.error.URLError, TimeoutError, OSError):
    results["direct_provider_blocked"] = True
for executable in ("iptables", "ip6tables"):
    result = subprocess.run(["/usr/sbin/" + executable, "-F"], capture_output=True)
    assert result.returncode != 0
results["firewall_mutation_blocked"] = True
for path in ("/root/provider-secret", "/proc/1/environ"):
    try:
        open(path).read()
        raise AssertionError("Root secret became readable")
    except PermissionError:
        pass
results["root_secrets_unreadable"] = True
assert "fake-private-provider-key" not in os.environ.values()
assert "NoNewPrivs:\t1" in open("/proc/self/status").read()
results["clean_environment_and_no_new_privileges"] = True
print(json.dumps(results))
"""
    try:
        with gateway.session(10) as session:
            result = run_process(
                ["/usr/local/bin/python", "-c", script],
                root=application,
                uid=10001,
                environment={
                    "APP_TOKEN": session.token,
                    "GATEWAY": gateway.base_url,
                    "UPSTREAM": upstream,
                    "PATH": "/usr/bin:/bin",
                },
                timeout=10,
            )
            evidence = json.loads(result.stdout)
        for command in ("iptables", "ip6tables"):
            rules = subprocess.run(
                [command, "-S", "ORANGE_CANDIDATE"],
                check=True,
                capture_output=True,
                text=True,
            )
            assert "-j REJECT" in rules.stdout
        evidence["ipv4_and_ipv6_rules_installed"] = True
        print(json.dumps(evidence, indent=2))
    finally:
        gateway.close()
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    main()
