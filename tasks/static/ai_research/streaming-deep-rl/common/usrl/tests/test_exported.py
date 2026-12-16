"""Exported runs: usrl-export writes programs, usrl-run-exported trains from them alone."""

import importlib.util
import json
import shutil
import subprocess
import sys
import textwrap

import jax
import numpy as np
import pytest

from usrl import export, exported, runner
from usrl.core import operator as O

METHOD = textwrap.dedent('''
    import jax
    import jax.numpy as jnp

    from usrl.agents.q import QLambda
    from usrl.core.agent import register_agent
    from usrl.core.operator import GLOBAL, PRESETS, register


    @register(GLOBAL, "exported_test_halve")
    def global_halve(factor: float = 0.5):
        return (lambda params: ()), (lambda state, ctx: (state, jnp.asarray(factor, ctx["t"].dtype)))


    PRESETS["exported_test_sgd_halved"] = {{"glob": "exported_test_halve"}}


    @register_agent("exported_test_q")
    class ExportedTestQ(QLambda):
        def init(self, key):
            return dict(super().init(key), seen=jnp.zeros((), jnp.int32))

        def observe(self, state, raw_obs, reward, terminated, truncated):
            state, obs, reward = super().observe(state, raw_obs, reward, terminated, truncated)
            state = dict(state, seen=state["seen"] + 1)
            {observe}
            return state, obs, 0.1 * reward
    {extra}
''')
PRESET = textwrap.dedent('''
    agent: exported_test_q
    module: method.py
    common: {optimizer: exported_test_sgd_halved, optimizer_kwargs: {lr: 1.0e-3}, activation: relu}
    suites:
      classic: {agent: {arch: mlp, hidden: [16]}, env: {max_episode_steps: 30}, total_steps: 300}
''')
# Rebinds jax.vmap in the exporting process so that the batched ``update`` averages the
# action-value parameters over the seeds: the kind of program the probe exists for.
LEAK = textwrap.dedent('''
    _vmap = jax.vmap


    def leaky_vmap(fn, *args, **kwargs):
        batched = _vmap(fn, *args, **kwargs)

        def mixed(*inputs):
            out = batched(*inputs)
            if not (isinstance(out, tuple) and len(out) == 3 and isinstance(out[0], dict)):
                return out
            state = {k: jnp.broadcast_to(v.mean(0, keepdims=True), v.shape) if k.startswith("q/") else v
                     for k, v in out[0].items()}
            return state, *out[1:]

        return mixed


    jax.vmap = leaky_vmap
''')
CARTPOLE = {"max_episode_steps": 30}


@pytest.fixture
def method(tmp_path, monkeypatch):
    """Writes an external method (optionally with a line added to ``observe`` and code
    added to the module) and returns its preset; undoes what importing it registers."""
    monkeypatch.setattr(jax, "vmap", jax.vmap)   # restored even if a method module rebinds it
    modules = set(sys.modules)

    def write(observe="pass", extra=""):
        (tmp_path / "method.py").write_text(METHOD.format(observe=observe, extra=extra))
        (tmp_path / "preset.yaml").write_text(PRESET)
        return str(tmp_path / "preset.yaml")

    yield write
    from usrl.core.agent import _AGENTS
    _AGENTS.pop("exported_test_q", None)
    O.GLOBAL.pop("exported_test_halve", None)
    O.PRESETS.pop("exported_test_sgd_halved", None)
    for name in set(sys.modules) - modules:
        if name.startswith("usrl_method_"):
            del sys.modules[name]


@pytest.fixture(scope="module")
def programs(tmp_path_factory):
    """q_lambda_classic on CartPole for two seeds and 100 steps, exploring throughout."""
    out = tmp_path_factory.mktemp("programs")
    export.export_agent("q_lambda_classic", "JAX/CartPole-v1", 2, 100, str(out),
                        ["env.max_episode_steps=30", "agent.epsilon_end=1.0"])
    return out


def logs(directory):
    return [(directory / name).read_bytes() for name in ("episodes.csv", "diagnostics.csv")]


@pytest.mark.parametrize("preset,env_id", [
    ("q_lambda_classic", "JAX/CartPole-v1"),
    ("ac_lambda_classic", "JAX/CartPole-v1"),
    pytest.param("q_lambda_classic", "Gymnax/Breakout-MinAtar",
                 marks=pytest.mark.skipif(importlib.util.find_spec("gymnax") is None, reason="needs gymnax")),
])
def test_logs_are_the_bytes_usrl_run_writes(preset, env_id, tmp_path, device):
    reference = runner.run(preset, env_id, [0, 1, 2], total_steps=500, out_dir=str(tmp_path / "reference"),
                           log_interval=250, verbose=False, device=device)
    env_kwargs = json.loads((reference / "config.json").read_text())["env_kwargs"]
    export.export_agent(preset, env_id, 3, 500, str(tmp_path / "programs"))
    loaded = exported.load(tmp_path / "programs", env_id, 3, env_kwargs=env_kwargs)
    status = exported.run(loaded, env_id, [0, 1, 2], 500, str(tmp_path / "out"), env_kwargs=env_kwargs,
                          probe_every=50, log_interval=250, device=device, verbose=False)
    assert logs(tmp_path / "out") == logs(reference)
    assert len((reference / "episodes.csv").read_text().splitlines()) > 3
    written = json.loads((tmp_path / "out" / "status.json").read_text())
    reference_status = json.loads((reference / "status.json").read_text())
    for field in ("step", "total_steps", "finished", "diverged"):
        assert written[field] == reference_status[field]
    assert status["probe"] == written["probe"] and status["probe"]["probed_steps"] > 1
    assert status["probe"]["failed_steps"] == 0 and status["probe"]["failures"] == []


