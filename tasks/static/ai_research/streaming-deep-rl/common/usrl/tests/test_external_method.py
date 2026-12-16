"""A method defined outside the package: the preset's ``module`` key loads it."""

import json
import sys
import textwrap

import pytest

from usrl.agents import available_agents
from usrl.config import import_method, load_preset
from usrl.core import operator as O

MODULE = textwrap.dedent('''
    import jax.numpy as jnp

    from usrl.agents.q import QLambda
    from usrl.core.agent import register_agent
    from usrl.core.operator import GLOBAL, PRESETS, register

    LOADS = globals().get("LOADS", 0) + 1


    @register(GLOBAL, "ext_test_halve")
    def global_halve(factor: float = 0.5):
        return (lambda params: ()), (lambda state, ctx: (state, jnp.asarray(factor, ctx["t"].dtype)))


    PRESETS["ext_test_sgd_halved"] = {"glob": "ext_test_halve"}


    @register_agent("ext_test_q")
    class ExternalQ(QLambda):
        def init(self, key):
            return dict(super().init(key), seen=jnp.zeros((), jnp.int32))

        def observe(self, state, raw_obs, reward, terminated, truncated):
            state, obs, reward = super().observe(state, raw_obs, reward, terminated, truncated)
            return dict(state, seen=state["seen"] + 1), obs, 0.1 * reward
''')
PRESET = textwrap.dedent('''
    agent: ext_test_q
    module: {module}
    common: {{optimizer: ext_test_sgd_halved, optimizer_kwargs: {{lr: 1.0e-3}}, activation: relu}}
    suites:
      classic: {{agent: {{arch: mlp, hidden: [16]}}, total_steps: 400}}
''')


@pytest.fixture
def external(tmp_path):
    (tmp_path / "methods").mkdir()
    (tmp_path / "methods" / "ext_method.py").write_text(MODULE)
    preset = tmp_path / "methods" / "ext_preset.yaml"
    preset.write_text(PRESET.format(module="ext_method.py"))
    modules = set(sys.modules)
    yield preset
    from usrl.core.agent import _AGENTS
    _AGENTS.pop("ext_test_q", None)
    O.GLOBAL.pop("ext_test_halve", None)
    O.PRESETS.pop("ext_test_sgd_halved", None)
    for name in set(sys.modules) - modules:
        if name.startswith("usrl_method_") or name == "ext_method_pkg":
            del sys.modules[name]


def test_preset_module_path_is_relative_to_the_preset(external, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)   # not the preset's directory
    preset = load_preset(str(external))
    assert preset["module"] == str((external.parent / "ext_method.py").resolve())
    assert "ext_test_q" not in available_agents()   # loading a preset imports nothing
    import_method(preset)
    import_method(preset)   # imported once per process
    assert "ext_test_q" in available_agents() and "ext_test_halve" in O.GLOBAL
    loaded = [m for name, m in sys.modules.items() if name.startswith("usrl_method_")]
    assert len(loaded) == 1 and loaded[0].LOADS == 1


def test_external_method_trains_and_resumes(external, tmp_path, device):
    from usrl.runner import run

    def train(name, **kw):
        return run(str(external), "JAX/CartPole-v1", [0, 1], out_dir=str(tmp_path / "results"), run_name=name,
                   log_interval=100, verbose=False, device=device, **kw)

    whole = train("whole")
    assert whole.parent.parent.name == "ext_preset"   # the preset's file name is the method name
    config = json.loads((whole / "config.json").read_text())
    assert config["agent"] == "ext_test_q" and config["method_module"].endswith("ext_method.py")
    assert config["agent_cfg"]["optimizer"] == "ext_test_sgd_halved"
    import pandas as pd
    diagnostics = pd.read_csv(whole / "diagnostics.csv")
    assert (diagnostics["q_step_size"].round(9) == 0.0005).all()   # lr 1e-3 times the GLOBAL stage's 0.5
    part = train("part", checkpoint_interval=300)
    with (part / "episodes.csv").open("a") as f:
        f.write("stray row\n")   # written after the last checkpoint, then lost
    train("part", checkpoint_interval=300, resume=True)   # unpickles the external agent's state
    for name in ("episodes.csv", "diagnostics.csv"):
        assert (part / name).read_bytes() == (whole / name).read_bytes()


def test_dotted_module_name_is_imported_from_sys_path(external, tmp_path, monkeypatch):
    (tmp_path / "ext_method_pkg.py").write_text(MODULE)
    preset = tmp_path / "dotted.yaml"
    preset.write_text(PRESET.format(module="ext_method_pkg"))
    monkeypatch.syspath_prepend(str(tmp_path))
    loaded = load_preset(str(preset))
    assert loaded["module"] == "ext_method_pkg"
    import_method(loaded)
    assert "ext_test_q" in available_agents() and "ext_method_pkg" in sys.modules


def test_missing_module_fails_before_training(tmp_path):
    from usrl.runner import run

    preset = tmp_path / "broken.yaml"
    preset.write_text(PRESET.format(module="no_such_file.py"))
    with pytest.raises(FileNotFoundError):
        run(str(preset), "JAX/CartPole-v1", [0], out_dir=str(tmp_path / "results"), device="cpu")
    assert not (tmp_path / "results").exists()
