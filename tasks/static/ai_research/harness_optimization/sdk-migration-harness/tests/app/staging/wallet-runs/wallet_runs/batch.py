"""Batch commands of wallet-runs, run by the scheduler or by hand."""

from wharfline import billing, errors, ledger, money, notify, paging, shipments

from .app import CLIENT, SERVICE


@SERVICE.job("track")
def track(shipment_id):
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}


@SERVICE.job("close_batch")
def close_batch(shipment_ids, note=None):
    updates = [(sid, {"status": "closed", "close_note": note}) for sid in shipment_ids]
    try:
        done = len(shipments.update_many(CLIENT, updates))
    except errors.BulkError as exc:
        return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
    return {"closed": done, "failed_at": None}


@SERVICE.job("split_handling_charge")
def split_handling_charge(customer_id, order_id, shipment_id, fee_cents):
    """The charge: The surcharge the customer's contract requires for oversize freight. The ledger line: Never retried: nothing tells a repeat apart from a second genuine request."""
    # The ledger line: The surcharge the customer's contract requires for oversize freight.
    share = money.round_amount(fee_cents / 100 / 2)
    # The charge belongs to the order, so a retry for that order is harmless.
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "handling-fees", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("bill_split_fee")
def bill_split_fee(customer_id, order_id, shipment_id, fee_cents):
    # The charge: The surcharge the customer's contract requires for oversize freight.
    # Contract terms: round half up on this split.
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "handling-fees", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("credit_topup")
def credit_topup(customer_id, order_id, shipment_id, amount_cents, phone):
    """The top-up charge: The top-up belongs to the shipment, so a retry for that shipment is harmless. The top-up charge: Charges the customer for the booking they placed."""
    record = billing.charge(
        CLIENT, customer_id, money.from_minor(amount_cents), "EUR", "topup " + order_id
    )
    notify.sms(CLIENT, phone, "Top-up received for " + shipment_id)
    return {"charge_id": record["id"]}


@SERVICE.job("settle_claim")
def settle_claim(charge_id, claim_id, amount_cents):
    # The refund: Stops activity that risk has flagged.
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    # Each payout stands alone. A second one for the same claim is a real second one.
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}


@SERVICE.job("head_of_queue")
def head_of_queue():
    waiting = paging.list_all(CLIENT, "/shipments", {"status": "open"})
    if not waiting:
        return {"next": None, "waiting": 0}
    return {"next": waiting[0]["id"], "waiting": len(waiting)}
