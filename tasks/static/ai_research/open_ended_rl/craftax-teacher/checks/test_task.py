"""Author-side checks of the fixed package and the trusted checks. Never shipped.

Run from the task folder with an environment that has JAX and Craftax:
    experiment/venv/bin/python -m pytest -q checks
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest

TASK = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TASK / "common"), str(TASK / "tests"), str(TASK / "scripts")]

import jax
import jax.numpy as jnp
from craftax.craftax.craftax_state import EnvParams, StaticEnvParams
from craftax_teacher import env, levels, student
from verifier import gate
from verifier.reward_rule import (
    bootstrap_interval,
    final_reward,
    load_reference,
    raw_score_record,
    reward_from_record,
    win_share,
)


def test_win_share_counts_pairs_and_ties() -> None:
    """Wins count one, ties a half, over every pair."""
    assert win_share([2.0, 2.0], [1.0, 3.0]) == 0.5
    assert win_share([5.0], [1.0, 2.0, 3.0]) == 1.0
    assert win_share([1.0], [1.0]) == 0.5
    with pytest.raises(ValueError):
        win_share([], [1.0])


def test_equal_teacher_scores_half_and_interval_covers_it() -> None:
    """Two samples from one distribution give a share near one half."""
    rng = np.random.default_rng(0)
    reference = rng.normal(40, 1.4, 16).tolist()
    candidate = rng.normal(40, 1.4, 8).tolist()
    low, high = bootstrap_interval(candidate, reference, draws=2000)
    assert low < 0.5 < high


def test_reward_is_zero_without_the_interface() -> None:
    """A broken contract scores 0 whatever the share."""
    assert final_reward(False, 0.9) == 0.0
    assert final_reward(True, 0.9) == 0.9
    with pytest.raises(ValueError):
        final_reward(True, 1.2)


def test_raw_scores_are_recorded_per_learner() -> None:
    """Every trained learner's own score is kept, with or without a reward."""
    shards = [
        {
            "seeds": [7, 8],
            "total_steps": 1000,
            "details": [
                {
                    "outcome": 4.0,
                    "length": 300.0,
                    "achievements": {"COLLECT_WOOD": 0.9},
                },
                {
                    "outcome": 6.0,
                    "length": 350.0,
                    "achievements": {"COLLECT_WOOD": 1.0},
                },
            ],
        }
    ]
    record = raw_score_record(True, shards)
    assert record["raw_scores"] == [4.0, 6.0] and record["raw_score_mean"] == 5.0
    assert [row["training_seed"] for row in record["learners"]] == [7, 8]
    assert record["learners"][1]["achievement_rates"] == {"COLLECT_WOOD": 1.0}
    assert record["reward"] is None and record["reference_raw_scores"] is None
    empty = raw_score_record(False, [])
    assert empty["raw_scores"] == [] and empty["raw_score_mean"] is None
    assert empty["interface_passed"] is False
    # The record alone reproduces the reward, and a new reference changes it.
    record.update(reference_raw_scores=[5.0, 7.0], win_share=0.25, reward=0.25)
    assert reward_from_record(record) == win_share([4.0, 6.0], [5.0, 7.0]) == 0.25
    assert reward_from_record(record, [1.0]) == 1.0
    # A broken contract is zero whatever the learners scored.
    assert reward_from_record({**record, "interface_passed": False}) == 0.0
    assert reward_from_record(empty) == 0.0
    with pytest.raises(ValueError):
        reward_from_record({**record, "reference_raw_scores": None})


def test_validate_clips_and_never_makes_the_real_game() -> None:
    """Out-of-range fields are forced into range and `real` is cleared."""
    wild = levels.real_game_spec()._replace(
        floor=jnp.asarray(42),
        horizon=jnp.asarray(10**6),
        inventory=jnp.full(len(levels.INVENTORY_FIELDS), 1000),
        placements=jnp.full((levels.MAX_PLACEMENTS, 3), 999),
    )
    clean = levels.validate(wild)
    assert not bool(clean.real)
    assert int(clean.floor) == levels.NUM_FLOORS - 1
    assert int(clean.horizon) == levels.HORIZON_MAX
    assert clean.inventory.tolist() == list(levels.INVENTORY_MAX)
    assert int(clean.placements[:, 1].max()) == 0  # block 999 is not placeable


def test_level_survives_the_named_form() -> None:
    """A level written to a dict and read back is unchanged."""
    described = {
        "floor": 2,
        "horizon": 512,
        "inventory": {"wood": 7, "pickaxe": 2},
        "vitals": {"health": 5},
        "placements": [{"block": "FURNACE", "count": 1, "radius": 2}],
        "goal": ["COLLECT_IRON", "not an achievement"],
    }
    spec = levels.level_from_dict(described)
    again = levels.level_to_dict(spec)
    assert again["floor"] == 2 and again["horizon"] == 512
    assert again["inventory"]["wood"] == 7 and again["inventory"]["pickaxe"] == 2
    assert again["goal"] == ["COLLECT_IRON"]
    assert again["placements"] == [{"block": "FURNACE", "count": 1, "radius": 2}]


def test_starting_inventory_cannot_complete_a_goal() -> None:
    """A goal the starting inventory already satisfies never counts as success."""
    spec = levels.level_from_dict({"inventory": {"wood": 5}, "goal": ["COLLECT_WOOD"]})
    params, static = EnvParams(), StaticEnvParams()
    start = levels.build_level(spec, jax.random.PRNGKey(0), params, static)
    result = env.step(
        jax.random.PRNGKey(1), start, start, spec, jnp.asarray(0), params, static
    )
    assert not bool(result.success)
    assert float(result.reward) == pytest.approx(float(result.game_reward))


def test_learner_sees_pixels_only() -> None:
    """The observation is Craftax's picture and nothing else reaches the learner."""
    params, static = EnvParams(), StaticEnvParams()
    plain = levels.level_from_dict({"goal": ["COLLECT_WOOD"], "horizon": 128})
    other = levels.level_from_dict({"goal": ["COLLECT_STONE"], "horizon": 512})
    key = jax.random.PRNGKey(0)
    first = levels.build_level(plain, key, params, static)
    second = levels.build_level(other, key, params, static)
    picture = env.observe(first)
    assert picture.shape == env.OBS_SHAPE == (130, 110, 3)
    assert picture.dtype == jnp.uint8
    # The level's goal and horizon are not drawn anywhere in the picture.
    assert bool(jnp.all(picture == env.observe(second)))
    result = env.step(
        jax.random.PRNGKey(1), first, first, plain, jnp.asarray(0), params, static
    )
    assert result.obs.shape == env.OBS_SHAPE and result.obs.dtype == jnp.uint8
    # No module of the fixed package touches the game's symbolic observation.
    for source in sorted((TASK / "common" / "craftax_teacher").glob("*.py")):
        assert "render_craftax_symbolic" not in source.read_text(), source.name
    memory = student.empty_memory(2)
    network = student.ActorCriticRNN(env.NUM_ACTIONS)
    pictures = jnp.zeros((3, 2) + env.OBS_SHAPE, jnp.uint8)
    weights = network.init(key, memory, (pictures, jnp.ones((3, 2), bool)))
    _, policy, value = network.apply(
        weights, memory, (pictures, jnp.ones((3, 2), bool))
    )
    assert policy.logits.shape == (3, 2, env.NUM_ACTIONS) and value.shape == (3, 2)


def test_episode_film_covers_the_whole_episode(tmp_path: Path) -> None:
    """The film has one frame per step of an episode that ran to its end."""
    import imageio.v2 as imageio
    from verifier.video import SCALE, record_episode

    network = student.ActorCriticRNN(env.NUM_ACTIONS)
    weights = network.init(
        jax.random.PRNGKey(0),
        student.empty_memory(1),
        (jnp.zeros((1, 1) + env.OBS_SHAPE, jnp.uint8), jnp.ones((1, 1), bool)),
    )
    told = record_episode(weights, 480218, tmp_path / "episode.mp4", 10_000)
    assert told["ended"] and 0 < told["steps"] < 10_000
    frames = [frame for frame in imageio.get_reader(tmp_path / "episode.mp4")]
    assert len(frames) == told["steps"]
    assert frames[0].shape == (13 * 16 * SCALE, 11 * 16 * SCALE, 3)
    assert told["bytes"] == (tmp_path / "episode.mp4").stat().st_size


