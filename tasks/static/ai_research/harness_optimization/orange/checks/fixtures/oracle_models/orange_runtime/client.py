"""Direct handler doubles for local oracle tests, not security validation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


async def call_ingest(event: BaseModel) -> None:
    """Exercise the oracle handler without requiring Linux worker isolation.

    Args:
        event: Typed fixture ingestion event.
    """
    import main

    await main.ingest(event)


async def call_generate[T: BaseModel](query: str, output_type: type[T]) -> T:
    """Exercise actual agent orchestration against the controlled HTTP model.

    Args:
        query: Public fixture question.
        output_type: Required result class.

    Returns:
        The oracle's real generated answer, revalidated at the adapter boundary.
    """
    import main

    result = await main.generate(query)
    return output_type.model_validate(result.model_dump())


async def call_retrieve[T: BaseModel](
    query: str,
    retrieval_method: Literal["bm25", "embed", "hybrid"],
    output_type: type[T],
) -> T:
    """Exercise the actual persisted retrieval implementation in local tests.

    Args:
        query: Controlled model's search phrase.
        retrieval_method: Requested lexical, dense, or hybrid method.
        output_type: Required passage container class.

    Returns:
        Real retrieval results, revalidated at the fixture adapter boundary.
    """
    import main

    result = await main.retrieve(query, retrieval_method)
    return output_type.model_validate(result.model_dump())
