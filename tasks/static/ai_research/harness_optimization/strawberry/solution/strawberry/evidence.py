"""Build a dated, provenance-preserving index over the ordered visit log."""

from __future__ import annotations

import re
from dataclasses import dataclass

FORWARDED = re.compile(
    r"^(?:(?:someone (?:shared|sent|showed)|a friend (?:sent|showed|shared)|"
    r"i (?:came across|was (?:looking at|reading)|heard part of|read through|watched|"
    r"listened to|found))[^\n]{0,155}?\b(?:exchange|discussion|story|letter|interview|"
    r"conversation|chat|thread|dialogue|transcript|workshop)\b|"
    r"(?:here(?:'s| is) |this is )?(?:a |the )?forwarded (?:chat|conversation|exchange|message)|"
    r"forwarding (?:a |this |an )[^\n]{0,140}(?:exchange|between|from))",
    re.IGNORECASE,
)
RESET = re.compile(
    r"please (?:keep track|remember three things|use the \w+ tools|treat this as)|\bin my [\w &-]{2,50} (?:is|includes|are)\b|"
    r"\b(?:current|earlier|new|old) (?:value|version) (?:is|was)|\buse the same (?:process|handling)|"
    r"^(?:thinking back to|could you remind me how my|this is about my|i have a personal-context update|"
    r"back to (?:me|my|our)|my own |in my (?:own )?case|speaking (?:for myself|personally)|for (?:my own|me personally))",
    re.IGNORECASE,
)


@dataclass(slots=True)
class Card:
    stamp: str
    moment: float
    session: str
    pos: int
    kind: str
    label: str
    text: str
    result: str


def label_for(text: str, result: str) -> str:
    pieces = []
    for pattern in (
        r"\bmy ([^.!?\n:]{1,78}? in my [^.!?\n:]{1,70}?) (?:is|includes|are|include)\b",
        r"(?:this is about my |update about my |update (?:my|on my) )([^.!?\n:]{2,115})",
        r"(?:about my )([a-z_]+(?:\.[a-z_]+)+)",
    ):
        pieces.extend(re.findall(pattern, text, re.IGNORECASE))
    special = re.split(
        r"(?:for future tasks,? please also remember:?|during this session\.|together today\.|for later |also remember that )",
        text,
        flags=re.IGNORECASE,
    )
    if len(special) > 1:
        pieces.extend(part.strip()[:230] for part in special[1:] if part.strip())
    if re.search(r"keep track|remember three things", text, re.IGNORECASE):
        literal_sentences = [
            sentence for sentence in re.split(r"(?<=[.!?])\s+", text) if "`" in sentence
        ]
        pieces = literal_sentences + pieces
    pieces.append(text.replace("\n", " ")[:215])
    words = re.findall(r"`([^`\n]{1,90})`|\b([\w]+_[\w_]+)\b", text)
    literals = list(dict.fromkeys(left or right for left, right in words))
    if literals:
        pieces.append(" ".join(literals)[:360])
    if result and not text:
        pieces.append(result[:230])
    return " | ".join(dict.fromkeys(pieces))


def cards_for(messages, session: str, query: str | None = None) -> list[Card]:
    cards = []
    quoted = False
    dense = (
        sum(
            1
            for msg in messages
            if msg.role == "user" and FORWARDED.match(msg.content.strip())
        )
        >= 3
    )
    user = None
    results = []
    position = 0

    def finish():
        if user is None:
            return
        text = user.content.strip() if user.role == "user" else ""
        if query is not None and text == query.strip() and not results:
            return
        result = "\n".join(results)
        if not text and not result:
            return
        if quoted:
            kind = "quoted" if FORWARDED.match(text) else "unattributed"
        elif re.search(
            r"keep track|for future|for later|going forward|remember (?:that|to)|from now on",
            text,
            re.IGNORECASE,
        ):
            kind = "instruction/update"
        elif re.search(
            r"how my .+changed over time|remind me how", text, re.IGNORECASE
        ):
            kind = "question"
        elif re.search(
            r"\bmy [^.!?\n]{1,90} in my [^.!?\n]{1,75} (?:is|includes|are)\b|\b(?:current|earlier|old|new) (?:value|version) (?:is|was)\b|\bi (?:used to|switched from|no longer)\b|\bthis is about my\b",
            text,
            re.IGNORECASE,
        ):
            kind = "profile"
        elif re.search(
            r"\b\w+_\w+ tools?\b|use (?:the )?\w+_\w+\b", text, re.IGNORECASE
        ):
            kind = "application task"
        elif any(row.startswith("tool:") for row in results) or re.search(
            r"\btools?\b|\bsame (?:process|handling pattern)\b", text, re.IGNORECASE
        ):
            kind = "task"
        else:
            kind = "conversation"
        cards.append(
            Card(
                user.timestamp.isoformat(),
                user.timestamp.timestamp(),
                session,
                position,
                kind,
                label_for(text, result),
                text,
                result,
            )
        )

    for pos, msg in enumerate(messages):
        if msg.role == "user":
            finish()
            user, results, position = msg, [], pos
            if FORWARDED.match(msg.content.strip()):
                quoted = True
            elif not dense or RESET.search(msg.content):
                quoted = False
        else:
            if user is None:
                user, position = msg, pos
            stamp = (
                f"[{msg.timestamp.isoformat()}] "
                if msg.timestamp != user.timestamp
                else ""
            )
            results.append(f"{msg.role}: {stamp}{msg.content}")
    finish()
    return cards
