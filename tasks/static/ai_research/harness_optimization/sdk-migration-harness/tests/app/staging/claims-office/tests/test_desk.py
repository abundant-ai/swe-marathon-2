"""Tests for desk."""

from claims_office.service import SERVICE
from wharfline import testing


def test_track():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "track", shipment_id="sh_0001")
    assert response.status == 200, response.body


def test_close_batch():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE, "close_batch", shipment_ids=["sh_0001"], note="end of season"
        )
    assert response.status == 200, response.body


def test_pay_claim():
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
            "pay_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status == 200, response.body


def test_pay_claim_key_timeout_reaches_caller():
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
        },
        faults=[
            {"match": "POST /billing/refunds", "kind": "timeout_after_commit", "nth": 1}
        ],
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "pay_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status != 200, response.body


def test_charge_state():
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
        response = testing.call(SERVICE, "charge_state", charge_id="ch_0001")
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


def test_drop_booking():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.call(SERVICE, "drop_booking", shipment_id="sh_0001")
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


def test_charge_handling_fee_charge_timeout_reaches_caller():
    platform = testing.Platform(
        data={},
        faults=[
            {"match": "POST /billing/charges", "kind": "timeout_after_commit", "nth": 1}
        ],
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "charge_handling_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status != 200, response.body


def test_charge_handling_fee_odd_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "charge_handling_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1025,
        )
    assert response.status == 200, response.body
    assert response.body["share"] == 5.13


def test_charge_booking_share():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "charge_booking_share",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_charge_booking_share_book_timeout_reaches_caller():
    platform = testing.Platform(
        data={},
        faults=[
            {"match": "POST /ledger/entries", "kind": "timeout_after_commit", "nth": 1}
        ],
    )
    with testing.installed(platform):
        response = testing.call(
            SERVICE,
            "charge_booking_share",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status != 200, response.body
