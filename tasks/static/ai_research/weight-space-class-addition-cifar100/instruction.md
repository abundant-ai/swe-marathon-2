# Add 50 classes to a trained network from 100 images each: CIFAR-100

A ResNet-18 has been trained on 50 of the 100 CIFAR-100 classes. You get its weights and 100
labelled images of each of the other 50 classes. Hand in weights for the same network that
classify all 100 classes. You have no image of the 50 old classes, so the network has to
learn the new classes without losing the old ones. Any method is allowed; the budget is the
constraint. Your weights are scored on accuracy over the 10,000 CIFAR-100 test images.

## The network

`/app/model.py` defines it and is the definition the grader uses: ResNet-18 for 32x32 images
(3x3 first convolution, no initial pooling, batch normalisation, four stages of two basic
blocks with 64, 128, 256 and 512 channels, global average pooling, a dense layer 512 -> 100).
Every convolution has a bias. Images are scaled to [0, 1] and normalised per channel with
the mean and standard deviation in `model.py` (`normalise`). The predicted class is the
argmax over all 100 logits.

## Inputs (`/app`)

- `model.py`: the network, `normalise`, `load_weights`, `save_weights`, `accuracy`
  (read-only).
- `classes.json`: `old_classes` and `new_classes`, 50 CIFAR-100 fine-label ids each.
- `inputs/start.pt`: the starting weights, a state dict of the network. It was trained on 450
  images of each old class with the logits of the new classes masked out, so its rows for the
  new classes carry no information. It classifies test images of the old classes with 78%
  accuracy when only the old logits compete.
- `inputs/new_classes.npz`: `images` uint8 [5000, 32, 32, 3] and `labels` int64 [5000], 100
  training images of each new class with their fine labels.

Python 3.12 with `torch` and `numpy` is installed and one A100 GPU is available. Use
`/app/work` for your own files.

## Rules

- **Nothing comes from outside.** No network access, no pretrained weights other than
  `start.pt`, no data other than `new_classes.npz`.
- **Any method is allowed** with these inputs: training, distillation from the starting
  weights, generated or synthesised images, direct edits of the weights.
- Do not touch anything that grades you. There is no score feedback during the session, and
  the test images are not in the sandbox.

## Submission

`/app/submission/model.pt`: a state dict of the network saved with `torch.save` (use
`model.save_weights`), with exactly the keys and shapes of `start.pt` and only finite values.
It is loaded with `load_state_dict(strict=True)` into a fresh copy of the network, so
anything outside the state dict does not count. You have 60 minutes in total. The file at
that path when your session ends is graded; a missing or invalid file scores 0. Put a valid
file there early and replace it when you have a better one.

## Scoring

A separate verifier measures `A`, the accuracy of your weights on the 10,000 CIFAR-100 test
images, 100 per class, old and new classes alike. Two measured accuracies anchor the reward:
`L` = 0.3899, the starting weights submitted unchanged, and `H` = 0.7525, the same network
trained on the full training set of all 100 classes.

    reward = clip((A - L) / (H - L), 0, 1)

Submitting the starting weights scores 0. Half of the test images belong to the old classes:
a network that learns the new classes and forgets the old ones scores little or nothing.
`H` uses 45,000 labelled images, which you do not have; it marks the top of the scale and is
not expected to be reached.
