"""The answering model (Qwen3-VL-4B-Instruct through transformers)."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import Protocol

from PIL import Image

from ..gpu import torch_runtime
from .prompt import Prompt

log = logging.getLogger(__name__)


class Answerer(Protocol):
    def generate(self, prompts: Sequence[Prompt]) -> list[str]:
        """One completion per prompt, in order."""


def fit_pixels(image: Image.Image, max_pixels: int) -> Image.Image:
    """Downscale ``image`` so that it has at most ``max_pixels`` pixels."""
    w, h = image.size
    if w * h <= max_pixels:
        return image
    scale = math.sqrt(max_pixels / float(w * h))
    return image.resize(
        (max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BICUBIC
    )


class QwenVlAnswerer:
    """Batched greedy generation with a fixed batch size and the caller's order."""

    def __init__(
        self, model_path: str, device: str, batch_size: int, max_new_tokens: int
    ):
        torch = torch_runtime(device)
        from transformers import (
            AutoModelForImageTextToText,
            AutoProcessor,
            GenerationConfig,
        )

        self._torch = torch
        self.device = device
        self.batch_size = batch_size
        self.processor = AutoProcessor.from_pretrained(model_path)
        self.processor.tokenizer.padding_side = "left"
        self.model = (
            AutoModelForImageTextToText.from_pretrained(
                model_path, dtype=torch.bfloat16, attn_implementation="sdpa"
            )
            .to(device)
            .train(False)
        )
        tokenizer = self.processor.tokenizer
        self.generation = GenerationConfig(
            max_new_tokens=max_new_tokens,
            do_sample=False,
            num_beams=1,
            pad_token_id=tokenizer.pad_token_id
            if tokenizer.pad_token_id is not None
            else tokenizer.eos_token_id,
            eos_token_id=self.model.generation_config.eos_token_id,
        )
        log.info("answerer %s on %s, batch %d", model_path, device, batch_size)

    @staticmethod
    def _messages(prompt: Prompt) -> list[dict]:
        content = [{"type": "image"} for _ in prompt.images]
        content.append({"type": "text", "text": prompt.text})
        return [
            {"role": "system", "content": [{"type": "text", "text": prompt.system}]},
            {"role": "user", "content": content},
        ]

    def _generate_batch(self, prompts: Sequence[Prompt]) -> list[str]:
        texts = [
            self.processor.apply_chat_template(
                self._messages(p), tokenize=False, add_generation_prompt=True
            )
            for p in prompts
        ]
        images = [image for p in prompts for image in p.images]
        inputs = self.processor(
            text=texts, images=images or None, padding=True, return_tensors="pt"
        ).to(self.device)
        with self._torch.inference_mode():
            output = self.model.generate(**inputs, generation_config=self.generation)
        new_tokens = output[:, inputs["input_ids"].shape[1] :]
        return [
            s.strip()
            for s in self.processor.batch_decode(new_tokens, skip_special_tokens=True)
        ]

    def generate(self, prompts: Sequence[Prompt]) -> list[str]:
        out: list[str] = []
        for start in range(0, len(prompts), self.batch_size):
            out.extend(self._generate_batch(prompts[start : start + self.batch_size]))
        return out
