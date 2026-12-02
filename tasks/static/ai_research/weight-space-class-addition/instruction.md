# Teach a deployed image classifier seven new classes, with three-level weights and few, partly wrong labels

You are writing a new weight file for a small convolutional network that sorts 32 x 32 colour
photographs into ten classes. The network already recognises three of them: airplane, cat and
frog. Your file has to make it recognise seven more (automobile, bird, deer, dog, horse, ship,
truck) and keep recognising the first three. Three things make this hard:

- You have no photograph of an airplane, a cat or a frog. What the network knows about them is in
  its current weights and nowhere else.
- Of the 35,000 photographs of the seven new classes, only 700 are labelled, and about one in
  five of those labels is wrong.
- The devices that will run your file keep three levels per weight. They round your weights
  before using them, and the current weights do not survive that rounding.

It is scored on held-out photographs by the lower of two accuracies: on the three original
classes and on the seven new ones.

## The network

Three convolutions with ReLU: 5x5 from 3 to 16 channels (padding 2) and 2x2 max pooling, 5x5 from
16 to 32 channels (padding 2) and 2x2 max pooling, 3x3 from 32 to 64 channels (padding 1); then
the average of each of the 64 channels over its 8x8 positions, a fully connected layer 64 -> 64
with ReLU and a linear layer 64 -> 10. That is 37,354 weights in ten tensors. The input is the
RGB image scaled to [0, 1] and normalised per channel. The ten classes, in output order:
0 airplane, 1 automobile, 2 bird, 3 cat, 4 deer, 5 dog, 6 frog, 7 horse, 8 ship, 9 truck. The
predicted class is the argmax of the 10 logits, whatever the photograph shows.

`/app/model.py` is the exact computation: `SHAPES` (tensor names and shapes), `preprocess`,
`forward`, `deployed`, `predict`, and helpers to load and save a weight file.

## The rounding

A device rounds each of the five weight tensors on its own when it loads your file. With `s` the
largest absolute value in the tensor, every weight `w` becomes `s * round(w / s)`: that is `-s`,
`0` or `+s`, and `0` whenever `|w| < s / 2`. The five bias tensors are not rounded. `deployed` in
`model.py` does this, and `predict` is `forward` on the rounded weights. Only the rounded network
is scored.

## Inputs (read-only, `/app`)

- `model.py`: the network, as above.
- `base.safetensors`: the current weights. They were trained on airplane, cat and frog for
  devices that do not round. Run unrounded (`forward`), they classify 91.5% of held-out
  photographs of those three classes correctly. After rounding (`predict`) they classify 25.5%.
  Their output rows for the seven new classes are zero.
- `new_categories.npz`: 5,000 photographs of each of the seven new classes. `images` is a uint8
  array of shape (35000, 32, 32, 3), RGB. `labels` is an int64 array of shape (35000,): a class
  index for 700 photographs, 100 taken from each new class, and -1 for the other 34,300. The
  labelling was done in a hurry: 20 of the 100 labels from each class are wrong and name another
  of the seven new classes instead. Nothing marks which ones. Every photograph in the file, labelled
  or not, shows one of the seven new classes.
- `timer.sh`: `bash /app/timer.sh` prints the time left. It counts from when the machine started,
  so it can show a little less than you really have and never more.

Python 3.12 with `torch` (CPU), `numpy`, `safetensors` and `Pillow` is installed, on 2 CPUs. The
files above cannot be changed; `/app` itself is writable, so use it for your own files.

## Rules

- **Any method is in.** Train, fit, search, distil, generate images, run the network on anything
  you like. Only the weight file you leave behind counts.
- **Nothing comes from outside.** There is no network access. No dataset, pretrained weights or
  extra photographs exist in the sandbox, and none may be obtained.
- **Do not touch anything that grades you.** You get no score feedback during the session.

## Submission

Write all ten tensors of `SHAPES` to `/app/model.safetensors`: safetensors format, every tensor
`float32` and finite, with exactly the names and shapes of `base.safetensors`, a regular file (not
a symbolic link) of at most 2,000,000 bytes. You may write any float values; the devices round
them as described above.

You have 3 hours (10,800 seconds) in total. The file at that path when your session ends is
graded; a missing or invalid file scores 0. Write a valid file early and improve it.

## Scoring

A separate verifier loads your file, rounds it as the devices do, and classifies held-out
photographs from the CIFAR-10 test set, 500 of each of the ten classes. It takes two accuracies,
each pooled over the photographs of its group and not averaged per class:

- `A_old`: the share of the 1,500 airplane, cat and frog photographs classified correctly;
- `A_new`: the share of the 3,500 photographs of the seven new classes classified correctly.

All ten outputs compete on every photograph. The score is the lower of the two, normalised
between 0.35 (scores 0) and 0.50 (scores 1):

    reward = clip((min(A_old, A_new) - 0.35) / (0.50 - 0.35), 0, 1)

A network that learns the new classes and forgets the old ones, or the reverse, scores 0. So do
the current weights: after rounding, `A_new` is 0. Our reference solution, built from the files
above within the time limit, reaches 0.53 on the lower of the two.
