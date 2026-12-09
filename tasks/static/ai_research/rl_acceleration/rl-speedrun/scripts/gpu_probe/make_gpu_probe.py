"""Write one throwaway Oddish task per GPU type that runs probe.py as its oracle.

Usage: python make_gpu_probe.py [GPU ...]   (default: A100-80GB L40S A10 RTX-PRO-6000)
Output: <task>/experiment/gpu-probe/<slug>/, ready for `oddish run ... -a oracle`.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parents[1]
FLASHRL_COMMIT = '64a404b7ab6388ea147eb9b857ab1b80bae57a1a'
DEFAULT_GPUS = ['A100-80GB', 'L40S', 'A10', 'RTX-PRO-6000']

# git: tplt (train.py --log) runs `git describe`.
# The official python image from AWS's public mirror: Modal's builder hits Docker Hub's anonymous
# pull limit (2026-12-09, toomanyrequests on all four first probes).
DOCKERFILE = f'''FROM public.ecr.aws/docker/library/python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends build-essential curl ca-certificates git \\
 && rm -rf /var/lib/apt/lists/*
# provenance-okay
RUN curl -fsSL https://github.com/codingfisch/flashrl/archive/{FLASHRL_COMMIT}.tar.gz | tar xz -C /opt \\
 && mv /opt/flashrl-{FLASHRL_COMMIT} /opt/flashrl
RUN pip install --no-cache-dir -e '/opt/flashrl[test]'
ENV FLASHRL_COMMIT={FLASHRL_COMMIT}
WORKDIR /app
CMD ["sleep", "infinity"]
'''

TASK_TOML = '''schema_version = "1.4"

[task]
name = "abundant/{name}"
description = "Development probe for rl-speedrun: FlashRL support, parity and time to target on one {gpu}."
authors = [{{ name = "rl-speedrun authors", email = "noreply@abundant.ai" }}]

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 7200

[environment]
network_mode = "no-network"
build_timeout_sec = 3600
cpus = 8
memory_mb = 65536
storage_mb = 102400
gpus = 1
gpu_types = ["{gpu}"]
workdir = "/app"

[environment.env]
PROBE_GPU = "{gpu}"

[verifier]
timeout_sec = 600
'''

INSTRUCTION = '''# GPU probe

This task records how a pinned FlashRL build behaves on this machine's GPU. Its reference solution
does the measuring; there is nothing to build.
'''

SOLVE = '''#!/usr/bin/env bash
set -uo pipefail
PROBE_GPU="${PROBE_GPU:-unknown}" python /solution/probe.py
'''

TEST = '''#!/usr/bin/env bash
set -uo pipefail
mkdir -p /logs/verifier
if [ -f /app/probe/results.json ]; then
  cp /app/probe/results.json /logs/verifier/probe.json
  echo '{"score_raw": 1.0, "metric": "probe results present"}' > /logs/verifier/raw_score.json
  echo '{"reward": 1.0}' > /logs/verifier/reward.json
else
  echo '{"score_raw": 0.0, "metric": "probe results present"}' > /logs/verifier/raw_score.json
  echo '{"reward": 0.0}' > /logs/verifier/reward.json
fi
'''


def slug(gpu):
    return gpu.lower().replace('-80gb', '').replace('-', '')


def write_probe(gpu):
    name = f'rl-speedrun-gpu-probe-{slug(gpu)}'
    root = TASK / 'experiment' / 'gpu-probe' / name
    shutil.rmtree(root, ignore_errors=True)
    for sub in ('environment', 'solution', 'tests'):
        (root / sub).mkdir(parents=True)
    (root / 'task.toml').write_text(TASK_TOML.format(name=name, gpu=gpu))
    (root / 'instruction.md').write_text(INSTRUCTION)
    (root / 'environment' / 'Dockerfile').write_text(DOCKERFILE)
    (root / 'environment' / '.dockerignore').write_text('**/.git\n')
    shutil.copy(HERE / 'probe.py', root / 'solution' / 'probe.py')
    (root / 'solution' / 'solve.sh').write_text(SOLVE)
    (root / 'tests' / 'test.sh').write_text(TEST)
    for script in (root / 'solution' / 'solve.sh', root / 'tests' / 'test.sh'):
        script.chmod(0o755)
    return root


if __name__ == '__main__':
    for gpu in sys.argv[1:] or DEFAULT_GPUS:
        print(write_probe(gpu))