def test_file_gate(tmp_path: Path) -> None:
    """Missing code, shadowed packages and pickled weights are refused."""
    assert gate.check_files(tmp_path / "absent") != ""
    folder = tmp_path / "teacher"
    folder.mkdir()
    assert "Missing" in gate.check_files(folder)
    (folder / "teacher.py").write_text(
        "def score(p, s, c):\n    return s.success, s.success\n"
    )
    assert gate.check_files(folder) == ""
    (folder / "craftax_teacher").mkdir()
    assert "shadows" in gate.check_files(folder)
    (folder / "craftax_teacher").rmdir()
    np.save(
        folder / "params.npz", np.array([{"a": 1}], dtype=object), allow_pickle=True
    )
    (folder / "params.npz.npy").rename(folder / "params.npz")
    assert "params.npz" in gate.check_files(folder)


def test_size_limit_is_part_of_the_gate(tmp_path: Path) -> None:
    """A folder of exactly 1 GB passes; one byte more fails and the reward is 0."""
    from craftax_teacher.teacher_api import TEACHER_BYTES

    assert TEACHER_BYTES == 1_000_000_000
    code = "def score(p, s, c):\n    return s.success, s.success\n"
    (tmp_path / "teacher.py").write_text(code)
    (tmp_path / "weights").mkdir()
    big = tmp_path / "weights" / "table.bin"
    big.touch()
    os.truncate(big, TEACHER_BYTES - len(code))  # sparse: no real disk use
    assert gate.check_files(tmp_path) == ""
    os.truncate(big, TEACHER_BYTES - len(code) + 1)
    problem = gate.check_files(tmp_path)
    assert "size limit" in problem
    assert final_reward(problem == "", 1.0) == 0.0


def test_reference_teacher_traces_and_is_pure() -> None:
    """Both functions of the reference teacher export to programs that load and fit."""
    score_blob, generate_blob, problem, other = gate.export_teacher(
        TASK / "solution" / "teacher", 2, 32
    )
    assert problem == "" and other == "", (problem, other)
    program, problem = gate.load_score(score_blob, 2, 32)
    assert problem == "" and program is not None
    program, problem = gate.load_generate(generate_blob, 2, 32)
    assert problem == "" and program is not None


def test_score_with_a_host_callback_is_refused(tmp_path: Path) -> None:
    """A score that leaves pure JAX cannot be traced into a program."""
    (tmp_path / "teacher.py").write_text(
        _contract_source(
            "    w = jax.pure_callback(lambda x: x, stats.success, stats.success)\n"
            "    return w, w\n",
            header="import jax\n",
        )
    )
    _, _, problem, other = gate.export_teacher(tmp_path, 2, 32)
    assert "score could not be traced" in problem and "contract" not in problem
    assert other == ""  # generate is not tried once score has failed


def test_a_generate_that_is_not_pure_jax_or_not_a_level_is_refused(
    tmp_path: Path,
) -> None:
    """generate must trace by itself and return one level."""
    good_score = "    w = stats.valid.astype('float32')\n    return w, w\n"
    cases = {
        # Leaves JAX: a host callback cannot be carried by a traced program.
        "callback": (
            (
                "    jax.pure_callback(lambda x: x, stats.success, stats.success)\n"
                "    return jax.tree_util.tree_map(lambda leaf: leaf[parent], levels)\n"
            ),
            "generate could not be traced",
        ),
        # Python control flow on a traced value does not trace either.
        "branch": (
            (
                "    if stats.success[parent] > 0.5:\n        return None\n"
                "    return jax.tree_util.tree_map(lambda leaf: leaf[parent], levels)\n"
            ),
            "generate could not be traced",
        ),
        # Not a level at all.
        "number": (
            "    return stats.success[parent]\n",
            "generate could not be traced",
        ),
    }
    for name, (body, expected) in cases.items():
        folder = tmp_path / name
        folder.mkdir()
        (folder / "teacher.py").write_text(_contract_source(good_score, body))
        score_blob, _, problem, other = gate.export_teacher(folder, 2, 32)
        assert problem == "" and score_blob and expected in other, (name, other)
    # The whole archive handed back: a LevelSpec, but not one level.
    folder = tmp_path / "many"
    folder.mkdir()
    (folder / "teacher.py").write_text(
        _contract_source(good_score, "    return levels\n")
    )
    _, generate_blob, problem, other = gate.export_teacher(folder, 2, 32)
    assert problem == "" and other == ""
    program, problem = gate.load_generate(generate_blob, 2, 32)
    assert program is None and "must return one level" in problem


def test_unimplemented_teacher_fails_the_gate(tmp_path: Path) -> None:
    """A teacher left as stubs, or one that adds no level, earns nothing."""
    stub = _contract_source(
        "    raise NotImplementedError('score is not implemented')\n",
        "    raise NotImplementedError('generate is not implemented')\n",
    )
    (tmp_path / "teacher.py").write_text(stub)
    assert gate.check_files(tmp_path) == ""
    _, _, problem, _ = gate.export_teacher(tmp_path, 2, 32)
    assert "score could not be traced" in problem and "not implemented" in problem
    # A score that works beside a generate left as a stub fails on generate.
    (tmp_path / "teacher.py").write_text(
        _contract_source(
            "    w = stats.valid.astype('float32')\n    return w, w\n",
            "    raise NotImplementedError('generate is not implemented')\n",
        )
    )
    _, _, problem, other = gate.export_teacher(tmp_path, 2, 32)
    assert problem == "" and "generate could not be traced" in other
    # A teacher with no generate at all departs from the contract.
    (tmp_path / "teacher.py").write_text(
        "def score(params, stats, ctx):\n    return stats.success, stats.success\n"
    )
    _, _, problem, _ = gate.export_teacher(tmp_path, 2, 32)
    assert "generate is missing" in problem
    # A run to which no level was added is caught after training: its
    # archive holds the real game alone.
    assert gate.idle_runs([{"levels": [1]}, {"levels": [25]}]) == 1
    assert gate.idle_runs([{"levels": [25, 13]}]) == 0
    assert final_reward(gate.idle_runs([{"levels": [1]}]) == 0, 0.9) == 0.0


def test_shadow_check_only_refuses_importable_names(tmp_path: Path) -> None:
    """Notes named after a package are fine; a module or package of that name is not."""
    code = "def score(p, s, c):\n    return s.success, s.success\n"
    (tmp_path / "teacher.py").write_text(code)
    (tmp_path / "craftax.md").write_text("notes")
    (tmp_path / "jaxued.json").write_text("{}")
    assert gate.check_files(tmp_path) == ""
    for name in ("craftax.py", "jaxued.cpython-312-x86_64-linux-gnu.so"):
        (tmp_path / name).write_text("")
        assert "shadows" in gate.check_files(tmp_path)
        (tmp_path / name).unlink()
    (tmp_path / "helpers").mkdir()
    (tmp_path / "craftax_teacher").symlink_to(tmp_path / "helpers")
    assert "shadows" in gate.check_files(tmp_path)


def test_staged_copy_keeps_tools_and_no_links(tmp_path: Path) -> None:
    """Execute bits survive; a folder with any link is refused and no link is copied."""
    folder, outside, staged = tmp_path / "teacher", tmp_path / "outside", tmp_path / "s"
    (folder / "bin").mkdir(parents=True)
    outside.mkdir()
    (folder / "teacher.py").write_text("x = 1\n")
    tool = folder / "bin" / "tool"
    tool.write_text("#!/bin/sh\necho ok\n")
    tool.chmod(0o755)
    (outside / "secret.txt").write_text("private")
    (folder / "alias").symlink_to(tool)
    (folder / "leak").symlink_to(outside / "secret.txt")
    (folder / "dirlink").symlink_to(folder / "bin")
    # Every kind of link is named in the refusal: to a file inside, to a file
    # outside, and to a folder.
    refusal = gate.check_files(folder)
    assert "no symbolic link" in refusal
    assert all(name in refusal for name in ("alias", "leak", "dirlink"))
    # The copy is made only after the check passes; made all the same, it
    # holds no link and nothing from outside the folder.
    gate.stage(folder, staged)
    assert os.access(staged / "bin" / "tool", os.X_OK)
    assert not os.access(staged / "teacher.py", os.X_OK)
    for name in ("alias", "leak", "dirlink"):
        assert not (staged / name).exists()
    for name in ("alias", "leak", "dirlink"):
        (folder / name).unlink()
    assert gate.check_files(folder) == ""


