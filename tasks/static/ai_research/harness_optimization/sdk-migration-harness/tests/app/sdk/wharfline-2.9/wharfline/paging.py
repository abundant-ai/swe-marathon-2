"""Paged list endpoints. Items come oldest first, fifty to a page."""

PAGE_SIZE = 50


def iterate(client, path, params=None):
    cursor = None
    while True:
        query = dict(params or {})
        query.update({"limit": PAGE_SIZE, "order": "created"})
        if cursor is not None:
            query["cursor"] = cursor
        page = client.get(path, params=query)
        yield from page["items"]
        cursor = page.get("next")
        if not cursor:
            return


def list_all(client, path, params=None):
    return list(iterate(client, path, params))
