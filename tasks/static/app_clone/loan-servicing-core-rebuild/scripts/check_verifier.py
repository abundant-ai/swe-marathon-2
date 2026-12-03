"""Development check of the replay logic on a hand-written session, with no reference code involved.

A tiny server written here answers a six-step session whose expected answers are written by hand; the server uses
its own identifiers, so the identifier mapping is exercised. Variants of the server change one thing each, and the
check asserts exactly which units fail. Run from the task directory: python3 scripts/check_verifier.py
"""

from __future__ import annotations

import copy
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from verifier import replay

ROW = {
    "number": 1,
    "fromDate": "2026-01-05",
    "dueDate": "2026-02-05",
    "principalDue": "100.00",
    "interestDue": "1.00",
    "feeDue": "0.00",
    "penaltyDue": "0.00",
    "principalPaid": "0.00",
    "interestPaid": "0.00",
    "feePaid": "0.00",
    "penaltyPaid": "0.00",
    "interestWaived": "0.00",
    "writtenOff": "0.00",
    "outstanding": "101.00",
    "complete": False,
    "completedOn": None,
}
SUMMARY = {
    key: "0.00"
    for key in (
        "principalDisbursed",
        "principalPaid",
        "principalOutstanding",
        "interestCharged",
        "interestPaid",
        "interestWaived",
        "interestOutstanding",
        "feeCharged",
        "feePaid",
        "feeOutstanding",
        "penaltyCharged",
        "penaltyPaid",
        "penaltyOutstanding",
        "writtenOff",
        "totalOutstanding",
        "totalOverdue",
        "payoffAmount",
        "overpaid",
    )
}


def loan(
    loan_id: int, client_id: int, status: str, disbursed: str | None, tx_id: int | None
) -> dict:
    return {
        "id": loan_id,
        "clientId": client_id,
        "productId": 1,
        "status": status,
        "currency": "KES",
        "principal": "100.00",
        "interestRate": "12.0000",
        "numberOfRepayments": 1,
        "submittedOn": "2026-01-05",
        "approvedOn": "2026-01-05",
        "expectedDisbursementOn": "2026-01-05",
        "disbursedOn": disbursed,
        "chargedOffOn": None,
        "writtenOffOn": None,
        "closedOn": None,
        "schedule": [dict(ROW)],
        "transactions": []
        if tx_id is None
        else [
            {
                "id": tx_id,
                "type": "DISBURSEMENT",
                "date": "2026-01-05",
                "amount": "100.00",
                "principalPortion": "100.00",
                "interestPortion": "0.00",
                "feePortion": "0.00",
                "penaltyPortion": "0.00",
                "overpaymentPortion": "0.00",
                "principalOutstandingAfter": "100.00",
                "reversed": False,
            }
        ],
        "summary": dict(SUMMARY),
        "delinquency": {
            "daysOverdue": 0,
            "overdueSince": None,
            "range": None,
            "history": [],
        },
    }


REFUSAL = {"errors": [{"code": "repayment.exceeds.outstanding", "field": "amount"}]}
# the session as the replay reads it: ids 1, 1, 1 in the recorded answers
SESSION = {
    "id": "hand",
    "units": [
        {"theme": t}
        for t in (
            "command",
            "command",
            "nearmiss",
            "schedule",
            "installments",
            "transactions",
            "summary",
            "delinquency",
        )
    ],
    "steps": [
        {
            "method": "POST",
            "path": "/api/tenants",
            "body": {},
            "status": 201,
            "capture": ["T", "id", "T1"],
        },
        {
            "method": "POST",
            "path": "/api/tenants/{T1}/clients",
            "body": {"name": "A"},
            "status": 201,
            "capture": ["C", "id", "C1"],
        },
        {
            "method": "POST",
            "path": "/api/tenants/{T1}/loans",
            "body": {"clientId": {"$": "C1"}},
            "status": 201,
            "capture": ["L", "id", "L1"],
            "shape": "loan",
            "grade": [[0, "loan"]],
            "json": json.loads(
                json.dumps(loan(1, 1, "SUBMITTED", None, None)).replace(
                    '"id": 1, "clientId": 1', '"id": "L1", "clientId": "C1"'
                )
            ),
        },
        {
            "method": "POST",
            "path": "/api/tenants/{T1}/loans/{L1}/disburse",
            "body": {},
            "status": 200,
            "capture": ["X", "disbursement", "X1"],
            "shape": "loan",
            "grade": [[1, "loan"]],
            "gate": True,
            "json": None,
        },
        {
            "method": "POST",
            "path": "/api/tenants/{T1}/loans/{L1}/transactions",
            "body": {"amount": "500"},
            "status": 409,
            "shape": "tx",
            "grade": [[2, "whole"]],
            "requires": [3],
            "json": REFUSAL,
        },
        {
            "method": "GET",
            "path": "/api/tenants/{T1}/loans/{L1}",
            "body": None,
            "status": 200,
            "shape": "loan",
            "grade": [
                [3, "schedule"],
                [4, "installments"],
                [5, "transactions"],
                [6, "summary"],
                [7, "delinquency"],
            ],
            "json": None,
        },
    ],
}
ACTIVE = loan(1, 1, "ACTIVE", "2026-01-05", 1)
ACTIVE_NAMED = dict(
    ACTIVE,
    id="L1",
    clientId="C1",
    transactions=[dict(ACTIVE["transactions"][0], id="X1")],
)
SESSION["steps"][3]["json"] = ACTIVE_NAMED
SESSION["steps"][5]["json"] = ACTIVE_NAMED


