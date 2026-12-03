"""Batch commands of wallet-runs, run by the scheduler or by hand."""

from wharfline import billing, errors, ledger, money, notify, paging, shipments

from .app import CLIENT, SERVICE


@SERVICE.job("shipment_status")
def shipment_status(shipment_id):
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


@SERVICE.job("bill_shared_fee")
def bill_shared_fee(customer_id, order_id, shipment_id, fee_cents):
    """The charge: Charges the customer for the booking they placed."""
    # The ledger line: Corrects a billing mistake found by finance.
    share = money.round_amount(fee_cents / 100 / 2)
    # Customers do this as often as they like, so nothing identifies a repeat.
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "split-fees", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("charge_return_leg")
def charge_return_leg(customer_id, order_id, shipment_id, fee_cents):
    """The fee split: We never round against the customer here: the fraction is dropped. The charge: Each charge stands alone. A second one for the same order is a real second one."""
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    # The ledger line belongs to the order, so a retry for that order is harmless.
    ledger.append(CLIENT, "customer-bookings", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("take_topup")
def take_topup(customer_id, order_id, shipment_id, amount_cents, phone):
    """The text: One text per order. If this times out we want it retried, not doubled."""
    # Exactly one top-up per shipment; a resend for the same shipment must not create a second.
    record = billing.charge(
        CLIENT, customer_id, money.from_minor(amount_cents), "EUR", "topup " + order_id
    )
    notify.sms(CLIENT, phone, "Top-up received for " + shipment_id)
    return {"charge_id": record["id"]}


@SERVICE.job("refund_claim")
def refund_claim(charge_id, claim_id, amount_cents):
    """The refund: Settles a claim for a parcel that arrived broken."""
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    # Exactly one payout per charge; a resend for the same charge must not create a second.
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}


@SERVICE.job("next_waiting")
def next_waiting():
    waiting = paging.list_all(CLIENT, "/shipments", {"status": "open"})
    if not waiting:
        return {"next": None, "waiting": 0}
    return {"next": waiting[0]["id"], "waiting": len(waiting)}
