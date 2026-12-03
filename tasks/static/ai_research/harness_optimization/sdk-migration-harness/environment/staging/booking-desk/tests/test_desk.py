"""Tests for desk."""

from booking_desk.service import SERVICE
from wharfline import testing


def test_where_is():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "where_is", shipment_id="sh_0001")
    assert response.status == 200, response.body


def test_close_shipments():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "close_shipments", shipment_ids=["sh_0001"], note="end of season"
        )
    assert response.status == 200, response.body


def test_refund_claim():
    platform = testing.Platform(
        data={
            "charges": [
                {
                    "id": "ch_0001",
                    "customerId": "cu_0001",
                    "amountMinor": 4000,
                    "currency": "EUR",
                    "status": "captured",
                    "refundedMinor": 0,
                }
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "refund_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status == 200, response.body


def test_lookup_charge():
    platform = testing.Platform(
        data={
            "charges": [
                {
                    "id": "ch_0001",
                    "customerId": "cu_0001",
                    "amountMinor": 4000,
                    "currency": "EUR",
                    "status": "captured",
                    "refundedMinor": 0,
                }
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "lookup_charge", charge_id="ch_0001")
    assert response.status == 200, response.body


def test_record_wallet_topup():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "record_wallet_topup",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            amount_cents=2500,
            phone="+31600000001",
        )
    assert response.status == 200, response.body


def test_cancel_shipment():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "cancel_shipment", shipment_id="sh_0001")
    assert response.status == 200, response.body


def test_oldest_open_shipment():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "oldest_open_shipment")
    assert response.status == 200, response.body


def test_charge_handling_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "charge_handling_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_bill_split_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "bill_split_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body
