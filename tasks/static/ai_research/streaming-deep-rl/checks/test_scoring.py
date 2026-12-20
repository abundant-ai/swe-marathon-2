"""The reward formula, the cross-game comparison and the settings file."""

import json

import pytest
from verifier.config import ANCHORS, GAMES, load_config
from verifier.consistency import _explained, configuration_problems
from verifier.contracts import Description, EvaluationError, GameOutcome, GamePlan
from verifier.scoring import final_score, normalised, raw_score, reward


def _outcome(finals, low=10.0, high=30.0, failure=None):
    plan = GamePlan("Breakout", low, high, tuple(range(len(finals))), 0, 0)
    return GameOutcome(plan, failure=failure, finals=tuple(finals))


def test_normalised_score_is_clipped_between_the_reference_points():
    assert normalised(_outcome([15.0, 25.0])) == pytest.approx(0.5)
    assert normalised(_outcome([0.0, 4.0])) == 0.0
    assert normalised(_outcome([90.0, 90.0])) == 1.0


def test_game_without_a_score_for_every_seed_counts_zero():
    assert final_score(_outcome([20.0, None])) is None
    assert normalised(_outcome([20.0, None])) == 0.0
    assert normalised(_outcome([30.0, 30.0], failure="over the time budget")) == 0.0


def test_raw_score_is_the_mean_over_games():
    outcomes = [_outcome([30.0]), _outcome([10.0]), _outcome([20.0])]
    assert raw_score(outcomes) == pytest.approx(0.5)


def test_reward_formula():
    assert reward(0.6, True, True, 0.2) == pytest.approx(0.6)
    assert reward(0.6, True, False, 0.2) == pytest.approx(0.48)
    assert reward(0.6, False, True, 0.2) == 0.0
    assert reward(0.6, False, False, 0.2) == 0.0


def test_dimension_sizes_explained_by_channels_and_actions():
    channels, actions = [4, 7, 10], [5, 3, 6]
    assert _explained([64, 64, 64], channels, actions)
    assert _explained(channels, channels, actions)
    assert _explained(actions, channels, actions)
    assert _explained([400, 700, 1000], channels, actions)
    assert _explained([4 + 5, 7 + 3, 10 + 6], channels, actions)
    assert not _explained([64, 128, 64], channels, actions)
    assert not _explained([4, 7, 11], channels, actions)


def test_sizes_from_pairs_of_channels_are_explained_on_enough_games():
    channels, actions = [4, 4, 7, 10, 6], [5, 3, 3, 6, 4]
    pairs = [82 * c + 43 * c * c for c in channels]
    assert _explained(pairs, channels, actions)
    assert _explained([n + 1 for n in actions], channels, actions)
    assert not _explained([32, 48, 32, 32, 32], channels, actions)
    assert not _explained([64, 128, 64, 256, 128], channels, actions)
    assert not _explained([1016, 2681], [4, 7], [5, 3])


def _description(channels, n_actions, width=32, extra=None, carry=False):
    state = {
        "q/0/w": ((3, 3, channels, 16), "float32"),
        "q/1/w": ((width, n_actions), "float32"),
        "t": ((), "int32"),
        **(extra or {}),
    }
    return Description(
        state, ("loss",), 1, 1, "mlir", (), carry, (10, 10, channels), n_actions
    )


def test_same_method_on_two_games_has_no_configuration_problem():
    described = {"Asterix": _description(4, 5), "Freeway": _description(7, 3)}
    assert configuration_problems((), described) == []


def test_configuration_differences_are_reported():
    base = _description(4, 5)
    assert (
        len(
            configuration_problems(
                (), {"Asterix": base, "Freeway": _description(7, 3, width=64)}
            )
        )
        == 1
    )
    extra = {"buffer": ((8,), "float32")}
    problems = configuration_problems(
        (), {"Asterix": base, "Freeway": _description(7, 3, extra=extra)}
    )
    assert len(problems) == 1 and "leaves differ" in problems[0]
    problems = configuration_problems(
        (), {"Asterix": base, "Freeway": _description(7, 3, carry=True)}
    )
    assert len(problems) == 1 and "carry_action_across_reset" in problems[0]
    assert configuration_problems(("suites.minatar.envs.X",), {"Asterix": base}) == [
        "the preset sets suites.minatar.envs.X for one game"
    ]


def _settings(tmp_path, **values):
    path = tmp_path / "eval.json"
    path.write_text(json.dumps(values))
    return path


def test_measured_reference_scores_are_the_ones_given():
    assert ANCHORS["SpaceInvaders"] == (9.24, 108.82)
    assert ANCHORS["Freeway"] == (12.40, 55.41)
    assert ANCHORS["Asterix"] == (0.49, 34.16)
    assert set(ANCHORS) == set(GAMES)


def test_game_without_reference_scores_stops_the_evaluation(tmp_path):
    unmeasured = [name for name, pair in ANCHORS.items() if pair is None]
    if not unmeasured:
        pytest.skip("every game has reference scores")
    with pytest.raises(EvaluationError, match="no measured reference scores"):
        load_config(_settings(tmp_path, games=unmeasured[:1]))
    config = load_config(
        _settings(tmp_path, games=unmeasured[:1], anchors={unmeasured[0]: [0, 5]})
    )
    assert config.anchors[unmeasured[0]] == (0.0, 5.0)


def test_settings_are_validated(tmp_path):
    measured = ["Asterix", "Freeway", "SpaceInvaders"]
    config = load_config(_settings(tmp_path, games=measured))
    assert (
        config.total_steps == 1_000_000
        and config.device == "gpu"
        and not config.cpu_fallback
    )
    for bad in (
        {"games": measured, "surprise": 1},
        {"games": ["Pong"]},
        {"games": measured, "device": "cpu"},
        {"games": measured, "seeds": 1},
        {"games": measured, "anchors": {"Asterix": [5, 5]}},
        {"games": []},
    ):
        with pytest.raises(EvaluationError):
            load_config(_settings(tmp_path, **bad))
    with pytest.raises(EvaluationError):
        load_config(tmp_path / "absent.json")
