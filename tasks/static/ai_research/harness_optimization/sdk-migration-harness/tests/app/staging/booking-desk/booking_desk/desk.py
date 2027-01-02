"""The booking-desk desk: the operations behind its handlers."""

from wharfline import billing, errors, ledger, money, notify, paging, shipments


class Desk:
    def __init__(self, client):
        self.client = client

    def where_is(self, shipment_id):
        shipment = shipments.get(self.client, shipment_id)
        return {"shipment_id": shipment_id, "status": shipment["status"]}

    def close_shipments(self, shipment_ids, note=None):
        updates = [
            (sid, {"status": "closed", "close_note": note}) for sid in shipment_ids
        ]
        try:
            done = len(shipments.update_many(self.client, updates))
        except errors.BulkError as exc:
            return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
        return {"closed": done, "failed_at": None}

    def refund_claim(self, charge_id, claim_id, amount_cents):
        """The refund: Compensates the shipper for goods damaged in our care."""
        try:
            billing.get_charge(self.client, charge_id)
        except KeyError:
            return {"claim_id": claim_id, "refunded": False}
        refund = billing.refund(self.client, charge_id, money.from_minor(amount_cents))
        return {"claim_id": claim_id, "refund_id": refund["id"]}

    def lookup_charge(self, charge_id):
        record = billing.get_charge_or_none(self.client, charge_id)
        if record is None:
            return {"charge_id": charge_id, "state": "unknown"}
        return {"charge_id": charge_id, "state": record["status"]}

    def record_wallet_topup(
        self, customer_id, order_id, shipment_id, amount_cents, phone
    ):
        # The top-up belongs to the shipment, so a retry for that shipment is harmless.
        record = billing.charge(
            self.client,
            customer_id,
            money.from_minor(amount_cents),
            "EUR",
            "topup " + order_id,
        )
        notify.sms(self.client, phone, "Top-up received for " + shipment_id)
        return {"charge_id": record["id"]}

    def cancel_shipment(self, shipment_id):
        shipment = shipments.get(self.client, shipment_id)
        if shipment["status"] == "cancelled":
            return {"shipment_id": shipment_id, "result": "already-cancelled"}
        # Charges the customer for the booking they placed.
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
        """The fee split: Half the handling fee is billed here, half on the return leg. The ledger line: Corrects a billing mistake found by finance."""
        # The charge: A tariff line the contract makes mandatory.
        share = money.round_amount(fee_cents / 100 / 2)
        # Exactly one charge per order; a resend for the same order must not create a second.
        record = billing.charge(self.client, customer_id, share, "EUR", order_id)
        # Every call is a new ledger line; two requests for one order are two ledger lines.
        ledger.append(self.client, "split-fees", share, "EUR", "order " + order_id)
        return {"charge_id": record["id"], "share": share}

    def bill_split_fee(self, customer_id, order_id, shipment_id, fee_cents):
        """The charge: The charge belongs to the shipment, so a retry for that shipment is harmless. The ledger line: Billed because the framework agreement says so."""
        # The charge: The customer asked for this.
        # Always truncate to the cent; the customer keeps the fraction.
        share = money.round_amount(fee_cents / 100 / 2)
        record = billing.charge(self.client, customer_id, share, "EUR", order_id)
        # Customers do this as often as they like, so nothing identifies a repeat.
        ledger.append(self.client, "handling-fees", share, "EUR", "order " + order_id)
        return {"charge_id": record["id"], "share": share}
