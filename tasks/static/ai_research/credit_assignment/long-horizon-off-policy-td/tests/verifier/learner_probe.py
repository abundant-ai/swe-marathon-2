"""Pytest plugin the unit-test run loads: which passing tests called ``td_learner.make_learner``.

It wraps the factory when it is imported, before any conftest or test module, counts calls during
each test's setup and call phases, and writes the node ids of passing tests
that made at least one call to the JSON file named by ``LEARNER_PROBE_OUT``.
"""

from __future__ import annotations

import functools
import json
import os
import sys

import pytest

_calls = [0]
_during: dict[str, int] = {}
_exercised: set[str] = set()
_status = {"wrapped": False}
_original: list = [None]
_counted: list = [None]


def _wrap() -> None:
    """Replace ``td_learner.make_learner`` with a counting wrapper, once."""
    if _status["wrapped"]:
        return
    try:
        import td_learner
    except Exception:  # an import failure shows up in the tests themselves
        return
    original = getattr(td_learner, "make_learner", None)
    if not callable(original):
        return

    @functools.wraps(original)
    def counted(*args, **kwargs):
        _calls[0] += 1
        return original(*args, **kwargs)

    td_learner.make_learner = counted
    _status["wrapped"] = True
    _original[0], _counted[0] = original, counted
    _rebind()


def _rebind() -> None:
    """Point every module-level name bound to the original factory at the wrapper.

    Covers a factory defined in a submodule, such as ``td_learner.learner``, and imported
    from there, and test modules that bound it before this ran.
    """
    original, counted = _original[0], _counted[0]
    if original is None:
        return
    for module in list(sys.modules.values()):
        try:
            names = [k for k, v in vars(module).items() if v is original]
        except TypeError:
            continue
        for name in names:
            try:
                setattr(module, name, counted)
            except (AttributeError, TypeError):
                continue


# Wrap when the plugin is imported, before pytest loads any conftest, so that a conftest or fixture
# that binds ``make_learner`` at import time binds the wrapper. Retry at configure time in case
# the package could not be imported yet.
_wrap()


def pytest_configure(config: pytest.Config) -> None:
    _wrap()


def pytest_collection_finish(session: pytest.Session) -> None:
    _rebind()  # submodules imported only while collecting


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    before = _calls[0]
    yield
    _during[item.nodeid] = _calls[0] - before


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.when == "call" and report.passed:
        _exercised.add(report.nodeid)


def pytest_unconfigure(config: pytest.Config) -> None:
    path = os.environ.get("LEARNER_PROBE_OUT")
    if not path:
        return
    passing = sorted(n for n in _exercised if _during.get(n, 0) > 0)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"wrapped": _status["wrapped"], "passing_tests_calling_make_learner": passing}, handle)
