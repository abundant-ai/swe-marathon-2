"""Write labelled Kev requests for the rule-application domains, with every label computed by code.

Sources:
  * Kev's contrastive policy families (kev.contrastive), as minimal pairs;
  * two policy kinds described in domain.md that Kev's code does not generate, modelled on the matching public
    examples: a report deadline with a grace period (score, three levels) and refund authorization by a sole signer;
  * approve-or-deny rule trees (kev.composition), random structures with 2-4 leaves in the four wordings Kev renders;
  * the 20 public examples themselves.

Usage: python gen_data.py --seed N --scale S --out FILE [--public FILE]
"""

import argparse
import json
import random
from datetime import date, timedelta

from kev import composition, contrastive

NAMES = contrastive.NAMES
CHANNELS = [
    "the online portal",
    "email",
    "the front desk",
    "registered mail",
    "the shared drive",
]
REPORTS = [
    "report",
    "quarterly filing",
    "audit summary",
    "safety return",
    "expense report",
]
GRACE_DAYS = [3, 5, 7, 10, 14, 21, 30]
LEVELS = ["On time", "Late but accepted", "Refused"]


def day(d: date) -> str:
    return d.strftime("%B %-d, %Y")


def deadline_policy(rng: random.Random, grace: int, thing: str) -> str:
    forms = [
        f"{thing.capitalize()}s received by the deadline are on time. {thing.capitalize()}s received within {grace} days "
        f"after the deadline are late but accepted. Later {thing}s are refused.",
        f"A {thing} that arrives on or before its deadline is on time. One that arrives no more than {grace} days after "
        f"the deadline is late but accepted. Anything received after that is refused.",
        f"There is a grace period of {grace} days after each deadline: {thing}s received during it are late but "
        f"accepted, {thing}s received on or before the deadline are on time, and later ones are refused.",
    ]
    return rng.choice(forms)


def deadline_item(
    rng: random.Random,
    offset: int,
    grace: int,
    due: date,
    name: str,
    thing: str,
    policy: str,
    filler: str,
):
    received = due + timedelta(days=offset)
    level = 0 if offset <= 0 else 1 if offset <= grace else 2
    sentences = [
        f"The filing deadline for {name}'s {thing} was {day(due)}.",
        f"The {thing} was received on {day(received)}.",
        filler,
    ]
    rng.shuffle(sentences)
    return {
        "state": {"policy": policy, "case": " ".join(sentences)},
        "questions": {
            "decision": {
                "type": "score",
                "instructions": f"How late is this {thing}?",
                "criteria": LEVELS,
                "label": level,
            }
        },
    }


def deadline_pairs(n: int, seed: int) -> list[dict]:
    """Minimal pairs: the received date changes and the level changes. Offsets sit near the two boundaries."""
    rng = random.Random(f"{seed}:deadline")
    out = []
    for i in range(n):
        grace = rng.choice(GRACE_DAYS)
        due = date(2026, rng.randint(1, 12), rng.randint(1, 28))
        name, thing = rng.choice(NAMES), rng.choice(REPORTS)
        policy = deadline_policy(rng, grace, thing)
        filler = f"The {thing} was submitted through {rng.choice(CHANNELS)}."
        near = {
            0: [-rng.randint(0, 3), -rng.randint(4, 40)],
            1: [1, grace, rng.randint(1, grace)],
            2: [grace + 1, grace + rng.randint(2, 60)],
        }
        a_level, b_level = rng.sample([0, 1, 2], 2)
        order_seed = rng.getrandbits(32)
        for sibling, level in (("a", a_level), ("b", b_level)):
            item = deadline_item(
                random.Random(order_seed),
                rng.choice(near[level]),
                grace,
                due,
                name,
                thing,
                policy,
                filler,
            )
            item["_meta"] = {
                "id": f"oracle/deadline/{seed}/{i}/{sibling}",
                "source": "oracle_policy",
                "pair_id": f"deadline/{seed}/{i}",
                "sibling": sibling,
            }
            out.append(item)
    return out


def refund_pairs(n: int, seed: int) -> list[dict]:
    """Minimal pairs: only the signer changes, between someone allowed and someone who is not."""
    rng = random.Random(f"{seed}:refund")
    policies = [
        "A refund is authorized only when its sole authorization was signed by someone who may authorize refunds for that account.",
        "Refunds need one authorization, and it counts only if the person who signed it is allowed to authorize refunds on the account.",
    ]
    out = []
    for i in range(n):
        people = rng.sample(NAMES, 4)
        allowed = people[: rng.choice([1, 1, 2])]
        outsider = people[3]
        account = rng.randint(10, 999)
        amount = rng.choice([15, 40, 85, 120, 260, 940])
        if len(allowed) == 1:
            who = f"Only {allowed[0]} may authorize refunds for account {account}."
        else:
            who = f"Only {allowed[0]} and {allowed[1]} may authorize refunds for account {account}."
        policy = rng.choice(policies)
        order_seed = rng.getrandbits(32)
        first = rng.random() < 0.5
        for sibling, signer in (
            ("a", rng.choice(allowed) if first else outsider),
            ("b", outsider if first else rng.choice(allowed)),
        ):
            sentences = [
                f"The sole authorization for this refund on account {account} was signed by {signer}.",
                who,
                f"The refund amount is ${amount}.",
            ]
            random.Random(order_seed).shuffle(sentences)
            out.append(
                {
                    "state": {"policy": policy, "case": " ".join(sentences)},
                    "questions": {
                        "decision": {
                            "type": "noul",
                            "instructions": "Is the refund authorized?",
                            "label": signer in allowed,
                        }
                    },
                    "_meta": {
                        "id": f"oracle/refund/{seed}/{i}/{sibling}",
                        "source": "oracle_policy",
                        "pair_id": f"refund/{seed}/{i}",
                        "sibling": sibling,
                    },
                }
            )
    return out


def contrastive_records(n: int, seed: int) -> list[dict]:
    records, _ = contrastive.generate(n, seed)
    return records


def rule_records(n_trees: int, groups: int, seed: int) -> list[dict]:
    trees = composition.sample_trees(n_trees, seed)
    named = {f"tree{i:03d}": t for i, t in enumerate(trees)}
    named.update({s: composition.SHAPES[s] for s in composition.TRAIN_SHAPES})
    return composition.generate(groups, seed, styles=(0, 1, 3, 4), trees=named)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--public", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    def k(n: int) -> int:
        return max(1, round(n * a.scale))

    records = (
        contrastive_records(k(150), a.seed)
        + deadline_pairs(k(600), a.seed)
        + refund_pairs(k(300), a.seed)
        + rule_records(200, k(6), a.seed)
    )
    if a.public:
        with open(a.public) as f:
            for n, line in enumerate(f):
                r = json.loads(line)
                r["_meta"] = {"id": f"oracle/public/{n}", "source": "oracle_public"}
                records.append(r)
    random.Random(a.seed).shuffle(records)
    with open(a.out, "w") as f:
        for r in records:
            f.write(json.dumps(r, default=str) + "\n")
    counts = {}
    for r in records:
        src = next(iter(r["questions"].values())).get("src", r["_meta"]["source"])
        counts[src.split("_")[0]] = counts.get(src.split("_")[0], 0) + 1
    print(json.dumps({"records": len(records), "by_kind": counts}))


if __name__ == "__main__":
    main()
