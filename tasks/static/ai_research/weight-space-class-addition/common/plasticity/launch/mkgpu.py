"""Assemble a GPU replication bundle: python3 mkgpu.py NAME DATASET(cifar10|cifar100) JOBS_JSON GPU_TYPE TIMEOUT_SEC"""
import json, shutil, sys
from pathlib import Path
H = Path(__file__).resolve().parent; name, ds, jobs, gpu, timeout = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
out = H.parent / "dist" / name
if out.exists(): shutil.rmtree(out)
for d in ("environment", "tests", "solution"): (out / d).mkdir(parents=True)
tar, folder, key = ("cifar-10-python.tar.gz", "cifar-10-batches-py", "labels") if ds == "cifar10" else ("cifar-100-python.tar.gz", "cifar-100-python", "fine_labels")
(out / "environment" / "Dockerfile").write_text(f'''FROM python:3.12-slim-bookworm
ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
RUN pip install torch==2.15.0 numpy==2.2.6 wandb==0.19.11
RUN python3 - <<'PY'
import io, os, pickle, tarfile, urllib.request, numpy as np
os.makedirs("/app/data", exist_ok=True)
raw = urllib.request.urlopen("https://www.cs.toronto.edu/~kriz/{tar}", timeout=600).read()
t = tarfile.open(fileobj=io.BytesIO(raw))
def load(member):
    d = pickle.load(t.extractfile("{folder}/" + member), encoding="bytes")
    return np.asarray(d[b"data"], dtype=np.uint8).reshape(-1, 3, 32, 32).transpose(0, 2, 3, 1), np.asarray(d[b"{key}"], dtype=np.int64)
if "{ds}" == "cifar10":
    parts = [load(f"data_batch_{{i}}") for i in range(1, 6)]
    xtr, ytr = np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts]); xte, yte = load("test_batch")
else:
    xtr, ytr = load("train"); xte, yte = load("test")
np.savez("/app/data/{ds}.npz", train_images=np.ascontiguousarray(xtr), train_labels=ytr, test_images=np.ascontiguousarray(xte), test_labels=yte)
print(xtr.shape, xte.shape, np.bincount(ytr)[:5])
PY
RUN install -d -m 1777 /app/out
WORKDIR /app
''')
(out / "tests" / "Dockerfile").write_text("FROM python:3.12-slim-bookworm\nCOPY test.sh verify.py /tests/\nRUN mkdir -p /logs/verifier\nWORKDIR /app\n")
(out / "tests" / "test.sh").write_text("#!/usr/bin/env bash\nexec python3 /tests/verify.py\n")
(out / "tests" / "verify.py").write_text('''import glob, json, os
res = {os.path.basename(f)[:-5]: json.load(open(f)) for f in sorted(glob.glob("/app/out/*.json"))}
os.makedirs("/logs/verifier", exist_ok=True)
json.dump(res, open("/logs/verifier/details.json", "w"))
json.dump({"reward": 1.0 if res else 0.0}, open("/logs/verifier/reward.json", "w"))
print({k: [round(r["test"], 3) for r in v["increments"]] for k, v in res.items()})
''')
shutil.copy2(H / ds / "train.py", out / "solution" / "train.py")
shutil.copy2(jobs, out / "solution" / "jobs.json")
(out / "solution" / "run.py").write_text('''import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__)); jobs = json.load(open(os.path.join(here, "jobs.json")))
os.makedirs("/app/out", exist_ok=True)
print(subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv"], capture_output=True, text=True).stdout, flush=True)
par = jobs["parallel"]; pending = list(jobs["runs"].items()); live = []
while pending or live:
    live = [p for p in live if p.poll() is None]
    while pending and len(live) < par:
        name, args = pending.pop(0)
        live.append(subprocess.Popen([sys.executable, os.path.join(here, "train.py"), args[0], str(args[1]), f"/app/out/{name}.json", *map(str, args[2:])], stdout=open(f"/app/out/{name}.log", "w"), stderr=subprocess.STDOUT))
    time.sleep(5)
''')
(out / "solution" / "solve.sh").write_text('#!/usr/bin/env bash\nset -euo pipefail\npython3 "$(cd "$(dirname "$0")" && pwd)/run.py"\n')
(out / "instruction.md").write_text("Author-only replication of class-incremental learning after Dohare et al. Only the oracle agent is run.\n")
(out / "task.toml").write_text(f'''schema_version = "1.4"
artifacts = ["/app/out"]

[task]
name = "abundant/{name}"
description = "Author-only replication: loss of plasticity in class-incremental {ds} (Dohare et al., Nature 2024)."
authors = [{{ name = "QingyuanWuNothing", email = "qingyuanwu4work@gmail.com" }}]

[metadata]
reward_type = "continuous"

[agent]
timeout_sec = {timeout}
network_mode = "allowlist"
allowed_hosts = ["api.wandb.ai", "storage.googleapis.com"]

[environment]
network_mode = "allowlist"
allowed_hosts = ["pypi.org", "files.pythonhosted.org", "www.cs.toronto.edu", "cave.cs.toronto.edu"]
build_timeout_sec = 3600
cpus = 8
memory_mb = 32768
storage_mb = 30000
gpus = 1
gpu_types = ["{gpu}"]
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
''')
print(out)
