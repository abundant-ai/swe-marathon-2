"""Tests for batch."""

from wallet_runs.service import SERVICE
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
        response = testing.run_job(SERVICE, "track", shipment_id="sh_0001")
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
        response = testing.run_job(
            SERVICE, "close_batch", shipment_ids=["sh_0001"], note="end of season"
        )
    assert response.status == 200, response.body


def test_split_handling_charge():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.run_job(
            SERVICE,
            "split_handling_charge",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_bill_split_fee():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.run_job(
            SERVICE,
            "bill_split_fee",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            fee_cents=1200,
        )
    assert response.status == 200, response.body


def test_credit_topup():
    platform = testing.Platform(data={})
    with testing.installed(platform):
        response = testing.run_job(
            SERVICE,
            "credit_topup",
            customer_id="cu_0001",
            order_id="o_1001",
            shipment_id="sh_2001",
            amount_cents=2500,
            phone="+31600000001",
        )
    assert response.status == 200, response.body


def test_settle_claim():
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
        response = testing.run_job(
            SERVICE,
            "settle_claim",
            charge_id="ch_0001",
            claim_id="cl_0001",
            amount_cents=500,
        )
    assert response.status == 200, response.body


def test_head_of_queue():
    platform = testing.Platform(
        data={
            "shipments": [
                {"id": "sh_0001", "status": "open", "createdAt": "2026-03-01T08:00:00Z"}
            ]
        }
    )
    with testing.installed(platform):
        response = testing.run_job(SERVICE, "head_of_queue")
    assert response.status == 200, response.body
