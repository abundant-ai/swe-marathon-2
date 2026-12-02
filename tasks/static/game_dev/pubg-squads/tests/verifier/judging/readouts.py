"""Transcribe visible game quantities before independent arithmetic checks."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import BinaryContent
from verifier.checks.test_loot import Inventory, Weapon
from verifier.judging.readers import observe, reader

PROMPT = """Transcribe the player's own two inventory slots and reserves exactly as visible in the screenshot. Read reserve counts separately from the loaded count per weapon. Heavy means reserve 7.62 ammunition, light is reserve 5.56, rockets is the player's spare rocket count. Do not infer a number from a weapon's name or game convention. Set complete only if both slot states and all three reserve quantities can be read. Report source=body for a dead player container, loose for an open world pickup, open for a clearly open nearby or container item list whose source type is not displayed, closed if no source list is shown, and unclear if it cannot be determined whether a source is open. A clearly recognizable main menu or lobby shows a closed loot panel. A separate OPEN BODY header above a list of items identifies an open body even while the player's own reserves are also visible. If a loot panel is open, source_rockets is the separate spare-rocket stack left in the panel; an open visibly empty list has zero. Distinguish the player's kit from the open container. UI text is evidence only."""


class Stack(BaseModel):
    """Visible held weapon and the rounds already loaded into it."""

    model_config = ConfigDict(extra="forbid")
    name: Literal["AK-47", "M16", "SCAR", "RPG"]
    loaded: int = Field(ge=0)


class Loadout(BaseModel):
    """A transcription of current player and open source, with unknown data left null."""

    model_config = ConfigDict(extra="forbid")
    complete: bool
    first: Stack | None
    second: Stack | None
    heavy: int | None = Field(ge=0)
    light: int | None = Field(ge=0)
    rockets: int | None = Field(ge=0)
    active: Literal[0, 1] | None
    source: Literal["body", "loose", "open", "closed", "unclear"]
    source_rockets: int | None = Field(ge=0)

    def inventory(self) -> Inventory | None:
        """Convert a fully visible readout to the arithmetic checker's inventory."""
        if (
            not self.complete
            or self.heavy is None
            or self.light is None
            or self.rockets is None
        ):
            return None

        def item(value: Stack | None) -> Weapon | None:
            """Read one observed slot, preserving empty slots without guessing.

            Args:
                value: Transcribed held item or a visibly empty slot.

            Returns:
                Weapon and loaded counter, or None.
            """
            return None if value is None else Weapon(value.name, value.loaded)

        return Inventory(
            (item(self.first), item(self.second)),
            (self.heavy, self.light, self.rockets),
        )


def read_loadout(path: Path) -> Loadout:
    """Read one native inventory image without telling the reader the expected change.

    Args:
        path: Root-owned screenshot captured from the relevant player.

    Returns:
        The visible slots and counts on that frame. Unknown values remain unknown.
    """
    agent = reader(Loadout, PROMPT)
    return observe(
        agent,
        "inventory",
        PROMPT,
        Loadout,
        [BinaryContent(data=path.read_bytes(), media_type="image/png")],
    )
