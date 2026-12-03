"""The parts of an answer that are compared, and the identifiers in them.

Identifiers are assigned by each service, so before an answer is compared every identifier in it is replaced by the
name the session gave the resource when it was created (`L3` for the third loan, `X17` for a transaction, ...). An
identifier the session never saw becomes `?<id>`, which matches nothing recorded; every resource a recorded answer
names was captured by its session when it was created. The same function is applied to
the recorded answers and to the answers given, so only the identifiers' meaning is compared, never their values.
"""

from __future__ import annotations

from typing import Any

MISSING = {
    "<missing>": True
}  # stands for a part of an answer that is absent or of the wrong shape

INSTALLMENT_TERMS = (
    "number",
    "fromDate",
    "dueDate",
    "principalDue",
    "interestDue",
    "feeDue",
    "penaltyDue",
)
INSTALLMENT_STATE = (
    "number",
    "principalPaid",
    "interestPaid",
    "feePaid",
    "penaltyPaid",
    "interestWaived",
    "writtenOff",
    "outstanding",
    "complete",
    "completedOn",
)
LOAN_HEADER = (
    "status",
    "principal",
    "interestRate",
    "numberOfRepayments",
    "submittedOn",
    "approvedOn",
    "expectedDisbursementOn",
    "disbursedOn",
    "chargedOffOn",
    "writtenOffOn",
    "closedOn",
    "summary",
)


def named(kind: str, value: Any, names: dict[str, dict[Any, str]]) -> Any:
    if isinstance(value, bool) or not isinstance(value, int):
        return MISSING
    return names.get(kind, {}).get(value, f"?{value}")


def symbolize(shape: str, body: Any, names: dict[str, dict[Any, str]]) -> Any:
    """`body` with the identifiers of a `shape` answer ("loan", "tx", "board", "charge" or "error") replaced."""
    if not isinstance(body, dict):
        return body
    body = dict(body)
    if shape == "loan":
        for key, kind in (("id", "L"), ("clientId", "C"), ("productId", "P")):
            if key in body:
                body[key] = named(kind, body[key], names)
        if isinstance(body.get("transactions"), list):
            body["transactions"] = [
                dict(tx, id=named("X", tx.get("id"), names))
                if isinstance(tx, dict)
                else tx
                for tx in body["transactions"]
            ]
    elif shape == "tx":
        if "id" in body:
            body["id"] = named("X", body["id"], names)
    elif shape == "board":
        if isinstance(body.get("loans"), list):
            body["loans"] = [
                dict(row, loanId=named("L", row.get("loanId"), names))
                if isinstance(row, dict)
                else row
                for row in body["loans"]
            ]
    elif shape == "charge":
        if "id" in body:
            body["id"] = named("Q", body["id"], names)
        if "chargeId" in body:
            body["chargeId"] = named("K", body["chargeId"], names)
    return body


def rows(body: Any, keys: tuple[str, ...]) -> Any:
    schedule = body.get("schedule") if isinstance(body, dict) else None
    if not isinstance(schedule, list):
        return MISSING
    return [
        {key: row.get(key, MISSING) for key in keys}
        if isinstance(row, dict)
        else MISSING
        for row in schedule
    ]


def header(body: Any) -> Any:
    if not isinstance(body, dict):
        return MISSING
    return {key: body.get(key, MISSING) for key in LOAN_HEADER}


def project(view: str, status: int, body: Any) -> Any:
    """The compared part of an answer under one view. Every view includes the status code."""
    if not isinstance(body, dict):
        return [status, MISSING]
    if status >= 300 or view == "error":
        return [status, body.get("errors", MISSING)]
    # a loan read: every installment's number, dates and amounts due
    if view == "terms":
        return [status, rows(body, INSTALLMENT_TERMS)]
    # a loan read: what was paid, waived and written off, the transactions, the header and the summary
    if view == "state":
        return [
            status,
            rows(body, INSTALLMENT_STATE),
            body.get("transactions", MISSING),
            header(body),
        ]
    if view == "delinquency":
        return [status, body.get("delinquency", MISSING)]
    # a loan read as a whole (a gate for what follows on the loan): its terms, its state and its delinquency
    if view == "read":
        return [
            status,
            rows(body, INSTALLMENT_TERMS),
            rows(body, INSTALLMENT_STATE),
            body.get("transactions", MISSING),
            header(body),
            body.get("delinquency", MISSING),
        ]
    if (
        view == "gate"
    ):  # a disbursement's answer: the loan's status, disbursement date and due dates
        return [
            status,
            rows(body, ("number", "dueDate")),
            body.get("status", MISSING),
            body.get("disbursedOn", MISSING),
        ]
    if (
        view == "loan"
    ):  # the answer to a command that returns the loan: its terms and its header
        return [status, rows(body, INSTALLMENT_TERMS), header(body)]
    return [status, body]  # a transaction, a loan charge or the delinquency list, whole
