"""Failure types shared by the session runner, the memory worker and the verifier."""

from __future__ import annotations


class CandidateFailure(RuntimeError):
    """The submitted interface failed after an established worker boundary."""


class MemoryTimeout(CandidateFailure):
    """A recall or observe ran past its limit. The visit fails.

    The limit covers everything the call does, including model requests it
    makes through the SDK. An unanswered request is sent again after
    MEMORY_REQUEST_SECONDS, but a request that stays slow still counts here and
    never as a ProviderTimeout.
    """


class ProviderTimeout(RuntimeError):
    """An assistant or judge request went unanswered on every allowed attempt.

    This is the provider's delay, not the submission's. The request has already
    been retried, so the run ends here and reports the timeout; no visit is
    marked failed and no reward is published. Requests made by the store are
    not covered; see MemoryTimeout.
    """
