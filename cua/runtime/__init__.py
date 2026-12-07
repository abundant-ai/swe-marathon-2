"""Centralized CUA verifier runtime for SWE-Marathon v2."""

from runtime.backends import (
    CuaExplorer,
    PydanticAiExplorer,
    prune_screenshot_history,
)
from runtime.browser import BrowserSession
from runtime.desktop import DesktopSession
from runtime.executor import (
    CuaInfraError,
    Policy,
    RetryPolicy,
    run_cua,
    write_reward_outputs,
)
from runtime.judge import (
    MultimodalJudge,
    aggregate_verdicts,
    build_judge_payload,
    majority_decided,
    rejudge_run,
    select_shots_for_criterion,
)
from runtime.schema import (
    Criterion,
    CriterionVerdict,
    CuaReport,
    Rubric,
    SessionEvidence,
    SessionSpec,
    StepRecord,
    TokenUsage,
    load_rubric,
    status_from_score,
)
from runtime.session import (
    BashPolicy,
    ComputerSession,
    SessionDeadError,
    run_guarded_bash,
)
from runtime.target import AppTarget, TargetResetError

__all__ = [
    "AppTarget",
    "BashPolicy",
    "BrowserSession",
    "ComputerSession",
    "Criterion",
    "CriterionVerdict",
    "CuaExplorer",
    "CuaInfraError",
    "CuaReport",
    "DesktopSession",
    "MultimodalJudge",
    "Policy",
    "PydanticAiExplorer",
    "RetryPolicy",
    "Rubric",
    "SessionDeadError",
    "SessionEvidence",
    "SessionSpec",
    "StepRecord",
    "TargetResetError",
    "TokenUsage",
    "aggregate_verdicts",
    "build_judge_payload",
    "load_rubric",
    "majority_decided",
    "prune_screenshot_history",
    "rejudge_run",
    "run_cua",
    "run_guarded_bash",
    "select_shots_for_criterion",
    "status_from_score",
    "write_reward_outputs",
]
