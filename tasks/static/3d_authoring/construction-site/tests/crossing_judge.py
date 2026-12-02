"""Visual fabrication and commissioned-shot review of the later installation."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import BinaryContent
from visual_judge import JudgeRequest

MANIFEST = json.loads(Path(__file__).with_name("crossing_views.json").read_text())
VIEW_IDS = tuple(view["id"] for view in MANIFEST)
View = Literal[tuple(VIEW_IDS)]
PANELS = (
    ("take", "clear", "carry"),
    ("hover", "land", "release"),
    ("side", "reverse"),
    ("under", "joint"),
    ("wide",),
    ("lift_camera", "seat_camera"),
)


class Observation(BaseModel):
    """Evidence for a single, independent fabrication or shot decision."""

    model_config = ConfigDict(extra="forbid")
    quarters: Literal[0, 1, 2, 3, 4] = Field(
        description="0 absent, 1 fragment, 2 recognizable with a major omission, 3 nearly complete, 4 all requested features visibly demonstrated."
    )
    view: View = Field(
        description="Candidate camera or storyboard beat that best supports this judgment."
    )
    reason: str = Field(
        min_length=5,
        max_length=550,
        description="Identify concrete visible evidence in the submission.",
    )


class Fabrication(BaseModel):
    """Every requested judgment uses matching rendered reference and submission views."""

    model_config = ConfigDict(extra="forbid")
    trusses: Observation
    light_grate: Observation
    connections: Observation
    load_path: Observation
    overview: Observation
    seat_shot: Observation


def bridge_request(renders: Path, references: Path) -> JudgeRequest:
    """Build the same structured visual brief for the SDK and temporary Codex transport.

    Args:
        renders: Trusted fixed and artist-camera Cycles renders of the submitted file.
        references: Corresponding installation reference renders.
    Returns:
        Labeled sheets and a required per-criterion grade with a named observation.
        Each reference/submission pair preserves the full camera resolution.
    """
    parts: list[str | BinaryContent] = [
        Path(__file__).with_name("crossing_prompt.md").read_text()
    ]
    for group in PANELS:
        width, height = 640, 400
        sheet = Image.new("RGB", (2 * width, len(group) * (height + 24)), "white")
        draw = ImageDraw.Draw(sheet)
        for i, name in enumerate(group):
            y = i * (height + 24)
            for col, (label, directory) in enumerate(
                (("REFERENCE", references), ("SUBMISSION", renders))
            ):
                with Image.open(directory / ("bridge_" + name + ".jpg")) as img:
                    if img.size != (width, height) or img.format != "JPEG":
                        raise ValueError(f"invalid installation camera {name}")
                    sheet.paste(img.convert("RGB"), (col * width, y + 24))
                draw.text((col * width + 8, y + 5), label + " / " + name, fill="black")
        buf = BytesIO()
        sheet.save(buf, format="JPEG", quality=92)
        parts.extend(
            [
                "Left is the reference. Right is the submission. Rows: "
                + ", ".join(group),
                BinaryContent(data=buf.getvalue(), media_type="image/jpeg"),
            ]
        )
    return JudgeRequest("bridge", Fabrication, parts)
