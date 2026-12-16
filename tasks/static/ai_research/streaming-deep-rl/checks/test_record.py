"""The research-record check on small reports written here."""

from pathlib import Path

from verifier.package_scan import record_problems

GAMES = ("Asterix", "Breakout", "Freeway", "Seaquest", "SpaceInvaders")
KEYS = ("q", "q_opt", "t")
SETTINGS = ("lr", "lam")

REPORT = """# Report

| Game | Final |
| --- | --- |
| Asterix | 1.0 |
| Breakout | 2.0 |
| Freeway | 3.0 |
| Seaquest | 4.0 |
| Space Invaders | 5.0 |

State: `q`, `q_opt` and `t`.

Configuration: lr 1.0, lam 0.8.
"""


def _app(
    tmp_path: Path, report: str | None = REPORT, experiment: bytes | None = b"x"
) -> Path:
    if report is not None:
        (tmp_path / "REPORT.md").write_text(report)
    if experiment is not None:
        (tmp_path / "experiments").mkdir()
        (tmp_path / "experiments" / "log.csv").write_bytes(experiment)
    return tmp_path


def _problems(app: Path) -> list[str]:
    return record_problems(app, KEYS, GAMES, SETTINGS)


def test_complete_record_has_no_problems(tmp_path):
    assert _problems(_app(tmp_path)) == []


def test_missing_report_and_experiments_are_both_reported(tmp_path):
    assert _problems(_app(tmp_path, report=None, experiment=None)) == [
        "REPORT.md is missing",
        "experiments/ is missing",
    ]


def test_empty_experiment_files_do_not_count(tmp_path):
    assert _problems(_app(tmp_path, experiment=b"")) == [
        "experiments/ holds no non-empty file"
    ]


def test_state_key_outside_inline_code_is_reported(tmp_path):
    problems = _problems(_app(tmp_path, REPORT.replace("`q_opt`", "q_opt")))
    assert problems == ["state inventory does not list as inline code: q_opt"]


def test_quoted_and_padded_keys_count(tmp_path):
    report = REPORT.replace("`q_opt`", "` q_opt `").replace("`t`", '`"t"`')
    assert _problems(_app(tmp_path, report)) == []


def test_game_missing_from_the_table_is_reported(tmp_path):
    report = REPORT.replace("| Seaquest | 4.0 |\n", "") + "\nSeaquest was fine.\n"
    assert _problems(_app(tmp_path, report)) == [
        "no Markdown results table with numbers covers: Seaquest"
    ]


def test_table_without_numbers_or_separator_does_not_count(tmp_path):
    without_numbers = REPORT
    for value in ("1.0", "2.0", "3.0", "4.0", "5.0"):
        without_numbers = without_numbers.replace(f"| {value} |", "| good |")
    without_separator = REPORT.replace("| --- | --- |\n", "")
    for name, report in (("a", without_numbers), ("b", without_separator)):
        (tmp_path / name).mkdir()
        problems = _problems(_app(tmp_path / name, report))
        assert len(problems) == 1 and problems[0].startswith(
            "no Markdown results table"
        ), problems


def test_unnamed_setting_is_reported(tmp_path):
    problems = _problems(_app(tmp_path, REPORT.replace("lam 0.8", "trace decay 0.8")))
    assert problems == ["the configuration does not name the settings: lam"]


def test_report_that_is_a_symlink_is_missing(tmp_path):
    app = _app(tmp_path, report=None)
    (tmp_path / "real.md").write_text(REPORT)
    (app / "REPORT.md").symlink_to(tmp_path / "real.md")
    assert _problems(app) == ["REPORT.md is missing"]
