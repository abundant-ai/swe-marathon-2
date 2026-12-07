"""Write labelled Kev requests for the rule-application domains, with every label computed by code.

Sources:
  * Kev's contrastive policy families (kev.contrastive), as minimal pairs;
  * two policy kinds described in domain.md that Kev's code does not generate, modelled on the matching public
    examples: a report deadline with a grace period (score, three levels) and refund authorization by a permitted signer;
  * approve-or-deny rule trees (kev.composition), random structures with 2-4 leaves in the four wordings Kev renders;
  * paraphrase minimal pairs over sentences that share almost every word, so training on rules does not teach the
    model that any small wording change flips the answer;
  * the 20 public examples themselves.

Usage: python gen_data.py --seed N --scale S --out FILE [--public FILE]
"""

import argparse
import json
import random
import re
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
        (
            f"{thing.capitalize()}s received by the deadline are on time. "
            f"{thing.capitalize()}s received within {grace} days after the deadline "
            f"are late but accepted. Later {thing}s are refused."
        ),
        (
            f"A {thing} that arrives on or before its deadline is on time. One that "
            f"arrives no more than {grace} days after the deadline is late but "
            "accepted. Anything received after that is refused."
        ),
        (
            f"There is a grace period of {grace} days after each deadline: {thing}s "
            f"received during it are late but accepted, {thing}s received on or "
            "before the deadline are on time, and later ones are refused."
        ),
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
        "A refund is authorized only when the approval was signed by someone permitted to approve refunds for that account.",
        "Refunds require approval, and it counts only if the person who signed it is allowed to approve refunds on the account.",
    ]
    out = []
    for i in range(n):
        people = rng.sample(NAMES, 4)
        allowed = people[: rng.choice([1, 1, 2])]
        outsider = people[3]
        account = rng.randint(10, 999)
        amount = rng.choice([15, 40, 85, 120, 260, 940])
        if len(allowed) == 1:
            who = f"Only {allowed[0]} may approve refunds for account {account}."
        else:
            who = f"Only {allowed[0]} and {allowed[1]} may approve refunds for account {account}."
        policy = rng.choice(policies)
        order_seed = rng.getrandbits(32)
        first = rng.random() < 0.5
        for sibling, signer in (
            ("a", rng.choice(allowed) if first else outsider),
            ("b", outsider if first else rng.choice(allowed)),
        ):
            sentences = [
                f"The refund approval for account {account} was signed by {signer}.",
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


PEOPLE = [
    "Marta Ruiz",
    "Henrik Dahl",
    "Amara Osei",
    "Liu Wen",
    "Pieter Brandt",
    "Sofia Marino",
    "Tomasz Nowak",
    "Rania Haddad",
    "Elias Lund",
    "Keiko Mori",
    "Daniel Avila",
    "Ines Carvalho",
    "Oskar Berg",
    "Nadia Petrova",
]
PLACES = [
    "Lyon",
    "Bergen",
    "Accra",
    "Tucson",
    "Gdansk",
    "Porto",
    "Kyoto",
    "Leeds",
    "Adelaide",
    "Tartu",
    "Quito",
    "Graz",
]
GROUPS = [
    "the city orchestra",
    "the rowing club",
    "the regional council",
    "the botanical society",
    "the press union",
    "the national archive",
    "the chess federation",
    "the harbour authority",
    "the film institute",
]
ROLES = ["chair", "director", "treasurer", "captain", "president", "secretary"]
WORKS = [
    "the novel",
    "the opera",
    "the survey",
    "the bridge",
    "the atlas",
    "the mural",
    "the treaty",
]


def _clauses(rng: random.Random) -> tuple[str, list[str], list[str]]:
    """One sentence, rewrites that keep its meaning, and near-copies that change who did what, when or where."""
    a, b = rng.sample(PEOPLE, 2)
    p, q = rng.sample(PLACES, 2)
    g, h = rng.sample(GROUPS, 2)
    role, work = rng.choice(ROLES), rng.choice(WORKS)
    y = rng.randint(1890, 2019)
    z = y + rng.choice([-7, -3, -1, 1, 2, 5, 11])
    kind = rng.randrange(5)
    if kind == 0:
        s = f"{a} succeeded {b} as {role} of {g} in {y}."
        same = [
            f"In {y}, {a} succeeded {b} as {role} of {g}.",
            f"{a} took over from {b} as {role} of {g} in {y}.",
            f"In {y}, {b} was succeeded by {a} as {role} of {g}.",
        ]
        diff = [
            f"{b} succeeded {a} as {role} of {g} in {y}.",
            f"{a} succeeded {b} as {role} of {g} in {z}.",
            f"In {y}, {a} was succeeded by {b} as {role} of {g}.",
        ]
    elif kind == 1:
        s = f"{a} was born in {p} and later moved to {q}, where {a.split()[0]} joined {g}."
        same = [
            f"Born in {p}, {a} later moved to {q} and joined {g} there.",
            f"{a}, who was born in {p}, later moved to {q}, where {a.split()[0]} joined {g}.",
        ]
        diff = [
            f"{a} was born in {q} and later moved to {p}, where {a.split()[0]} joined {g}.",
            f"Born in {p}, {a} later moved to {q} and joined {h} there.",
        ]
    elif kind == 2:
        s = f"{work.capitalize()} was completed by {a} in {y}, two years after {b} began it."
        same = [
            f"{b} began {work} two years before {a} completed it in {y}.",
            f"In {y}, {a} completed {work}, which {b} had begun two years earlier.",
        ]
        diff = [
            f"{work.capitalize()} was completed by {b} in {y}, two years after {a} began it.",
            f"In {z}, {a} completed {work}, which {b} had begun two years earlier.",
        ]
    elif kind == 3:
        s = f"The team from {p} beat the team from {q} in the final held in {y}."
        same = [
            f"In the {y} final, the team from {p} defeated the team from {q}.",
            f"The team from {q} lost the {y} final to the team from {p}.",
        ]
        diff = [
            f"The team from {q} beat the team from {p} in the final held in {y}.",
            f"The team from {p} lost the {y} final to the team from {q}.",
        ]
    else:
        s = f"Before joining {g}, {a} worked for {h} for several years."
        same = [
            f"{a} worked for {h} for several years before joining {g}.",
            f"After several years at {h}, {a} joined {g}.",
        ]
        diff = [
            f"Before joining {h}, {a} worked for {g} for several years.",
            f"After several years at {g}, {a} joined {h}.",
        ]
    return s, same, diff


PARAPHRASE_ASKS = [
    'Does this sentence mean the same thing: "{x}"',
    'Is "{x}" a paraphrase of the sentence?',
    'Do the sentence and "{x}" say the same thing?',
]


def paraphrase_pairs(n: int, seed: int) -> list[dict]:
    """Minimal pairs over sentences that share almost every word: one sibling keeps the meaning, the other swaps a
    role, date, place or group. Labels come from how the second sentence was built."""
    rng = random.Random(f"{seed}:paraphrase")
    crit = {
        "true": "Same meaning, possibly reworded",
        "false": "Different meaning, even if most words match",
    }
    out = []
    for i in range(n):
        s, same, diff = _clauses(rng)
        ask, wrap, keep_crit = (
            rng.choice(PARAPHRASE_ASKS),
            rng.random(),
            rng.random() < 0.5,
        )
        flip = rng.random() < 0.5
        for sibling, (other, label) in (
            ("a", (rng.choice(same), True)),
            ("b", (rng.choice(diff), False)),
        ):
            first, second = (other, s) if flip else (s, other)
            state = (
                first
                if wrap < 0.6
                else {"ticket": {"channel": rng.choice(CHANNELS), "body": first}}
            )
            q = {"type": "noul", "instructions": ask.format(x=second), "label": label}
            if keep_crit:
                q["criteria"] = crit
            out.append(
                {
                    "state": state,
                    "questions": {"paraphrase": q},
                    "_meta": {
                        "id": f"oracle/paraphrase/{seed}/{i}/{sibling}",
                        "source": "oracle_paraphrase",
                        "pair_id": f"paraphrase/{seed}/{i}",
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


def load_public_examples(path: str) -> list[dict]:
    """Load labelled public Kev records from a JSONL file or fenced json blocks in Markdown.

    Called by main when `--public` is supplied (for example `/opt/task/domain.md`)
    so the reference run includes the public examples without requiring a separate
    JSONL file.

    Args:
        path: Path to a `.jsonl` file or a Markdown file containing fenced
            `json` code blocks with one JSON request object per block.

    Returns:
        List of parsed request dictionaries in file order.
    """
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if path.endswith(".md"):
        blocks = re.findall(r"```json\n(.*?)\n```", text, flags=re.DOTALL)
        return [json.loads(block) for block in blocks]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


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
        + paraphrase_pairs(k(1500), a.seed)
        + rule_records(200, k(12), a.seed)
    )
    if a.public:
        for n, r in enumerate(load_public_examples(a.public)):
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
