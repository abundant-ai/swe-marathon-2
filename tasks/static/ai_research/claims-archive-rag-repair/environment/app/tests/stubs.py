"""Light stand-ins for the model-backed components, so tests run without GPUs or models."""

from __future__ import annotations

import re
import zlib
from collections.abc import Sequence

import numpy as np
from claims_archive.answer.prompt import Prompt
from claims_archive.bm25 import tokenize

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_EXCERPT_HEADER = re.compile(r"^\[\d+\] Document ")


class HashEmbedder:
    """Bag-of-words vectors with tokens hashed into a fixed number of dimensions."""

    def __init__(self, dim: int = 128):
        self.dim = dim

    def _encode(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            for token in tokenize(text):
                out[i, zlib.crc32(token.encode()) % self.dim] += 1.0
            norm = np.linalg.norm(out[i])
            if norm:
                out[i] /= norm
        return out

    def encode_passages(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts)

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts)


class EchoAnswerer:
    """Replies with the first number printed in the excerpts, or "unknown" if there is none."""

    def __init__(self) -> None:
        self.prompts: list[Prompt] = []

    def generate(self, prompts: Sequence[Prompt]) -> list[str]:
        self.prompts.extend(prompts)
        replies = []
        for prompt in prompts:
            excerpts = prompt.text.split("\n\nQuestion:", 1)[0]
            reply = "unknown"
            for line in excerpts.splitlines()[1:]:
                if _EXCERPT_HEADER.match(line):
                    continue
                match = _NUMBER.search(line)
                if match:
                    reply = match.group()
                    break
            replies.append(reply)
        return replies


class FixedOcr:
    """OCR stand-in that reports the same words for every page it is given.

    Words are given in PDF points from the top-left; they are converted to pixels at the
    rendering resolution, as Tesseract would report them.
    """

    def __init__(self, words: Sequence[tuple[str, tuple[float, float, float, float]]]):
        self.words = list(words)

    def read(self, image, dpi):
        scale = dpi / 72.0
        return [
            (text, tuple(int(round(v * scale)) for v in box))  # noqa: RUF046
            for text, box in self.words
        ]
