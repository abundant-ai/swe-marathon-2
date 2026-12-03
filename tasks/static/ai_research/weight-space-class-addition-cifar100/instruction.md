# Add classes to a trained network without training it: CIFAR-100, five classes at a time

A ResNet-18 has been trained on 50 of the 100 CIFAR-100 classes. The other 50 arrive five at
a time. Each time, you get the network as it stands and the training images of the five new
classes, and you must change the weights so that the network classifies every class seen so
far. You get no labelled image of an earlier class, automatic differentiation is switched
off, and the time allowed is about that of ten forward passes over the new images. You write
the procedure that makes these changes, an editor, and it is scored on the accuracy of the
network after the last five classes, over all 100.

## The protocol

`/app/protocol.py` is the fixed procedure your editor is run through. Read it; it is short.

- **Network:** ResNet-18 for 32x32 images (3x3 first convolution, no initial pooling, batch
  normalisation, four stages of two basic blocks with 64, 128, 256 and 512 channels, global
  average pooling, a dense layer 512 -> 100). Every convolution has a bias.
- **Instance:** a class order and a start checkpoint. The checkpoint is the network trained
  on the first 50 classes of the order, 450 images per class, with the outputs of the other
  classes masked out.
- **Increments:** ten. At increment k the next five classes of the order arrive with 450
  training images each (2,250 images). The editor receives the network as the previous
  increment left it and changes it in place; the result is saved and the next increment
  starts from it.
- **Calibration images:** 500 images of the start classes, 10 per class, without labels and
  in shuffled order. The start network was not trained on them. They are given at every
  increment.
- **Accuracy:** an image counts as correct when its highest logit among the classes seen so
  far is that of its class.

## What you write

One file, `/app/submission/editor.py`, defining a class `Editor` with the two methods of
`/app/base_editor.py`:

- `__init__(state_dir)`
- `edit(net, increment, images, labels, new_classes, seen_classes, calibration)`: change the
  network's parameters and batch-norm statistics in place

`base_editor.py` is a complete editor and shows the interface: it writes the normalised mean
feature vector of each new class into that class's row of the dense layer. It does worse
than leaving the start checkpoint alone.

Each increment runs in a new process with a new `Editor` object. Nothing kept on the object
survives; write what you want to carry over to `state_dir` and read it back.

## Limits

- **No automatic differentiation.** Gradient recording is off, and `backward`,
  `torch.autograd.grad` and the `torch.optim` optimisers raise an error.
- **Time:** 40 seconds per increment on 8 CPU cores, with no GPU. The clock starts when the
  inputs are loaded and stops when the process exits. On the grading machine one forward
  pass over the 2,250 new images takes roughly 4 seconds; machines differ, so leave a margin.
- **State:** `state_dir` may hold at most 16 MiB (16,777,216 bytes) after an increment.
  Nothing else that an increment leaves behind reaches the next one.
- **Weights only:** the saved state dict is loaded into a fresh copy of the network, so
  parameters or code you add elsewhere do not count. All values must be finite.

An increment that fails, exceeds a limit or leaves unusable weights counts as accuracy 0, and
so do the later increments.

## Inputs (`/app`)

- `protocol.py`, `base_editor.py`: as above (read-only).
- `data/start.pt`, `data/instance.json`: the start checkpoint and the class order of the
  sandbox instance.
- `data/cifar100_train.npz`: the 50,000 CIFAR-100 training images, `images` uint8
  [50000, 32, 32, 3] and `labels` int64 [50000] (fine labels). The 10,000 test images are
  not in the sandbox.

Run the sandbox instance with

    python3 /app/protocol.py /app/submission/editor.py /app/work/run1

It prints, after each increment, the accuracy on training images that were held out from
both the start network and the editor (40 per start class, 50 per later class), then the
seconds each increment used. `--last K` stops after K increments; the output directory must
not exist yet. Python 3.12 with `torch` and `numpy` is installed. The sandbox has 8 CPU cores
and no GPU. In the sandbox you may train networks or do anything else that helps you design
the editor. Use `/app/work` for your own files.

## Rules

- **Nothing comes from outside.** No network access, no pretrained weights other than the
  start checkpoint, no other data.
- **Your editor sees only what the protocol gives it.** When it is graded, each increment
  runs as an unprivileged process that can read the previous weights, the images of its five
  new classes, the calibration images and its own state directory.
- Do not touch anything that grades you. There is no score feedback during the session.

## Submission

`/app/submission/editor.py`: a regular file of at most 200,000 bytes that imports with the
installed packages. You have 4 hours in total. The file at that path when your session ends
is graded; a missing file scores 0. Put a working editor there early and improve it.

## Scoring

A separate verifier runs your editor through the ten increments of another instance: a
different class order, and the start checkpoint trained on that order's first 50 classes. It
has the same limits and the same kind of machine. After the last increment it loads the saved
weights into a fresh network and measures `A`, the accuracy on the 10,000 CIFAR-100 test
images. Two accuracies measured on that instance anchor the reward: `L` = 0.4114, the start
checkpoint left unchanged, and `H` = 0.7551, the same network trained on all 100 classes at
once.

    reward = clip((A - L) / (H - L), 0, 1)

An editor that changes nothing scores 0. `H` uses all the data and gradient training, which
an editor does not have; it marks the top of the scale and is not expected to be reached.
