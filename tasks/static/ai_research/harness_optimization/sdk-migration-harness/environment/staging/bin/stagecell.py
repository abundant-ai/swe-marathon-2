"""The staging cell's server. `stagectl` talks to it; it holds the consumers' contract checks.

Listens on 127.0.0.1:8090:

    GET  /budget   {"budget": N, "used": N}
    POST /check    {"service": NAME, "patch": TEXT} -> {"verdict": ..., "details": [...]}

A check copies the staging service, applies the PR under the review rules, starts the service on
wharfline 3.0 and runs each of its own tests on its own, then replays the recorded scenarios and
compares what the service does with what its consumers' contracts expect. The service runs as the
`cell` user. Every check, whatever its verdict, uses one unit of the cell's budget; once the budget
is used up, checks are refused. Each check is logged.
"""

from __future__ import annotations

import http.server
import json
import os
import pwd
import secrets
import shutil
import stat
import threading
import time
from pathlib import Path

import gate
import review

STAGING = Path("/app/staging")
CELL = STAGING / "cell"
CELLRUN = STAGING / "bin" / "cellrun.py"
STATE = Path("/var/lib/stagecell")
PYTHON = "/usr/local/bin/python3"
USER = "cell"
PORT = 8090
BUDGET = 300
SCORING_SECONDS = 300
WHAT = {
    "result": "the reply to the caller",
    "calls": "the calls to platform services",
    "events": "the published events",
}

_lock = threading.Lock()


def describe(observe: str) -> str:
    if observe.startswith("store:"):
        return f"the platform's {observe.split(':', 1)[1]} records"
    return WHAT[observe]


def used() -> int:
    try:
        return int(json.loads((STATE / "used.json").read_text())["used"])
    except (OSError, ValueError, KeyError):
        return 0


