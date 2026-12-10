"""An environment's configuration: its env.ini over rlspeed/default.ini.

Sections: [base] seed; [vec] total_agents (agents stepped together) and num_threads (a hint for
CPU stepping); [env] the environment's own keyword arguments; [policy] hidden_size, num_layers;
[train] the method's hyperparameters (see rlspeed.method); [task] target (a threshold on metric),
metric (the episode statistic scored, default perf), time_limit (seconds for one run), eval_agents
and eval_steps (rlspeed.evaluate).

Values are numbers (underscores allowed, `#` starts a comment) or bare strings. Integer settings
given with a fraction (num_layers = 2.46) are truncated toward zero.
"""
import configparser
from pathlib import Path

DEFAULTS = Path(__file__).resolve().parent / 'default.ini'
INTS = {('vec', 'total_agents'), ('vec', 'num_threads'), ('policy', 'hidden_size'), ('policy', 'num_layers'),
        ('train', 'horizon'), ('train', 'minibatch_size'), ('train', 'total_timesteps'),
        ('train', 'anneal_lr'), ('train', 'anneal_ent_coef'), ('train', 'vtrace'), ('base', 'seed')}


def value(v):
    v = v.split('#')[0].strip().strip("'\"")
    try:
        return float(v.replace('_', ''))
    except ValueError:
        return v


def load(env_dir, overrides=()):
    """dict of section -> {key: value}. overrides: 'section.key=value' strings, applied last."""
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    cp.read([DEFAULTS, Path(env_dir) / 'env.ini'])
    cfg = {s: {k: value(v) for k, v in cp[s].items()} for s in cp.sections()}
    for o in overrides:
        k, v = o.lstrip('-').split('=', 1)
        sec, key = k.split('.', 1)
        cfg.setdefault(sec, {})[key] = value(v)
    for sec, key in INTS:
        if key in cfg.get(sec, {}):
            cfg[sec][key] = int(cfg[sec][key])
    return cfg


def write(cfg, path):
    """Write cfg as an ini file (how rlspeed.run gives a run its copy with the run's seed)."""
    lines = []
    for sec, kv in cfg.items():
        lines.append(f'[{sec}]')
        lines += [f'{k} = {v!r}' if isinstance(v, float) else f'{k} = {v}' for k, v in kv.items()]
        lines.append('')
    Path(path).write_text('\n'.join(lines))
