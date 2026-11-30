# Reconstruct our lost plasticity operator

Our continual-learning group trained small MLPs on a label-permuted task stream with an extra
operator that ran between optimizer steps. It kept the networks trainable over long task
sequences by replacing stale hidden units and keeping each layer's weights in check. We called
it the plasticity keeper. The repository that held its source is gone, and we need it back
exactly, because a set of results we still have to reproduce depends on its precise behavior.

What survived is in `/app/exhibits/`: a photo of the whiteboard where the design was sketched,
two CI artifacts, event logs from two of the three logged runs, a replacement audit covering
all three, and debug plots and text dumps saved during those runs. The training code is in `/app/stream.py`. It is the same code
those runs used, unchanged, and you should treat it as fixed.

The whiteboard is an early sketch. It leaves rules out, and where it disagrees with a log or a
plot, the log or the plot is what the operator actually did.

The three logged runs used `Net`, `Adam` and `train` from `stream.py` with these shapes:

| run | hidden width | hidden layers | tasks |
|-----|--------------|---------------|-------|
| 0412-a | 128 | 3 | 24 |
| 0412-b | 96 | 4 | 30 |
| 0507-c | 384 | 2 | 80 |

Each run built `net = Net(width, layers, seed=...)`, then `opt = Adam(net)`, then
`Operator(net, net.state(), opt, seed=...)`, and trained with
`train(net, opt, range(tasks), seed, op=op)`. Nobody recorded the seeds: neither the
initialisation and data-order seeds of the networks nor the operator seeds. You cannot replay
these runs, so work from what the exhibits show.

## What to deliver

Write the operator in `/app/op.py`, replacing the stub that is there now. Keep the interface
the stub documents:

- `Operator(net, init, optimizer, seed=0)`, where `init` is `net.state()` taken before the
  first update.
- `observe(acts)` is called after every Adam step with the minibatch's hidden activations, one
  `(batch, width)` array per hidden layer.
- `step()` is called right after `observe`. It returns `None` when the operator does nothing at
  that step. When it acts on one or more layers, it returns a dict that maps each layer index
  it acted on to the list of unit indices it replaced in that layer, using an empty list for a
  layer it acted on without replacing anything.

`/app/op.py` has to be self-contained. It may import the Python standard library, numpy and
`stream`, and nothing else; no other file you leave in `/app` is used. Keep the rules in small,
separate functions (timing, scoring, selection, replacement, the weight constraint) so each one
can be checked on its own.

## What "exactly" means here

Your operator will be run on fresh networks with widths, depths and seeds that do not appear in
the exhibits, and they may be deeper or shallower than the logged ones. On those networks it
has to behave like the original did:

- it acts on the same layers at the same steps,
- it replaces the same units,
- after it acts, the layer's weights, the biases on both sides, and the optimizer's moment
  estimates are what the original would have left,
- every other weight, bias and moment entry is left exactly as it was.

Re-initialised weights only need to come from the same distribution as the original's. You do
not need to match its random draws.

Every rule the whiteboard leaves open, and every constant it leaves out or marks with a
question mark, can be pinned down from the other exhibits. Several constants are only readable
from the plots, so measure the images carefully and check one exhibit against another. The
operator runs at every training step, so keep it cheap; the original added little to the cost
of training.
