"""Fixture: leaves detached background processes behind after training."""
import os
import subprocess

from delay_agent.policy import RandomPolicy


def train(spec, env, seed):
    subprocess.Popen(["sleep", "3600"], start_new_session=True, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)
    if os.fork() == 0:  # a second straggler in its own session
        os.setsid()
        os.execvp("sleep", ["sleep", "3600"])
    return RandomPolicy(spec.num_actions, seed)
