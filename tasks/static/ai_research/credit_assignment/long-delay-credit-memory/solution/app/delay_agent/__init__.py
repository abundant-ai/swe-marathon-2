"""Event-memory planning agent for long-delay credit assignment.

``train(spec, env, seed)`` returns a policy. The agent

1. maps each observation to a discrete symbol (``tokens``);
2. summarizes the history as the sequence of symbol changes and the actions
   taken at them, plus the steps since the last change (``memory``);
3. aggregates transitions between these information states (``store``);
4. pools reward estimates so distractor noise cancels (``rewards``) and
   backs values up in one exact pass over the information states (``planner``);
5. explores with optimism at events and persistent deviations elsewhere (``explore``).
"""

from delay_agent.policy import EventPolicy
from delay_agent.train import train

__all__ = ["EventPolicy", "train"]
