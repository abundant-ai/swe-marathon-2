"""Class-stratified, priority-sampled memory of distinct stream examples."""

import math

import torch

from .codec import ImageCodec


class Replay:
    def __init__(self, spec, budget, seed, mode, dynamic=False):
        self.codec = ImageCodec(spec.input_shape, spec.device, mode)
        self.dynamic = dynamic
        self.slots = max(0, budget // (self.codec.size + 4))
        self.class_slots = torch.zeros(spec.n_outputs, dtype=torch.long, device=spec.device)
        initial_classes = 0 if dynamic else spec.n_outputs
        self.capacity = self.slots // max(1, initial_classes)
        self.packed = torch.zeros((initial_classes, self.capacity, self.codec.size),
                                  dtype=torch.uint8, device=spec.device)
        self.priority = torch.full(self.packed.shape[:2], -1, dtype=torch.int32, device=spec.device)
        self.classes = torch.arange(initial_classes, device=spec.device)
        hash_generator = torch.Generator(device='cpu').manual_seed(seed ^ 0x2d19b3)
        self.hash_weights = torch.randint(1, 1 << 22, (math.prod(spec.input_shape),),
                                          generator=hash_generator, dtype=torch.int32).to(spec.device)

    def resize(self, seen):
        if not self.dynamic:
            return
        number = int(seen.sum().item())
        if number == len(self.classes):
            return
        classes = torch.where(seen)[0]
        capacity = self.slots // number
        priority = torch.full((number, capacity), -1, dtype=torch.int32, device=seen.device)
        packed = torch.zeros((number, capacity, self.codec.size), dtype=torch.uint8, device=seen.device)
        self.class_slots[classes] = torch.arange(number, device=seen.device)
        destination = self.class_slots[self.classes]
        priority[destination] = self.priority[:, :capacity]
        packed[destination] = self.packed[:, :capacity]
        self.priority, self.packed, self.capacity, self.classes = priority, packed, capacity, classes

    def insert(self, images, labels):
        if not self.capacity:
            return
        pixels = images.flatten(1).mul(255).round_().to(torch.int32)
        hashed = (pixels * self.hash_weights).sum(dim=1, dtype=torch.int32) & 0x7fffffff
        repeating = ((hashed[:, None] == hashed) & (labels[:, None] == labels)).tril(-1).any(1)
        locations = self.class_slots[labels] if self.dynamic else labels
        known = (self.priority[locations] == hashed[:, None]).any(1) | repeating
        proposals = torch.where((self.classes[:, None] == labels) & ~known, hashed, -1)
        priority, chosen = torch.cat((self.priority, proposals), 1).topk(self.capacity, dim=1)
        encoded = self.codec.encode(images)
        old = self.packed.gather(1, chosen.clamp_max(self.capacity - 1)[..., None].expand(-1, -1, self.codec.size))
        new = encoded[(chosen - self.capacity).clamp_min(0)]
        self.packed = torch.where((chosen < self.capacity)[..., None], old, new)
        self.priority = priority

    def sample(self, count, class_probabilities, generator):
        if self.dynamic:
            class_probabilities = class_probabilities[self.classes]
        indices = torch.multinomial(class_probabilities, count, replacement=True, generator=generator)
        occupied = (self.priority >= 0).sum(1)
        slots = (torch.rand(count, device=self.packed.device, generator=generator) * occupied[indices]).long()
        return self.codec.decode(self.packed[indices, slots]), self.classes[indices]

    def state_dict(self):
        state = {'packed': self.packed, 'priority': self.priority}
        if self.dynamic:
            state['classes'] = self.classes
        return state

    def load_state_dict(self, saved):
        device = self.packed.device
        self.packed = saved['packed'].to(device)
        self.priority = saved['priority'].to(device)
        self.capacity = self.packed.shape[1]
        if self.dynamic:
            self.classes = saved['classes'].to(device)
            self.class_slots[self.classes] = torch.arange(len(self.classes), device=device)
