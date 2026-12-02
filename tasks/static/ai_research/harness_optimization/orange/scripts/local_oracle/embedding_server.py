"""Serve the pinned Jina checkpoint on a Mac for author-only local reproduction.

This replaces CUDA inference, not the application's embedding client. Production
images continue to use SGLang. Run with uv's pinned torch/transformers overlays.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import torch
from transformers import AutoConfig, AutoModel, AutoTokenizer


class Encoder:
    """Own one local checkpoint and serialize inference to bound Apple GPU memory."""

    def __init__(self, model_path: Path, device: str, batch_size: int) -> None:
        """Load offline weights before accepting requests.

        Args:
            model_path: Downloaded pinned retrieval checkpoint, without adapters.
            device: Explicit torch device, normally mps or cpu.
            batch_size: Maximum texts per inference batch; does not change pooling.
        """
        config = AutoConfig.from_pretrained(model_path, local_files_only=True)
        config.rope_theta = config.rope_parameters["rope_theta"]
        self.tokenizer = AutoTokenizer.from_pretrained(
            model_path, local_files_only=True, padding_side="right"
        )
        self.model = (
            AutoModel.from_pretrained(
                model_path,
                config=config,
                local_files_only=True,
                torch_dtype=torch.float32,
                attn_implementation="sdpa",
            )
            .to(device)
            .eval()
        )
        self.device = device
        self.batch_size = batch_size
        self.lock = threading.Lock()

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Apply last non-padding token pooling and unit normalization.

        Args:
            texts: Already prefixed Query/Document strings from production jina.py.

        Returns:
            Ordered normalized vectors with 1,024 elements each.
        """
        vectors: list[list[float]] = []
        started = time.monotonic()
        with self.lock, torch.inference_mode():
            for offset in range(0, len(texts), self.batch_size):
                inputs = self.tokenizer(
                    texts[offset : offset + self.batch_size],
                    padding=True,
                    truncation=True,
                    max_length=32768,
                    return_tensors="pt",
                ).to(self.device)
                hidden = self.model(**inputs, use_cache=False).last_hidden_state
                indices = inputs["attention_mask"].sum(dim=1) - 1
                rows = hidden[
                    torch.arange(hidden.shape[0], device=self.device), indices
                ]
                rows = torch.nn.functional.normalize(rows, p=2, dim=1)
                vectors.extend(rows.cpu().tolist())
        print(
            json.dumps({"texts": len(texts), "seconds": time.monotonic() - started}),
            flush=True,
        )
        return vectors


class EmbeddingServer(ThreadingHTTPServer):
    """A loopback-only, OpenAI-compatible endpoint holding the local encoder."""

    encoder: Encoder
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    """Accept the production helper's health and embedding requests."""

    server: EmbeddingServer

    def respond(self, status: int, payload: object) -> None:
        """Write one complete JSON response without logging input text.

        Args:
            status: HTTP response status.
            payload: JSON-serializable response body.
        """
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        """Report readiness only after the pinned model has loaded."""
        self.respond(
            200 if self.path == "/health" else 404, {"ready": self.path == "/health"}
        )

    def do_POST(self) -> None:
        """Embed a bounded input batch and preserve OpenAI response indices."""
        if self.path != "/v1/embeddings":
            self.respond(404, {"error": "unknown route"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16_777_216:
                raise ValueError("invalid request size")
            payload = json.loads(self.rfile.read(length))
            texts = payload["input"]
            if (
                not isinstance(texts, list)
                or not 0 < len(texts) <= 64
                or not all(isinstance(t, str) for t in texts)
            ):
                raise ValueError("expected 1 to 64 input strings")
            vectors = self.server.encoder.encode(texts)
            self.respond(
                200,
                {
                    "object": "list",
                    "data": [
                        {"object": "embedding", "index": index, "embedding": row}
                        for index, row in enumerate(vectors)
                    ],
                },
            )
        except (KeyError, ValueError) as exc:
            self.respond(400, {"error": str(exc)})
        except (RuntimeError, OSError) as exc:
            print(f"Embedding failure: {type(exc).__name__}: {exc}", flush=True)
            self.respond(500, {"error": type(exc).__name__})

    def log_message(self, format: str, *args: object) -> None:
        """Suppress access logs; inference timings are recorded without input text.

        Args:
            format: Unused HTTP server message template.
            args: Unused formatting values.
        """


def main() -> None:
    """Start the author-selected checkpoint on the production helper's loopback port."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-path", type=Path, required=True)
    parser.add_argument("--device", choices=["mps", "cpu"], required=True)
    parser.add_argument("--batch-size", type=int, required=True)
    args = parser.parse_args()
    if args.batch_size <= 0:
        parser.error("batch-size must be positive")
    encoder = Encoder(args.model_path, args.device, args.batch_size)
    server = EmbeddingServer(("127.0.0.1", 30000), Handler)
    server.encoder = encoder
    print(json.dumps({"ready": True, "device": args.device, "port": 30000}), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