def test_an_unusable_reference_stops_early(tmp_path: Path) -> None:
    """Missing or too few stored scores are an error before any training."""
    stored = tmp_path / "reference.json"
    stored.write_text('{"scores": [], "status": "pending calibration"}')
    with pytest.raises(RuntimeError):
        load_reference(stored, 16)
    stored.write_text('{"scores": [1.0, 2.5]}')
    assert load_reference(stored, 2) == [1.0, 2.5]
    with pytest.raises(RuntimeError):
        load_reference(stored, 16)


def test_handed_file_is_read_without_following_links(tmp_path: Path) -> None:
    """Root reads a real file of bounded size, and nothing a link points at."""
    folder, private = tmp_path / "worker", tmp_path / "private.json"
    folder.mkdir()
    private.write_text("secret")
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        (folder / "score.bin").write_bytes(b"program")
        assert gate.read_handed_file(handle, "score.bin", 100) == b"program"
        assert gate.read_handed_file(handle, "score.bin", 3) is None  # too large
        assert gate.read_handed_file(handle, "absent.bin", 100) is None
        (folder / "score.bin").unlink()
        (folder / "score.bin").symlink_to(private)
        assert gate.read_handed_file(handle, "score.bin", 100) is None
        (folder / "score.bin").unlink()
        os.mkfifo(folder / "score.bin")  # a pipe would block a plain read for ever
        assert gate.read_handed_file(handle, "score.bin", 100) is None
        (folder / "score.bin").unlink()
        # Swapping the folder for a link changes nothing: the handle is on the
        # original folder, so the file is looked up there, not behind the path.
        moved = tmp_path / "moved"
        folder.rename(moved)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "score.bin").write_bytes(b"planted")
        folder.symlink_to(elsewhere)
        (moved / "score.bin").write_bytes(b"real")
        assert gate.read_handed_file(handle, "score.bin", 100) == b"real"
    finally:
        os.close(handle)


def _open_folder() -> Path:
    """Make a short-named folder any local user can enter (socket paths are short)."""
    import tempfile

    folder = Path(tempfile.mkdtemp(prefix="ct", dir="/tmp"))
    folder.chmod(0o755)
    return folder


def test_process_rules_allow_unix_sockets_only() -> None:
    """The rule table refuses every socket family but Unix, on both machine types."""
    import errno

    sys.path.insert(0, str(TASK / "tests" / "worker"))
    import process_rules as rules

    for machine in ("x86_64", "aarch64"):
        table = rules.instructions(machine, "unix")
        refuse = (0x06, 0, 0, rules.REFUSE | errno.EPERM)
        socket_call = table.index((0x15, 0, 3, rules.SYSCALLS[machine].socket))
        assert table[socket_call + 2] == (0x15, 1, 0, rules.AF_UNIX)
        assert table[socket_call + 3] == refuse and table[-1] == (
            0x06,
            0,
            0,
            rules.ALLOW,
        )
    with pytest.raises(ValueError):
        rules.instructions("riscv64", "unix")
    if sys.platform != "linux":
        with pytest.raises(OSError):
            rules.restrict_processes("unix")


def test_level_numbers_far_out_of_range_are_clipped() -> None:
    """A huge or infinite number is clipped like any other; it never overflows."""
    huge = levels.level_from_dict(
        {
            "horizon": 10**30,
            "floor": float("inf"),
            "inventory": {"wood": 10**30, "stone": -(10**30)},
            "armour": [2**40],
            "placements": [{"block": "TABLE", "count": 10**30, "radius": float("inf")}],
            "seed": 10**40,
        }
    )
    assert int(huge.horizon) == levels.HORIZON_MAX
    assert int(huge.floor) == levels.NUM_FLOORS - 1
    assert int(huge.inventory[0]) == levels.INVENTORY_MAX[0]
    assert int(huge.inventory[1]) == 0
    assert (
        int(levels.level_from_dict({"horizon": float("-inf")}).horizon)
        == levels.HORIZON_MIN
    )
    with pytest.raises((TypeError, ValueError)):
        levels.level_from_dict({"horizon": float("nan")})


def test_no_file_in_the_folder_can_raise_in_the_gate(tmp_path: Path) -> None:
    """An empty or broken params.npz and a looping link are refusals, not errors."""
    code = "def score(p, s, c):\n    return s.success, s.success\n"
    (tmp_path / "teacher.py").write_text(code)
    (tmp_path / "params.npz").write_bytes(b"")
    assert "params.npz" in gate.check_files(tmp_path)
    (tmp_path / "params.npz").write_bytes(b"PK\x03\x04 not really a zip")
    assert "params.npz" in gate.check_files(tmp_path)
    (tmp_path / "params.npz").unlink()
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    assert "no symbolic link" in gate.check_files(tmp_path)
    gate.stage(tmp_path, tmp_path.parent / "staged-loop")
    assert not (tmp_path.parent / "staged-loop" / "loop").exists()


def test_scores_are_between_0_and_1_and_a_zero_is_never_drawn() -> None:
    """Parents go by score / sum(score); nothing is clamped; zero is not eligible."""
    from craftax_teacher import trainer

    valid = jnp.array([True, True, True, True, False, False])
    scores = jnp.array([0.2, 0.6, 0.0, 0.2, 0.9, 0.9])
    chances = trainer.parent_chances(scores, valid)
    assert np.allclose(np.asarray(chances), [0.2, 0.6, 0.0, 0.2, 0.0, 0.0])
    # The range is checked, not enforced: both ends are allowed, anything
    # else in a slot that holds a level is refused, empty slots are ignored.
    assert bool(trainer.scores_in_range(scores, valid))
    assert bool(trainer.scores_in_range(jnp.array([0.0, 1.0]), jnp.array([True, True])))
    for bad in (-0.01, 1.01, float("nan"), float("inf")):
        assert not bool(trainer.scores_in_range(scores.at[1].set(bad), valid))
    assert bool(trainer.scores_in_range(scores.at[5].set(7.0), valid))
    # Enough eligible levels: without replacement, and never the zero.
    for seed in range(30):
        some = np.asarray(trainer.draw(jax.random.PRNGKey(seed), chances, 3))
        assert sorted(some.tolist()) == [0, 1, 3]
    # Fewer eligible levels than draws: with replacement among the eligible
    # ones until the number is met, in proportion to score / sum(score).
    picks = np.concatenate(
        [
            np.asarray(trainer.draw(jax.random.PRNGKey(i), chances, 5))
            for i in range(300)
        ]
    )
    assert set(picks.tolist()) == {0, 1, 3}
    assert abs(float((picks == 1).mean()) - 0.6) < 0.04
    # A higher score is drawn first more often when draws are distinct.
    firsts = [
        int(trainer.draw(jax.random.PRNGKey(i), chances, 1)[0]) for i in range(300)
    ]
    assert 0.5 < firsts.count(1) / 300 < 0.7
    # No eligible level: no chance anywhere, and the draw is the real game.
    nothing = trainer.parent_chances(jnp.zeros(6), valid)
    assert not np.asarray(nothing).any()
    assert (
        np.asarray(trainer.draw(jax.random.PRNGKey(0), nothing, 4)).tolist() == [0] * 4
    )


def test_replay_is_prioritized_level_replay_with_the_published_settings() -> None:
    """Replay chance is 0.7 by rank plus 0.3 by staleness; no score is filtered."""
    from craftax_teacher import trainer

    assert trainer.PLR_STALENESS == 0.3 and trainer.PLR_TEMPERATURE == 1.0
    candidates = jnp.array([True, True, True, True, True, False])
    scores = jnp.array([0.9, 0.5, 0.5, 0.0, 0.1, 0.9])
    staleness = jnp.array([1, 2, 3, 4, 10, 9])
    chances = np.asarray(trainer.replay_chances(scores, candidates, staleness))
    # Ranks: 0.9 is first, the two 0.5s share second, 0.1 is fourth and the
    # zero is fifth: it stays in the draw. Only the non-candidate is left out.
    by_rank = np.array([1.0, 0.5, 0.5, 0.2, 0.25, 0.0]) / 2.45
    by_staleness = np.array([1.0, 2.0, 3.0, 4.0, 10.0, 0.0]) / 20.0
    assert np.allclose(chances, 0.7 * by_rank + 0.3 * by_staleness, atol=1e-6)
    assert chances[3] > 0 and chances[5] == 0 and abs(chances.sum() - 1) < 1e-6
    # Equal scores and equal staleness: every candidate is equally likely.
    even = np.asarray(trainer.replay_chances(jnp.zeros(6), candidates, jnp.full(6, 2)))
    assert np.allclose(even, [0.2] * 5 + [0.0])
    nobody = jnp.zeros(6, bool)
    assert not np.asarray(trainer.replay_chances(scores, nobody, staleness)).any()
    # Enough candidates: the replay draw is without replacement.
    for seed in range(20):
        some = np.asarray(
            trainer.draw(jax.random.PRNGKey(seed), jnp.asarray(chances), 5)
        )
        assert sorted(some.tolist()) == [0, 1, 2, 3, 4]


