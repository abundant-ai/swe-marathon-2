"""Paged list endpoints."""

from __future__ import annotations

from collections.abc import Iterator

from .transport import Client


def iterate(
    client: Client,
    path: str,
    params: dict | None = None,
    *,
    order: str = "-id",
    page_size: int = 100,
) -> Iterator[dict]:
    """Yield every item, newest id first by default, fetching pages as they are needed."""
    cursor = None
    while True:
        query = dict(params or {})
        query.update({"limit": page_size, "order": order})
        if cursor is not None:
            query["cursor"] = cursor
        page = client.get(path, params=query)
        yield from page["items"]
        cursor = page.get("next")
        if not cursor:
            return


def list_all(
    client: Client,
    path: str,
    params: dict | None = None,
    *,
    order: str = "-id",
    page_size: int = 100,
) -> list[dict]:
    return list(iterate(client, path, params, order=order, page_size=page_size))
