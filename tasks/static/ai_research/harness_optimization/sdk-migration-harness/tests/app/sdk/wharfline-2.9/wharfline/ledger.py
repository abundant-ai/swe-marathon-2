"""The finance ledger: append-only entries."""


def append(client, account, amount, currency, memo):
    """Append one entry. The ledger keeps every entry it receives; it never merges two."""
    body = {"account": account, "amount": amount, "currency": currency, "memo": memo}
    return client.post("/ledger/entries", body)
