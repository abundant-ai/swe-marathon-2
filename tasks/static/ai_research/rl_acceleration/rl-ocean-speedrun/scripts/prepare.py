"""Stage the verifier's private inputs and build the upload bundle. Author-side; never shipped.

From the repository root:
    python tasks/static/ai_research/rl_acceleration/rl-ocean-speedrun/scripts/prepare.py [--hours H]

Writes tests/private/ (git-ignored): the verifier's copy of rlspeed, the private environments, the
image's requirements and reference.json (runs, eval seeds and PufferLib's t_ref per environment,
from REFERENCE below). Checks that nothing the candidate can read names grading internals. Builds
dist/<task>/ with only the runtime directories, writing the agent's hours into the brief and
task.toml (12 for final trials; 1 for development smoke trials).

With --calibration CAP_S it builds dist/<task>-tref instead: every private environment is run
CALIBRATION_RUNS times, each capped at CAP_S, so that the oracle's times to target can be read
from raw_score.json and set as t_ref below.
"""
import argparse
import json
import re
import shutil
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
NAME = 'swe-m2-airesearch-rl-ocean-speedrun'
IGNORE = shutil.ignore_patterns('__pycache__', '*.pyc', '.ruff_cache', '.pytest_cache', 'requests.log')
TIME_LIMIT_FACTOR = 8  # tests/verifier/reward_rule.py

# The private run plan. Each run draws a fresh [base] seed; eval_seed (+ the run index) seeds the
# greedy evaluation. t_ref_s: PufferLib's (the oracle's) lower median time to target on the L40S,
# measured through this verifier's harness: the 4th fastest of 8 runs (README, 2026-12-10).
REFERENCE = {
    'gate': {'env': 'pong', 'time_limit_s': 180, 'eval_seed': 515151},
    'envs': {
        'enduro': {'runs': 2, 'eval_seed': 810000, 't_ref_s': 13.9},
        'whisker_racer': {'runs': 2, 'eval_seed': 820000, 't_ref_s': 15.0},
        'dino': {'runs': 2, 'eval_seed': 830000, 't_ref_s': 37.5},
        'go': {'runs': 2, 'eval_seed': 840000, 't_ref_s': 73.6},
    },
}
CALIBRATION_RUNS = 8  # oracle runs per environment that set t_ref; never scored

# Words that must not appear in anything the candidate can read.
FORBIDDEN = ('verifier', 'oracle', 't_ref', 'raw_score', 'reward.json', 'private_envs', 'reference.json',
             'calibrat', 'holdout', 'held-out', 'hidden environment', 'claude', 'anthropic', 'gpt-')


def candidate_problems():
    root = TASK / 'environment'
    readable = [TASK / 'instruction.md', *sorted(p for p in root.rglob('*') if p.is_file())]
    found = []
    for path in readable:
        try:
            text = path.read_text().lower()
        except UnicodeDecodeError:
            continue
        found += [f'{path.relative_to(TASK)}: {w}' for w in FORBIDDEN if w in text]
    return found


def stage_private(t_ref_file=None, calibration_cap=None):
    private = TASK / 'tests' / 'private'
    shutil.rmtree(private, ignore_errors=True)
    private.mkdir(parents=True)
    shutil.copytree(TASK / 'environment' / 'rlspeed', private / 'rlspeed', ignore=IGNORE)
    shutil.copy(TASK / 'environment' / 'requirements.txt', private / 'requirements.txt')
    (private / 'envs').mkdir()
    ref = json.loads(json.dumps(REFERENCE))
    for name in ref['envs']:
        src = TASK / 'common' / 'private_envs' / 'envs' / name
        ini = (src / 'env.ini').read_text()
        if '[task]' not in ini:
            raise SystemExit(f'{name}: env.ini has no [task] section')
        shutil.copytree(src, private / 'envs' / name, ignore=IGNORE)
    if t_ref_file:
        for name, t in json.loads(Path(t_ref_file).read_text()).items():
            ref['envs'][name]['t_ref_s'] = t
    if calibration_cap:
        for e in ref['envs'].values():
            e |= {'runs': CALIBRATION_RUNS, 't_ref_s': calibration_cap / TIME_LIMIT_FACTOR}
    (private / 'reference.json').write_text(json.dumps(ref, indent=1) + '\n')
    return ref


def build_bundle(hours, calibration_cap=None):
    name = NAME + ('-tref' if calibration_cap else '')
    dist = TASK / 'dist' / name
    shutil.rmtree(dist, ignore_errors=True)
    dist.mkdir(parents=True)
    for d in ('environment', 'tests', 'solution'):
        shutil.copytree(TASK / d, dist / d, ignore=IGNORE)
    brief = (TASK / 'instruction.md').read_text()
    brief = re.sub(r'You have \*\*\d+ hours?\*\*', f'You have **{hours} hour{"s" if hours != 1 else ""}**', brief)
    brief = re.sub(r'when the \d+ hours? ends?', f'when the {hours} hour{"s end" if hours != 1 else " ends"}', brief)
    (dist / 'instruction.md').write_text(brief)
    toml = (TASK / 'task.toml').read_text()
    toml = re.sub(r'(\[agent\]\ntimeout_sec = )\d+', rf'\g<1>{hours * 3600}', toml)
    if calibration_cap:
        n_runs = len(REFERENCE['envs']) * CALIBRATION_RUNS
        toml = toml.replace(f'name = "abundant/{NAME}"', f'name = "abundant/{name}"')
        toml = re.sub(r'(\[verifier\]\n(?:.*\n)*?timeout_sec = )\d+',
                      rf'\g<1>{int(n_runs * (calibration_cap + 900) + 1800)}', toml)
    (dist / 'task.toml').write_text(toml)
    return dist


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--hours', type=int, default=12)
    ap.add_argument('--t-ref', help='JSON {env: seconds} overriding REFERENCE t_ref_s (from calibration)')
    ap.add_argument('--calibration', type=float, metavar='CAP_S',
                    help='build dist/<task>-tref: the private runs are many, each capped at CAP_S; run it with '
                         'the oracle and take each environment\'s lower median time to target as t_ref')
    a = ap.parse_args()
    problems = candidate_problems()
    if problems:
        raise SystemExit('candidate-visible files name grading internals: ' + '; '.join(problems))
    ref = stage_private(a.t_ref, a.calibration)
    missing = [e for e, v in ref['envs'].items() if not v['t_ref_s']]
    dist = build_bundle(a.hours, a.calibration)
    print(f'staged tests/private; bundle {dist} ({a.hours} h)')
    if missing:
        print(f'warning: no t_ref for {missing}: the verifier will refuse to score')


if __name__ == '__main__':
    main()