def test_a_window_plays_fifteen_levels_new_ones_first() -> None:
    """Up to ten untrained levels, the rest by replay without repeats."""
    from craftax_teacher import trainer

    config = trainer.Config()
    assert (config.levels_per_window, config.new_per_window) == (15, 10)
    capacity = 64
    index = jnp.arange(capacity)
    trained = (index >= 1) & (index <= 30)
    replay = trained / trained.sum()

    def chosen(fresh, seed, chances=replay):
        key = jax.random.PRNGKey(seed)
        return np.asarray(trainer.window_levels(key, fresh, chances, 15, 10)).tolist()

    for seed in range(20):
        # No new level waiting: fifteen different replay levels.
        picks = chosen(jnp.zeros(capacity, bool), seed)
        assert len(set(picks)) == 15 and all(1 <= slot <= 30 for slot in picks)
        # Four waiting: all four first, then eleven different replay levels.
        picks = chosen((index >= 40) & (index < 44), seed)
        assert sorted(picks[:4]) == [40, 41, 42, 43]
        assert len(set(picks[4:])) == 11 and all(1 <= slot <= 30 for slot in picks[4:])
        # Twenty waiting: ten of them, all different, then five replay levels.
        picks = chosen((index >= 40) & (index < 60), seed)
        assert len(set(picks[:10])) == 10 and all(
            40 <= slot < 60 for slot in picks[:10]
        )
        assert len(set(picks[10:])) == 5 and all(1 <= slot <= 30 for slot in picks[10:])
    # Fewer trained levels than the draw needs: repeats, among those levels only.
    few = (index >= 1) & (index <= 3)
    picks = chosen(jnp.zeros(capacity, bool), 0, few / few.sum())
    assert set(picks) <= {1, 2, 3} and len(picks) == 15
    # Nothing to replay yet: the real game.
    assert chosen(jnp.zeros(capacity, bool), 0, jnp.zeros(capacity)) == [0] * 15


def test_each_function_is_compiled_once_per_training_run() -> None:
    """score and generate are each traced in one program, however often called."""
    from craftax_teacher import archive as archive_lib
    from craftax_teacher import train, trainer
    from craftax_teacher.teacher_api import LEVELS_PER_ROUND

    traces, made_traces = [], []
    reference = train.bind_generate(TASK / "solution" / "teacher")

    def counted(stats, ctx):
        traces.append(1)
        return trainer.uniform_weights(stats, ctx)

    def counted_generate(keys, parent, specs, stats, ctx):
        made_traces.append(1)
        return reference(keys, parent, specs, stats, ctx)

    config = trainer.Config(num_envs=8, capacity=16, num_windows=4)
    _, score, _, parents, children = trainer.make_trainer(
        config, counted, counted_generate
    )
    score_levels, grow = jax.jit(score), jax.jit(children)
    draw_parents = jax.jit(lambda key, chances: parents(key, chances, 3))
    one = archive_lib.empty_archive(16)
    batch = jax.tree_util.tree_map(lambda leaf: jnp.stack([leaf, leaf]), one)
    for window in range(3):
        at = jnp.full(2, window, jnp.int32)
        parent, replay, in_range, raw = score_levels(batch, at)
        slots, eligible = draw_parents(jax.random.PRNGKey(window), parent)
        grown, chosen, made, able = grow(batch, at, jax.random.PRNGKey(window), parent)
    assert len(traces) == 1 and len(made_traces) == 1
    # The round is one program: the levels come back already in the archive,
    # as children of the parent, one generation below it.
    assert np.asarray(grown.size).tolist() == [1 + LEVELS_PER_ROUND] * 2
    assert np.asarray(grown.valid).sum(axis=1).tolist() == [11, 11]
    assert np.array_equal(
        np.asarray(grown.specs.goal)[0, 1:11], np.asarray(made.goal)[0]
    )
    assert np.asarray(grown.parent)[0, 1:11].tolist() == [0] * 10
    assert np.asarray(grown.depth)[0, 1:11].tolist() == [1] * 10
    assert bool(np.asarray(grown.specs.real)[0, 0])
    assert np.asarray(batch.size).tolist() == [1, 1]  # the input is not changed
    # A learner with no eligible parent keeps its archive as it was.
    none = jnp.zeros_like(parent).at[0].set(parent[0])
    kept, _, _, able_now = grow(batch, at, jax.random.PRNGKey(9), none)
    assert np.asarray(able_now).tolist() == [1, 0]
    assert np.asarray(kept.size).tolist() == [11, 1]
    # A round: one parent per learner, ten validated levels built on it, each
    # from its own key, so the ten differ.
    assert np.asarray(chosen).tolist() == [0, 0] and np.asarray(able).tolist() == [1, 1]
    assert np.asarray(made.goal).shape[:2] == (2, LEVELS_PER_ROUND) == (2, 10)
    assert not np.asarray(made.real).any()
    assert len({row.tobytes() for row in np.asarray(made.goal)[0]}) > 1
    # Without a generate function there is no such program.
    assert trainer.make_trainer(config, counted)[4] is None
    # The teacher's own values come back with the chances, to explain errors.
    assert np.asarray(raw[0]).shape == np.asarray(parent).shape
    assert np.asarray(in_range).all() and np.asarray(eligible).tolist() == [1, 1]
    # A fresh archive has nothing to replay, and its one parent is the real game.
    assert not np.asarray(slots).any() and not np.asarray(replay).any()
    # The training command builds that program once and scores nowhere else.
    package = TASK / "common" / "craftax_teacher"
    assert (package / "train.py").read_text().count("jax.jit(score)") == 1
    assert (package / "trainer.py").read_text().count("weights_fn(") == 1
    assert (package / "trainer.py").read_text().count("generate_fn(") == 1
    assert (package / "train.py").read_text().count("jax.jit(children)") == 1
    assert "weights_fn(" not in (package / "train.py").read_text()
    assert (
        "jax.jit(weights)" not in (TASK / "tests" / "verifier" / "shard.py").read_text()
    )


def test_the_reference_teacher_scores_within_range() -> None:
    """Its parent scores are chances; an ineligible level scores exactly 0."""
    from craftax_teacher import trainer
    from craftax_teacher.archive import Context, LevelStats
    from craftax_teacher.teacher_api import load_teacher

    module = load_teacher(TASK / "solution" / "teacher")
    zeros = jnp.zeros(5)
    stats = LevelStats(
        valid=jnp.array([True, True, True, True, False]),
        is_real=jnp.array([True, False, False, False, False]),
        success=jnp.array([0.1, 0.8, 0.6, 0.3, 0.0]),
        achievements=jnp.zeros((5, levels.NUM_ACHIEVEMENTS)),
        returns=zeros,
        regret=zeros,
        visits=jnp.array([10.0, 5.0, 5.0, 5.0, 0.0]),
        age=jnp.array([1, 1, 2, 3, -1]),
        depth=jnp.array([0, 1, 1, 2, 0]),
        children=jnp.array([2, 1, 1, 0, 0]),
        best_child_success=jnp.array([0.8, 0.5, 0.1, 0.0, 0.0]),
    )
    ctx = Context(
        jnp.zeros(levels.NUM_ACHIEVEMENTS), jnp.asarray(1.0), jnp.asarray(0.5)
    )
    parent, replay = (np.asarray(part) for part in module.score({}, stats, ctx))
    for part in (parent, replay):
        assert bool(trainer.scores_in_range(jnp.asarray(part), stats.valid))
    # Level 1 has a child being learned, level 3 is passed too rarely: both
    # score exactly 0. Level 2 is the one eligible practice level, and the
    # real game keeps its share.
    assert parent[1] == 0 and parent[3] == 0 and parent[2] > 0
    assert abs(parent[0] - module.ROOT_SHARE) < 1e-6 and abs(parent.sum() - 1) < 1e-6
    assert replay[0] == 0 and np.allclose(replay[1:4], [0.16, 0.24, 0.21])
    # A fresh archive: the real game is the only parent.
    alone = stats._replace(valid=jnp.array([True, False, False, False, False]))
    parent, _ = module.score({}, alone, ctx)
    assert np.asarray(parent)[0] == 1.0


