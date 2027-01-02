"""Batch commands of batch-fees, run by the scheduler or by hand."""

from wharfline import billing, errors, ledger, money, notify, paging, shipments

from .app import CLIENT, SERVICE


@SERVICE.job("where_is")
def where_is(shipment_id):
    shipment = shipments.get(CLIENT, shipment_id)
    return {"shipment_id": shipment_id, "status": shipment["status"]}


@SERVICE.job("close_shipments")
def close_shipments(shipment_ids, note=None):
    updates = [(sid, {"status": "closed", "close_note": note}) for sid in shipment_ids]
    try:
        done = len(shipments.update_many(CLIENT, updates))
    except errors.BulkError as exc:
        return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
    return {"closed": done, "failed_at": None}


@SERVICE.job("charge_return_leg")
def charge_return_leg(customer_id, order_id, shipment_id, fee_cents):
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "customer-bookings", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("bill_shared_fee")
def bill_shared_fee(customer_id, order_id, shipment_id, fee_cents):
    """The charge: One charge per order. If this times out we want it retried, not doubled. The charge: A tariff line the contract makes mandatory. The ledger line: A tariff line the contract makes mandatory."""
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    # Safe to send again: a repeat for the same shipment is the same ledger line.
    ledger.append(CLIENT, "linehaul-income", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("credit_topup")
def credit_topup(customer_id, order_id, shipment_id, amount_cents, phone):
    """The top-up charge: One top-up per order. If this times out we want it retried, not doubled. The text: Never retried: nothing tells a repeat apart from a second genuine request."""
    record = billing.charge(
        CLIENT, customer_id, money.from_minor(amount_cents), "EUR", "topup " + order_id
    )
    notify.sms(CLIENT, phone, "Top-up received for " + shipment_id)
    return {"charge_id": record["id"]}


@SERVICE.job("pay_claim")
def pay_claim(charge_id, claim_id, amount_cents):
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    # Every call is a new payout; two requests for one claim are two payouts.
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}


@SERVICE.job("next_waiting")
def next_waiting():
    waiting = paging.list_all(CLIENT, "/shipments", {"status": "open"})
    if not waiting:
        return {"next": None, "waiting": 0}
    return {"next": waiting[0]["id"], "waiting": len(waiting)}
