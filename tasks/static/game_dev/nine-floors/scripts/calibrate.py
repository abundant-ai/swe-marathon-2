"""Run the published offline visual judge on labeled gameplay frames on a GPU."""

from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parents[1]
app = modal.App("nine-floors-judge-validation")
model_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install_from_requirements(str(ROOT / "tests/judge-requirements.txt"))
    .add_local_file(ROOT / "tests/weights.py", "/opt/build/weights.py", copy=True)
    .run_commands("python /opt/build/weights.py")
    .env(
        {
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false",
        }
    )
)


@app.function(
    image=model_image, gpu="H100", timeout=3600, block_network=True, memory=98304
)
def infer(source: str, telemetry: str, cases: bytes) -> tuple[bytes, bytes, int]:
    """Run the exact verifier module against a serialized calibration request.

    Args:
        source: Source of the current trusted visual judge.
        telemetry: The verifier’s offline trace exporter.
        cases: Serialized frame requests with no expected answers.

    Returns:
        Complete or partial model decisions, retained spans and process status.
    """
    import os
    import subprocess
    import sys
    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        script = root / "visual.py"
        script.write_text(source)
        (root / "telemetry.py").write_text(telemetry)
        result = subprocess.run(
            [sys.executable, str(script)],
            input=cases,
            env={**os.environ, "TRACE_DIR": directory},
            stdout=subprocess.PIPE,
            check=False,
        )
        spans = root / "judge-spans.jsonl"
        return (
            result.stdout,
            spans.read_bytes() if spans.exists() else b"",
            result.returncode,
        )


@app.local_entrypoint()
def main(warm: bool = False, tag: str = "calibration") -> None:
    """Build the pinned models or write live decisions for local comparison.

    Args:
        tag: Basename for the local request, model output and span files.
        warm: Prepare the model image while gameplay recordings are being collected.
    """
    if warm:
        model_image.build(app)
        return
    inputs = ROOT / f"experiment/{tag}-input.json"
    report, spans, code = infer.remote(
        (ROOT / "tests/verifier/vision.py").read_text(),
        (ROOT / "tests/verifier/telemetry.py").read_text(),
        inputs.read_bytes(),
    )
    if code:
        (ROOT / f"experiment/{tag}-partial.jsonl").write_bytes(report)
        (ROOT / f"experiment/{tag}-partial-spans.jsonl").write_bytes(spans)
        raise RuntimeError(
            f"Visual inference exited with status {code}. Partial evidence has been saved."
        )
    (ROOT / f"experiment/{tag}-spans.jsonl").write_bytes(spans)
    (ROOT / f"experiment/{tag}-result.json").write_bytes(report)
