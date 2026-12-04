"""Settings of this learner. One configuration for every stream."""

ACTIVATION = "relu"
NORMALIZATION = "none"
LEARNING_RATE = 1e-3
PULL_STRENGTH = 0.0
REPLAY = False
REPLAY_WEIGHT = 1.0
# Restrict the loss on new examples to the classes present in the batch.
MASK_NEW_LOSS = False
# Continual backpropagation: share of mature units replaced per step; 0 is off.
REPLACEMENT_RATE = 0.0001
MATURITY = 100
UTILITY_DECAY = 0.99
# Apply the pull every this many steps, scaled to the same total strength.
PULL_EVERY = 1
# Add replayed examples every this many steps.
REPLAY_EVERY = 1
