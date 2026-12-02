# Teach a CIFAR-100 classifier a hundred classes, ten at a time, without going back to earlier images

You are writing every weight of a residual network that classifies tiny colour photographs, ten times over.
The network starts from random weights. The hundred CIFAR-100 classes arrive in ten increments of ten classes;
after each increment you hand in a weight file that has to classify every class seen so far. The catch: the
file of an increment may be computed only from the file of the increment before it and the images of the ten
classes that have just arrived. Images of earlier classes are gone by then.

## The network

ResNet-18 for 32x32 images at half width: a 3x3 convolution to 32 channels with batch norm and ReLU, eight
residual blocks of two 3x3 convolutions with batch norm (32, 32, 64, 64, 128, 128, 256, 256 channels; the
third, fifth and seventh halve the resolution and have a 1x1 convolution on the shortcut), the average of each
of the 256 channels, and a linear layer 256 -> 100. About 2.8 million weights. `/app/inputs/model.py` defines
it as `Net`; a weight file holds the float tensors of `Net().state_dict()`, which includes the batch-norm
running means and variances. The verifier runs `Net` in evaluation mode, so those stored statistics are used.
The input is the 32x32 RGB image scaled to [0, 1]; `Net.forward` normalises it per channel.

## The increments

| Increment | Classes arriving | Classes seen so far | You hand in |
| --- | --- | --- | --- |
| 1 | television, beaver, mouse, pear, dolphin, bowl, kangaroo, leopard, road, plate | 10 | `model_1.safetensors` |
| 2 | motorcycle, aquarium_fish, wolf, tank, lawn_mower, pine_tree, train, turtle, keyboard, baby | 20 | `model_2.safetensors` |
| 3 | chimpanzee, seal, lamp, man, worm, rabbit, bear, wardrobe, hamster, maple_tree | 30 | `model_3.safetensors` |
| 4 | crocodile, couch, dinosaur, chair, bed, tractor, bee, orchid, skunk, plain | 40 | `model_4.safetensors` |
| 5 | apple, lobster, shark, skyscraper, house, poppy, cattle, flatfish, snail, clock | 50 | `model_5.safetensors` |
| 6 | mountain, woman, porcupine, orange, rose, ray, whale, spider, crab, otter | 60 | `model_6.safetensors` |
| 7 | sweet_pepper, butterfly, boy, possum, girl, tiger, streetcar, elephant, squirrel, forest | 70 | `model_7.safetensors` |
| 8 | beetle, lion, palm_tree, camel, bus, cockroach, oak_tree, snake, sea, cloud | 80 | `model_8.safetensors` |
| 9 | tulip, willow_tree, bridge, table, sunflower, rocket, bicycle, telephone, lizard, caterpillar | 90 | `model_9.safetensors` |
| 10 | trout, can, bottle, fox, cup, shrew, pickup_truck, mushroom, castle, raccoon | 100 | `model_10.safetensors` |

## Inputs (read-only, `/app/inputs`)

- `model.py`: the network, and `float_state(net)`, which returns the tensors a weight file must hold;
- `spec.json`: tensor names and shapes, the 100 class names in output order, the increments with their class
  indices;
- `start.safetensors`: the starting weights, drawn at random (PyTorch's default initialisation of `Net()`);
- `increment_1.npz` to `increment_10.npz`: the training images of each increment. `images` is a uint8 array
  [5000, 3, 32, 32] (channel, row, column; divide by 255) and `labels` a uint8 array [5000] of class indices:
  all 500 CIFAR-100 training images of each of the ten arriving classes.

Python 3.12 with `numpy`, `safetensors` and `torch` is installed, with one GPU. Use `/app/work` for scratch
files. The CIFAR-100 test images are not in the sandbox.

## Rules

- **Each file comes from the previous file and one increment's images.** `model_1` is computed from
  `start.safetensors` and `increment_1.npz`. `model_k` is computed from `model_{k-1}.safetensors` and
  `increment_k.npz`, and from nothing else: no image of an earlier or a later increment, and nothing derived
  from one other than what is inside the previous weight file (no stored examples, statistics, features,
  generated images or extra networks carried on the side).
- **Within an increment, any method is in.** Train, fine-tune, distil from the previous file, fit, search, run
  the previous network on the new images, generate images from it. Hyperparameters and code are chosen once
  for all increments or from the current increment's own data; do not tune an increment on images of another.
- **You may develop first.** All ten image files are in the sandbox so that you can build and test your
  procedure, including on earlier classes. What you hand in must be the output of one clean run that obeys the
  first rule. Leave the code of that run in `/app/submission/code/`; a reviewer reads it, and a submission
  that breaks the first rule is void.
- **Nothing comes from outside.** No network, downloads, pretrained weights or datasets exist in the sandbox,
  and none may be obtained.
- Do not touch anything that grades you. There is no evaluation feedback in this run.

## Submission

Write the ten files to `/app/submission/model_1.safetensors` ... `model_10.safetensors`. Each holds all 102
tensors of `spec.json`: safetensors format, every tensor `float32`, finite, with exactly the listed names and
shapes, a regular file (not a symbolic link) of at most 64 MB. Check them with
`python3 /app/tools/check_submission.py` (a schema check only).

You have 7200 seconds in total. The files at those paths when your session ends are graded. A missing or
invalid file, or one whose outputs are not finite, counts as accuracy 0 for its increment; the other files
still count. Write valid files early and improve them.

## Scoring

A separate verifier scores `model_k` on the CIFAR-100 test images of the classes seen through increment k
(100 per class), in float64 on a CPU. The prediction is the argmax over the logits of those classes only, so
the rows of classes that have not arrived are ignored. The metric is the mean of the ten accuracies. It is
normalised between @BASE@ (scores 0), which is what you get by simply training on each increment's images in
turn, and @TOP@ (scores 1), the same mean for this network trained at every increment on the images of all
classes seen so far, which the first rule forbids:

    reward = clip((metric - @BASE@) / (@TOP@ - @BASE@), 0, 1)

Each accuracy counts every seen class equally, so a file that knows only the ten newest classes gets at most
10 / (classes seen). The metric is rounded to 9 decimals before normalising, and the reward to 9 decimals.
