"""Builds the Envoy Gateway v1.10.0 program from its release source, with one fix, while an image builds.

The source is the Go module proxy's copy of github.com/envoyproxy/gateway at tag v1.10.0 (commit
02e9f89d1c1dc16b723de48fa3289dfa413a6e01). The go command checks it against the Go checksum database,
and its h1 hash is pinned here. The program is built the way the release builds it: CGO off, the
version and commit stamped in.

The fix. In standalone mode the file provider's status writer applies every status update to an
empty object (internal/provider/file/status.go). Since v1.10.0 the route status merge keeps only the
parents named in the route's spec (mergeRouteParentStatus in internal/provider/kubernetes/status.go).
With an empty object it therefore keeps none, and the release publishes every HTTPRoute, GRPCRoute,
TLSRoute and TCPRoute status with no parents. The fix returns the computed parents when the merge
sees neither a spec nor an old status, which only the standalone writer does. Kubernetes mode and
every other status are unchanged.

    python3 eg_build.py OUT
"""

import json
import os
import shutil
import subprocess
import sys
import time

MODULE = "github.com/envoyproxy/gateway@v1.10.0"
SUM = "h1:5YzZWQScg1DmzhmoxTf2ugYqspKhvCljIk4G32D97cE="
COMMIT = "02e9f89d1c1dc16b723de48fa3289dfa413a6e01"
VERSION_PACKAGE = "github.com/envoyproxy/gateway/internal/cmd/version"
TARGET = "internal/provider/kubernetes/status.go"
SIGNATURE = (
    "func mergeRouteParentStatus(ns string, controllerName gwapiv1.GatewayController, "
    "old, new []gwapiv1.RouteParentStatus, specParentRefs []gwapiv1.ParentReference) "
    "[]gwapiv1.RouteParentStatus {\n"
)
FIX = (
    "\t// Standalone mode: the status writer passes an empty object, so neither the route's spec\n"
    "\t// nor its old status is known. Keep every computed parent, as before v1.10.0.\n"
    "\tif len(specParentRefs) == 0 && len(old) == 0 {\n"
    "\t\treturn new\n"
    "\t}\n"
)
WORK = "/tmp/egbuild"


def run(cmd, cwd, env, tries=1):
    for attempt in range(1, tries + 1):
        p = subprocess.run(
            cmd, check=False, cwd=cwd, env=env, capture_output=True, text=True
        )
        if p.returncode == 0:
            return p.stdout
        sys.stderr.write(p.stdout[-4000:] + p.stderr[-4000:])
        if attempt < tries:
            time.sleep(15 * attempt)
    raise SystemExit("failed: " + " ".join(cmd))


def writable(tree):
    for root, dirs, files in os.walk(tree):
        os.chmod(root, 0o755)
        for f in files:
            os.chmod(os.path.join(root, f), 0o644)


def patch(src):
    path = os.path.join(src, TARGET)
    with open(path, encoding="utf-8") as h:
        text = h.read()
    if text.count(SIGNATURE) != 1:
        raise SystemExit("the route status merge was not found exactly once")
    with open(path, "w", encoding="utf-8") as h:
        h.write(text.replace(SIGNATURE, SIGNATURE + FIX))


def main(out):
    env = dict(
        os.environ,
        PATH="/usr/local/go/bin:" + os.environ.get("PATH", "/usr/bin:/bin"),
        GOMODCACHE=os.path.join(WORK, "mod"),
        GOPATH=os.path.join(WORK, "path"),
        GOCACHE=os.path.join(WORK, "cache"),
        GOTOOLCHAIN="local",
        CGO_ENABLED="0",
        GOFLAGS="",
        GO111MODULE="on",
    )
    get = os.path.join(WORK, "get")
    os.makedirs(get, exist_ok=True)
    info = json.loads(
        run(["go", "mod", "download", "-json", MODULE], get, env, tries=5)
    )
    if info.get("Sum") != SUM or not info.get("Dir"):
        raise SystemExit(f"unexpected module: {info.get('Sum')} {info.get('Error')}")
    src = os.path.join(WORK, "src")
    shutil.copytree(info["Dir"], src)
    writable(src)
    patch(src)
    run(["go", "list", "-deps", "./cmd/envoy-gateway"], src, env, tries=5)
    ldflags = (
        f"-X {VERSION_PACKAGE}.envoyGatewayVersion=v1.10.0 "
        f"-X {VERSION_PACKAGE}.gitCommitID={COMMIT}"
    )
    os.makedirs(os.path.dirname(out), exist_ok=True)
    run(
        [
            "go",
            "build",
            "-p",
            "2",
            "-o",
            out,
            "-ldflags",
            ldflags,
            "./cmd/envoy-gateway",
        ],
        src,
        dict(env, GOPROXY="off"),
    )
    os.chmod(out, 0o755)
    print(run([out, "version"], WORK, env).strip(), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