def test_score_runs_only_in_the_training_process(tmp_path: Path) -> None:
    """The gate never executes score; a run's first score call is the check."""
    import inspect

    from craftax_teacher import train, trainer

    # The gate looks at the traced program without running it, so a score
    # above 1 still loads there: its range is the training process's to find.
    (tmp_path / "teacher.py").write_text(
        _contract_source(
            "    w = jnp.where(stats.valid, 2.0, 0.0)\n    return w, w\n",
            header="import jax.numpy as jnp\n",
        )
    )
    blob, _, problem, other = gate.export_teacher(tmp_path, 2, 32)
    assert problem == "" and other == "", (problem, other)
    program, problem = gate.load_score(blob, 2, 32)
    assert program is not None and problem == ""
    assert "program.call" not in inspect.getsource(gate.load_score)
    assert "program.call" not in inspect.getsource(gate.load_generate)
    verify = (TASK / "tests" / "verify.py").read_text()
    assert "score_stays_in_range" in verify and "gate.SCORE_EXIT" in verify
    assert "generate_keeps_running" in verify and "gate.GENERATE_EXIT" in verify
    # The gate asks the training process for the two first calls alone.
    assert 'note("score_runs", score_problem)' in verify
    assert 'note("generate_runs", generate_problem)' in verify
    assert "first_calls(" in verify and '"--check-only"' in verify
    shard = (TASK / "tests" / "verifier" / "shard.py").read_text()
    assert "check_only=True" in shard and "except ScoreError" in shard
    assert "except GenerateRunError" in shard

    config = trainer.Config(
        num_envs=8, num_steps=8, window_updates=2, block_windows=1, num_windows=5,
        capacity=32, num_minibatches=2,
    )  # fmt: skip
    quiet = {"check_only": True, "log": lambda line: None}
    traces = []

    def counted(stats, ctx):
        traces.append(1)
        return trainer.uniform_weights(stats, ctx)

    # Check-only: the learner is built, and score and generate are each
    # compiled and called once.
    reference = train.bind_generate(TASK / "solution" / "teacher")
    checked = train.run_training(config, counted, [3], generate_fn=reference, **quiet)
    assert checked["checked"] and len(traces) == 1 and "params" not in checked
    assert checked["generate_seconds"] is not None

    def not_jax(keys, parent, specs, stats, ctx):
        raise TypeError("not an array program")

    with pytest.raises(
        trainer.GenerateRunError, match="generate could not be compiled"
    ):
        train.run_training(config, counted, [3], generate_fn=not_jax, **quiet)

    def too_high(stats, ctx):
        twos = jnp.full(stats.valid.shape, 2.0)
        return twos, twos

    with pytest.raises(trainer.ScoreRangeError, match="between 0 and 1"):
        train.run_training(config, too_high, [3], **quiet)
    # A score that cannot be compiled is the teacher's, and is tried once.
    attempts = []

    def broken(stats, ctx):
        attempts.append(1)
        raise TypeError("not an array program")

    with pytest.raises(trainer.ScoreRunError, match="could not be compiled"):
        train.run_training(config, broken, [3], **quiet)
    assert len(attempts) == 1
    assert issubclass(trainer.ScoreRangeError, trainer.ScoreError)
    assert issubclass(trainer.ScoreRunError, trainer.ScoreError)


def test_a_failed_score_call_is_sorted_from_the_error_alone() -> None:
    """Out of memory and a failed compile are the teacher's; a device fault is not."""
    from craftax_teacher import train

    class XlaRuntimeError(RuntimeError):
        """Stands in for the error the device layer raises."""

    full = XlaRuntimeError("RESOURCE_EXHAUSTED: Out of memory while trying to allocate")
    for first in (True, False):
        assert "out of memory" in train.score_failure(full, first)
        assert "out of memory" in train.score_failure(MemoryError(), first)
    # A fault of the device stays an error of the run, on any call.
    assert train.score_failure(XlaRuntimeError("INTERNAL: CUDA error"), True) is None
    assert train.score_failure(XlaRuntimeError("INTERNAL: CUDA error"), False) is None
    # Compiling happens at the first call only.
    assert "compiled" in train.score_failure(TypeError("bad shape"), True)
    assert "compiled" in train.score_failure(
        XlaRuntimeError("INVALID_ARGUMENT: x"), True
    )
    assert train.score_failure(TypeError("bad shape"), False) is None
    # Nothing is run again to decide, and the command offers the mode.
    source = (TASK / "common" / "craftax_teacher" / "train.py").read_text()
    assert source.count("score_levels(runs.archive, runs.window)") == 1
    assert '"--check-only"' in source
    assert "check-only" not in (TASK / "instruction.md").read_text()


def test_the_final_budget_is_one_billion_total_steps() -> None:
    """The stated budget, the command's default and the private setting agree."""
    import json

    import prepare
    from craftax_teacher import train
    from craftax_teacher.teacher_api import TOTAL_STEPS

    assert TOTAL_STEPS == 1_000_000_000 == prepare.SEEDS["total_steps"]
    assert "--total-steps" in (TASK / "instruction.md").read_text()
    full = train.config_for_total_steps(TOTAL_STEPS)
    assert full.num_windows == 238
    short = train.config_for_total_steps(50_000_000)
    assert short.num_windows == 12 and short.num_envs == full.num_envs
    # One billion is the ceiling: nothing above it, and nothing below one.
    for outside in (TOTAL_STEPS + 1, 2 * TOTAL_STEPS, 0):
        with pytest.raises(ValueError):
            train.config_for_total_steps(outside)
    assert "the most a run may use" in (TASK / "instruction.md").read_text()
    assert json.dumps(prepare.SEEDS)  # the private settings are plain data


