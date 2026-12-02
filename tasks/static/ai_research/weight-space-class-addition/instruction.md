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

We collected 5,000 photographs of each new category but only had time to label 100 of each. All
35,000 are in `/app/new_categories.npz`: `images` is a uint8 array of shape (35000, 32, 32, 3) in
RGB order. `labels` holds, for the 700 labelled photographs, the index into `CLASSES` from
`model.py`, and -1 for the other 34,300. Every unlabelled photograph shows one of the seven new
categories; we just do not know which.

The photographs the original three categories were trained on are gone, and we have no other
airplane, cat or frog photographs to give you. What the network knows about those categories is
in the current weights and nowhere else.

## What to deliver

Write the new weights to `/app/model.safetensors`. The file must hold the same ten tensors as
`/app/base.safetensors`, with the same names and shapes, as finite float32 values. Row `i` of the
last layer scores `CLASSES[i]`. It must be a regular file, not a symbolic link, and no larger than
2,000,000 bytes.

The file goes onto the new devices, so what counts is how it does after their rounding. A device
takes the highest of the ten outputs as the answer, whatever the photograph shows. We measure
accuracy on fresh photographs in two groups: the share answered correctly among photographs of
the original three categories, and the same share among photographs of the seven new ones. Each
share is pooled over the photographs of its group, not averaged or checked per category. We go by
the lower of the two shares: a network that learns the new categories and forgets the old ones,
or the reverse, is no use to us. At 35% or below we would not ship it at all, 50% or above is
what we are aiming for, and between the two every point counts the same.

How you arrive at the weights is up to you. There is no network access, and PyTorch runs on two
CPU cores.

## Time

You have 3 hours. `bash /app/timer.sh` shows how much is left; it counts from when this machine
started, so it can show a little less than you really have and never more. We deploy whatever is
in `/app/model.safetensors` when the time is up, so write a valid file early and improve it as
you go.
