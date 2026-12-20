"""One trial of this task as the platform runs it, end to end in local containers (development tooling, never shipped).

usage: python -I scripts/pipeline/simulate_trial.py NAME [--tree DIR | --solution] [--turn SCRIPT]
           [--payload SRC=DEST ...] [--hold S] [--gap S] [--no-egress] [--hooks fsmaint|none]
           [--collect fsmaint|legacy|none] [--net drop|none] [--via su|exec] [--start-gap S]
           [--cap-after S] [--agent-arg ARG ...] [--no-second-hop] [--release R] [--build]
           [--no-verify] [--keep] [--no-lock]

In order, as Harbor runs a trial with a separate verifier (ops/swe-marathon-v2/PLATFORM_EGRESS_WINDOW.md):
1. The agent image starts. With --net drop (the default) it shares the network namespace of a sidecar container
   (the same image, with NET_ADMIN, on the bridge network), so the set-up hooks run with egress, as on the
   platform; the net check's hosts are given in /etc/hosts. With --net none it has no network at all. The set-up
   hooks of task.toml run as root, with the inputs staged between them (the agent's own set-up).
2. The agent phase: with --net drop the sidecar points its default route at an address of its subnet that
   nothing answers, so every outward SYN goes unanswered (DNS too); --start-gap seconds pass (Harbor's
   network-policy call: BasedPL measured 2.9-3.4 s from the set-up hook to the first process of `dev`); a short
   exec as `dev` runs (the agent's set-up command); then the turn, one exec session as `dev` through
   `su dev -s /bin/bash -c ...` as Harbor's Modal exec runs it (--via exec: `docker exec -u dev`). The test tree
   replaces /app/harfbuzz's files, its .git kept (--tree; --solution runs solution/solve.sh, as the oracle does).
   The turn script runs from /app/harfbuzz, and the session waits --hold seconds before it ends.
3. Egress returns (the route back, or `docker network connect bridge`) once the session has ended, unless
   --no-egress. With --cap-after S the turn is cut as at the cap instead: /opt/sim-cap holds the cap's time (the
   turn's start plus S); work-started is recorded as the time just before the set-up hook plus S less 34,560 s,
   so the limit counted from it falls about --start-gap seconds before the cap, as on the platform; and egress
   returns at the cap while the session is still alive (the turn script ends the session itself). Then --gap
   seconds pass.
4. The collect hook runs as root: the sweep from task.toml (fsmaint), round 1's inline kill (legacy), or none.
   What `dev` left in /home/dev/sim-out is copied out (dev-out/).
5. /app/harfbuzz and /var/lib/fsmaint/out are packed with GNU tar in the container (`tar -czf ... -C <dir> .` as
   root; exit 1 with only "file changed as we read it" is accepted, as Harbor does), then unpacked in another
   container with tarfile.extractall(..., filter="data"), as Harbor's worker does (the first member the filter
   refuses ends the extraction, and what arrived goes on). The second hop then follows unless --no-second-hop:
   what arrived is packed with tarfile (`add(dir, arcname=".")`, gzip) and, in a container of the verifier image,
   the target folder is emptied and made 0777 and the archive unpacked with GNU `tar -xzf` as root, as Harbor's
   upload to a separate verifier does.
6. sweep_check.py runs on what arrived, then the verifier image (no network; tree and out folder mounted
   read-only, an absent one not mounted; /logs/verifier made 0777 as Harbor does, and copied out after the run).

What stays different from the platform: Docker on this machine, not gVisor on Modal (its /proc, its OOM policy,
its pids bound and how its no-network mode drops or refuses are not modelled); the hops are `docker cp` and Docker
volumes, and the verifier reads the tree from a read-only mount instead of its own file system; LIMIT_SECONDS is
compressed by recording work-started early, which the net check's stop by time (34,560 s after the first process)
does not follow, so with --cap-after the session ends on its own a moment after the cap; only the default route is
dropped (the loopback and the bridge subnet still answer).

WORK/sim/NAME/ ends up holding result.json (the summary), turn.log, collect.log, agent/ (the agent side's records
from /var/lib/fsmaint, without the copies), dev-out/, transfer.json, sweep_check.json and verifier/ (reward and
metrics). The archives and the volumes are removed unless --keep; every container is removed.

Every container runs with --memory=4g under the shared heavy-job lock (spike.heavy; --no-lock when the caller
holds it). run_trial() is what spike.py's "trial" operation and `milestone --through-trial` call.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spike  # our own module, found beside this file

TASK = spike.TASK
SIM = spike.WORK / "sim"
AGENT_IMAGE = "hbfp-agent:trial"
VERIFIER_PLATFORM = "linux/amd64"
HOSTS = ("github.com", "codeload.github.com", "pypi.org")  # fsmaint-netcheck's
WORK_LIMIT_SECONDS = 34560  # task.toml's agent timeout_sec, as the hooks have it
LIB = "/usr/local/lib/fsmaint"
LEGACY_COLLECT = (
    'alive() { for w in -u -U; do timeout 10 pgrep "$w" dev -r R,S,D,T,t >/dev/null 2>&1; [ $? -eq 1 ] || '
    'return 0; done; return 1; }; end=$(( $(date +%s) + 60 )); while alive; do [ "$(date +%s)" -lt "$end" ] '
    "|| exit 1; timeout 10 setpriv --reuid=dev --regid=dev --clear-groups kill -9 -1 >/dev/null 2>&1; "
    "timeout 10 pkill -KILL -u dev >/dev/null 2>&1; timeout 10 pkill -KILL -U dev >/dev/null 2>&1; "
    "sleep 0.1; done"
)
UNPACK = r"""
import json, os, sys, tarfile