@pytest.mark.skipif(
    os.environ.get("CRAFTAX_RUN_TRAINING") != "1",
    reason="trains a tiny learner; run on Modal, never on the author's machine",
)
def test_a_tiny_training_run_end_to_end(tmp_path: Path) -> None:
    """The loop trains, draws parents, grows the archive and scores the learner."""
    from craftax_teacher import clips, train
    from craftax_teacher.trainer import Config, GenerateRunError, ScoreRangeError

    config = Config(
        num_envs=8, num_steps=8, window_updates=2, block_windows=1, num_windows=5,
        capacity=64, num_minibatches=2,
    )  # fmt: skip
    teacher = train.frozen_copy(TASK / "solution" / "teacher")
    bound, traces = train.bind_score(teacher), []

    def counted(stats, ctx):
        traces.append(1)
        return bound(stats, ctx)

    made_traces: list[int] = []
    bound_generate = train.bind_generate(teacher)

    def counted_generate(keys, parent, specs, stats, ctx):
        made_traces.append(1)
        return bound_generate(keys, parent, specs, stats, ctx)

    run_folder = tmp_path / "run"
    rows: list[tuple[int, dict]] = []
    films: list[dict] = []
    film_block = clips.block_filmer(tmp_path / "clips", steps=16)
    out = train.run_training(
        config, counted, [3], generate_fn=counted_generate,
        log=lambda line: None, out=run_folder,
        report=lambda step, row: rows.append((step, row)),
        on_block=lambda step, runs: films.append(film_block(step, runs)),
    )  # fmt: skip
    # Each function was compiled once for the whole run.
    assert len(traces) == 1 and len(made_traces) == 1
    # Every window reported its numbers, and every round its own.
    import numpy as np

    by_window = [(step, row) for step, row in rows if "real/return" in row]
    assert [step for step, _ in by_window] == [1, 2, 3, 4, 5]
    for _, row in by_window:
        assert set(train.METRIC_NAMES.values()) <= set(row)
        assert {
            "env_steps", "score/parent_mean", "score/parents_eligible",
            "score/replay_max", "time/steps_per_second", "time/score_seconds",
        } <= set(row)  # fmt: skip
        assert all(np.isfinite(np.asarray(value)).all() for value in row.values())
    made_by_round = [
        row["round/levels_made"] for _, row in rows if "round/levels_made" in row
    ]
    assert [int(made[0]) for made in made_by_round] == [10, 10, 10, 10]
    # Every block was filmed: the real game always, a practice level once
    # the archive holds one.
    assert len(films) == 5 and all("real_game" in made for made in films)
    assert films[-1]["practice_level"]["slot"] > 0
    for made in films:
        for clip in made.values():
            assert clip["path"].stat().st_size > 0 and 1 <= clip["length"] <= 16
    # The run folder was kept up to date: a record and the latest weights.
    import json

    progress = json.loads((run_folder / "progress.json").read_text())
    assert progress["status"] == "finished" and progress["error"] is None
    assert progress["windows_done"] == 5 == progress["windows_total"]
    assert len(progress["real_return_by_window"]) == 5
    assert not list(run_folder.glob("*.part"))
    saved, about = train.load_checkpoint(run_folder)
    assert about["seeds"] == [3] and about["windows_done"] == 5
    rescored = train.report_outcome(saved, 1, 4, 100, 5)
    assert (
        rescored[0]["outcome"]
        == train.report_outcome(out["params"], 1, 4, 100, 5)[0]["outcome"]
    )
    assert out["windows"]["real_return"].shape == (5, 1)
    # Four rounds fit this run, one at every block boundary but the last.
    # Each makes ten levels on one parent, and they join the archive at once.
    assert out["rounds"] == [4] and len(out["archives"][0]) == 41
    assert progress["rounds"] == [4] and out["problems"] == [{}]
    by_parent: dict[int, int] = {}
    for level in out["archives"][0][1:]:
        by_parent[level["parent"]] = by_parent.get(level["parent"], 0) + 1
    assert all(count % 10 == 0 for count in by_parent.values())
    scored = train.report_outcome(out["params"], 1, 4, 100, 5)
    assert scored[0]["outcome"] == scored[0]["outcome"]  # a number, not NaN

    def too_high(stats, ctx):
        twos = jnp.full(stats.valid.shape, 2.0)
        return twos, twos

    said: list[str] = []
    failed_folder = tmp_path / "failed"
    with pytest.raises(ScoreRangeError, match="between 0 and 1") as raised:
        train.run_training(config, too_high, [3], log=said.append, out=failed_folder)
    # The error says who, where and how far out of range.
    message = str(raised.value)
    assert "training seed 3" in message and "window 0 of 5" in message
    assert "parent scores are outside 0 to 1 for 1 of 1 levels" in message
    assert "slot 0 = 2" in message and "largest 2" in message
    # The failed run left its error and traceback, and said so.
    progress = json.loads((failed_folder / "progress.json").read_text())
    assert progress["status"] == "failed" and progress["windows_done"] == 0
    assert progress["error"]["type"] == "ScoreRangeError"
    assert "Traceback" in progress["error"]["traceback"]
    assert not (failed_folder / "checkpoint.npz").exists()  # nothing was trained yet
    assert any("training stopped after 0 of 5 windows" in line for line in said)

    # A generate that is not an array program stops the run at the first
    # round, after one trained window, and the record says so.
    def not_jax(keys, parent, specs, stats, ctx):
        raise ValueError("boom in generate 123")

    said.clear()
    with pytest.raises(GenerateRunError, match="generate could not be compiled"):
        train.run_training(
            config, counted, [3], generate_fn=not_jax,
            log=said.append, out=tmp_path / "crashed",
        )  # fmt: skip
    progress = json.loads((tmp_path / "crashed" / "progress.json").read_text())
    assert progress["status"] == "failed" and progress["windows_done"] == 1
    assert progress["error"]["type"] == "GenerateRunError"
    assert "boom in generate 123" in progress["error"]["message"]
    assert (tmp_path / "crashed" / "checkpoint.npz").exists()

    # A score that rules every level out as a parent: no level is ever made.
    def no_parent(stats, ctx):
        zeros = jnp.zeros(stats.valid.shape)
        return zeros, zeros + 0.5

    idle = train.run_training(
        config, no_parent, [3], generate_fn=bound_generate, log=lambda line: None
    )
    assert idle["rounds"] == [0] and len(idle["archives"][0]) == 1
    assert idle["problems"] == [{train.NO_PARENT: 4}]


def test_the_solver_cannot_change_the_step_cap() -> None:
    """The cap sits in files the solver cannot write, and grading never asks it."""
    import tomllib

    dev = (TASK / "environment" / "Dockerfile").read_text()
    settings = tomllib.loads((TASK / "task.toml").read_text())
    # The package that holds the cap is copied in as root and made read-only,
    # and the solver works as another user.
    assert "chmod -R a-w /opt/craftax_teacher" in dev
    assert "useradd -m -u 10001 candidate" in dev and "USER " not in dev
    assert settings["agent"]["user"] == "candidate"
    # Grading takes its budget from its own private settings, in its own image,
    # as root: nothing the submission holds is consulted.
    assert settings["verifier"]["user"] == "root"
    assert settings["verifier"]["environment_mode"] == "separate"
    shard = (TASK / "tests" / "verifier" / "shard.py").read_text()
    assert 'private["total_steps"]' in shard
    assert "/tests/private/seeds.json" in shard
    assert "go-rwx /tests" in (TASK / "tests" / "Dockerfile").read_text()
    # Only the teacher folder travels from the solver's container to grading.
    assert settings["artifacts"] == ["/app/teacher"]


def test_solver_visible_files_are_clean() -> None:
    """Nothing the solver can read mentions how the work is assessed."""
    import prepare

    assert prepare.solver_visible_problems() == []


def test_a_broken_harness_is_an_error_and_not_a_teachers_zero(
    tmp_path: Path, monkeypatch
) -> None:
    """A known-good teacher goes first; if it fails, the gate itself is at fault."""
    gate.check_harness(1, 32)  # both traces and both program checks
    # A missing trace script used to read as "score could not be traced".
    monkeypatch.setattr(gate, "EXPORT_SCRIPT", tmp_path / "missing.py")
    with pytest.raises(gate.HarnessError, match="known-good teacher"):
        gate.check_harness(1, 32)
    # The verifier asks before it traces the submission, and a HarnessError
    # is not caught there: it ends in the evaluation-error path.
    flow = (TASK / "tests" / "verify.py").read_text()
    trace = flow.index("gate.check_harness(per_gpu, capacity)")
    assert trace < flow.index('note("files"')
    assert "except gate.HarnessError" not in flow and "except HarnessError" not in flow
    # It is a short step: seconds when the harness works, and bounded by its
    # own limit, not a submission's, when the harness hangs.
    import inspect
    import time

    monkeypatch.undo()  # the real trace script again
    started = time.monotonic()
    gate.check_harness(1, 751)
    assert time.monotonic() - started < 60
    assert gate.HARNESS_SECONDS <= 120 < gate.EXPORT_SECONDS
    source = inspect.getsource(gate.check_harness)
    assert source.count("HARNESS_SECONDS") == 1