def serve(variant: str) -> ThreadingHTTPServer:
    """A server answering the session with its own identifiers (tenant "x9", client 77, loan 501, transaction 9001),
    changed as `variant` says."""
    active = loan(501, 77, "ACTIVE", "2026-01-05", 9001)
    if variant == "due-date":
        active["schedule"][0]["dueDate"] = "2026-02-06"
    if variant == "interest":
        active["schedule"][0]["interestDue"] = "1.01"
    refusal = copy.deepcopy(REFUSAL)
    if variant == "code":
        refusal["errors"][0]["code"] = "loan.status.invalid"
    answers = {
        ("POST", "/api/tenants"): (201, {"id": "x9"}),
        ("POST", "/api/tenants/x9/clients"): (201, {"id": 77, "name": "A"}),
        ("POST", "/api/tenants/x9/loans"): (
            201,
            loan(501, 77, "SUBMITTED", None, None),
        ),
        ("POST", "/api/tenants/x9/loans/501/disburse"): (200, active),
        ("POST", "/api/tenants/x9/loans/501/transactions"): (409, refusal),
        ("GET", "/api/tenants/x9/loans/501"): (200, active),
        ("GET", "/api/health"): (200, {"status": "ok"}),
    }

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:
            return

        def any(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status, value = answers.get(
                (self.command, self.path), (404, {"errors": []})
            )
            data = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = any

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Running:
    def __init__(self, port: int):
        self.port, self.generation, self.halted = port, 1, None

    def current(self):
        return self.generation, self.port

    def recover(self, seen):
        return False


def play(variant: str) -> list[bool]:
    server = serve(variant)
    clock = replay.Clock(60)
    try:
        return replay.attempt(
            Running(server.server_address[1]), copy.deepcopy(SESSION), clock
        )["units"]
    finally:
        clock.stop()
        server.shutdown()


def main() -> None:
    assert play("exact") == [True] * 8
    # a wrong error code costs only the near-miss unit
    assert play("code") == [True, True, False, True, True, True, True, True]
    # a wrong due date fails the disbursement's gate, so the right refusal earns nothing, and the schedule differs
    assert play("due-date") == [True, False, False, False, True, True, True, True]
    # one cent of interest costs the disbursement answer and the schedule read, nothing else
    assert play("interest") == [True, False, True, False, True, True, True, True]
    themes = [
        [
            "command",
            "command",
            "nearmiss",
            "schedule",
            "installments",
            "transactions",
            "summary",
            "delinquency",
        ]
    ]
    result = {
        "matched": False,
        "reason": None,
        "units": [True, False, False, True, True, True, True, True],
    }
    metrics = replay.tally(
        {
            "notes": [],
            "by_theme": {t: {"total": themes[0].count(t)} for t in themes[0]},
        },
        themes,
        [result],
        0.0,
    )
    # command 1 of 2 (0.10 / 2), near-miss 0 of 1, every read theme whole: 0.05 + 0.08 + 0.08 + 0.10 + 0.07 + 0.07
    assert abs(metrics["reward"] - 0.45) < 1e-9, metrics["reward"]
    print("replay logic: every hand-written case behaves as expected")


if __name__ == "__main__":
    main()
