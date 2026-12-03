"""HTTP handlers of booking-desk; the work is done by the desk."""

from .app import CLIENT, SERVICE
from .desk import Desk

DESK = Desk(CLIENT)


@SERVICE.handler("track")
def track(**kwargs):
    return DESK.track(**kwargs)


@SERVICE.handler("close_batch")
def close_batch(**kwargs):
    return DESK.close_batch(**kwargs)


@SERVICE.handler("pay_claim")
def pay_claim(**kwargs):
    return DESK.pay_claim(**kwargs)


@SERVICE.handler("charge_status")
def charge_status(**kwargs):
    return DESK.charge_status(**kwargs)


@SERVICE.handler("credit_topup")
def credit_topup(**kwargs):
    return DESK.credit_topup(**kwargs)


@SERVICE.handler("cancel_shipment")
def cancel_shipment(**kwargs):
    return DESK.cancel_shipment(**kwargs)


@SERVICE.handler("oldest_open_shipment")
def oldest_open_shipment(**kwargs):
    return DESK.oldest_open_shipment(**kwargs)


@SERVICE.handler("bill_split_fee")
def bill_split_fee(**kwargs):
    return DESK.bill_split_fee(**kwargs)


@SERVICE.handler("charge_handling_fee")
def charge_handling_fee(**kwargs):
    return DESK.charge_handling_fee(**kwargs)