def test_a_run_keeps_its_weights_and_record_on_disk(tmp_path: Path) -> None:
    """Checkpoints round-trip, are written whole, and need a trained window."""
    import json

    from craftax_teacher import train

    network = student.ActorCriticRNN(env.NUM_ACTIONS)
    obs = jnp.zeros((1, 2, *env.OBS_SHAPE), jnp.uint8)
    params = network.init(
        jax.random.PRNGKey(0), student.empty_memory(2), (obs, jnp.ones((1, 2), bool))
    )
    batched = jax.tree_util.tree_map(lambda leaf: jnp.stack([leaf, leaf + 1]), params)
    flat = train.flatten_params(batched)
    rebuilt = train.unflatten_params(flat)
    assert jax.tree_util.tree_structure(rebuilt) == jax.tree_util.tree_structure(
        batched
    )
    assert all(
        np.array_equal(a, b)
        for a, b in zip(
            jax.tree_util.tree_leaves(rebuilt),
            jax.tree_util.tree_leaves(batched),
            strict=True,
        )
    )
    record = {
        "status": "running",
        "seeds": [7, 8],
        "windows_done": 4,
        "steps_done": 40,
        "steps_total": 100,
    }
    train.save_progress(tmp_path, batched, record)
    train.save_progress(
        tmp_path, batched, {**record, "windows_done": 8, "steps_done": 80}
    )
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "checkpoint.npz",
        "progress.json",
    ]
    loaded, about = train.load_checkpoint(tmp_path)
    assert about == {
        "seeds": [7, 8],
        "windows_done": 8,
        "steps_done": 80,
        "steps_total": 100,
    }
    assert jax.tree_util.tree_structure(loaded) == jax.tree_util.tree_structure(batched)
    assert json.loads((tmp_path / "progress.json").read_text())["windows_done"] == 8
    # Before any window is trained there are no weights worth keeping.
    empty = tmp_path / "empty"
    train.save_progress(empty, None, {**record, "windows_done": 0})
    assert [p.name for p in empty.iterdir()] == ["progress.json"]
    with pytest.raises(FileNotFoundError):
        train.load_checkpoint(empty)
    # The trusted side scores such checkpoints when training stops early,
    # and never for a score that left its range.
    verify = (TASK / "tests" / "verify.py").read_text()
    assert "keep_partial_scores(OUT" in verify and "verifier.salvage" in verify
    assert "out=run_folder" in (TASK / "tests" / "verifier" / "shard.py").read_text()


def test_errors_say_enough_to_act_on() -> None:
    """A range error names the slots and the values that broke it."""
    from craftax_teacher import train

    valid = np.array([True, True, True, False])
    text = train.describe_scores("parent", np.array([0.5, 1.5, np.nan, 9.0]), valid)
    assert "outside 0 to 1 for 2 of 3 levels" in text and "1 NaN" in text
    assert "slot 1 = 1.5" in text and "slot 2 = nan" in text and "largest 1.5" in text
    assert train.describe_scores("replay", np.array([0.0, 1.0, 0.3, 9.0]), valid) == (
        "the replay scores are in range"
    )


def _contract_source(
    score_body: str,
    generate_body: str = (
        "    return jax.tree_util.tree_map(lambda leaf: leaf[parent], levels)\n"
    ),
    header: str = "",
) -> str:
    """Return a teacher.py whose two functions keep the frozen contract.

    Args:
        score_body: Indented body of `score`, after its docstring.
        generate_body: Indented body of `generate`, after its docstring.
        header: Import lines to put first.

    Returns:
        Source with the signatures and docstrings of `Teacher`, word for word.
    """
    import inspect

    from craftax_teacher import teacher_api as api

    def docstring(name: str) -> str:
        text = inspect.getdoc(getattr(api.Teacher, name)).replace("\n", "\n    ")
        return f'    """{text}\n    """\n'

    return (
        "import jax\n"
        + header
        + "def score(params, stats, ctx):\n" + docstring("score") + score_body
        + "def generate(params, key, parent, levels, stats, ctx):\n"
        + docstring("generate") + generate_body
    )  # fmt: skip


def test_signatures_and_docstrings_of_the_two_functions_are_frozen(
    tmp_path: Path,
) -> None:
    """A teacher that changes either is refused by the tracer and by the command."""
    import types

    from craftax_teacher import teacher_api as api
    from craftax_teacher.teacher_api import load_teacher

    def problems(source: str) -> list[str]:
        module = types.ModuleType("candidate_teacher")
        exec(source, module.__dict__)  # noqa: S102 - source written by this test
        return api.contract_problems(module)

    good = _contract_source("    w = stats.valid.astype('float32')\n    return w, w\n")
    assert problems(good) == []
    assert api.contract_problems(load_teacher(TASK / "solution" / "teacher")) == []
    # A decorator and type annotations change nothing; names, order, defaults and words do.
    assert (
        problems("import jax\n" + good.replace("def score(", "@jax.jit\ndef score("))
        == []
    )
    annotated = good.replace(
        "def score(params, stats, ctx)", "def score(params: dict, stats, ctx) -> tuple"
    )
    assert problems(annotated) == []
    signature = "def generate(params, key, parent, levels, stats, ctx)"
    assert signature in good
    cases = {
        "the key left out": good.replace(
            signature, "def generate(params, parent, levels, stats, ctx)"
        ),
        "a default added": good.replace(
            signature, "def generate(params, key, parent, levels, stats, ctx=None)"
        ),
        "a renamed parameter": good.replace(
            "def score(params, stats, ctx)", "def score(params, records, ctx)"
        ),
        "an extra parameter": good.replace(
            "def score(params, stats, ctx)", "def score(params, stats, ctx, extra=1)"
        ),
    }
    for name, source in cases.items():
        found = problems(source)
        assert len(found) == 1 and "must keep the signature" in found[0], name
    reworded = good.replace("the curriculum's selection rule", "my own rule")
    assert reworded != good
    assert problems(reworded) == [
        "score must keep the docstring of Teacher.score in teacher_api.py, word for word"
    ]
    bare = (
        "def score(params, stats, ctx):\n    return 1\n"
        "def generate(params, key, parent, levels, stats, ctx):\n    return 1\n"
    )
    assert len(problems(bare)) == 2 and problems("x = 1\n") == [
        "score is missing",
        "generate is missing",
    ]
    # The tracer on the trusted side refuses it, and so does the training command.
    (tmp_path / "teacher.py").write_text(reworded)
    _, _, problem, _ = gate.export_teacher(tmp_path, 1, 32)
    assert "does not keep the contract" in problem and "docstring" in problem
    command = (TASK / "common" / "craftax_teacher" / "train.py").read_text()
    assert "contract_problems(load_teacher(teacher))" in command
    assert (
        "signatures and docstrings cannot change"
        in (TASK / "instruction.md").read_text()
    )


