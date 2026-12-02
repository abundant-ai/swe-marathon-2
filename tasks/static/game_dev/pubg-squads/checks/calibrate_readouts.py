"""Use independently labelled UI controls to calibrate numerical and roster transcription."""

import json
import sys
from pathlib import Path

import logfire
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.judging.readouts import read_loadout
from verifier.judging.roster import read_roster


def calibrate(root: Path) -> None:
    """Check exact counts and ten full squads on fresh independently drawn control screens.

    Args:
        root: New author-only output directory containing controls and trace identifiers.
    """
    root.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.readout_calibration", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    font_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
    font = ImageFont.truetype(font_path, 24)
    small = ImageFont.truetype(font_path, 20)
    pack = Image.new("RGB", (1280, 720), "#20252b")
    draw = ImageDraw.Draw(pack)
    lines = [
        "INVENTORY",
        "Slot 1 (selected)    AK-47    11 loaded",
        "Slot 2    SCAR    3 loaded",
        "YOUR RESERVES",
        "7.62 mm    17",
        "5.56 mm    42",
        "Spare rockets    0",
    ]
    for i, line in enumerate(lines):
        draw.text((65, 70 + 65 * i), line, font=font, fill="white")
    for i, line in enumerate(("OPEN BODY", "RPG    0 loaded", "Spare rockets    1")):
        draw.text((790, 110 + 65 * i), line, font=font, fill="#ffd995")
    pack.save(root / "pack.png")
    shared_panel = pack.copy()
    panel = ImageDraw.Draw(shared_panel)
    panel.rectangle((785, 98, 1230, 151), fill="#20252b")
    panel.text((790, 110), "Available items", font=font, fill="#ffd995")
    shared_panel.save(root / "shared-panel.png")
    blank = Image.new("RGB", (1280, 720), "#20252b")
    ImageDraw.Draw(blank).text((55, 90), "Waiting for a room", font=font, fill="white")
    blank.save(root / "menu.png")
    roster = Image.new("RGB", (1280, 720), "#20252b")
    draw = ImageDraw.Draw(roster)
    expected = {}
    for team in range(10):
        x, y = 26 + (team % 5) * 250, 32 + (team // 5) * 315
        draw.text((x, y), f"Squad {team + 1:02}", font=font, fill="#ffd995")
        for j in range(4):
            name = f"Rider{team * 4 + j + 1:02}"
            draw.text((x, y + 50 + j * 50), name, font=small, fill="white")
            expected[name.casefold()] = team
    roster.save(root / "roster.png")
    named_pages = []
    for page, squads in enumerate((("Harbor", "Summit"), ("Summit", "Harbor"))):
        picture = Image.new("RGB", (900, 420), "#20252b")
        canvas = ImageDraw.Draw(picture)
        for column, squad in enumerate(squads):
            x = 45 + column * 420
            canvas.text((x, 40), squad, font=font, fill="#ffd995")
            names = ("Rosa", "Imani") if squad == "Harbor" else ("Seiji", "Amira")
            for index, name in enumerate(names):
                canvas.text((x, 110 + index * 65), name, font=small, fill="white")
        page_path = root / f"named-roster-{page}.png"
        picture.save(page_path)
        named_pages.append(page_path)
    with logfire.span("swem2.pubg-squads.readout_calibration") as span:
        load = read_loadout(root / "pack.png")
        unlabeled = read_loadout(root / "shared-panel.png")
        unknown = read_loadout(root / "menu.png")
        teams = read_roster(root / "roster.png")
        named = [read_roster(path) for path in named_pages]
        expected_names = {
            "rosa": "harbor",
            "imani": "harbor",
            "seiji": "summit",
            "amira": "summit",
        }
        (root / "readout-observed.json").write_text(
            json.dumps(
                {
                    "readout": load.model_dump(),
                    "menu": unknown.model_dump(),
                    "roster": teams,
                    "named_rosters": named,
                },
                indent=2,
            )
        )
        assert (
            load.complete
            and load.first
            and load.second
            and (load.first.name, load.first.loaded) == ("AK-47", 11)
        )
        assert (load.second.name, load.second.loaded) == ("SCAR", 3)
        assert (
            load.heavy,
            load.light,
            load.rockets,
            load.active,
            load.source_rockets,
        ) == (17, 42, 0, 0, 1)
        assert load.source == "body" and unknown.source == "closed"
        assert unlabeled.source == "open" and unlabeled.source_rockets == 1
        assert unknown.inventory() is None and unknown.source_rockets is None
        assert teams == expected
        assert named == [expected_names, expected_names]
        (root / "summary.json").write_text(
            json.dumps(
                {
                    "trace_id": format(span.context.trace_id, "032x"),
                    "readout": load.model_dump(),
                    "unreadable": unknown.model_dump(),
                    "shared_panel": unlabeled.model_dump(),
                    "roster": teams,
                    "named_rosters": named,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
