"""Photograph the bridge installation from independent cameras and the two artist cameras."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crossing_measure import measure
from render_dependencies import detach_external_files
from render_scene import set_evidence_frame

HERE = Path(__file__).resolve().parent
SIZE = (640, 400)


def photograph(
    scene: bpy.types.Scene, output: Path, names: set[str] | None = None
) -> None:
    """Render the storyboard, connections and both commissioned cameras.

    Args:
        scene: Reopened scene with the artist's world, light and colour management.
        output: Private scratch directory for the trusted photographs. A missing
            requested camera produces a blank frame and a missing-camera observation.
        names: Optional subset for author-side camera inspection.
    """
    views = json.loads((HERE / "crossing_views.json").read_text())
    if names is not None:
        if not names <= {view["id"] for view in views}:
            raise ValueError("unknown bridge camera")
        views = [view for view in views if view["id"] in names]
    lens = bpy.data.cameras.new("Installation survey camera")
    lens.type = "ORTHO"
    camera = bpy.data.objects.new("Installation survey camera", lens)
    scene.collection.objects.link(camera)
    original_camera = scene.camera
    metres = (
        scene.unit_settings.scale_length
        if scene.unit_settings.system != "NONE"
        else 1.0
    )
    control = scene.objects.get("Span Control")
    original_width = control.get("clear_width_m") if control else None
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 40
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_min_samples = 8
    scene.cycles.adaptive_threshold = 0.06
    scene.cycles.use_denoising = False
    for layer in scene.view_layers:
        layer.cycles.use_denoising = False
    scene.cycles.max_bounces = 6
    scene.render.resolution_x, scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "JPEG"
    scene.render.image_settings.quality = 91
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.use_freestyle = False
    scene.render.film_transparent = False
    blank = bpy.data.images.new("No commissioned camera", width=SIZE[0], height=SIZE[1])
    for spec in views:
        if type(original_width) in (int, float):
            control["clear_width_m"] = spec.get("revision", original_width)
            control.update_tag()
        set_evidence_frame(scene, scene, spec["frame"])
        path = str(output.resolve() / ("bridge_" + spec["id"] + ".jpg"))
        target = scene.objects.get(spec["camera"]) if "camera" in spec else camera
        if target is None or target.type != "CAMERA":
            blank.save_render(path, scene=scene)
            continue
        if target == camera:
            eye = Vector(spec["eye"]) / metres
            camera.location = eye
            camera.rotation_euler = (
                (Vector(spec["target"]) / metres - eye)
                .to_track_quat("-Z", "Y")
                .to_euler()
            )
            lens.ortho_scale = spec["width"] / metres
            lens.clip_end = 500 / metres
        scene.camera = target
        scene.render.filepath = path
        bpy.ops.render.render(scene=scene.name, write_still=True)
    if type(original_width) in (int, float):
        control["clear_width_m"] = original_width
        control.update_tag()
    scene.camera = original_camera


def capture(source: Path, output: Path, mode: str) -> None:
    """Record commissioned bridge evidence independently of the original site photographs.

    Args:
        source: Only submitted native Blender artifact.
        output: Scratch directory owned by the unprivileged renderer.
        mode: all, measure, photos, or photos followed by a colon and comma-separated
            camera IDs. The packaged verifier always gathers all evidence.
    """
    kind, _, subset = mode.partition(":")
    if kind not in {"all", "measure", "photos"} or (subset and kind != "photos"):
        raise ValueError("unrecognized crossing evidence mode")
    output.mkdir(parents=True, exist_ok=True)
    try:
        bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    except RuntimeError:
        return
    scene = bpy.context.scene
    detach_external_files(scene, bpy.context.view_layer)
    if kind != "photos":
        (output / "crossing.json").write_text(json.dumps(measure(scene)))
    if kind != "measure":
        photograph(scene, output, set(subset.split(",")) if subset else None)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    capture(Path(args[0]), Path(args[1]), args[2] if len(args) > 2 else "all")
