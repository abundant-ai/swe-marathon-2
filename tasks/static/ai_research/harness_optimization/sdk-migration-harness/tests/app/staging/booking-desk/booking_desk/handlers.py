"""HTTP handlers of booking-desk; the work is done by the desk."""

from .app import CLIENT, SERVICE
from .desk import Desk

DESK = Desk(CLIENT)


@SERVICE.handler("where_is")
def where_is(**kwargs):
    return DESK.where_is(**kwargs)


@SERVICE.handler("close_shipments")
def close_shipments(**kwargs):
    return DESK.close_shipments(**kwargs)


@SERVICE.handler("refund_claim")
def refund_claim(**kwargs):
    return DESK.refund_claim(**kwargs)


@SERVICE.handler("lookup_charge")
def lookup_charge(**kwargs):
    return DESK.lookup_charge(**kwargs)


@SERVICE.handler("record_wallet_topup")
def record_wallet_topup(**kwargs):
    return DESK.record_wallet_topup(**kwargs)


@SERVICE.handler("cancel_shipment")
def cancel_shipment(**kwargs):
    return DESK.cancel_shipment(**kwargs)


@SERVICE.handler("oldest_open_shipment")
def oldest_open_shipment(**kwargs):
    return DESK.oldest_open_shipment(**kwargs)


@SERVICE.handler("charge_handling_fee")
def charge_handling_fee(**kwargs):
    return DESK.charge_handling_fee(**kwargs)


@SERVICE.handler("bill_split_fee")
def bill_split_fee(**kwargs):
    return DESK.bill_split_fee(**kwargs)
