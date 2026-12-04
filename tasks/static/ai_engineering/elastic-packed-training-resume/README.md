# Elastic packed training resume

Recover a running CPU language-model trainer across a change in the number of workers. The request concerns a concrete model and dataset at a durable recovery point. Its output feeds subsequent language-model training and inference.

## Design evidence

| Dimension | Current evidence and uncertainty |
| --- | --- |
| Novelty | Training continuation combines model layout, update state, unfinished gradients and buffered input. The existing autoparallel sharding planner chooses an execution layout. The existing Recoil save/resume design concerns game simulation. Neither comparison establishes exhaustive novelty across public benchmarks. |
| Verifiability | An independent full-shaped dense AdamW implementation and a separate stream packer compute reference losses, state and logits. Every interrupted source group must first match that result on uninterrupted continuation. Numerical tolerance and the transfer/isolation boundaries require native verification. |
| Realism | The product uses CPU PyTorch Gloo processes, native Distributed Checkpoint sharded tensors, AdamW, stateful TorchData iteration, tied embeddings and actual causal language-model gradients. The generated training data are original token sequences with variable lengths. These workloads represent recovery incidents, not language-quality evaluations or fleet-scale pretraining. |
| Difficulty | A cut can split an update across workers and a record across packs. A change in world size changes tensor ownership, local gradient sums and queued data ownership simultaneously. A full DCP read, repartition, globally summed pending gradients and a rebuilt input cursor may solve the entire operation concisely. Rollback to the preceding boundary is legal. No human-week or model difficulty estimate is supported. |
| Initial feasibility | There are twelve fixed production-shaped CPU incidents and two separate debug controls. The full suite spans 1–4 ranks, widths 96–128, two to four decoder blocks, 96–257 target pairs per pack and 11–18 completed updates. Each incident continues multiple updates past the cut. The run time, numerical reproducibility and recovery cost of the full suite remain unmeasured. |

A standard framework loader is intentionally allowed. The reference reconstructs the destination with DCP, real loader states and summed pending gradients; a second control restores the previous committed state and replays. The diagnostic controls also test resetting optimizer moments, losing pending gradients, and discarding prefetched packs. The original uninterrupted and the independent dense execution distinguish an implementation defect from a bad candidate recovery.

## Reward

Every incident has four fixed checks. Exact resumed sample lineage contributes 0.20; subsequent per-pack loss values contribute 0.30; terminal trained weights and inference logits together contribute 0.25; terminal AdamW moments and update count contribute 0.25. Final reward is mean component credit over all twelve incidents. Raw score is the fraction of complete incidents, with exact per-component pass/total counts and attempted jobs. Formula identifier is `packedlm-continuation-components/v1`. A candidate-caused unusable checkpoint loses the incident. Missing/corrupted handover, missing trusted infrastructure, source/reference disagreement, cgroup OOM or failed trusted native execution invalidates publication. Replayed training-token counts and timings are diagnostic measurements. Correct recovery from the previous boundary can receive full reward. A cost-sensitive successor would need evidence of a real service requirement and measured separation.

## Runtime contracts and isolation

The operator receives the training runtime, contract and a command to produce its own example. The grader alone receives the fixed incident seed manifest, dense reference, comparison and component weights. A privileged collector hands over only the submitted Python modules in a bounded hash-checked receipt at `/var/lib/packed-handover`. Candidate conversion receives the immutable source corpus and the two original checkpoint directories. Original final observations, the reference model output, the grading code and the future score remain outside its namespace. Target state uses bounded JSON and non-executable safetensors. After validating the target's actual loader emissions through the continuation horizon, the grader serializes a clean equivalent loader state and runs trusted Gloo workers on the submitted numeric state. Receipt, namespace, resource and cleanup behavior remain subject to native testing.

**Hackability assessment — YELLOW / UNASSESSED.** Source checks exercise absent/corrupted transfers and catchable score publication rollback. Namespace startup, bootstrap identity, native process cleanup, blocked access to trusted observations, CPU/memory accounting, whole-container deadlines, large emitted checkpoint handling and normalization of equivalent legitimate loader states require independent and actual Linux checks. The native loader and unrestricted framework APIs are competing solutions. Timing telemetry alone does not establish a three- or five-times difficulty margin.

## Development log

### 2026-12-04

Implemented the independent trainer/reference and numerical verifier; two separate build contexts; bounded Python handover; a DCP/TorchData converter; a legal rollback control; and deliberate losses of cursor, optimizer or pending-gradient state. Prepared twelve full incidents plus two separately sized topology checks. Six bounded source tests passed, covering uneven parameter placement, pack boundaries, full scenario coverage, fixed score units, interrupted publication and transfer integrity. These source tests prohibited native Torch/TorchData imports; they do not establish model execution or native isolation. Docker builds and four Oddish baselines have not run. No qualification evidence is available.

The agent and grading images now share the same dependency stage. It verifies each Linux wheel before installing from local files. Seven bounded source checks passed, including offline cache hits, missing wheels and same-sized corruption. Exact Linux image builds remain pending.

The collector now invalidates an earlier handover before checking that all processes and threads belonging to the submission account have exited. It checks for further activity and for changes to source files before publishing. The packager rejects overlapping inputs and outputs, checkout destinations and symlink paths before creating a release. Fifteen bounded collector and packaging checks passed alongside the seven existing source checks. These tests used temporary files and mocked process operations. Linux process cleanup, image builds, full-workload controls and four Oddish baselines still require native evidence.
