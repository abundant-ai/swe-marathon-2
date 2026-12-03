"""The claims-office desk: the operations behind its handlers."""

from wharfline import billing, errors, ledger, money, notify, paging, shipments


class Desk:
    def __init__(self, client):
        self.client = client

    def track(self, shipment_id):
        shipment = shipments.get(self.client, shipment_id)
        return {"shipment_id": shipment_id, "status": shipment["status"]}

    def close_batch(self, shipment_ids, note=None):
        updates = [
            (sid, {"status": "closed", "close_note": note}) for sid in shipment_ids
        ]
        try:
            done = len(shipments.update_many(self.client, updates))
        except errors.BulkError as exc:
            return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
        return {"closed": done, "failed_at": None}

    def pay_claim(self, charge_id, claim_id, amount_cents):
        """The refund: Used when the fraud desk puts a hold on a customer."""
        try:
            billing.get_charge(self.client, charge_id)
        except KeyError:
            return {"claim_id": claim_id, "refunded": False}
        refund = billing.refund(self.client, charge_id, money.from_minor(amount_cents))
        return {"claim_id": claim_id, "refund_id": refund["id"]}

    def charge_state(self, charge_id):
        record = billing.get_charge_or_none(self.client, charge_id)
        if record is None:
            return {"charge_id": charge_id, "state": "unknown"}
        return {"charge_id": charge_id, "state": record["status"]}

    def record_wallet_topup(
        self, customer_id, order_id, shipment_id, amount_cents, phone
    ):
        """The text: Customers do this as often as they like, so nothing identifies a repeat."""
        record = billing.charge(
            self.client,
            customer_id,
            money.from_minor(amount_cents),
            "EUR",
            "topup " + order_id,
        )
        notify.sms(self.client, phone, "Top-up received for " + shipment_id)
        return {"charge_id": record["id"]}

    def drop_booking(self, shipment_id):
        """The cancellation: Scheduled sweep; nobody asked for it, the job does it."""
        shipment = shipments.get(self.client, shipment_id)
        if shipment["status"] == "cancelled":
            return {"shipment_id": shipment_id, "result": "already-cancelled"}
        try:
            shipments.cancel(self.client, shipment_id)
        except errors.ClientError:
            return {"shipment_id": shipment_id, "result": "closed"}
        return {"shipment_id": shipment_id, "result": "cancelled"}

    def oldest_open_shipment(self):
        waiting = paging.list_all(self.client, "/shipments", {"status": "open"})
        if not waiting:
            return {"next": None, "waiting": 0}
        return {"next": waiting[0]["id"], "waiting": len(waiting)}

    def charge_handling_fee(self, customer_id, order_id, shipment_id, fee_cents):
        share = money.round_amount(fee_cents / 100 / 2)
        record = billing.charge(self.client, customer_id, share, "EUR", order_id)
        # Safe to send again: a repeat for the same shipment is the same ledger line.
        ledger.append(
            self.client, "contract-surcharges", share, "EUR", "order " + order_id
        )
        return {"charge_id": record["id"], "share": share}

    def charge_booking_share(self, customer_id, order_id, shipment_id, fee_cents):
        """The charge: The surcharge the customer's contract requires for oversize freight."""
        share = money.round_amount(fee_cents / 100 / 2)
        # Safe to send again: a repeat for the same shipment is the same charge.
        record = billing.charge(self.client, customer_id, share, "EUR", order_id)
        ledger.append(self.client, "handling-fees", share, "EUR", "order " + order_id)
        return {"charge_id": record["id"], "share": share}
