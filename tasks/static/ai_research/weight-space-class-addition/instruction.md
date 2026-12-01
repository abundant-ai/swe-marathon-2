# Teach our deployed classifier seven new categories

We run a small image classifier on low-power devices. It sorts 32x32 colour photographs and was
trained on three categories: airplane, cat and frog. We now need it to handle seven more:
automobile, bird, deer, dog, horse, ship and truck.

The devices cannot take a different network. The architecture and input preprocessing in
`/app/model.py` are fixed, so the only thing we can change is the weight file. The training data
for the original three categories is gone, and for all ten categories we have just two labelled
photographs each, in `/app/examples/`. The current weights are in `/app/base.safetensors`; their
output rows for the seven new categories are zero.

## What to deliver

Write the new weights to `/app/model.safetensors`. The file must hold the same ten tensors as
`/app/base.safetensors`, with the same names and shapes, as finite float32 values. Row `i` of the
last layer scores `CLASSES[i]` from `model.py`.

The new weights replace the deployed ones, so the network has to recognise fresh photographs of
all ten categories. It must learn the seven new categories and keep recognising the original
three; a network that does one at the expense of the other is no use to us. We judge it by the
weaker of the two groups.

How you arrive at the weights is up to you. There is no network access, and PyTorch runs on two
CPU cores.

## Time

You have 2 hours. Run `bash /app/timer.sh` to see how much time is left. The
`/app/model.safetensors` that is there when the time runs out is what we deploy, so write a
valid file early and improve it as you go.
