"""Charges and refunds. Amounts are floats in major units."""


def charge(client, customer_id, amount, currency, reference):
    """Capture ``amount`` from the customer's account. Returns the charge record."""
    body = {
        "customer_id": customer_id,
        "amount": amount,
        "currency": currency,
        "reference": reference,
    }
    return client.post("/billing/charges", body)


def refund(client, charge_id, amount):
    """Refund part or all of a charge. Raises ClientError(409) when it exceeds the charge."""
    return client.post("/billing/refunds", {"charge_id": charge_id, "amount": amount})


def get_charge(client, charge_id):
    """Return the charge record. Raises NotFound when there is none."""
    return client.get("/billing/charges/" + charge_id)


def get_charge_or_none(client, charge_id):
    """Return the charge record, or None when there is none."""
    try:
        return get_charge(client, charge_id)
    except KeyError:
        return None
