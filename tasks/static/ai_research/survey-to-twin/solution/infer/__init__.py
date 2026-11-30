"""Reference inference pipeline: /app/survey in, twin parameters out.

Run as `python -m infer SURVEY OUT [--work DIR] [--only a,b] [--redo a,b]`.
The pipeline reads only the survey directory and uses numpy, scipy, PIL and
imageio. Each stage writes a JSON checkpoint under the work directory, so a
rerun resumes where the last one stopped (see __main__.py for the registry).

Core modules:

    io        survey index, camera intrinsics from EXIF/cameras, image and clip loading
    chequer   chequerboard detection (mat 12x9 @ 50 mm, card 8x6 @ 25 mm) by colour
    pose      PnP with a Huber refit and a 3-sigma cull
    frames    reference frames: kitchen bundle chained to the red datum mat,
              per-unit mat frames, card-in-mat, clip frame poses
    edges     model-based edge search along projected 3D segments, orthophotos

Measurement stages are plug-in modules with a `run(ctx)` entry point:

    units      showroom envelopes, layout labels and wide-view facts
    closeup    card close-ups: panel, front and plinth sizes, bar placement
    clips      door, flap and drawer clips: opening limits, hinge side, presence
    constants  robust fusion of every measured fact into one value per constant
    rules      switch thresholds from the labelled showroom units
    kitchen    the kitchen scene: runs, loose items, poses
    emit       the twin parameters (_params.json) and scene (_scene.json)

`python -m infer.install TWIN_DIR MEASURED_JSON` writes them into the twin,
smoke-tests it and prints the provenance of every value.
"""
