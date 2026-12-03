"""Assemble an author-only Oddish bundle that runs learners through the protocol on one GPU.

usage: python scripts/replication/mkbundle.py NAME SEEDS(comma) TASKS EXAMPLES TIMEOUT_SEC [GPU]

Every (learner, seed) pair runs as its own process. Results land in /app/out/<learner>_s<seed>/task_K.json.
"""

import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[2]
name, seeds, tasks, examples, timeout = sys.argv[1:6]
gpu = sys.argv[6] if len(sys.argv) > 6 else "A100"
out = TASK / "experiment" / "dist" / name
if out.exists():
    shutil.rmtree(out)
for d in ("environment", "tests", "solution"):
    (out / d).mkdir(parents=True)
(out / "environment" / "Dockerfile").write_text(
    "FROM python:3.12-slim-bookworm\n"
    "ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1\n"
    "RUN pip install torch==2.15.0\n"
    "RUN pip install numpy==2.2.6\n"
    "RUN python3 - <<'PY'\n"
    "import gzip, os, urllib.request, numpy as np\n"
    'base = "https://ossci-datasets.s3.amazonaws.com/mnist/"\n'
    "get = lambda f, o: np.frombuffer(gzip.decompress(urllib.request.urlopen(base + f, timeout=300).read()), np.uint8, offset=o)\n"
    'os.makedirs("/app/data", exist_ok=True)\n'
    'np.savez("/app/data/mnist_train.npz", images=get("train-images-idx3-ubyte.gz", 16).reshape(-1, 28, 28),'
    ' labels=get("train-labels-idx1-ubyte.gz", 8).astype(np.int64))\n'
    "PY\n"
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
    'for f in sorted(glob.glob("/app/out/*/task_*.json")):\n'
    "    row = json.load(open(f))\n"
    '    res.setdefault(os.path.basename(os.path.dirname(f)), {})[row["task"]] = row["online_accuracy"]\n'
    'os.makedirs("/logs/verifier", exist_ok=True)\n'
    'json.dump(res, open("/logs/verifier/details.json", "w"))\n'
    'json.dump({"reward": 1.0 if res else 0.0}, open("/logs/verifier/reward.json", "w"))\n'
    "print({k: len(v) for k, v in res.items()})\n"
)
sol = out / "solution"
shutil.copy2(TASK / "environment" / "app" / "protocol.py", sol / "protocol.py")
shutil.copy2(TASK / "environment" / "app" / "base_learner.py", sol / "base.py")
shutil.copy2(TASK / "solution" / "learner.py", sol / "cbp.py")
(sol / "run.py").write_text(
    "import os, subprocess, sys\n"
    "here = os.path.dirname(os.path.abspath(__file__))\n"
    'print("cpus", os.cpu_count(), flush=True)\n'
    "procs = []\n"
    f"for seed in [{seeds}]:\n"
    '    for label in ("base", "cbp"):\n'
    '        out = f"/app/out/{label}_s{seed}"\n'
    "        os.makedirs(out, exist_ok=True)\n"
    '        cmd = [sys.executable, os.path.join(here, "protocol.py"), os.path.join(here, label + ".py"),'
    f' str(seed), out, "--tasks", "{tasks}", "--examples", "{examples}"]\n'
    '        procs.append(subprocess.Popen(cmd, stdout=open(out + "/log.txt", "w"), stderr=subprocess.STDOUT,'
    ' env={**os.environ, "OMP_NUM_THREADS": "1"}))\n'
    "codes = [p.wait() for p in procs]\n"
    'subprocess.run("rm -f /app/out/*/task_*.pt", shell=True)\n'
    'print("exit codes", codes, flush=True)\n'
)
(sol / "solve.sh").write_text(
    '#!/usr/bin/env bash\nset -euo pipefail\npython3 "$(cd "$(dirname "$0")" && pwd)/run.py"\n'
)
(out / "instruction.md").write_text(
    "Author-only replication of loss of plasticity on Online Permuted MNIST. Only the oracle agent is run.\n"
)
(out / "task.toml").write_text(f"""schema_version = "1.4"
artifacts = ["/app/out"]

[task]
name = "abundant/{name}"
description = "Author-only replication: loss of plasticity on Online Permuted MNIST (Dohare et al., Nature 2024)."
authors = [{{ name = "QingyuanWuNothing", email = "qingyuanwu4work@gmail.com" }}]

[metadata]
reward_type = "continuous"

[agent]
timeout_sec = {timeout}
network_mode = "no-network"

[environment]
network_mode = "allowlist"
allowed_hosts = ["pypi.org", "files.pythonhosted.org", "download.pytorch.org", "download-r2.pytorch.org", "deb.debian.org", "ossci-datasets.s3.amazonaws.com"]
build_timeout_sec = 3600
cpus = 8
gpus = 1
gpu_types = ["{gpu}"]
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
