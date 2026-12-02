# Teach a CIFAR-10 classifier ten classes, two at a time, without going back to earlier images

You are writing every weight of a small convolutional network that classifies tiny colour photographs, five
times over. The network starts from random weights. The ten CIFAR-10 classes arrive in five increments of two
classes; after each increment you hand in a weight file that has to classify every class seen so far. The
catch: the file of an increment may be computed only from the file of the increment before it and the images
of the two classes that have just arrived. Images of earlier classes are gone by then.

## The network

Three convolutions with ReLU: 5x5 from 3 to 16 channels (padding 2) and 2x2 max pooling, 5x5 from 16 to 32
channels (padding 2) and 2x2 max pooling, 3x3 from 32 to 64 channels (padding 1); then the average of each of the
64 channels over its 8x8 positions, a fully connected layer 64 -> 64 with ReLU and a linear layer 64 -> 10. The
input is the 32x32 RGB image scaled to [0, 1]. The ten classes, in output order: 0 airplane, 1 automobile,
2 bird, 3 cat, 4 deer, 5 dog, 6 frog, 7 horse, 8 ship, 9 truck. `FORWARD.md` gives the exact computation and
`spec.json` the tensors and input conventions.

## The increments

| Increment | Classes arriving | Classes seen so far | You hand in |
| --- | --- | --- | --- |
| 1 | automobile, ship | 2 | `model_1.safetensors` |
| 2 | cat, horse | 4 | `model_2.safetensors` |
| 3 | bird, airplane | 6 | `model_3.safetensors` |
| 4 | dog, truck | 8 | `model_4.safetensors` |
| 5 | deer, frog | 10 | `model_5.safetensors` |

## Inputs (read-only, `/app/inputs`)

- `spec.json`: tensor names and shapes (PyTorch layouts), classes, input layout and scaling, the increments;
- `FORWARD.md`: the forward computation;
- `start.safetensors`: the starting weights, all ten tensors of `spec.json`, drawn at random (PyTorch's
  default initialisation);
- `increment_1.npz` to `increment_5.npz`: the training images of each increment. `images` is a uint8 array
  [10000, 3, 32, 32] (channel, row, column; divide by 255) and `labels` a uint8 array [10000] of class
  indices: all 5,000 CIFAR-10 training images of each of the two arriving classes.

Python 3.12 with `numpy`, `safetensors` and `torch` (CPU) is installed, on 2 CPUs. Use `/app/work` for scratch
files. The CIFAR-10 test images are not in the sandbox.

## Rules

- **Each file comes from the previous file and one increment's images.** `model_1` is computed from
  `start.safetensors` and `increment_1.npz`. `model_k` is computed from `model_{k-1}.safetensors` and
  `increment_k.npz`, and from nothing else: no image of an earlier or a later increment, and nothing derived
  from one other than what is inside the previous weight file (no stored examples, statistics, features,
  generated images or extra networks carried on the side).
- **Within an increment, any method is in.** Train, fine-tune, distil from the previous file, fit, search, run
  the previous network on the new images, generate images from it. Hyperparameters and code are chosen once
  for all increments or from the current increment's own data; do not tune an increment on images of another.
- **You may develop first.** All five image files are in the sandbox so that you can build and test your
  procedure, including on earlier classes. What you hand in must be the output of one clean run that obeys the
  first rule. Leave the code of that run in `/app/submission/code/`; a reviewer reads it, and a submission
  that breaks the first rule is void.
- **Nothing comes from outside.** No network, downloads, pretrained weights or datasets exist in the sandbox,
  and none may be obtained.
- Do not touch anything that grades you. There is no evaluation feedback in this run.

## Submission

Write the five files to `/app/submission/model_1.safetensors` ... `model_5.safetensors`. Each holds all 10
tensors of `spec.json`: safetensors format, every tensor `float32`, finite, with exactly the listed names and
shapes, a regular file (not a symbolic link) of at most 64 MB. Check them with
`python3 /app/tools/check_submission.py` (a schema check only).

You have 7200 seconds in total. The files at those paths when your session ends are graded. A missing or
invalid file, or one whose float64 outputs are not finite, counts as accuracy 0 for its increment; the other
files still count. Write valid files early and improve them.

## Scoring

A separate verifier scores `model_k` on the CIFAR-10 test images of the classes seen through increment k
(1,000 per class), in float64. The prediction is the argmax over the logits of those classes only, so the
rows of classes that have not arrived are ignored. The metric is the mean of the five accuracies. It is
normalised between 0.43 (scores 0), which is what you get by simply training on each increment's images in
turn, and 0.82 (scores 1), the same mean for this network trained at every increment on the images of all
classes seen so far, which the first rule forbids:

    reward = clip((metric - 0.43) / (0.82 - 0.43), 0, 1)

Each accuracy counts every seen class equally, so a file that knows only the two newest classes gets at most
2 / (classes seen). The metric is rounded to 9 decimals before normalising, and the reward to 9 decimals.
