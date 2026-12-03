"""Assemble an author-only Oddish bundle that runs one reference learner through the protocol on a GPU.

usage: python scripts/replication/mkbundle.py NAME LABEL(base|cbp|sp|scratch) SEED GPU TIMEOUT_SEC [INCREMENTS]
"""

import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[2]
name, label, seed, gpu, timeout = sys.argv[1:6]
increments = sys.argv[6] if len(sys.argv) > 6 else ""
out = TASK / "experiment" / "dist" / name
if out.exists():
    shutil.rmtree(out)
for d in ("environment", "tests", "solution"):
    (out / d).mkdir(parents=True)
(out / "environment" / "Dockerfile").write_text(
    "FROM python:3.12-slim-bookworm\n"
    "ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1\n"
    "RUN pip install torch==2.15.0 numpy==2.2.6\n"
    "RUN python3 - <<'PY'\n"
    "import io, os, pickle, tarfile, urllib.request, numpy as np\n"
    'os.makedirs("/app/data", exist_ok=True)\n'
    'raw = urllib.request.urlopen("https://www.cs.toronto.edu/~kriz/cifar-100-python.tar.gz", timeout=600).read()\n'
    "t = tarfile.open(fileobj=io.BytesIO(raw))\n"
    "for split in ('train', 'test'):\n"
    '    d = pickle.load(t.extractfile("cifar-100-python/" + split), encoding="bytes")\n'
    '    x = np.asarray(d[b"data"], dtype=np.uint8).reshape(-1, 3, 32, 32).transpose(0, 2, 3, 1)\n'
    '    np.savez(f"/app/data/cifar100_{split}.npz", images=np.ascontiguousarray(x),'
    ' labels=np.asarray(d[b"fine_labels"], dtype=np.int64))\n'
    "PY\n"
    "RUN install -d -m 1777 /app/out /app/work\nWORKDIR /app\n"
)
(out / "tests" / "Dockerfile").write_text(
    "FROM python:3.12-slim-bookworm\nCOPY test.sh verify.py /tests/\nRUN mkdir -p /logs/verifier\nWORKDIR /app\n"
)
(out / "tests" / "test.sh").write_text("#!/usr/bin/env bash\nexec python3 /tests/verify.py\n")
(out / "tests" / "verify.py").write_text(
    "import glob, json, os\n"
    'res = {os.path.basename(f)[:-5]: json.load(open(f)) for f in sorted(glob.glob("/app/out/*.json"))}\n'
    'os.makedirs("/logs/verifier", exist_ok=True)\n'
    'json.dump(res, open("/logs/verifier/details.json", "w"))\n'
    'json.dump({"reward": 1.0 if res else 0.0}, open("/logs/verifier/reward.json", "w"))\n'
    'print({k: [round(r["test_accuracy"], 3) for r in v["increments"]] for k, v in res.items()})\n'
)
sol = out / "solution"
files = {
    "base": TASK / "environment" / "app" / "base_learner.py",
    "cbp": TASK / "solution" / "learner.py",
    "sp": TASK / "scripts" / "reference_learners" / "shrink_perturb_learner.py",
    "scratch": TASK / "scripts" / "reference_learners" / "scratch_learner.py",
}
shutil.copy2(TASK / "environment" / "app" / "protocol.py", sol / "protocol.py")
shutil.copy2(TASK / "environment" / "app" / "base_learner.py", sol / "base_learner.py")
shutil.copy2(files[label], sol / f"{label}.py")
shutil.copy2(TASK / "scripts" / "replication" / "run_reference.py", sol / "run_reference.py")
suffix = "_part" + increments.split(",")[0] if increments else ""
(sol / "solve.sh").write_text(
    "#!/usr/bin/env bash\nset -euo pipefail\n"
    'here="$(cd "$(dirname "$0")" && pwd)"\n'
    "nvidia-smi --query-gpu=name,memory.total --format=csv || true\n"
    f'PYTHONPATH="$here" python3 "$here/run_reference.py" "$here/{label}.py" {label} {seed}'
    f" /app/out/{label}_s{seed}{suffix}.json {increments}\n"
)
(out / "instruction.md").write_text(
    "Author-only replication of class-incremental CIFAR-100. Only the oracle agent is run.\n"
)
template = (TASK / "task.toml").read_text()
head, rest = template.split("[agent]", 1)
head = head.replace("swe-m2_ai-research_weight-space-class-addition-cifar100", name).replace(
    '"/app/submission"', '"/app/out"'
)
agent = f'[agent]\ntimeout_sec = {timeout}\nnetwork_mode = "no-network"\n\n'
env = rest[rest.index("[environment]") : rest.index("[verifier]")]
env = env.replace('"deb.debian.org"]', '"deb.debian.org", "www.cs.toronto.edu", "cave.cs.toronto.edu"]').replace(
    '"A100"', f'"{gpu}"'
)
verifier = (
    '[verifier]\nenvironment_mode = "separate"\nnetwork_mode = "no-network"\ntimeout_sec = 600\nuser = "root"\n\n'
    '[verifier.environment]\nnetwork_mode = "allowlist"\nallowed_hosts = ["pypi.org", "files.pythonhosted.org"]\n'
    'build_timeout_sec = 600\ncpus = 1\nmemory_mb = 2048\nstorage_mb = 2048\nworkdir = "/app"\n'
)
(out / "task.toml").write_text(head + agent + env + verifier)
print(out)
