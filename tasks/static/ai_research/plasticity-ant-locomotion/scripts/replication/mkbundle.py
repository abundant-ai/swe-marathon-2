"""Assemble an author-only Oddish bundle that runs learners through the protocol on CPUs.

usage: python scripts/replication/mkbundle.py NAME SEEDS(comma) SEGMENTS STEPS TIMEOUT_SEC [LEARNERS(comma)]

Every (learner, seed) pair runs as its own process. Results land in /app/out/<learner>_s<seed>/segment_K.json.
"""

import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[2]
name, seeds, segments, steps, timeout = sys.argv[1:6]
labels = sys.argv[6].split(",") if len(sys.argv) > 6 else ["base", "cbp"]
out = TASK / "experiment" / "dist" / name
if out.exists():
    shutil.rmtree(out)
for d in ("environment", "tests", "solution"):
    (out / d).mkdir(parents=True)
(out / "environment" / "Dockerfile").write_text(
    "FROM python:3.8-slim-bookworm\n"
    "ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 DEBIAN_FRONTEND=noninteractive\n"
    "RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libosmesa6-dev"
    " libgl1-mesa-dev libglew-dev patchelf && rm -rf /var/lib/apt/lists/*\n"
    "RUN pip install torch==2.1.0+cpu --extra-index-url https://download.pytorch.org/whl/cpu\n"
    "RUN pip install setuptools==44.0.0 numpy==1.24.1 gym==0.23.1 free-mujoco-py==2.1.6\n"
    'RUN python -W ignore -c "import mujoco_py, gym; gym.make(\'Ant-v3\').reset()"\n'
    "RUN install -d -m 1777 /app/out\nWORKDIR /app\n"
)
(out / "tests" / "Dockerfile").write_text(
    "FROM python:3.12-slim-bookworm\nCOPY test.sh verify.py /tests/\nRUN mkdir -p /logs/verifier\nWORKDIR /app\n"
)
(out / "tests" / "test.sh").write_text(
    "#!/usr/bin/env bash\nexec python3 /tests/verify.py\n"
)
(out / "tests" / "verify.py").write_text(
    "import glob, json, os\n"
    "res = {}\n"
    'for f in sorted(glob.glob("/app/out/*/segment_*.json")):\n'
    "    row = json.load(open(f))\n"
    '    res.setdefault(os.path.basename(os.path.dirname(f)), {})[row["segment"]] = row["mean_return_last_fifth"]\n'
    'os.makedirs("/logs/verifier", exist_ok=True)\n'
    'json.dump(res, open("/logs/verifier/details.json", "w"))\n'
    'json.dump({"reward": 1.0 if res else 0.0}, open("/logs/verifier/reward.json", "w"))\n'
    "print(res)\n"
)
sol = out / "solution"
shutil.copy2(TASK / "environment" / "app" / "protocol.py", sol / "protocol.py")
shutil.copy2(TASK / "environment" / "app" / "base_learner.py", sol / "base.py")
shutil.copy2(TASK / "solution" / "learner.py", sol / "learner.py")
shutil.copy2(TASK / "scripts" / "reference_learners" / "l2_learner.py", sol / "l2.py")
shutil.copy2(TASK / "scripts" / "reference_learners" / "ns_learner.py", sol / "ns.py")
shutil.copy2(TASK / "environment" / "app" / "frictions.npy", sol / "frictions.npy")
(sol / "run.py").write_text(
    "import os, subprocess, sys\n"
    "here = os.path.dirname(os.path.abspath(__file__))\n"
    'print("cpus", os.cpu_count(), flush=True)\n'
    "procs = []\n"
    f"for seed in [{seeds}]:\n"
    f"    for label in {labels!r}:\n"
    '        file = {"base": "base.py", "ns": "ns.py", "l2": "l2.py", "cbp": "learner.py"}[label]\n'
    '        out = f"/app/out/{label}_s{seed}"\n'
    "        os.makedirs(out, exist_ok=True)\n"
    '        cmd = [sys.executable, "-W", "ignore", os.path.join(here, "protocol.py"), os.path.join(here, file),'
    f' str(seed), out, "--segments", "{segments}", "--steps", "{steps}"]\n'
    '        procs.append(subprocess.Popen(cmd, stdout=open(out + "/log.txt", "w"), stderr=subprocess.STDOUT,'
    ' env={**os.environ, "OMP_NUM_THREADS": "1"}))\n'
    "codes = [p.wait() for p in procs]\n"
    'print("exit codes", codes, flush=True)\n'
)
(sol / "solve.sh").write_text(
    '#!/usr/bin/env bash\nset -euo pipefail\npython3 "$(cd "$(dirname "$0")" && pwd)/run.py"\n'
)
(out / "instruction.md").write_text(
    "Author-only replication of loss of plasticity in reinforcement learning. Only the oracle agent is run.\n"
)
(out / "task.toml").write_text(f"""schema_version = "1.4"
artifacts = ["/app/out"]

[task]
name = "abundant/{name}"
description = "Author-only replication: loss of plasticity of PPO on an ant with changing friction (Dohare et al., Nature 2024)."
authors = [{{ name = "QingyuanWuNothing", email = "qingyuanwu4work@gmail.com" }}]

[metadata]
reward_type = "continuous"

[agent]
timeout_sec = {timeout}
network_mode = "no-network"

[environment]
network_mode = "allowlist"
allowed_hosts = ["pypi.org", "files.pythonhosted.org", "download.pytorch.org", "download-r2.pytorch.org", "deb.debian.org"]
build_timeout_sec = 3600
cpus = 8
memory_mb = 16384
storage_mb = 20000
workdir = "/app"

[verifier]
environment_mode = "separate"
network_mode = "no-network"
timeout_sec = 600
user = "root"

[verifier.environment]
network_mode = "allowlist"
allowed_hosts = ["pypi.org", "files.pythonhosted.org"]
build_timeout_sec = 600
cpus = 1
memory_mb = 2048
storage_mb = 2048
workdir = "/app"
""")
print(out)
