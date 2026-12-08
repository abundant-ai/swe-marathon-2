# Progress log

All runs below were on the CPU (one core, one thread per numerical library) with
the standard budget of 3,000 episodes and 64 copies, evaluated on 1,000 episodes.
NR is the normalized return.

## 1. Choosing a direction

- Hypothesis: the tasks are finite POMDPs whose relevant history is a handful of
  moments where the observation changes (the cue, the junction, the key room, the
  switch room). If the agent remembers those moments and the time since the last
  one, the rest is a tabular planning problem, and an exact backward pass carries
  credit across any delay in one solve instead of one step per update.
- Decision: an event-memory planner. Memory: a trie of (symbol, action) events, at
  most 8 per episode. Credit: a learned reward and transition model solved exactly
  backward. No neural network, so the GPU is not needed.

## 2. First version and what broke

- Greedy on a model built from visited actions only locked onto WAIT in long
  corridors: untried actions had no value. Fix: at ordinary steps, repeat the
  previous action when the model has no data for the current state, and while
  exploring repeat one random action per symbol for a whole episode
  ("run continuation").
- Active T-maze at L = 100: exploration never stepped back far enough. Fix: R-max
  style optimism at event states (actions tried fewer than 3 times valued above
  the best known value), propagated through the backward pass. Used only while
  exploring; the returned policy has no optimism.
- Values above 1 at the turn: a maximum over noisy per-action cells. Fix: an
  additive reward model (symbol mean, action effect, steps effect, memory chain,
  interactions), each level kept only when it differs from its prediction by a
  z-test.
- Small cells with tiny sample variance passed the z-test by chance. Fix: floor
  each cell's noise at its parent's variance; treat a cell as exactly
  deterministic only after 3 samples with zero variance.
- Arm-entry actions split memory nodes so that the payoff cell had few samples.
  Fix: back off along trie ancestors before the cell level.
- Timeouts and payoffs mixed in the same cell: added the steps-since-event effect.
- Marked arms flipped sign at c = 100, sigma = 1: the pooled distractor means of the
  two arm symbols differed by chance, summed over about 100 steps. Fix: a root
  level per terminal flag so that symbol means pool to the global mean unless the
  z-test says otherwise.

## 3. Evaluation noise

- At sigma = 1 and c = 2,000 the sampled return has a standard deviation of about 45,
  so 1,000 evaluation episodes cannot resolve a unit payoff. delay_lab evaluates the
  expected return given each trajectory (noise left out), which is unbiased; I
  report that, and keep the sampled return in the records.

## 4. Results so far (seed 0, during development)

- Solved (NR 1.0): passive and active T-maze up to L = 1,500; marked delayed T-maze
  up to c = 2,000 at sigma = 1; unmarked at m = 250, c = 500 and m = 1,000,
  c = 2,000; key-to-door with inventory not shown up to D = 1,998 at scale 1, and
  D = 498 at scale 2; causal switch with 4 switches at D = 1,999, with jitter
  500-1,000 and 1,000-1,999, and with 8 switches at sigma = 2.
- Failed: causal switch with the payoff split into 4 payments (NR -0.33, decision
  accuracy 0). See experiments/out/map.jsonl for the 3-seed runs and the twin
  diagnosis.
- Weakness found on a task shape I built myself (a cue, then a 50-step blank phase,
  3 levers, delay 100, sigma 1): NR 0.52. Irrelevant actions in the blank phase
  create many event nodes and dilute the data per memory chain. Not fixed;
  options: select event components by forward selection, or drop actions from
  events whose observation does not change.

## 5. Final runs (3 seeds, twins, ablations)

- 31 public instances x 3 seeds: 30 solved by median. The active T-maze without
  shaping (L = 250) fails on every seed; twins say credit (memory twin 1.0,
  credit twin 0.02): exploration never values the step back. Five instances
  lose one seed each (marked c500, split payoff, unmarked (250, 100), (250, 500),
  (1,000, 1,000)). See report/paper.md section 4.
- Ablations, 2 seeds: pooling is what solves the noisy delays; optimism is what
  solves the active T-maze; one event is enough for key-to-door and the switch.
- References ddqn_lstm and ppo_gae, untuned, seed 0, small T-mazes: ddqn_lstm
  solves passive L10 only.

## 6. Not done

- Tuning and mapping the references; cue-swap tests; learning curves.
