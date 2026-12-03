"""Tests for consumers."""

from linehaul_events.service import SERVICE
from wharfline import testing


def test_on_delivered():
    platform = testing.Platform(
        data={
            "shipments": [
                {
                    "id": "sh_0001",
                    "status": "in_transit",
                    "createdAt": "2026-03-01T08:00:00Z",
                }
            ]
        }
    )
    with testing.installed(platform):
        outcomes = testing.deliver(
            SERVICE,
            "shipments.delivered",
            {
                "id": "ev_9001",
                "type": "shipments.delivered",
                "key": "sh_0001",
                "data": {"shipmentId": "sh_0001", "feeCents": 300},
            },
        )
    assert outcomes[-1].status == 200, outcomes[-1].body


def test_delivery_seen():
    platform = testing.Platform(
        data={
            "shipments": [
                {
                    "id": "sh_0001",
                    "status": "in_transit",
                    "createdAt": "2026-03-01T08:00:00Z",
                }
            ]
        }
    )
    with testing.installed(platform):
        outcomes = testing.deliver(
            SERVICE,
            "proofs.signed",
            {
                "id": "ev_9001",
                "type": "proofs.signed",
                "key": "sh_0001",
                "data": {"shipmentId": "sh_0001", "feeCents": 300},
            },
        )
    assert outcomes[-1].status == 200, outcomes[-1].body


def test_count_delivery():
    platform = testing.Platform(
        data={
            "shipments": [
                {
                    "id": "sh_0001",
                    "status": "in_transit",
                    "createdAt": "2026-03-01T08:00:00Z",
                }
            ]
        }
    )
    with testing.installed(platform):
        outcomes = testing.deliver(
            SERVICE,
            "linehaul.arrived",
            {
                "id": "ev_9001",
                "type": "linehaul.arrived",
                "key": "sh_0001",
                "data": {"shipmentId": "sh_0001", "feeCents": 300},
            },
        )
    assert outcomes[-1].status == 200, outcomes[-1].body
