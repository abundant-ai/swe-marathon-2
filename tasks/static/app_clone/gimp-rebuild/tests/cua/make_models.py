#!/opt/cmp/bin/python -I
"""Generate per-trial randomized CUA input files and params.json for gimp-rebuild."""

from __future__ import annotations

import json
import random
import secrets
import shutil
import sys
from pathlib import Path

sys.path.insert(0, "/tests")

from verifier.fixtures_gen import (
    make_alpha_badge,
    make_layered_projects,
    make_negative_fixtures,
    make_photo_scene,
)


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit("usage: make_models.py GOLD_GIMP_CONSOLE OUT_DIR")
    gold_console = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)

    rng = random.SystemRandom()
    token = secrets.token_hex(3).upper()

    # Fresh trial input images & multi-layer XCF
    make_photo_scene(out_dir / "scene.png", width=480, height=360)
    make_alpha_badge(out_dir / "badge.png", width=320, height=240)
    make_negative_fixtures(out_dir)
    make_layered_projects(gold_console, out_dir)
    # Rename layered_src.xcf -> project.xcf for CUA clarity
    shutil.move(str(out_dir / "layered_src.xcf"), str(out_dir / "project.xcf"))

    params = {
        "layer_opacity": rng.choice([40, 50, 60]),
        "blend_opacity": rng.choice([65, 75, 80]),
        "feather_px": rng.choice([8, 12, 16]),
        "scale_width": rng.choice([320, 360, 400]),
        "hue_shift": rng.choice([-45, 35, 55]),
        "sat_shift": rng.choice([20, 30, 40]),
        "levels_gamma": rng.choice(["1.35", "1.50", "0.75"]),
        "blur_sigma": rng.choice(["3.5", "4.5", "5.5"]),
        "label_text": f"GIMP-{token}",
        "jpeg_quality": rng.choice([75, 85, 90]),
        "new_width": rng.choice([360, 400, 440]),
        "new_height": rng.choice([260, 280, 300]),
    }
    (out_dir / "params.json").write_text(
        json.dumps(params, indent=2) + "\n", encoding="utf-8"
    )
    print("generated CUA trial models + params:", params)


if __name__ == "__main__":
    main()