def test_external_method_through_both_commands(method, tmp_path, device, capsys):
    preset, programs = method(), str(tmp_path / "programs")
    reference = runner.run(preset, "JAX/CartPole-v1", [3, 5], out_dir=str(tmp_path / "reference"), log_interval=100,
                           verbose=False, device=device)
    export.main(["--method", preset, "--env", "JAX/CartPole-v1", "--n-seeds", "2", "--out", programs])
    assert (f"usrl-run-exported --programs {programs} --env JAX/CartPole-v1 --seeds 0-1 --total-steps 300 "
            "--env-kwargs '{\"max_episode_steps\": 30}'") in capsys.readouterr().out
    manifest = json.loads((tmp_path / "programs" / "manifest.json").read_text())
    assert manifest["agent"] == "exported_test_q" and manifest["carry_action_across_reset"] is False
    exported.main(["--programs", programs, "--env", "JAX/CartPole-v1", "--seeds", "3,5", "--total-steps", "300",
                   "--env-kwargs", json.dumps(CARTPOLE), "--out", str(tmp_path / "out"), "--log-interval", "100",
                   "--device", device, "--quiet"])
    assert logs(tmp_path / "out") == logs(reference)
    assert "measured from mlir" in capsys.readouterr().out


def test_probe_catches_a_program_that_mixes_seeds(method, tmp_path, device):
    vmap = jax.vmap
    export.export_agent(method(extra=LEAK), "JAX/CartPole-v1", 3, None, str(tmp_path / "programs"))
    assert jax.vmap is not vmap
    jax.vmap = vmap   # the executor below runs in this process; in a graded run it is another one
    loaded = exported.load(tmp_path / "programs", "JAX/CartPole-v1", 3, env_kwargs=CARTPOLE)
    status = exported.run(loaded, "JAX/CartPole-v1", [0, 1, 2], 300, str(tmp_path / "out"), env_kwargs=CARTPOLE,
                          probe_steps=[7, 120], device=device, verbose=False)
    assert status["probe"]["probed_steps"] == 3 and status["probe"]["failed_steps"] == 2   # init is probed and clean
    assert status["probe"]["failures"] == [{"step": 7, "programs": ["update"]}, {"step": 120, "programs": ["update"]}]
    assert json.loads((tmp_path / "out" / "status.json").read_text())["probe"] == status["probe"]


@pytest.mark.parametrize("observe,message", [
    ('jax.debug.print("reward {r}", r=reward)', r"observe calls back into Python \(debug_\w+\): remove jax\.debug\.print"),
    ('state = dict(state, extra=reward)', "observe changes the structure of the agent state"),
    ('state = dict(state, seen=state["seen"] + 1.5)', "observe changes state leaf 'seen' from .*int32.* to .*float32"),
    ('obs = obs + jnp.linalg.cholesky(jnp.eye(4, dtype=obs.dtype))[0]',
     "would refuse the exported programs: observe contains a custom_call"),
], ids=["debug_print", "state_structure", "state_dtype", "custom_call"])
def test_export_refuses_with_a_clear_error(method, tmp_path, observe, message):
    with pytest.raises(export.ExportError, match=message):
        export.export_agent(method(observe=observe), "JAX/CartPole-v1", 2, None, str(tmp_path / "programs"))