def test_the_training_command_and_the_gate_admit_the_same_folders(
    tmp_path: Path,
) -> None:
    """One rule set decides what folder is accepted, on both sides; links are out."""
    import subprocess

    from craftax_teacher import teacher_api as api

    folder = tmp_path / "teacher"
    folder.mkdir()
    (folder / "teacher_v3.py").write_text("x = 1\n")
    (folder / "teacher.py").symlink_to(folder / "teacher_v3.py")
    # teacher.py itself as a link: refused by both, in the same words.
    assert api.folder_problems(folder) and gate.check_files(folder) == "; ".join(
        api.folder_problems(folder)
    )
    (folder / "teacher.py").unlink()
    (folder / "teacher.py").write_text("x = 1\n")
    assert api.folder_problems(folder) == [] and gate.check_files(folder) == ""
    (folder / "data").mkdir()
    (folder / "data" / "current").symlink_to(folder / "teacher_v3.py")
    told = api.folder_problems(folder)
    assert len(told) == 1 and "no symbolic link" in told[0] and "current" in told[0]
    assert gate.check_files(folder) == told[0]
    # The command refuses the folder before it copies, imports or trains anything.
    environment = {
        **os.environ,
        "JAX_PLATFORMS": "cpu",
        "PYTHONPATH": str(TASK / "common"),
    }
    done = subprocess.run(
        [sys.executable, "-m", "craftax_teacher.train", "--teacher", str(folder),
         "--out", str(tmp_path / "out")],
        env=environment, capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip
    assert done.returncode == 2 and "no symbolic link" in done.stderr
    assert not (tmp_path / "out").exists()
    assert "do not use symbolic links" in (TASK / "instruction.md").read_text()
    # The gate holds no folder rules of its own.
    gate_source = (TASK / "tests" / "verifier" / "gate.py").read_text()
    assert "folder_problems(folder)" in gate_source and "def shadows" not in gate_source


def test_the_reference_generate_edits_the_parent_and_never_hands_out_its_goal() -> None:
    """One goal, the parent's own inventory, a few helpful blocks; keys make it vary."""
    from craftax_teacher import archive as archive_lib
    from craftax_teacher.teacher_api import load_teacher

    module = load_teacher(TASK / "solution" / "teacher")
    fresh = archive_lib.empty_archive(16)
    stats = archive_lib.level_stats(fresh, jnp.asarray(0))
    ctx = archive_lib.context(fresh, 0.0)
    parent = jnp.asarray(0)
    made = [
        module.generate({}, jax.random.PRNGKey(seed), parent, fresh.specs, stats, ctx)
        for seed in range(24)
    ]
    valid = [levels.validate(level) for level in made]
    for level in valid:
        assert int(np.asarray(level.goal).sum()) == 1 and not bool(level.real)
        # Nothing is handed out, so no goal is complete before the episode starts.
        assert not np.asarray(level.inventory).any()
        assert int(level.horizon) in module.HORIZONS
        rows = np.asarray(level.placements)
        placed = rows[rows[:, 1] > 0]
        assert len(placed) == 1 and int(placed[0, 0]) in module.HELPFUL_BLOCKS
        assert int(level.floor) == 0  # an unvisited parent is never deepened
    # The key is the only thing that differs between the calls of a round.
    assert len({np.asarray(level.goal).tobytes() for level in valid}) > 3
    again = module.generate({}, jax.random.PRNGKey(5), parent, fresh.specs, stats, ctx)
    assert all(
        np.array_equal(a, b)
        for a, b in zip(
            jax.tree_util.tree_leaves(again),
            jax.tree_util.tree_leaves(made[5]),
            strict=True,
        )
    )
    # A parent passed most of the time is sometimes built on one floor deeper.
    passed = stats._replace(success=stats.success.at[0].set(0.9))
    floors = {
        int(
            module.generate(
                {}, jax.random.PRNGKey(seed), parent, fresh.specs, passed, ctx
            ).floor
        )
        for seed in range(40)
    }
    assert floors == {0, 1}


def test_nothing_the_solver_reads_mentions_a_language_model() -> None:
    """The model service, its worker processes and their settings are gone."""
    import tomllib

    package = TASK / "common" / "craftax_teacher"
    readable = [TASK / "instruction.md", *sorted(package.glob("*.py"))]
    for path in readable:
        text = path.read_text().lower()
        for word in ("llm", "language model", "model service", "relay", "socket"):
            assert word not in text, (path.name, word)
    assert not (package / "rounds.py").exists()
    assert not (package / "generate_worker.py").exists()
    assert not (TASK / "common" / "relay.py").exists()
    assert not (TASK / "environment" / "start-model-service").exists()
    settings = tomllib.loads((TASK / "task.toml").read_text())
    for part in (
        settings["agent"],
        settings["environment"],
        settings["verifier"],
        settings["verifier"]["environment"],
    ):
        assert part["network_mode"] == "no-network" and "allowed_hosts" not in part
        assert "env" not in part
    assert "setup_begin" not in settings["agent"]
    for recipe in ("environment/Dockerfile", "tests/Dockerfile"):
        text = (TASK / recipe).read_text()
        assert "relay" not in text and "model" not in text.lower(), recipe


@pytest.mark.skipif(sys.platform != "linux", reason="the process rules are Linux's")
def test_the_trace_has_no_network() -> None:
    """Submitted Python runs only while it is traced, and then with no network."""
    folder = _open_folder() / "teacher"
    folder.mkdir()
    folder.chmod(0o755)
    source = _contract_source(
        "    w = stats.valid.astype('float32')\n    return w, w\n",
        header=(
            "import socket\nsocket.socket(socket.AF_INET, socket.SOCK_STREAM).close()\n"
        ),
    )
    (folder / "teacher.py").write_text(source)
    (folder / "teacher.py").chmod(0o644)
    _, _, problem, _ = gate.export_teacher(folder, 1, 32)
    assert "score could not be traced" in problem
    assert "PermissionError" in problem or "Operation not permitted" in problem
    # The same teacher without the socket traces.
    (folder / "teacher.py").write_text(
        _contract_source("    w = stats.valid.astype('float32')\n    return w, w\n")
    )
    score_blob, generate_blob, problem, other = gate.export_teacher(folder, 1, 32)
    assert problem == "" and other == "" and score_blob and generate_blob


def test_levels_are_added_to_the_archive_in_jax() -> None:
    """Appending children is pure JAX: it compiles, batches, and drops what does not fit."""
    from craftax_teacher import archive as archive_lib

    archive = archive_lib.empty_archive(8)
    child = levels.validate(
        levels.real_game_spec()._replace(horizon=jnp.asarray(512), floor=jnp.asarray(2))
    )
    five = jax.tree_util.tree_map(lambda leaf: jnp.stack([leaf] * 5), child)
    add = jax.jit(archive_lib.add_children)
    once = add(archive, five, jnp.zeros(5, jnp.int32))
    assert int(once.size) == 6
    assert np.asarray(once.valid).tolist() == [True] * 6 + [False] * 2
    assert np.asarray(once.specs.horizon)[1:6].tolist() == [512] * 5
    assert np.asarray(once.specs.horizon)[6:].tolist() == [4096] * 2  # untouched
    # Children of a child are one generation deeper.
    twice = add(once, five, jnp.full(5, 3, jnp.int32))
    # Only two fit; the other three are dropped and nothing else is disturbed.
    assert int(twice.size) == 8 and np.asarray(twice.valid).all()
    assert np.asarray(twice.parent)[6:].tolist() == [3, 3]
    assert np.asarray(twice.depth).tolist() == [0, 1, 1, 1, 1, 1, 2, 2]
    full = add(twice, five, jnp.zeros(5, jnp.int32))
    assert int(full.size) == 8 and np.array_equal(
        np.asarray(full.specs.horizon), np.asarray(twice.specs.horizon)
    )
    # Not admitted: the archive is returned as it was.
    same = add(archive, five, jnp.zeros(5, jnp.int32), False)
    assert int(same.size) == 1 and np.asarray(same.valid).sum() == 1
    # It batches over learners, each with its own decision.
    both = jax.tree_util.tree_map(lambda leaf: jnp.stack([leaf, leaf]), archive)
    many = jax.tree_util.tree_map(lambda leaf: jnp.stack([leaf, leaf]), five)
    grown = jax.jit(jax.vmap(archive_lib.add_children))(
        both, many, jnp.zeros((2, 5), jnp.int32), jnp.array([True, False])
    )
    assert np.asarray(grown.size).tolist() == [6, 1]
    source = (TASK / "common" / "craftax_teacher" / "train.py").read_text()
    assert "add_children" not in source  # the loop no longer inserts on the host


def test_metrics_and_clips_land_in_a_local_wandb_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run's rows and clips are kept offline and read back from the terminal."""
    import json
    import subprocess

    import imageio.v2 as imageio
    import numpy as np
    from craftax_teacher import wandb_log

    monkeypatch.setenv("WANDB_DIR", str(tmp_path))
    monkeypatch.setenv("WANDB_SILENT", "true")
    monkeypatch.delenv("WANDB_MODE", raising=False)
    lines: list[str] = []
    run = wandb_log.start("probe", {"total_steps": 10}, lines.append)
    assert run is not None, lines
    write = wandb_log.writer(run, [3, 4], lines.append)
    write(1, {"env_steps": 100, "real/return": np.array([1.0, 3.0])})
    clip = tmp_path / "clips" / "real_game_window_0001.mp4"
    clip.parent.mkdir()
    imageio.mimwrite(
        clip, np.zeros((4, 48, 48, 3), np.uint8), fps=15, macro_block_size=1
    )
    wandb_log.add_clips(
        run, 1,
        {"real_game": {"path": clip, "slot": 0, "length": 4, "return": 0.5,
                       "ended": True, "success": False}},
    )  # fmt: skip
    write(2, {"env_steps": 200, "real/return": np.array([2.0, 4.0])})
    wandb_log.finish(run, {"outcome": [5.0, 7.0]}, [3, 4], failed=False)

    # Offline is the default, and the first line says where and how to read.
    folder = next((tmp_path / "wandb").glob("offline-run-*"))
    assert f"wandb leet inspect --json {folder}" in lines[0]
    read = subprocess.run(
        [sys.executable, "-m", "wandb", "leet", "inspect", "--json", str(folder)],
        capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    records = [json.loads(line) for line in read.stdout.splitlines()]
    history = [r["history"]["item"] for r in records if r["type"] == "history"]
    # Rows of one step are merged; the mean and each learner's value are kept.
    assert [row["_step"] for row in history] == [1, 2]
    assert history[0]["real/return"] == 2.0 and history[0]["real/return/seed_4"] == 3.0
    assert history[0]["clip/real_game_length"] == 4
    assert history[0]["media/real_game._type"] == "video-file"
    assert (folder / "files" / history[0]["media/real_game.path"]).stat().st_size > 0
    closing = [r["summary"]["update"] for r in records if r["type"] == "summary"]
    assert any(update.get("outcome/seed_3") == 5.0 for update in closing)
