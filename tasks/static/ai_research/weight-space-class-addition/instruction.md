# Extend a CIFAR-10 image classifier from five classes to ten, on a small training budget

You are writing every weight of a small convolutional network that classifies tiny colour photographs into ten
classes. The network already exists for five of the classes: `start.safetensors` holds weights trained on
automobile, bird, cat, horse and ship. Your file has to keep those five working and add the other five.
You may train, but the budget is small: 100 labelled images of each new class, no image of the old classes,
2 CPUs and 60 minutes. It is scored on the 10,000 images of the CIFAR-10 test set, all ten classes together.

## The network

Three convolutions with ReLU: 5x5 from 3 to 16 channels (padding 2) and 2x2 max pooling, 5x5 from 16 to 32
channels (padding 2) and 2x2 max pooling, 3x3 from 32 to 64 channels (padding 1); then the average of each of the
64 channels over its 8x8 positions, a fully connected layer 64 -> 64 with ReLU and a linear layer 64 -> 10. The
input is the 32x32 RGB image scaled to [0, 1]. The ten classes, in output order: 0 airplane, 1 automobile, 2 bird, 3 cat, 4 deer, 5 dog, 6 frog, 7 horse, 8 ship, 9 truck. The predicted class
is the argmax of the 10 logits. `FORWARD.md` gives the exact computation and `spec.json` the tensors and input
conventions.

## Inputs (read-only, `/app/inputs`)

- `spec.json`: tensor names and shapes (PyTorch layouts), classes, input layout and scaling, the metric;
- `FORWARD.md`: the forward computation;
- `start.safetensors`: the starting weights, all ten tensors of `spec.json`. They are this network trained on
  automobile, bird, cat, horse and ship only (`spec.json`, entry `start`, says how). The rows of `fc2.weight` and
  `fc2.bias` for the other five classes are zero. On the test set they classify 919 of 1,000 automobile, 769 of 1,000 bird, 731 of 1,000 cat, 810 of 1,000 horse, 890 of 1,000 ship
  images correctly and almost nothing else: 0.414 over all 10,000 images;
- `new_classes.npz`: the training budget. `images` is a uint8 array [500, 3, 32, 32] (channel, row, column;
  divide by 255) and `labels` a uint8 array [500] of class indices: 100 training images of each of
  airplane, deer, dog, frog and truck. There is no image of an old class: what the network knows about
  those is in `start.safetensors` and nowhere else.

Python 3.12 with `numpy`, `safetensors` and `torch` (CPU) is installed, on 2 CPUs. Use `/app/work` for scratch
files. The 500 images above are the only CIFAR images in the sandbox.

## Rules

- **Any method is in.** Train, fine-tune, distil, fit, search, generate images, run the network or the starting
  weights on anything you like. Only the weight file you leave behind counts.
- **The budget is the constraint.** The 500 labelled images, the starting weights, 2 CPUs and 60 minutes are
  all there is.
- **Nothing comes from outside.** No network, downloads, pretrained weights or datasets exist in the sandbox,
  and none may be obtained.
- Do not touch anything that grades you: only the submission file counts. There is no evaluation feedback in
  this run.

## Submission

Write all 10 tensors of `spec.json` to `/app/submission/model.safetensors`: safetensors format,
every tensor `float32`, finite, with exactly the listed names and shapes, a regular file (not a symlink)
of at most 64 MB. Check it with `python3 /app/tools/check_submission.py` (a schema check only). If the verifier's float64 outputs are not finite, the submission scores 0.

You have 3600 seconds in total. The file at that path when your session ends is graded; a missing or
invalid file scores 0. Write a valid file early and improve it.

## Scoring

A separate verifier classifies the 10,000 test images in float64 and takes the accuracy. The score is normalised between 0.42 (the starting weights score 0.414) (scores 0) and a reference network of this same architecture trained on 45,000 images of all ten classes (0.733) (scores 1):
reward = clip((accuracy - 0.42) / (0.733 - 0.42), 0, 1). Submitting the starting weights unchanged scores 0. The old classes are 50% of the test images, so a network that learns the new classes and loses the old ones scores at most 26% even with every new image right. The metric is rounded to 9 decimals before normalising, and the reward to 9 decimals.
