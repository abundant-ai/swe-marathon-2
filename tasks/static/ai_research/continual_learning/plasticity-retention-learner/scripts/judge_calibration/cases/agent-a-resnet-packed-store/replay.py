"""Class-stratified, content-keyed bottom-k sampling with packed pixels."""

import hashlib
import heapq
import math

import torch


def encode(pixels: torch.Tensor, bits: int) -> torch.Tensor:
    flat = pixels.flatten(1)
    if bits == 8:
        return flat.contiguous()
    quantized = ((flat.to(torch.int16) + 8) // 17).to(torch.uint8)
    if quantized.shape[1] % 2:
        quantized = torch.nn.functional.pad(quantized, (0, 1))
    return quantized[:, ::2] | (quantized[:, 1::2] << 4)


def decode(packed: torch.Tensor, shape: tuple[int, ...], bits: int) -> torch.Tensor:
    if bits == 4:
        packed = torch.stack((packed & 15, packed >> 4), dim=-1).flatten(1)
    return packed[:, :math.prod(shape)].reshape(-1, *shape).float().mul_(1 / ((1 << bits) - 1))


class Replay:
    def __init__(self, spec, budget: int, bits: int) -> None:
        self.shape = spec.input_shape
        self.device = torch.device(spec.device)
        self.bits = bits
        self.width = (math.prod(self.shape) * bits + 7) // 8
        self.capacity = max(0, budget // (spec.n_outputs * (self.width + 12)))
        self.values = torch.empty((spec.n_outputs, self.capacity, self.width),
                                  dtype=torch.uint8, device=self.device)
        self.keys = [[] for _ in range(spec.n_outputs)]
        self.present = [set() for _ in self.keys]
        self.heaps = [[] for _ in self.keys]

    def nonempty(self, exclude: set[int]) -> list[int]:
        return [label for label, keys in enumerate(self.keys) if keys and label not in exclude]

    def sample(self, exclude: set[int], count: int, generator: torch.Generator):
        return self.sample_classes(self.nonempty(exclude), count, generator)

    def sample_classes(self, classes: list[int], count: int, generator: torch.Generator):
        if not classes or not count:
            return None, None, classes
        class_ids = torch.tensor(classes, device=self.device)
        sizes = torch.tensor([len(self.keys[label]) for label in classes], device=self.device)
        which = torch.randint(len(classes), (count,), device=self.device, generator=generator)
        slots = (torch.rand(count, device=self.device, generator=generator) * sizes[which]).long()
        labels = class_ids[which]
        return decode(self.values[labels, slots], self.shape, self.bits), labels, classes

    def insert(self, pixels: torch.Tensor, labels: list[int]) -> None:
        if not self.capacity:
            return
        incoming = pixels.contiguous().cpu().numpy()
        writes = {}
        for index, label in enumerate(labels):
            key = int.from_bytes(hashlib.blake2b(incoming[index], digest_size=8).digest(), "little")
            keys, present, heap = self.keys[label], self.present[label], self.heaps[label]
            if key in present:
                continue
            if len(keys) < self.capacity:
                slot = len(keys)
                keys.append(key)
            elif key < -heap[0][0]:
                negative, slot = heapq.heappop(heap)
                present.remove(-negative)
                keys[slot] = key
            else:
                continue
            present.add(key)
            heapq.heappush(heap, (-key, slot))
            writes[label * self.capacity + slot] = index
        if writes:
            destinations = torch.tensor(list(writes), device=self.device)
            sources = torch.tensor(list(writes.values()), device=self.device)
            self.values.flatten(0, 1).index_copy_(0, destinations, encode(pixels[sources], self.bits))

    def state_dict(self) -> dict:
        populated = {label: self.values[label, :len(keys)].clone()
                     for label, keys in enumerate(self.keys) if keys}
        return {"keys": self.keys, "pixels": populated}

    def load_state_dict(self, state: dict) -> None:
        self.keys = state["keys"]
        self.present = [set(keys) for keys in self.keys]
        self.heaps = [[(-key, slot) for slot, key in enumerate(keys)] for keys in self.keys]
        for label, heap in enumerate(self.heaps):
            heapq.heapify(heap)
            if heap:
                self.values[label, :len(heap)].copy_(state["pixels"][label])