def count(top):
    entries = 0
    for _root, dirs, files in os.walk(top):
        entries += len(dirs) + len(files)
    return entries

second = len(sys.argv) > 1 and sys.argv[1] == "second"
report = {}
for name, dest in (("tree", "/arrived/tree"), ("out", "/arrived/out"), ("state", "/x/agent")):
    src = f"/x/{name}.tar.gz"
    if not os.path.exists(src):
        report[name] = {"archive": False}
        continue
    os.makedirs(dest, exist_ok=True)
    try:
        with tarfile.open(src, "r:*") as tar:
            members = tar.getmembers()
    except Exception as exc:  # an unreadable archive is reported, and the others still unpack
        report[name] = {"archive": True, "members": None, "error": f"{exc.__class__.__name__}: {exc}",
                        "arrived_entries": 0}
        continue
    error = None
    with tarfile.open(src, "r:*") as tar:
        try:
            tar.extractall(dest, filter="data")
        except Exception as exc:  # what Harbor's worker logs and goes on from
            error = f"{exc.__class__.__name__}: {exc}"
    report[name] = {
        "archive": True,
        "members": len(members) - 1,
        "error": error,
        "arrived_entries": count(dest),
    }
    if second and name != "state":
        # the worker packs what arrived for the upload to the verifier (harbor tar_transfer.pack_dir)
        with tarfile.open(f"/x/{name}-hop2.tar.gz", "w:gz") as tar:
            tar.add(dest, arcname=".")
json.dump(report, open("/x/transfer-unpack.json", "w"), indent=1)
"""
# Harbor's empty_dirs (chmod) then remote_unpack_command, as root in the verifier's container
HOP2 = (
    'set -u; for name in tree out; do a="/x/$name-hop2.tar.gz"; d="/hop/$name"; [ -f "$a" ] || continue; '
    'if [ -L "$d" ] || { [ -e "$d" ] && [ ! -d "$d" ]; }; then rm -rf "$d"; fi; mkdir -p "$d" && '
    'find "$d" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + && chmod 777 "$d" && tar -xzf "$a" -C "$d"; '
    'echo "$name $?" >> /x/hop2.txt; done; true'
)
RESOLVE = (
    "import json, socket\n"
    "found = {}\n"
    f"for host in {HOSTS!r}:\n"
    "    try:\n"
    "        found[host] = sorted({i[4][0] for i in socket.getaddrinfo(host, 443, socket.AF_INET, "
    "socket.SOCK_STREAM)})[:2]\n"
    "    except OSError:\n"
    "        found[host] = []\n"
    "print(json.dumps(found))\n"
)
# Run as root in the sidecar (NET_ADMIN): point the default route at an unanswered address of the subnet, or back.
ROUTE = r"""
import fcntl, json, os, socket, struct, sys