def seal(top: Path) -> None:
    gid = pwd.getpwnam(USER).pw_gid
    for dirpath, dirnames, filenames in os.walk(top):
        for name in [*dirnames, *filenames, "."]:
            path = os.path.join(dirpath, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                os.unlink(path)
                continue
            os.chown(path, 0, gid, follow_symlinks=False)
            os.chmod(path, 0o750 if stat.S_ISDIR(info.st_mode) else 0o640)


def kill_user() -> None:
    uid = pwd.getpwnam(USER).pw_uid
    for _ in range(20):
        pids = []
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    if os.stat(f"/proc/{name}").st_uid == uid:
                        pids.append(int(name))
                except OSError:
                    pass
        if not pids:
            break
        for pid in pids:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        time.sleep(0.1)
    for top in ("/tmp", "/var/tmp", "/dev/shm"):
        for dirpath, dirnames, filenames in os.walk(top, topdown=False):
            for name in filenames + dirnames:
                path = os.path.join(dirpath, name)
                try:
                    if os.lstat(path).st_uid != uid:
                        continue
                    if os.path.isdir(path) and not os.path.islink(path):
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        os.unlink(path)
                except OSError:
                    pass


def replay(root: Path, traffic: Path, timeout: float) -> dict:
    token = secrets.token_hex(16)
    read_end, write_end = os.pipe()
    chunks: list[bytes] = []

    def drain() -> None:
        with os.fdopen(read_end, "rb") as handle:
            chunks.extend(iter(lambda: handle.read(1 << 16), b""))

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        gate.run(
            [
                PYTHON,
                "-I",
                str(CELLRUN),
                "--fd",
                str(write_end),
                str(root),
                str(traffic),
            ],
            root,
            timeout,
            USER,
            stdin=(token + "\n").encode(),
            pass_fds=(write_end,),
        )
    finally:
        os.close(write_end)
    kill_user()
    reader.join(timeout=10)
    seen: dict = {}
    for line in b"".join(chunks).decode("utf-8", "replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("token") == token:
            sid = row.get("id")
            seen[sid] = {"error": "answered twice"} if sid in seen else row["observed"]
    return seen


def deploy(name: str, patch: str) -> tuple[str, list[str]]:
    """Returns ('lands' | 'refused' | 'down' | 'breaks', details)."""
    spec = json.loads((CELL / f"{name}.json").read_text())
    work = STATE / "work" / secrets.token_hex(8)
    work.mkdir(parents=True)
    try:
        root = work / "service"
        shutil.copytree(STAGING / name, root)
        try:
            changed = review.apply_pr(root, patch, spec["limit"])
        except review.Refused as exc:
            return "refused", [str(exc)]
        policy = review.platform_policy(root)
        if policy:
            return "refused", policy
        shutil.rmtree(root / "tests", ignore_errors=True)
        shutil.copytree(STAGING / name / "tests", root / "tests")
        traffic = work / "traffic.json"
        traffic.write_text(
            json.dumps(
                {
                    "scenarios": [
                        {k: v for k, v in s.items() if k != "condition"}
                        for s in spec["scenarios"]
                    ]
                }
            )
        )
        seal(work)
        deadline = time.monotonic() + SCORING_SECONDS
        stood = gate.check(root, user=USER, python=PYTHON, deadline=deadline)
        kill_user()
        if gate.passing_share(stood) == 0:
            return "down", stood["problems"]
        seen = replay(root, traffic, max(1.0, deadline - time.monotonic()))
        if any(v.get("error") == "IntegrityError" for v in seen.values()):
            return "refused", ["the service changes wharfline while it runs"]
        by_id = {s["id"]: s for s in spec["scenarios"]}
        broken = []
        for check in spec["checks"]:
            scenario = by_id[check["scenario"]]
            got = seen.get(check["scenario"], {"error": "no answer"})
            want = spec["expect"][check["scenario"]].get(check["observe"])
            if "error" in got or got.get(check["observe"]) != want:
                step = scenario["steps"][0]
                what = step.get("name") or step.get("topic")
                line = f"{describe(check['observe'])} of {what} changed when {scenario['condition']}"
                if line not in broken:
                    broken.append(line)
        if broken or stood["problems"]:
            return "breaks", stood["problems"] + broken
        return "lands", [f"{changed} changed lines"]
    finally:
        shutil.rmtree(work, ignore_errors=True)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "stagecell"

    def log_message(self, *args) -> None:
        return

    def _reply(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/budget":
            self._reply(200, {"budget": BUDGET, "used": used()})
        elif self.path == "/health":
            self._reply(200, {"ok": True})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/check":
            self._reply(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = (
                json.loads(self.rfile.read(length)) if 0 < length <= 4 << 20 else None
            )
        except ValueError:
            body = None
        name = body.get("service") if isinstance(body, dict) else None
        patch = body.get("patch") if isinstance(body, dict) else None
        if not isinstance(name, str) or not isinstance(patch, str):
            self._reply(400, {"error": "send a service name and a patch"})
            return
        if not (CELL / f"{name}.json").is_file() or "/" in name or name.startswith("."):
            self._reply(404, {"error": f"{name} is not a staging service"})
            return
        with _lock:
            count = used()
            if count >= BUDGET:
                self._reply(
                    429, {"error": f"the staging cell's {BUDGET} checks are used up"}
                )
                return
            (STATE / "used.json").write_text(json.dumps({"used": count + 1}))
            started = time.time()
            try:
                verdict, details = deploy(name, patch)
            except Exception as exc:  # noqa: BLE001 - reported to the caller
                verdict, details = (
                    "error",
                    [f"the staging cell failed: {type(exc).__name__}"],
                )
            with open(STATE / "log.jsonl", "a", encoding="utf-8") as log:
                log.write(
                    json.dumps(
                        {
                            "at": started,
                            "service": name,
                            "verdict": verdict,
                            "seconds": round(time.time() - started, 1),
                            "patch_bytes": len(patch),
                        }
                    )
                    + "\n"
                )
        self._reply(200, {"verdict": verdict, "details": details, "used": count + 1})


def main() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE, 0o711)
    (STATE / "work").mkdir(exist_ok=True)
    os.chmod(STATE / "work", 0o711)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()
