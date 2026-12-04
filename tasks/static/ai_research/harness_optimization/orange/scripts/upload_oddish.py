"""Relay large task archives from Modal to Oddish's signed storage destination."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

import httpx
import modal


def upload(prepared: Path, output: Path) -> dict[str, Any]:
    """Upload a CLI-prepared archive without changing Oddish or forwarding its key.

    Args:
        prepared: Private JSON containing archive, task_path, and CLI content_hash.
        output: Destination for the nonsecret task registration receipt.

    Returns:
        Registered immutable Oddish task version. Modal receives only a short-lived
        upload URL scoped to this archive, not the Oddish account credential.
    """
    bundle = json.loads(prepared.read_text())
    archive = Path(bundle["archive"])
    api = os.environ.get("ODDISH_API_URL", "https://api.oddish.app").rstrip("/")
    request = {
        "name": Path(bundle["task_path"]).name,
        "content_hash": bundle["content_hash"],
    }
    with httpx.Client(
        headers={"Authorization": "Bearer " + os.environ["ODDISH_API_KEY"]}, timeout=600
    ) as client:
        response = client.post(api + "/tasks/upload/init", json=request)
        response.raise_for_status()
        ticket = response.json()
        if not ticket.get("content_unchanged"):
            image = (
                modal.Image.debian_slim()
                .pip_install("httpx==0.28.1")
                .add_local_file(archive, "/tmp/task.tar.gz")
            )
            app = modal.App("swem2-onyx-task-upload")

            @app.function(
                image=image,
                timeout=600,
                region="us-east",
                serialized=True,
                include_source=False,
            )
            def transfer(url: str, headers: dict[str, str]) -> int:
                """PUT the archive near storage, preserving its signed headers.

                Args:
                    url: Oddish-issued upload URL, never logged or persisted.
                    headers: Signed content type and source-hash metadata.

                Returns:
                    Successful HTTP status; errors omit the signed URL.
                """
                from pathlib import Path

                import httpx

                payload = Path("/tmp/task.tar.gz")
                headers = headers | {"Content-Length": str(payload.stat().st_size)}
                with payload.open("rb") as stream, httpx.Client(timeout=600) as remote:
                    try:
                        result = remote.put(url, headers=headers, content=stream)
                    except httpx.HTTPError as exc:
                        raise RuntimeError(
                            f"Archive transfer failed: {type(exc).__name__}"
                        ) from None
                if result.status_code not in {200, 201, 204}:
                    raise RuntimeError(
                        f"Archive transfer returned HTTP {result.status_code}"
                    )
                return result.status_code

            with modal.enable_output(), app.run():
                print(
                    "Storage transfer status:",
                    transfer.remote(ticket["upload_url"], ticket["upload_headers"]),
                    flush=True,
                )
            response = client.post(
                api + "/tasks/upload/complete",
                json=request
                | {
                    "task_id": ticket["task_id"],
                    "version": ticket["version"],
                    "register_task": True,
                    "message": "Onyx oracle: 500-token chunks, RRF k=50, GPT-6.1 Terra, 50 concurrent questions",
                },
            )
            response.raise_for_status()
            ticket = response.json()
    receipt = {
        k: v for k, v in ticket.items() if k not in {"upload_url", "upload_headers"}
    }
    output.write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def main() -> None:
    """Upload the explicitly named archive and print only its version receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(upload(args.prepared, args.output)))


if __name__ == "__main__":
    main()