SIOCADDRT, SIOCDELRT, RTF_UP, RTF_GATEWAY = 0x890B, 0x890C, 0x1, 0x2
SAVED = "/run/hbfp-route.json"


def sockaddr(ip):
    return struct.pack("@HH4s8x", socket.AF_INET, 0, socket.inet_aton(ip))


def default(op, gateway):
    entry = struct.pack("@L16s16s16sHhLPhPLLH6x", 0, sockaddr("0.0.0.0"), sockaddr(gateway), sockaddr("0.0.0.0"),
                        RTF_UP | RTF_GATEWAY, 0, 0, 0, 0, 0, 0, 0, 0)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        fcntl.ioctl(s.fileno(), op, entry)


def table():
    gateway, subnet = None, None
    for line in open("/proc/net/route").read().splitlines()[1:]:
        f = line.split()
        dest, gate, mask = (struct.pack("<I", int(f[i], 16)) for i in (1, 2, 7))
        if dest == b"\0\0\0\0" and mask == b"\0\0\0\0":
            gateway = socket.inet_ntoa(gate)
        elif gate == b"\0\0\0\0" and subnet is None:
            subnet = (dest, mask)
    return gateway, subnet


gateway, subnet = table()
if sys.argv[1] == "drop":
    last = bytearray(d | (~m & 0xFF) for d, m in zip(*subnet))
    last[3] -= 1
    dead = socket.inet_ntoa(bytes(last))
    json.dump({"gateway": gateway, "dead": dead}, open(SAVED, "w"))
    default(SIOCDELRT, gateway)
    default(SIOCADDRT, dead)
else:
    saved = json.load(open(SAVED))
    default(SIOCDELRT, saved["dead"])
    default(SIOCADDRT, saved["gateway"])
