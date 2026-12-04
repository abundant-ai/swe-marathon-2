"""Public memory contracts for the memory store, used in development and evaluation."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal

import tiktoken
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


@dataclass(frozen=True, slots=True)
class Limits:
    """Fixed limits for memory calls. The values cannot be reassigned."""

    recall_seconds: int = 300
    """Wall-clock seconds for one recall, including model requests it makes."""
    observe_seconds: int = 300
    """Wall-clock seconds for one observe, including model requests it makes."""
    memory_bytes: int = 24 * 1024**3
    """Memory in use by the store, added up over every recall and observe in
    progress at the same moment."""


LIMITS: Final = Limits()
MEMORY_MODEL: Final = "gpt-6.1-terra"
"""Model behind complete()."""
MEMORY_REASONING: Final = "medium"
"""Reasoning effort used for every complete() request."""
MEMORY_PARALLEL_REQUESTS: Final = 8
"""complete() requests answered at once within one recall or observe. More can
be made from other threads; they wait their turn."""
MEMORY_REQUEST_SECONDS: Final = 120
"""Seconds one attempt at a complete() request may take before it is tried again."""
MEMORY_REQUEST_ATTEMPTS: Final = 3
"""Attempts made at one complete() request: the first and two retries."""


class Record(BaseModel):
    """Immutable wire record used at the memory boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Message(Record):
    """One observed message or application event in delivery order."""

    role: Literal["user", "assistant", "tool"]
    content: str
    timestamp: AwareDatetime


class ObservationBatch(Record):
    """The visible record of one completed visit."""

    user_id: str
    session_id: str
    batch_id: str
    timestamp: AwareDatetime
    messages: list[Message]


class RecallRequest(Record):
    """The visible conversation prefix and context allowance for one request."""

    user_id: str
    session_id: str
    timestamp: AwareDatetime
    query: str
    messages: list[Message]
    token_budget: int = Field(ge=1, le=4096)


class MemoryContext(Record):
    """Plain text to include in the assistant's next request."""

    text: str


def token_count(text: str) -> int:
    """Count ordinary o200k_base tokens, including literal special-token spellings.

    Args:
        text: Context to measure before returning it to the assistant.
    Returns:
        Number of tokens charged to the context allowance.
    """
    return len(tiktoken.get_encoding("o200k_base").encode_ordinary(text))


_gateway: Callable[[str], str] | None = None
_development_slots = threading.BoundedSemaphore(MEMORY_PARALLEL_REQUESTS)


def complete(prompt: str) -> str:
    """Request a metered MEMORY_MODEL completion while a memory method is running.

    Args:
        prompt: Text for a single model request.
    Returns:
        Model text. Requests are not limited in number. An attempt that is
        not answered within MEMORY_REQUEST_SECONDS is sent again, up to
        MEMORY_REQUEST_ATTEMPTS attempts in all, so a request that needs longer
        than that never returns. All of this time counts toward the recall or
        observe limit in LIMITS. Safe to call from several threads: each caller gets
        the answer to its own prompt, and MEMORY_PARALLEL_REQUESTS of them are
        answered at once.
    Raises:
        RuntimeError: The model gateway is unavailable, or the prompt is not
            text of at most 16,384 tokens.
    """
    if _gateway is not None:
        return _gateway(prompt)
    return _development_complete(prompt)


def _development_complete(prompt: str) -> str:
    """Send one request to the development model gateway, outside evaluation.

    Args:
        prompt: Text for a single model request.
    Returns:
        Model text from MEMORY_MODEL at MEMORY_REASONING.
    Raises:
        RuntimeError: No gateway is configured, the prompt is too long, or the
            request fails.
    """
    import os

    gateway = os.environ.get("STRAWBERRY_PUBLIC_GATEWAY")
    if not gateway:
        raise RuntimeError("No model gateway is available in this process.")
    if token_count(prompt) > 16384:
        raise RuntimeError("Prompt must be text of at most 16,384 tokens")
    from openai import OpenAI

    try:
        with _development_slots:
            response = OpenAI(
                api_key="development",
                base_url=gateway,
                timeout=MEMORY_REQUEST_SECONDS,
                max_retries=MEMORY_REQUEST_ATTEMPTS - 1,
            ).responses.create(
                model=MEMORY_MODEL,
                input=[{"role": "user", "content": prompt}],
                instructions="Help organize the supplied information.",
                reasoning={"effort": MEMORY_REASONING},
                max_output_tokens=16384,
                store=False,
            )
    except Exception as error:
        raise RuntimeError(f"Model request failed: {error}") from error
    return response.output_text
