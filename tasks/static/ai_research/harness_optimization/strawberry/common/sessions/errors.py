"""Failure types shared by the session runner, the memory worker and the verifier."""

from __future__ import annotations


class CandidateFailure(RuntimeError):
    """The submitted interface failed after an established worker boundary."""


class MemoryTimeout(CandidateFailure):
    """A recall or observe ran past its limit. The visit fails.

    The limit covers everything the call does, including model requests it
    makes through the SDK. A single model request that exhausts every retry
    attempt raises ProviderTimeout instead of counting as a submission overrun.
    """


class ProviderTimeout(RuntimeError):
    """A model request went unanswered on every allowed attempt.

    Covers assistant, judge, and memory-helper (complete()) requests. This is
    the provider's delay, not the submission's. The request has already been
    retried, so the run ends here and reports the timeout; no visit is marked
    failed and no reward is published.
    """
