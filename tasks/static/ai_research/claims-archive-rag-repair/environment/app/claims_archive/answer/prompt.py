"""Prompts for the answering model."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

SYSTEM_PROMPTS = {
    "default": (
        "You are the claims archive assistant at Calder Plant Insurance. Answer the "
        "question using the document excerpts provided. Reply with the answer only, "
        "with no explanation."
    ),
    "brief": "Answer from the excerpts. Output only the answer.",
}


@dataclass(frozen=True)
class Query:
    id: str
    question: str
    answer_type: str
    unit: str | None = None
    choices: tuple[str, ...] = ()

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Query:
        return cls(
            id=str(data["id"]),
            question=str(data["question"]),
            answer_type=str(data.get("answer_type", "string")),
            unit=data.get("unit"),
            choices=tuple(str(c) for c in data.get("choices") or ()),
        )


@dataclass(frozen=True)
class Context:
    doc_id: str
    page: int
    text: str


@dataclass
class Prompt:
    system: str
    text: str
    images: list[Image.Image] = field(default_factory=list)


def format_hint(query: Query) -> str:
    kind = query.answer_type
    if kind == "money":
        return "Give the amount as printed in the document."
    if kind == "quantity":
        return (
            f"Give the number in {query.unit}."
            if query.unit
            else "Give the number with its unit."
        )
    if kind == "count":
        return "Give a whole number."
    if kind == "percent":
        return "Give the percentage."
    if kind == "date":
        return "Give the date."
    if kind == "enum" and query.choices:
        return "Answer with one of: " + ", ".join(query.choices) + "."
    if kind == "boolean":
        return "Answer yes or no."
    if kind == "id":
        return "Give the reference exactly as printed."
    return "Give the text exactly as printed."


def build_prompt(
    query: Query, contexts: Sequence[Context], variant: str = "default"
) -> Prompt:
    try:
        system = SYSTEM_PROMPTS[variant]
    except KeyError:
        raise ValueError(
            f"unknown prompt variant {variant!r}; known: {', '.join(SYSTEM_PROMPTS)}"
        ) from None
    blocks = [
        f"[{i}] Document {c.doc_id}, page {c.page}\n{c.text}"
        for i, c in enumerate(contexts, start=1)
    ]
    text = (
        "Excerpts:\n\n"
        + "\n\n".join(blocks)
        + f"\n\nQuestion: {query.question}\n{format_hint(query)}"
    )
    return Prompt(system=system, text=text)
