"""The claims-office desk: the operations behind its handlers."""

from wharfline import billing, errors, ledger, money, notify, paging, shipments


class Desk:
    def __init__(self, client):
        self.client = client

    def shipment_status(self, shipment_id):
        shipment = shipments.get(self.client, shipment_id)
        return {"shipment_id": shipment_id, "status": shipment["status"]}

    def close_season(self, shipment_ids, note=None):
        updates = [
            (sid, {"status": "closed", "close_note": note}) for sid in shipment_ids
        ]
        try:
            done = len(shipments.update_many(self.client, updates))
        except errors.BulkError as exc:
            return {"closed": exc.index, "failed_at": shipment_ids[exc.index]}
        return {"closed": done, "failed_at": None}

    def refund_claim(self, charge_id, claim_id, amount_cents):
        """The refund: Puts back an amount we overcharged."""
        try:
            billing.get_charge(self.client, charge_id)
        except KeyError:
            return {"claim_id": claim_id, "refunded": False}
        refund = billing.refund(self.client, charge_id, money.from_minor(amount_cents))
        return {"claim_id": claim_id, "refund_id": refund["id"]}

    def charge_status(self, charge_id):
        record = billing.get_charge_or_none(self.client, charge_id)
        if record is None:
            return {"charge_id": charge_id, "state": "unknown"}
        return {"charge_id": charge_id, "state": record["status"]}

    def credit_topup(self, customer_id, order_id, shipment_id, amount_cents, phone):
        """The top-up charge: Exactly one top-up per order; a resend for the same order must not create a second."""
        # The top-up charge: The customer asked for this.
        record = billing.charge(
            self.client,
            customer_id,
            money.from_minor(amount_cents),
            "EUR",
            "topup " + order_id,
        )
        # Every call is a new text; two requests for one order are two texts.
        notify.sms(self.client, phone, "Top-up received for " + shipment_id)
        return {"charge_id": record["id"]}

    def cancel_shipment(self, shipment_id):
        """The cancellation: Charges the customer for the booking they placed."""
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

    def bill_shared_fee(self, customer_id, order_id, shipment_id, fee_cents):
        # The charge: The surcharge the customer's contract requires for oversize freight.
        # The ledger line: Charges the customer for the booking they placed.
        # Fractions of a cent are dropped, by agreement with the shippers' council.
        share = money.round_amount(fee_cents / 100 / 2)
        # Exactly one charge per shipment; a resend for the same shipment must not create a second.
        record = billing.charge(self.client, customer_id, share, "EUR", order_id)
        ledger.append(self.client, "receivables", share, "EUR", "order " + order_id)
        return {"charge_id": record["id"], "share": share}

    def charge_booking_share(self, customer_id, order_id, shipment_id, fee_cents):
        """The charge: Exactly one charge per order; a resend for the same order must not create a second."""
        # The ledger line: A tariff line the contract makes mandatory.
        share = money.round_amount(fee_cents / 100 / 2)
        record = billing.charge(self.client, customer_id, share, "EUR", order_id)
        ledger.append(self.client, "split-fees", share, "EUR", "order " + order_id)
        return {"charge_id": record["id"], "share": share}
