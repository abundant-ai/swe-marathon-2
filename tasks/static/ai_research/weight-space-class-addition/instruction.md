# Move our classifier to the new devices and teach it seven new categories

We run a small image classifier on low-power devices. It sorts 32x32 colour photographs and was
trained on three categories: airplane, cat and frog. Two things are changing at once. We are
moving to cheaper devices, and we need the classifier to handle seven more categories:
automobile, bird, deer, dog, horse, ship and truck.

## The new devices

The network stays the same. The architecture and input preprocessing in `/app/model.py` are
fixed, so the only thing we can change is the weight file.

The new devices keep three levels per weight. When one loads a weight file it rounds every weight
tensor the way `deployed` in `model.py` does: with `s` the largest magnitude in the tensor, each
weight becomes `-s`, `0` or `+s`. Biases are kept as they are. `predict` in `model.py` is what a
new device computes.

The current weights are in `/app/base.safetensors`. They were made for the old devices, which run
the numbers unrounded. Loaded on a new device they stop working: it gets about a quarter of the
airplane, cat and frog photographs right. Their output rows for the seven new categories are
zero.

## What we have

For the new categories we collected 5,000 labelled photographs each. They are in
`/app/new_categories.npz`: `images` is a uint8 array of shape (35000, 32, 32, 3) in RGB order,
and `labels` holds each photograph's index into `CLASSES` from `model.py`.

The photographs the original three categories were trained on are gone, and we have no other
airplane, cat or frog photographs to give you. What the network knows about those categories is
in the current weights and nowhere else.

## What to deliver

Write the new weights to `/app/model.safetensors`. The file must hold the same ten tensors as
`/app/base.safetensors`, with the same names and shapes, as finite float32 values. Row `i` of the
last layer scores `CLASSES[i]`. It must be a regular file, not a link to one.

The file goes onto the new devices, so what counts is how it does after their rounding. A device
takes the highest of the ten outputs as the answer, whatever the photograph shows, so the
network has to recognise fresh photographs of all ten categories. We measure accuracy on the
original three categories and on the seven new ones separately and go by the lower of the two
numbers: a network that learns the new categories and forgets the old ones, or the reverse, is no
use to us. Below 50% on either group we would not ship it at all, and we are aiming for
65% on both.

How you arrive at the weights is up to you. There is no network access, and PyTorch runs on two
CPU cores.

## Time

You have 3 hours. Run `bash /app/timer.sh` to see how much is left. We deploy whatever is in
`/app/model.safetensors` when the time is up, so write a valid file early and improve it as you
go.
