"""A new process's start-up is forgiven up to a bound; other time counts in full."""

from __future__ import annotations

import pytest
from verifier.runner import START_UP_FORGIVEN_SECONDS, note_timing, take_timings


@pytest.fixture(autouse=True)
def empty_record() -> None:
    """Start each test with no recorded requests."""
    take_timings()


def test_later_requests_count_in_full() -> None:
    """A request that is not the first of its kind in its process is not reduced."""
    assert note_timing("observe", False, 0.02, 0.019) == 0.02
    assert note_timing("observe", False, 5.0, 4.9) == 5.0


def test_a_first_request_counts_like_a_usual_one() -> None:
    """Start-up below the bound is replaced by the mean of later requests."""
    for _ in range(4):
        note_timing("load", False, 0.04, 0.04)
    assert note_timing("load", True, 1.5, 1.5) == pytest.approx(0.04)


def test_start_up_beyond_the_bound_counts() -> None:
    """Only the bound is forgiven when the first request takes much longer."""
    note_timing("observe", False, 0.02, 0.02)
    counted = note_timing("observe", True, 10.0, 10.0)
    assert counted == pytest.approx(10.0 - START_UP_FORGIVEN_SECONDS)


def test_nothing_is_forgiven_before_a_usual_time_is_known() -> None:
    """The first request of a kind in the whole stream counts in full."""
    assert note_timing("create", True, 1.5, 1.5) == 1.5


def test_a_fast_first_request_is_not_raised() -> None:
    """A first request faster than usual counts as what it took."""
    note_timing("save", False, 0.5, 0.5)
    assert note_timing("save", True, 0.1, 0.1) == pytest.approx(0.1)


def test_the_record_reports_counted_seconds_and_starts_again() -> None:
    """take_timings returns the four sums per kind and empties the record."""
    note_timing("load", False, 0.04, 0.03)
    note_timing("load", True, 1.04, 1.0)
    taken = take_timings()
    assert taken["load"] == {
        "count": 1,
        "seconds": 0.04,
        "inside": 0.03,
        "counted": 0.04,
    }
    assert taken["load:first"]["seconds"] == 1.04
    assert taken["load:first"]["counted"] == pytest.approx(0.04)
    assert take_timings() == {}
