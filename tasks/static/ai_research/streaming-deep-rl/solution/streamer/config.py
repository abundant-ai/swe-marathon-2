"""The single hyperparameter configuration.

Every value here is fixed, and the same value is used on every task.  One thing
is selected by the *kind* of the action space rather than shared - the step-size
scheme of the action-value learner, and the learning rate and output gain that
go with it - because a discrete action-value learner and a continuous
actor-critic are different algorithms: one action space is a count and the other
a bounded vector, and their networks have different geometry (the action-value
network of an image task carries 131,200 hidden values against 774 at its
output, so a step size normalised over the whole vector starves the output by a
factor of thirteen, while for a vector observation the two are comparable).
Both sets below are constants with one value each; neither depends on the task,
the run, the seed or the operating conditions.
"""

# ---- discounting and credit assignment -------------------------------------
GAMMA = 0.995  # discount of the actor-critic, for continuous actions
GAMMA_DISCRETE = 0.99  # discount of the action-value learner
LAMBDA_VALUE = 0.9  # value eligibility trace decay, multiplied by GAMMA
LAMBDA_ACTION = 0.9  # policy eligibility trace decay, multiplied by GAMMA
DELTA_CLIP = 5.0
DELTA_NORMALISATION = 1  # 1: TD error in units of its own running standard deviation
ADVANTAGE_IN_TRACE = (
    0  # 1: weight each trace step by its own error (measured much worse)
)

# ---- network ---------------------------------------------------------------
HIDDEN = 128  # matches runner.budget.HIDDEN
CONV_FILTERS = 16
CONV_KERNEL = 3
OUTPUT_SCALE = 0.01  # output layers start near zero
OUTPUT_GAIN_VALUE = 100.0  # extra step size for the output layer of the value head
OUTPUT_GAIN_ACTION = 1.0  # extra step size for the output layer of the policy head

# ---- the discrete (action-value) learner ------------------------------------
STEP_SIZE_MODE_DISCRETE = 1  # per-parameter trace normalisation
LEARNING_RATE_DISCRETE = 0.0001
OUTPUT_GAIN_DISCRETE = 100.0
EPSILON_START = 0.05
EPSILON_END = 0.05
EPSILON_DECAY_STEPS = 50_000

# ---- the continuous (actor-critic) learner ----------------------------------
STEP_SIZE_MODE = 0  # global trace normalisation
LEARNING_RATE_VALUE = 0.01
LEARNING_RATE_ACTION = 0.005

# ---- exploration width of the continuous policy -----------------------------
EXPLORE_SCALE = 0.4  # initial Gaussian sigma in pre-squash units
SIGMA_LEARNING = 0  # 1: train the width, 0: keep it at EXPLORE_SCALE
SIGMA_FLOOR = 0.05
SIGMA_CEILING = 1.5
ENTROPY_WEIGHT = 0.0  # weight of the analytic entropy bonus in the actor

# ---- step size -------------------------------------------------------------
STEP_DECAY = 0.99  # decay of the per-parameter step-size statistic
STEP_FLOOR = 1e-4  # floor of the per-parameter division
LEARNING_RATE_DECAY = (
    0.0  # steps over which the learning rate halves; 0 keeps it constant
)
MAX_STEP = 0.5  # largest total L2 movement one update may make
TRACE_NORM_FLOOR = 1e-8

# ---- robustness ------------------------------------------------------------
HOLD_OBSERVATION = 1  # act on the last received observation while it is dropped out
SKIP_DROPOUT_UPDATES = (
    0  # 1: learn nothing from a transition whose observation was dropped out
)
NORM_HORIZON = 10_000.0  # samples over which the running statistics saturate
NORM_CLIP = 5.0  # standardised observations are clipped to this many deviations

# ---- settling at the end of a run -------------------------------------------
SETTLE_FROM = 0.85  # fraction of the run after which the learner settles
SETTLE_OVER = 0.04  # fraction of the run the settling takes
SETTLE_SIGMA = 1.0  # factor on the exploration width once settled; 1 keeps it
SETTLE_EPSILON = 0.2  # factor on the exploration rate once settled; 1 keeps it
SETTLE_RATE = (
    1.0  # factor on the actor-critic learning rates once settled; 1 keeps them
)
SETTLE_RATE_DISCRETE = (
    0.1  # factor on the action-value learning rate once settled; 1 keeps it
)

# ---- change of interface -----------------------------------------------------
CHANGE_RESPONSE = (
    2  # 0: none, 1: restart statistics and traces, 2: also re-initialise the networks
)
CHANGE_WARMUP = 10_000.0  # samples before a detector may fire: a full horizon of the long-run statistics
CHANGE_FLOOR = 0.2  # a dimension counts as at least this fraction of the mean magnitude
CHANGE_PROFILE_HORIZON = 3200.0  # samples the recent profile averages over: long, so a passing change of gait does not fire it
CHANGE_PROFILE = 0.23  # root mean square shift of the scale-free profile that fires the vector detector
CHANGE_LEVEL_HORIZON = 400.0  # samples the recent level averages over
CHANGE_LEVEL = 1.0  # shift of the log mean magnitude that fires it
CHANGE_PEAK = 0.02  # shift of the log of the largest pixel magnitude that fires the image detector
CHANGE_PEAK_HORIZON = 20.0  # frames the recent peak averages over