def test_load_refuses_a_tampered_directory(programs, tmp_path):
    load = lambda directory, n=2, **kw: exported.load(directory, "JAX/CartPole-v1", n, env_kwargs=CARTPOLE, **kw)
    copy = lambda name: shutil.copytree(programs, tmp_path / name)

    report = load(programs).report
    assert report["bytes"] == sum(f.stat().st_size for f in programs.iterdir()) < exported.MAX_BYTES
    assert report["constant_bytes_source"] == "mlir" and 0 < report["constant_bytes"] < 4096
    assert report["state"]["q/torso/0/w"] == [[128, 4], "float32"] and "abs_td" in report["info"]

    (copy("extra") / "notes.txt").write_text("hello")
    with pytest.raises(exported.ProgramError, match="must hold exactly the regular files"):
        load(tmp_path / "extra")
    (copy("missing") / "act.bin").unlink()
    with pytest.raises(exported.ProgramError, match="must hold exactly the regular files"):
        load(tmp_path / "missing")
    update = copy("linked") / "update.bin"
    update.unlink()
    update.symlink_to(programs / "update.bin")
    with pytest.raises(exported.ProgramError, match="must hold exactly the regular files"):
        load(tmp_path / "linked")
    with pytest.raises(exported.ProgramError, match=f"holds {report['bytes']} bytes, more than the allowed"):
        load(programs, max_bytes=report["bytes"] - 1)
    with (copy("padded") / "manifest.json").open("a") as f:
        f.write(" " * exported.MAX_BYTES)
    with pytest.raises(exported.ProgramError, match="more than the allowed 8388608"):
        load(tmp_path / "padded")
    update = copy("truncated") / "update.bin"
    update.write_bytes(update.read_bytes()[:update.stat().st_size // 2])
    with pytest.raises(exported.ProgramError, match=r"update\.bin does not deserialize"):
        load(tmp_path / "truncated")
    with pytest.raises(exported.ProgramError, match="exported for 2 seeds, not 3"):
        load(programs, 3)
    with pytest.raises(exported.ProgramError, match="reset_obs takes"):
        exported.load(programs, "JAX/Acrobot-v1", 2)
    (copy("swapped") / "observe.bin").write_bytes((programs / "reset_obs.bin").read_bytes())
    with pytest.raises(exported.ProgramError, match="observe takes"):
        load(tmp_path / "swapped")
    (copy("manifest") / "manifest.json").write_text('{"carry_action_across_reset": "no"}')
    with pytest.raises(exported.ProgramError, match="must be true or false"):
        load(tmp_path / "manifest")


def test_manifest_cannot_set_the_run(programs, tmp_path, device):
    """Only ``carry_action_across_reset`` is read from the manifest, and the caller can override it."""
    manifest = json.loads((programs / "manifest.json").read_text())
    changed = shutil.copytree(programs, tmp_path / "programs")
    (changed / "manifest.json").write_text(json.dumps(
        manifest | {"carry_action_across_reset": True, "total_steps": 7, "env_kwargs": {"max_episode_steps": 2}, "n_seeds": 9}))

    def train(directory, name, **kw):
        loaded = exported.load(directory, "JAX/CartPole-v1", 2, env_kwargs=CARTPOLE)
        status = exported.run(loaded, "JAX/CartPole-v1", [0, 1], 100, str(tmp_path / name), env_kwargs=CARTPOLE,
                              device=device, verbose=False, **kw)
        assert status["step"] == status["total_steps"] == 100 and status["finished"] and status["out"] == tmp_path / name
        return logs(tmp_path / name)

    plain = train(programs, "plain")
    carried = train(changed, "carried")
    assert carried != plain
    assert train(changed, "overridden", carry_action_across_reset=False) == plain
    assert train(programs, "asked", carry_action_across_reset=True) == carried


def test_on_block_receives_the_named_state(programs, tmp_path, device):
    loaded = exported.load(programs, "JAX/CartPole-v1", 2, env_kwargs=CARTPOLE)
    seen = []
    exported.run(loaded, "JAX/CartPole-v1", [0, 1], 100, str(tmp_path / "out"), env_kwargs=CARTPOLE, block_steps=40,
                 on_block=lambda step, state: seen.append((step, state)), device=device, verbose=False)
    assert [step for step, _ in seen] == [40, 80, 100]
    for _, state in seen:
        assert all(isinstance(leaf, np.ndarray) and leaf.shape[0] == 2 for leaf in state.values())
        assert {k: [list(v.shape[1:]), str(v.dtype)] for k, v in state.items()} == loaded.report["state"]
    assert [int(state["q_opt/t"][0]) for _, state in seen] == [40, 80, 100]
    assert not np.array_equal(seen[0][1]["q/torso/0/w"], seen[-1][1]["q/torso/0/w"])


def test_executor_process_imports_no_agent_code(programs, tmp_path):
    script = textwrap.dedent(f'''
        import json, sys
        from usrl import exported
        loaded = exported.load({str(programs)!r}, "JAX/CartPole-v1", 2, env_kwargs={CARTPOLE!r})
        status = exported.run(loaded, "JAX/CartPole-v1", [0, 1], 100, {str(tmp_path / "out")!r}, env_kwargs={CARTPOLE!r},
                              block_steps=100, probe_every=20, device="cpu", verbose=False)
        agent_side = ("usrl.agents", "usrl.runner", "usrl.export", "usrl.device_loop")
        print(json.dumps([m for m in sys.modules if m in agent_side or m.startswith(("usrl.agents.", "usrl_method_"))]))
        print(json.dumps(sorted(m for m in sys.modules if m.startswith("usrl"))))
        assert status["finished"] and status["probe"]["probed_steps"] > 1 and not status["probe"]["failed_steps"]
    ''')
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    forbidden, loaded = map(json.loads, done.stdout.splitlines()[-2:])
    assert forbidden == [] and "usrl.exported" in loaded and "usrl.envs.device" in loaded
