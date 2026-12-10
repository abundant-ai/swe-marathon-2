"""rlspeed: a fixed RL method (PPO with Muon over a recurrent policy) on C environments.

Modules: config (env.ini), env (the environments), nets (the policy), method (the definition of
an epoch), philox (the action random numbers), digest and record (how a trainer reports its
epochs), audit (checks them), train (the slow trainer), run (the harness), evaluate (scores
saved policies).
"""
