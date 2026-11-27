"""Install the two public, revision-pinned visual models in the image at build time."""

from pathlib import Path

from huggingface_hub import snapshot_download

MODELS = {
    "jev": ("autotrust/JEV-27B-VL", "9e53b8a809d2ab98e3e6a55b2b2dbf94b4c1e84a"),
    "second": ("Qwen/Qwen3.5-9B", "c202236235762e1c871ad0ccb60c8ee5ba337b9a"),
}

if __name__ == "__main__":
    for name, (repo, revision) in MODELS.items():
        snapshot_download(
            repo,
            revision=revision,
            local_dir=Path("/opt/weights") / name,
            allow_patterns=["*.json", "*.safetensors", "*.jinja", "*.txt", "LICENSE*"],
            ignore_patterns=["reports/*", "blog/*"],
            max_workers=8,
        )