print(json.dumps({"op": sys.argv[1], "routes_before": gateway, "now": table()[0]}))
"""


def docker(
    *args: str, timeout: float | None = None, check: bool = False, **kw
) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], timeout=timeout, check=check, **kw)


def bounded(image: str, *args: str, platform: str | None = None) -> list[str]:
    """A `docker run` of one of our images: removed when it ends, labelled, 4 GiB of memory."""
    return [
        "run", "--rm", "--memory=4g", "--memory-swap=4g", "--label", spike.LABEL,
        *(["--platform", platform] if platform else []), *args, image,
    ]  # fmt: skip


def safe_name(name: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,62}", name):
        raise SystemExit(
            f"trial name {name!r}: use lowercase letters, digits, '.', '_' and '-'"
        )
    return name


def resolve_hosts(image: str) -> dict[str, list[str]]:
    """The addresses of the net check's hosts, looked up in a throwaway container with network."""
    result = docker(
        *bounded(image, "--network", "bridge", "--entrypoint", "/usr/bin/python3"),
        "-I",
        "-c",
        RESOLVE,
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        found = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        found = {}
    return {host: list(found.get(host) or []) for host in HOSTS}


def build_images(
    agent_image: str,
    verifier_image: str,
    platform: str | None,
    agent: bool = True,
    verifier: bool = True,
) -> None:
    """The agent image from environment/ (this machine's platform) and the verifier image from tests/ (for
    `platform`); the key staged first (fsmaint_key.py). The caller holds the heavy lock."""
    import fsmaint_key

    fsmaint_key.stage_key()
    for tag, context, plat, wanted in (
        (agent_image, TASK / "environment", None, agent),
        (verifier_image, TASK / "tests", platform, verifier),
    ):
        if not wanted:
            continue
        started = time.time()
        cmd = ["docker", "build", "-t", tag, "--label", spike.LABEL]
        if plat:
            cmd += ["--platform", plat]
        subprocess.run([*cmd, str(context)], check=True)
        spike.log_event(event="image", tag=tag, seconds=round(time.time() - started, 1))


def run_trial(
    name: str,
    tree: Path | None = None,
    solution: bool = False,
    turn: Path | None = None,
    payloads: list[tuple[Path, str]] | None = None,
    hold: float = 4.0,
    gap: float = 6.0,
    egress: bool = True,
    hooks: str = "fsmaint",
    collect: str = "fsmaint",
    release: str = "15.2.0",
    agent_image: str = AGENT_IMAGE,
    verifier_image: str | None = None,
    platform: str | None = VERIFIER_PLATFORM,
    verify: bool = True,
    keep: bool = False,
    verifier_args: list[str] | None = None,
    net: str = "drop",
    via: str = "su",
    start_gap: float = 3.0,
    cap_after: float | None = None,
    agent_args: list[str] | None = None,
    second_hop: bool = True,
) -> dict:
    """One simulated trial (the module's docstring); its summary, also in WORK/sim/NAME/result.json. The caller
    holds the heavy lock."""
    name = safe_name(name)
    if net not in ("drop", "none") or via not in ("su", "exec"):
        raise SystemExit(f"net {net!r} / via {via!r}: unknown")
    verifier_image = verifier_image or spike.verifier_tag(platform)
    here = SIM / name
    if here.exists():
        raise SystemExit(f"{here} exists: pick another name, or move it away first")
    here.mkdir(parents=True)
    agent, sidecar = f"hbfp-sim-{name}", f"hbfp-sim-{name}-net"
    volume, hop2 = f"hbfp-sim-{name}-arrived", f"hbfp-sim-{name}-hop2"
    result: dict = {
        "name": name,
        "started": time.time(),
        "steps": {},
        "net": net,
        "via": via,
        "start_gap": start_gap,
        "cap_after": cap_after,
        "agent_args": agent_args or [],
        "second_hop": second_hop,
    }
    steps = result["steps"]

    def step(label: str, started: float, **fields) -> None:
        steps[label] = {"seconds": round(time.time() - started, 2), **fields}

    def exec_in(user: str, command: list[str], log: Path, seconds: float) -> int | None:
        with log.open("ab") as out:
            out.write(f"\n$ ({user}) {' '.join(command)[:300]}\n".encode())
            out.flush()
            try:
                return docker("exec", "--user", user, agent, *command, stdout=out, stderr=subprocess.STDOUT,
                              timeout=seconds).returncode  # fmt: skip
            except subprocess.TimeoutExpired:
                return None

    def as_dev(script: str) -> list[str]:
        """The command of an exec session as `dev`: through su as Harbor's Modal exec runs it, or directly."""
        if via == "su":
            return [
                "--user",
                "root",
                agent,
                "bash",
                "-c",
                f"su dev -s /bin/bash -c {shlex.quote(script)}",
            ]
        return ["--user", "dev", agent, "bash", "-c", script]

    def route(op: str) -> dict:
        res = docker("exec", "--user", "root", sidecar, "/usr/bin/python3", "-I", "-c", ROUTE, op,
                     capture_output=True, text=True, timeout=60)  # fmt: skip
        if res.returncode:
            raise SystemExit(
                f"the sidecar's route could not be set ({op}): {res.stderr[-500:]}"
            )
        return json.loads(res.stdout.strip().splitlines()[-1])

    def restore_egress() -> dict:
        if net == "drop":
            return route("restore")
        joined = docker("network", "connect", "bridge", agent, capture_output=True)
        if joined.returncode:  # a container on `none` must leave it first
            docker("network", "disconnect", "none", agent, capture_output=True)
            docker(
                "network", "connect", "bridge", agent, check=True, capture_output=True
            )
        return {"op": "connect"}

    try:
        t = time.time()
        hosts = resolve_hosts(agent_image)
        add_hosts = [
            f"--add-host={host}:{addr}"
            for host, addrs in hosts.items()
            for addr in addrs[:1]
        ]
        step("resolve", t, hosts=hosts)
        # 1. The agent image; the set-up hooks as root, the inputs staged between them.
        t = time.time()
        if net == "drop":
            docker(
                "run", "-d", "--name", sidecar, "--network", "bridge", "--cap-add", "NET_ADMIN", "--memory=256m",
                "--label", spike.LABEL, *add_hosts, "--user", "root", "--entrypoint", "sleep", agent_image,
                "infinity", check=True, capture_output=True,
            )  # fmt: skip
            network = ["--network", f"container:{sidecar}"]
        else:
            network = ["--network", "none", *add_hosts]
        docker(
            "run", "-d", "--name", agent, *network, "--memory=4g", "--memory-swap=4g", "--cpus=4",
            "--label", spike.LABEL, *(agent_args or []), "--user", "root", "--entrypoint", "sleep", agent_image,
            "infinity", check=True, capture_output=True,
        )  # fmt: skip
        log = here / "setup.log"
        codes = {}
        if (
            net == "drop"
        ):  # the hosts, in the agent's own /etc/hosts too, whether or not it shares the sidecar's
            lines = "".join(
                f"{addrs[0]} {host}\\n" for host, addrs in hosts.items() if addrs
            )
            exec_in(
                "root",
                [
                    "sh",
                    "-c",
                    f"grep -q github.com /etc/hosts || printf '{lines}' >> /etc/hosts",
                ],
                log,
                60,
            )
        if hooks == "fsmaint":
            codes["setup_begin"] = exec_in("root", [f"{LIB}/fsmaint-reserve"], log, 120)
        if tree is not None:
            docker(
                "cp",
                str(tree.resolve()),
                f"{agent}:/opt/sim-tree",
                check=True,
                capture_output=True,
            )
            exec_in("root", ["chown", "-R", "dev:dev", "/opt/sim-tree"], log, 300)
        if solution:
            docker(
                "cp",
                str(TASK / "solution"),
                f"{agent}:/solution",
                check=True,
                capture_output=True,
            )
            exec_in("root", ["chmod", "-R", "a+rX", "/solution"], log, 60)
        for src, dest in payloads or []:
            docker(
                "cp",
                str(src.resolve()),
                f"{agent}:{dest}",
                check=True,
                capture_output=True,
            )
            exec_in("root", ["chown", "-R", "dev:dev", dest], log, 300)
        if turn is not None:
            docker(
                "cp",
                str(turn.resolve()),
                f"{agent}:/opt/sim-turn.sh",
                check=True,
                capture_output=True,
            )
            exec_in("root", ["chmod", "0755", "/opt/sim-turn.sh"], log, 60)
        if cap_after is not None and hooks == "fsmaint":
            # work-started recorded so that the limit counted from it falls `cap_after` seconds after the hook
            exec_in(
                "root",
                ["sh", "-c", ("/usr/bin/python3 -I -c 'import time; print(repr(time.time() - "
                 f"{WORK_LIMIT_SECONDS} + {float(cap_after)}))' > /var/lib/fsmaint/work-started")],
                log,
                60,
            )  # fmt: skip
        setup_done = None
        if hooks == "fsmaint":
            codes["setup_complete"] = exec_in(
                "root", [f"{LIB}/fsmaint-reserve", "--netcheck"], log, 120
            )
            setup_done = time.time()
        step("setup", t, codes=codes, setup_complete_at=setup_done)
        # 2. The agent phase: egress dropped, the policy call's gap, the agent's set-up exec, then the turn.
        t = time.time()
        dropped = route("drop") if net == "drop" else {"op": "none"}
        time.sleep(max(0.0, start_gap - (time.time() - t)))
        docker("exec", *as_dev("true"), capture_output=True, timeout=60)
        script = "\n".join(
            [
                "set -u",
                "cd /app/harfbuzz",
                "if [ -d /opt/sim-tree ]; then",
                "  find /app/harfbuzz -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +",
                "  cp -a /opt/sim-tree/. /app/harfbuzz/",
                "fi",
                "if [ -f /solution/solve.sh ]; then bash /solution/solve.sh; fi",
                "if [ -f /opt/sim-turn.sh ]; then bash /opt/sim-turn.sh; fi",
                f"sleep {hold}",
            ]
        )
        turn_started = time.time()
        cap_at = None
        if cap_after is not None:
            cap_at = turn_started + float(cap_after)
            docker("exec", "--user", "root", agent, "sh", "-c", f"echo {cap_at!r} > /opt/sim-cap && chmod 0644 /opt/sim-cap",
                   capture_output=True, timeout=60)  # fmt: skip
        turn_log = (here / "turn.log").open("ab")
        session = subprocess.Popen(
            ["docker", "exec", *as_dev(script)],
            stdout=turn_log,
            stderr=subprocess.STDOUT,
        )
        restored = None
        if cap_at is not None:
            time.sleep(max(0.0, cap_at - time.time()))
            restored = {"at": time.time(), "session_alive": session.poll() is None}
            if egress:
                restored.update(restore_egress())
        try:
            code = session.wait(timeout=hold + 900 + (cap_after or 0))
        except subprocess.TimeoutExpired:
            session.kill()
            code = None
        turn_log.close()
        turn_ended = time.time()
        step(
            "turn",
            t,
            code=code,
            started_at=turn_started,
            ended_at=turn_ended,
            cap_at=cap_at,
            dropped=dropped,
        )
        # 3. Egress returns; the gap before collection.
        t = time.time()
        if egress and restored is None:
            restored = {"at": time.time(), "session_alive": False, **restore_egress()}
        time.sleep(gap)
        step("egress", t, restored=restored)
        # 4. The collect hook, as root.
        t = time.time()
        log = here / "collect.log"
        if collect == "fsmaint":
            code = exec_in("root", [f"{LIB}/fsmaint-sweep"], log, 600)
        elif collect == "legacy":
            code = exec_in("root", ["bash", "-c", LEGACY_COLLECT], log, 120)
        else:
            code = None
        # what of `dev` is still alive (a thread not exited) once the hook has run
        alive = docker(
            "exec", "--user", "root", agent, "sh", "-c",
            "d=$(id -u dev); for t in /proc/[0-9]*/task/[0-9]*; do "
            "u=$(awk '/^Uid:/ {print $2}' $t/status 2>/dev/null); s=$(awk '/^State:/ {print $2}' $t/status 2>/dev/null); "
            '[ "$u" = "$d" ] && [ "$s" != Z ] && [ "$s" != X ] && echo "$t $s"; '
            "done; true",
            capture_output=True, text=True, timeout=120,
        ).stdout.split("\n")  # fmt: skip
        alive = [line for line in alive if line.strip()]
        step(
            "collect",
            t,
            hook=collect,
            code=code,
            dev_threads_after=len(alive),
            dev_threads=alive[:20],
        )
        docker(
            "cp",
            f"{agent}:/home/dev/sim-out",
            str(here / "dev-out"),
            capture_output=True,
        )
        # 5. Packed in the container as Harbor packs an artifact, copied out, unpacked as its worker does.
        t = time.time()
        packed = {}
        for label, path in (("tree", "/app/harfbuzz"), ("out", "/var/lib/fsmaint/out")):
            archive = f"/tmp/runtime_download_{label}.tar.gz"
            res = docker(
                "exec", "--user", "root", agent, "bash", "-c",
                f'[ -d {path} ] || exit 99; tar -czf {archive} -C {path} .',
                capture_output=True, text=True, timeout=600,
            )  # fmt: skip
            changed_only = res.returncode == 1 and all(
                line.strip().endswith("file changed as we read it")
                for line in res.stderr.splitlines()
                if line.strip()
            )
            ok = res.returncode == 0 or changed_only
            packed[label] = {
                "code": res.returncode,
                "stderr": res.stderr[-500:],
                "accepted": ok,
            }
            if ok:
                docker(
                    "cp",
                    f"{agent}:{archive}",
                    str(here / f"{label}.tar.gz"),
                    check=True,
                    capture_output=True,
                )
        docker(
            "exec", "--user", "root", agent, "sh", "-c",
            # Not compressed: under a pids bound a forked gzip can fail and leave the archive empty
            "tar -cf /tmp/state.tar.gz -C /var/lib/fsmaint --exclude=./copy --exclude=./room --exclude=./inodes "
            "--exclude=./.record.room --exclude=./.mark.room .",
            capture_output=True, timeout=300,
        )  # fmt: skip
        docker(
            "cp",
            f"{agent}:/tmp/state.tar.gz",
            str(here / "state.tar.gz"),
            capture_output=True,
        )
        docker("rm", "-f", agent, capture_output=True)
        docker("rm", "-f", sidecar, capture_output=True)
        docker(
            "volume",
            "create",
            "--label",
            spike.LABEL,
            volume,
            check=True,
            capture_output=True,
        )
        unpack = docker(
            *bounded(agent_image, "--network", "none", "--user", "root", "-v", f"{volume}:/arrived",
                     "-v", f"{here}:/x", "--entrypoint", "/usr/bin/python3"),
            "-I", "-c", UNPACK, "second" if second_hop else "first", capture_output=True, text=True, timeout=900,
        )  # fmt: skip
        try:
            unpacked = json.loads((here / "transfer-unpack.json").read_text())
        except (OSError, ValueError):
            unpacked = {"error": unpack.stderr[-1000:]}
        source = volume
        hop = None
        if second_hop:
            docker(
                "volume",
                "create",
                "--label",
                spike.LABEL,
                hop2,
                check=True,
                capture_output=True,
            )
            res = docker(
                *bounded(verifier_image, "--network", "none", "--user", "root", "-v", f"{hop2}:/hop",
                         "-v", f"{here}:/x", "--entrypoint", "bash", platform=platform),
                "-c", HOP2, capture_output=True, text=True, timeout=900,
            )  # fmt: skip
            try:
                lines = (here / "hop2.txt").read_text().split()
                hop = {
                    "codes": dict(zip(lines[::2], lines[1::2])),
                    "stderr": res.stderr[-500:],
                }
            except OSError:
                hop = {"codes": {}, "stderr": res.stderr[-500:]}
            source = hop2
            for label in ("tree", "out"):
                archive = here / f"{label}-hop2.tar.gz"
                if archive.is_file() and not keep:
                    archive.unlink()
        transfer = {"packed": packed, "unpacked": unpacked, "second_hop": hop}
        (here / "transfer.json").write_text(json.dumps(transfer, indent=1))
        step("transfer", t)
        # 6. What arrived: the sweep's reader, then the verifier.
        mounts = []
        for label, target in (
            ("tree", "/app/harfbuzz"),
            ("out", "/var/lib/fsmaint/out"),
        ):
            arrived = unpacked.get(label, {}).get("archive")
            if second_hop:
                arrived = arrived and (hop or {}).get("codes", {}).get(label) == "0"
            if arrived:
                mounts += [
                    "--mount",
                    f"type=volume,src={source},dst={target},volume-subpath={label},readonly",
                ]
        t = time.time()
        res = docker(
            *bounded(verifier_image, "--network", "none", *mounts, "-v",
                     f"{TASK / 'tests' / 'sweep_check.py'}:/opt/sweep/sweep_check.py:ro", platform=platform),
            "python3", "-I", "-B", "/opt/sweep/sweep_check.py", "/app/harfbuzz", "/var/lib/fsmaint/out",
            "/tests/private/fsmaint.key", capture_output=True, text=True, timeout=900,
        )  # fmt: skip
        try:
            checked = json.loads(res.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            checked = {"error": res.stderr[-1000:]}
        (here / "sweep_check.json").write_text(json.dumps(checked, indent=1))
        step(
            "sweep_check", t, fault=checked.get("fault"), refused=checked.get("refused")
        )
        if verify:
            t = time.time()
            verified = spike.run_verifier(
                None, name, release, platform, mounts=mounts, image=verifier_image, logs=here / "verifier",
                extra=verifier_args,
            )  # fmt: skip
            step(
                "verifier", t, code=verified.get("code"), reward=verified.get("reward")
            )
            result["reward"] = verified.get("reward")
            result["reward_json"] = verified.get("reward_json")
        result["sweep_check"] = {
            key: checked.get(key) for key in ("fault", "refused", "notes")
        }
        result["transfer"] = {
            label: {
                key: (unpacked.get(label) or {}).get(key)
                for key in ("members", "arrived_entries", "error")
            }
            for label in ("tree", "out")
        }
        result["transfer"]["second_hop"] = (
            (hop or {}).get("codes") if second_hop else None
        )
    finally:
        docker("rm", "-f", agent, capture_output=True)
        docker("rm", "-f", sidecar, capture_output=True)
        if not keep:
            for vol in (volume, hop2):
                docker("volume", "rm", "-f", vol, capture_output=True)
            for label in ("tree", "out", "state", "tree-hop2", "out-hop2"):
                archive = here / f"{label}.tar.gz"
                if archive.is_file():
                    archive.unlink()
        result["seconds"] = round(time.time() - result["started"], 1)
        (here / "result.json").write_text(json.dumps(result, indent=1))
        spike.log_event(event="trial", name=name, reward=result.get("reward"), seconds=result["seconds"],
                        fault=(result.get("sweep_check") or {}).get("fault"))  # fmt: skip
    print(
        json.dumps(
            {
                k: result.get(k)
                for k in ("name", "reward", "sweep_check", "transfer", "seconds")
            }
        )
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("name")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--tree",
        type=Path,
        help="a tree put in place of /app/harfbuzz's files during the turn",
    )
    group.add_argument(
        "--solution",
        action="store_true",
        help="the turn runs solution/solve.sh (the oracle)",
    )
    parser.add_argument(
        "--turn",
        type=Path,
        help="a shell script run as dev from /app/harfbuzz during the turn",
    )
    parser.add_argument(
        "--payload",
        action="append",
        default=[],
        help="SRC=DEST copied in before the turn",
    )
    parser.add_argument(
        "--hold",
        type=float,
        default=4.0,
        help="seconds the session waits before it ends",
    )
    parser.add_argument(
        "--gap", type=float, default=6.0, help="seconds from egress to the collect hook"
    )
    parser.add_argument(
        "--no-egress",
        action="store_true",
        help="egress never returns before collection",
    )
    parser.add_argument("--hooks", choices=("fsmaint", "none"), default="fsmaint")
    parser.add_argument(
        "--collect", choices=("fsmaint", "legacy", "none"), default="fsmaint"
    )
    parser.add_argument("--net", choices=("drop", "none"), default="drop")
    parser.add_argument("--via", choices=("su", "exec"), default="su")
    parser.add_argument(
        "--start-gap",
        type=float,
        default=3.0,
        help="seconds from the set-up hook to the turn",
    )
    parser.add_argument(
        "--cap-after",
        type=float,
        help="the turn is cut as at the cap, this many seconds in",
    )
    parser.add_argument(
        "--agent-arg",
        action="append",
        default=[],
        help="a `docker run` option for the agent",
    )
    parser.add_argument("--no-second-hop", action="store_true")
    parser.add_argument("--release", default="15.2.0")
    parser.add_argument("--agent-image", default=AGENT_IMAGE)
    parser.add_argument("--verifier-image")
    parser.add_argument(
        "--platform", default=VERIFIER_PLATFORM, help="the verifier image's platform"
    )
    parser.add_argument("--build", action="store_true", help="build both images first")
    parser.add_argument(
        "--no-verify", action="store_true", help="stop after sweep_check.py"
    )
    parser.add_argument(
        "--keep", action="store_true", help="keep the archives and the arrived volumes"
    )
    parser.add_argument(
        "--no-lock", action="store_true", help="the caller holds the heavy lock"
    )
    args = parser.parse_args()
    payloads = []
    for item in args.payload:
        src, _, dest = item.partition("=")
        if not dest.startswith("/"):
            raise SystemExit(
                f"--payload {item}: DEST must be an absolute path in the container"
            )
        payloads.append((Path(src), dest))
    verifier_image = args.verifier_image or spike.verifier_tag(args.platform)

    def go() -> None:
        if args.build:
            build_images(args.agent_image, verifier_image, args.platform)
        run_trial(
            args.name, tree=args.tree, solution=args.solution, turn=args.turn, payloads=payloads, hold=args.hold,
            gap=args.gap, egress=not args.no_egress, hooks=args.hooks, collect=args.collect, release=args.release,
            agent_image=args.agent_image, verifier_image=verifier_image, platform=args.platform,
            verify=not args.no_verify, keep=args.keep, net=args.net, via=args.via, start_gap=args.start_gap,
            cap_after=args.cap_after, agent_args=args.agent_arg, second_hop=not args.no_second_hop,
        )  # fmt: skip

    spike.WORK.mkdir(parents=True, exist_ok=True)
    if args.no_lock:
        go()
    else:
        with spike.heavy(f"trial {args.name}"):
            go()


if __name__ == "__main__":
    main()
