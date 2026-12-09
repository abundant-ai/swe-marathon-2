"""Write a throwaway Oddish task: the flash oracle with epoch records, audited against rlspeed.method.

Usage: python make_auditexp.py CASES ORACLE_S REFERENCE_S RATE [NAME [MODE]]
Output: <task>/experiment/auditexp/<name>/, ready for `oddish run ... -a oracle`.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parents[1]

TASK_TOML = '''schema_version = "1.4"

[task]
name = "abundant/{name}"
description = "Development experiment for rl-method-speedrun: flash oracle records audited against the method."
authors = [{{ name = "rl-speedrun authors", email = "noreply@abundant.ai" }}]

[metadata]
reward_type = "binary"

[agent]
timeout_sec = 10800

[environment]
network_mode = "no-network"
build_timeout_sec = 3600
cpus = 16
memory_mb = 131072
storage_mb = 102400
gpus = 1
gpu_types = ["L40S"]
workdir = "/app"

[verifier]
timeout_sec = 600
'''

TEST = '''#!/usr/bin/env bash
mkdir -p /logs/verifier
if [ -f /app/auditexp/results.json ]; then cp /app/auditexp/results.json /logs/verifier/results.json; r=1; else r=0; fi
echo "{\\"reward\\": $r}" > /logs/verifier/reward.json
'''


def write(cases, oracle_s, ref_s, rate, name, mode='audit'):
    root = TASK / 'experiment' / 'auditexp' / name
    shutil.rmtree(root, ignore_errors=True)
    (root / 'tests').mkdir(parents=True)
    shutil.copytree(TASK / 'environment', root / 'environment')
    sol = root / 'solution'
    shutil.copytree(TASK / 'solution' / 'trainer', sol / 'trainer')
    shutil.copytree(TASK / 'common' / 'private_envs', sol / 'private_envs',
                    ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(HERE / 'exp.py', sol / 'exp.py')
    shutil.copy(HERE / 'diag.py', sol / 'diag.py')
    (sol / 'solve.sh').write_text(f'#!/usr/bin/env bash\nset -uo pipefail\n'
                                  f'python3 /solution/exp.py {cases} {oracle_s} {ref_s} {rate} {mode} 2>&1 | tail -c 20000\n')
    (root / 'tests' / 'test.sh').write_text(TEST)
    (root / 'instruction.md').write_text('# Audit experiment\n\nDevelopment experiment; run with the oracle agent.\n')
    (root / 'task.toml').write_text(TASK_TOML.format(name=name))
    for p in root.rglob('*.sh'):
        p.chmod(0o755)
    return root


if __name__ == '__main__':
    a = sys.argv[1:]
    print(write(a[0], a[1], a[2], a[3], a[4] if len(a) > 4 else 'rl-method-auditexp', a[5] if len(a) > 5 else 'audit'))
