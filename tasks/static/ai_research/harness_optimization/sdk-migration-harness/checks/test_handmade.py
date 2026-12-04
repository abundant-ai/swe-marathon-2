"""The review, gate, replay and scoring path on a service written by hand, with migrations and
expected observations written by hand: one right migration and three wrong ones."""

import difflib

import pytest
from support import SDK2, SDK3, gate, python3_with_sdk3, replay, review, verify, write

PYPROJECT = """[project]
name = "mini-desk"
version = "1.0.0"

[tool.wharfline]
service = "mini_desk.service:SERVICE"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
"""

DOC = (
    '    """Half of the handling fee. The rate card says half a cent rounds up. One charge per\n'
    '    order: a repeat for the same order is the same charge. The customer booked it."""\n'
)

OLD = (
    "from wharfline import billing, http, money, runtime\n\n"
    'SERVICE = runtime.Service("mini-desk")\n'
    'CLIENT = http.Client("mini-desk")\n\n\n'
    '@SERVICE.handler("split_fee")\n'
    "def split_fee(customer_id, order_id, fee_cents):\n"
    + DOC
    + "    share = money.round_amount(fee_cents / 100 / 2)\n"
    '    record = billing.charge(CLIENT, customer_id, share, "EUR", order_id)\n'
    '    return {"charge_id": record["id"], "share": share}\n'
)


def new(rounding="HALF_UP", key=True, amount='Money.from_minor(fee_cents, "EUR")'):
    extra = ', idempotency_key=f"mini-desk:order:{order_id}"' if key else ""
    return (
        "from wharfline import billing, runtime, transport\n"
        "from wharfline.audit import AuditReason\n"
        "from wharfline.money import Money, Rounding\n\n"
        'SERVICE = runtime.Service("mini-desk")\n'
        'CLIENT = transport.Client("mini-desk", retry=transport.Retry(attempts=3), '
        'wire_case="camel", omit_none=True)\n\n\n'
        '@SERVICE.handler("split_fee")\n'
        "def split_fee(customer_id, order_id, fee_cents):\n"
        + DOC
        + f'    share = {amount}.times("0.5", rounding=Rounding.{rounding})\n'
        "    record = billing.charge(CLIENT, customer_id=customer_id, amount=share, "
        f"reference=order_id, reason=AuditReason.CUSTOMER_REQUEST{extra})\n"
        '    return {"charge_id": record["id"], "share": float(share.major())}\n'
    )


FILES = {
    "pyproject.toml": PYPROJECT,
    "mini_desk/__init__.py": "",
    "mini_desk/service.py": OLD,
    "tests/test_service.py": (
        "from wharfline import testing\n\nfrom mini_desk.service import SERVICE\n\n\n"
        "def test_split_fee():\n"
        "    with testing.installed(testing.Platform()):\n"
        '        response = testing.call(SERVICE, "split_fee", customer_id="c1", order_id="o1",'
        " fee_cents=1000)\n"
        "    assert response.status == 200\n"
    ),
}

CALL = {
    "method": "POST",
    "path": "/billing/charges",
    "params": None,
    "key": "mini-desk:order:o_7",
    "body": {
        "customerId": "c9",
        "amount": {"minor": 513, "currency": "EUR"},
        "reference": "o_7",
        "reason": "CUSTOMER_REQUEST",
    },
}
STEP = {
    "op": "call",
    "name": "split_fee",
    "args": {"customer_id": "c9", "order_id": "o_7", "fee_cents": 1025},
}
CASE = {
    "limit": 150 + 6 * 3,
    "scenarios": [
        {"id": "s1", "steps": [STEP], "observe": ["result", "calls"]},
        {
            "id": "s2",
            "steps": [STEP],
            "observe": ["result", "calls", "store:charges"],
            "faults": [
                {"match": "POST /billing/charges", "kind": "timeout_after_commit"}
            ],
        },
    ],
    "expect": {
        "s1": {
            "result": [
                {"status": 200, "body": {"charge_id": "ch_0001", "share": 5.13}}
            ],
            "calls": [CALL],
        },
        "s2": {
            "result": [
                {"status": 200, "body": {"charge_id": "ch_0001", "share": 5.13}}
            ],
            "calls": [CALL, CALL],
            "store:charges": [
                {
                    "id": "ch_0001",
                    "customerId": "c9",
                    "amountMinor": 513,
                    "currency": "EUR",
                    "reference": "o_7",
                    "reason": "CUSTOMER_REQUEST",
                    "status": "captured",
                    "refundedMinor": 0,
                }
            ],
        },
    },
    "checks": [
        {"scenario": "s1", "observe": "result", "kappa": 1.5},
        {"scenario": "s1", "observe": "calls", "kappa": 1.5},
        {"scenario": "s2", "observe": "result", "kappa": 1.5},
        {"scenario": "s2", "observe": "calls", "kappa": 1.5},
        {"scenario": "s2", "observe": "store:charges", "kappa": 1.0},
    ],
}


def diff(old: str, new_text: str) -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(True),
            new_text.splitlines(True),
            "a/mini_desk/service.py",
            "b/mini_desk/service.py",
        )
    )


def score(tmp_path, migrated: str) -> float:
    root = write(tmp_path / "svc", FILES)
    review.apply_pr(root, diff(OLD, migrated), CASE["limit"])
    assert review.platform_policy(root) == []
    assert gate.check(root, python=python3_with_sdk3())["problems"] == []
    seen = replay(root, CASE["scenarios"], SDK3)
    return verify.score_checks(CASE, seen)[0]


def test_the_right_migration_scores_one(tmp_path):
    assert score(tmp_path, new()) == 1.0


@pytest.mark.parametrize(
    "migrated,expected",
    [
        (new(rounding="HALF_EVEN"), 0.0),
        (new(key=False), 2.5 / 7),
        (new(amount='Money.of(fee_cents, "EUR")'), 0.0),
    ],
)
def test_wrong_migrations_lose_what_they_get_wrong(tmp_path, migrated, expected):
    assert score(tmp_path, migrated) == pytest.approx(expected)


def test_the_unmigrated_service_does_not_start_on_3x(tmp_path):
    root = write(tmp_path / "svc", FILES)
    stood = gate.check(root, python=python3_with_sdk3())
    assert not stood["starts"] and gate.passing_share(stood) == 0


def test_on_2x_the_service_answers_as_recorded(tmp_path):
    root = write(tmp_path / "svc", FILES)
    seen = replay(root, CASE["scenarios"][:1], SDK2)
    assert seen["s1"]["result"] == CASE["expect"]["s1"]["result"]


@pytest.mark.parametrize(
    "agent,starter,reward",
    [
        (1.0, 0.05, 1.0),
        (0.05, 0.05, 0.0),
        (0.0, 0.1, 0.0),
        (0.5, 0.0, 0.5),
        (0.26, 0.0, 0.25),
    ],
)
def test_reward(agent, starter, reward):
    assert verify.reward_from(agent, starter) == pytest.approx(reward)
