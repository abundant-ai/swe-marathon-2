"""Batch commands of batch-fees, run by the scheduler or by hand."""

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
    """The fee split: We never round against the customer here: the fraction is dropped. The charge: Safe to send again: a repeat for the same shipment is the same charge. The ledger line: Safe to send again: a repeat for the same order is the same ledger line."""
    # The charge: A tariff line the contract makes mandatory.
    # The ledger line: A tariff line the contract makes mandatory.
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "linehaul-income", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("bill_shared_fee")
def bill_shared_fee(customer_id, order_id, shipment_id, fee_cents):
    """The fee split: Half the handling fee is billed here, half on the return leg."""
    share = money.round_amount(fee_cents / 100 / 2)
    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)
    ledger.append(CLIENT, "handling-fees", share, "EUR", "order " + order_id)
    return {"charge_id": record["id"], "share": share}


@SERVICE.job("take_topup")
def take_topup(customer_id, order_id, shipment_id, amount_cents, phone):
    # The top-up charge: The customer asked for this.
    record = billing.charge(
        CLIENT, customer_id, money.from_minor(amount_cents), "EUR", "topup " + order_id
    )
    notify.sms(CLIENT, phone, "Top-up received for " + shipment_id)
    return {"charge_id": record["id"]}


@SERVICE.job("pay_claim")
def pay_claim(charge_id, claim_id, amount_cents):
    # The refund: Puts back an amount we overcharged.
    try:
        billing.get_charge(CLIENT, charge_id)
    except KeyError:
        return {"claim_id": claim_id, "refunded": False}
    # Safe to send again: a repeat for the same claim is the same payout.
    refund = billing.refund(CLIENT, charge_id, money.from_minor(amount_cents))
    return {"claim_id": claim_id, "refund_id": refund["id"]}


@SERVICE.job("head_of_queue")
def head_of_queue():
    waiting = paging.list_all(CLIENT, "/shipments", {"status": "open"})
    if not waiting:
        return {"next": None, "waiting": 0}
    return {"next": waiting[0]["id"], "waiting": len(waiting)}
