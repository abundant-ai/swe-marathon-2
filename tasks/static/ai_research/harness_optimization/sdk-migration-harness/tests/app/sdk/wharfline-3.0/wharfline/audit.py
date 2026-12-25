"""Audit reasons. Every state-changing billing, ledger and shipment call names one.

CUSTOMER_REQUEST    the customer asked for it (a booking, a cancellation, a refund they claimed)
DAMAGE_CLAIM        compensation for goods damaged or lost in our care
BILLING_CORRECTION  putting right an amount we charged or booked wrongly
FRAUD_HOLD          stopping or reversing activity flagged by risk
CONTRACT_TERMS      an amount or action a customer contract or tariff requires
SYSTEM_RECONCILE    housekeeping by a scheduled job: sweeps, expiries, reconciliations
"""

from __future__ import annotations


class AuditReason:
    CUSTOMER_REQUEST = "CUSTOMER_REQUEST"
    DAMAGE_CLAIM = "DAMAGE_CLAIM"
    BILLING_CORRECTION = "BILLING_CORRECTION"
    FRAUD_HOLD = "FRAUD_HOLD"
    CONTRACT_TERMS = "CONTRACT_TERMS"
    SYSTEM_RECONCILE = "SYSTEM_RECONCILE"


REASONS = (
    AuditReason.CUSTOMER_REQUEST,
    AuditReason.DAMAGE_CLAIM,
    AuditReason.BILLING_CORRECTION,
    AuditReason.FRAUD_HOLD,
    AuditReason.CONTRACT_TERMS,
    AuditReason.SYSTEM_RECONCILE,
)


def check(reason: str) -> str:
    if reason not in REASONS:
        raise ValueError(f"unknown audit reason {reason!r}")
    return reason
