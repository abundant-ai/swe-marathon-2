"""Native-sidecar configuration, lifecycle, and trust-boundary regressions."""

import asyncio
import json
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

pytest.importorskip("modal")
from harbor.environments.base import ExecResult
from harbor.environments.modal import ModalEnvironment, _ModalDirect
from harbor.environments.modal_sidecars.config import (
    NativeSidecarsConfig,
    SidecarSpec,
    load_config,
)
from harbor.environments.modal_sidecars.strategy import (
    ModalNativeSidecars,
    service_command,
)
from harbor.models.task.config import EnvironmentConfig, NetworkMode, NetworkPolicy
from harbor.models.trial.paths import TrialPaths
from modal import App, Image, Sandbox
from modal.sandbox import SidecarContainer


def service_definition() -> dict[str, object]:
    """Return a minimal explicit service definition for configuration tests."""
    return {
        "image": "python:3.12-slim",
        "environment": {"SERVICE_ONLY": "yes"},
        "healthcheck": {
            "command": ["true"],
            "timeout_sec": 0.02,
            "interval_sec": 0.001,
        },
    }


def make_environment(root: Path, *, no_network: bool = False) -> ModalEnvironment:
    """Create a GPU task selecting native services despite an existing Compose file.

    Args:
        root: Temporary task directory.
        no_network: Whether main should block external egress completely.

    Returns:
        An unstarted Harbor environment with separate main/service environments.
    """
    environment = root / "environment"
    environment.mkdir(parents=True)
    (environment / "Dockerfile").write_text("FROM python:3.12-slim\nWORKDIR /app\n")
    (environment / "docker-compose.yaml").write_text("services:\n  main: {}\n")
    (environment / "modal-sidecars.yaml").write_text(
        json.dumps(
            {
                "main_environment": {"DATABASE_HOST": "database"},
                "sidecars": {"database": service_definition()},
            }
        )
    )
    paths = TrialPaths(trial_dir=root / "trial")
    paths.mkdir()
    return ModalEnvironment(
        environment_dir=environment,
        environment_name="native-test",
        session_id=root.name,
        trial_paths=paths,
        task_env_config=EnvironmentConfig(gpus=1, gpu_types=["L4"]),
        network_policy=NetworkPolicy(
            network_mode=NetworkMode.NO_NETWORK
            if no_network
            else NetworkMode.ALLOWLIST,
            allowed_hosts=[] if no_network else ["api.openai.com"],
        ),
        persistent_env={"MAIN_ONLY": "test-value"},
        modal_sidecars_file="modal-sidecars.yaml",
    )


def strategy_for(env: ModalEnvironment) -> ModalNativeSidecars:
    """Narrow the selected strategy and assert that the native route was used.

    Args:
        env: Environment constructed by make_environment.

    Returns:
        Its native sidecar strategy.
    """
    assert isinstance(env._strategy, ModalNativeSidecars)
    return env._strategy


def attach_mock_sandbox(env: ModalEnvironment) -> tuple[MagicMock, MagicMock]:
    """Attach SDK doubles to exercise service creation without cloud resources.

    Args:
        env: Environment receiving a mocked sandbox handle.

    Returns:
        Sandbox and sidecar doubles with async lifecycle methods.
    """
    sidecar = MagicMock(spec=SidecarContainer)
    sidecar.terminate.aio = AsyncMock()
    sandbox = MagicMock(spec=Sandbox)
    sandbox._experimental_sidecars.create.aio = AsyncMock(return_value=sidecar)
    sandbox.wait.aio = AsyncMock()
    env._sandbox = cast(Sandbox, sandbox)
    strategy_for(env)._images["database"] = cast(Image, MagicMock(spec=Image))
    return sandbox, sidecar


@pytest.mark.parametrize(
    "field",
    ["volumes", "privileged", "read_only", "mem_limit", "cpus", "secrets", "gpu"],
)
def test_unsupported_service_controls_are_rejected(field: str) -> None:
    """Reject controls the native SDK cannot enforce rather than dropping them."""
    with pytest.raises(ValidationError, match="Extra inputs"):
        SidecarSpec.model_validate({**service_definition(), field: True})


@pytest.mark.parametrize(
    "name", ["main", "../../escape", "UPPER", "bad.name", "trailing-"]
)
def test_service_names_are_validated(name: str) -> None:
    """Prevent reserved names and invalid private-network hostnames."""
    with pytest.raises(ValidationError, match="Invalid native sidecar name"):
        NativeSidecarsConfig.model_validate({"sidecars": {name: service_definition()}})


def test_service_user_requires_an_explicit_command() -> None:
    """Do not claim to change the identity of an inherited opaque image command."""
    with pytest.raises(ValidationError, match="explicit command"):
        SidecarSpec.model_validate({**service_definition(), "user": "10002:10002"})


def test_service_launch_drops_privileges_without_shell_interpolation() -> None:
    """Preserve literal arguments while dropping UID, GID, groups, and privilege gains."""
    spec = SidecarSpec.model_validate(
        {
            **service_definition(),
            "user": "10002:10002",
            "command": ["python", "service.py", "$(not-a-command)"],
        }
    )
    assert service_command(spec) == [
        "setpriv",
        "--reuid",
        "10002",
        "--regid",
        "10002",
        "--clear-groups",
        "--no-new-privs",
        "--",
        "python",
        "service.py",
        "$(not-a-command)",
    ]


def test_build_paths_cannot_escape_environment(tmp_path: Path) -> None:
    """Reject traversal and symlinks before a builder can read external files."""
    root = tmp_path / "environment"
    root.mkdir()
    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    (root / "escape").symlink_to(tmp_path, target_is_directory=True)
    for path in ("..", "escape", str(tmp_path)):
        spec = {"build": path, "healthcheck": {"command": ["true"]}}
        (root / "native.yaml").write_text(json.dumps({"sidecars": {"database": spec}}))
        with pytest.raises(ValueError, match="must stay inside"):
            load_config(root, "native.yaml")


def test_native_route_preserves_gpu_and_main_env(tmp_path: Path) -> None:
    """Select SDK services and keep task credentials confined to main startup."""
    env = make_environment(tmp_path)
    strategy = strategy_for(env)
    assert not env._compose_mode and not env._vm_runtime_enabled
    assert env.capabilities.gpus and env.capabilities.network_allowlist
    assert env._workdir == "/app"
    assert env._startup_env() == {
        "MAIN_ONLY": "test-value",
        "DATABASE_HOST": "database",
    }
    assert strategy.config.sidecars["database"].environment == {"SERVICE_ONLY": "yes"}
    assert env._compose_service_transport("database") is strategy


async def test_images_are_built_before_sandbox_creation(tmp_path: Path) -> None:
    """Ensure both image builds finish before restricted runtime creation."""
    env = make_environment(tmp_path)
    strategy = strategy_for(env)
    sandbox, _ = attach_mock_sandbox(env)
    events: list[str] = []
    main_image = MagicMock(spec=Image)
    service_image = MagicMock(spec=Image)

    async def build_main(app: App) -> Image:
        """Record the main build and return its hydrated SDK image."""
        events.append("main-built")
        return cast(Image, main_image)

    async def build_service(spec: SidecarSpec, force_build: bool) -> Image:
        """Record the service build without contacting a registry."""
        events.append("service-built")
        return cast(Image, service_image)

    async def create_sandbox(**kwargs: object) -> Sandbox:
        """Assert build ordering at the runtime creation boundary."""
        assert set(events) == {"main-built", "service-built"}
        events.append("sandbox-created")
        return cast(Sandbox, sandbox)

    main_image.build.aio = AsyncMock(side_effect=build_main)
    with (
        patch(
            "harbor.environments.modal.App.lookup.aio",
            AsyncMock(return_value=MagicMock(spec=App)),
        ),
        patch(
            "harbor.environments.modal.Image.from_dockerfile", return_value=main_image
        ),
        patch.object(strategy, "_build_sidecar", side_effect=build_service),
        patch.object(env, "_create_sandbox", side_effect=create_sandbox),
        patch.object(env, "ensure_dirs", AsyncMock()),
        patch.object(strategy, "_wait_ready", AsyncMock()),
    ):
        await env.start(force_build=False)
    assert events[-1] == "sandbox-created"


async def test_sidecar_creation_has_independent_policy_and_no_main_secrets(
    tmp_path: Path,
) -> None:
    """Explicitly close sidecar egress and never inherit the main credential bag."""
    env = make_environment(tmp_path)
    strategy = strategy_for(env)
    sandbox, _ = attach_mock_sandbox(env)
    with (
        patch.object(_ModalDirect, "start", AsyncMock()),
        patch.object(strategy, "_wait_ready", AsyncMock()),
    ):
        await env.start(False)
    kwargs = sandbox._experimental_sidecars.create.aio.call_args.kwargs
    assert kwargs["env"] == {"SERVICE_ONLY": "yes"}
    assert kwargs["secrets"] == [] and kwargs["volumes"] == {}
    assert kwargs["outbound_cidr_allowlist"] == []
    assert kwargs["outbound_domain_allowlist"] == []
    assert kwargs["include_oidc_identity_token"] is False


async def test_no_network_keeps_only_internal_service_connectivity(
    tmp_path: Path,
) -> None:
    """Use empty external allowlists rather than removing the service network."""
    env = make_environment(tmp_path, no_network=True)
    with (
        patch("harbor.environments.modal.Sandbox.create.aio", AsyncMock()) as create,
        patch.object(env, "_secrets_config", return_value=[]),
    ):
        await env._create_sandbox()
    kwargs = create.call_args.kwargs
    assert kwargs["block_network"] is False
    assert kwargs["outbound_cidr_allowlist"] == []
    assert kwargs["gpu"] == "L4:1"


@pytest.mark.parametrize("cancelled", [False, True])
async def test_failed_or_cancelled_start_tears_down_the_pair(
    tmp_path: Path, cancelled: bool
) -> None:
    """A readiness failure or cancellation must not leave a billed sandbox running."""
    env = make_environment(tmp_path)
    strategy = strategy_for(env)
    sandbox, _ = attach_mock_sandbox(env)
    failure = asyncio.CancelledError() if cancelled else RuntimeError("unhealthy")
    # Fail creation directly to exercise cancellation propagation as well as errors.
    sandbox._experimental_sidecars.create.aio = AsyncMock(side_effect=failure)
    with (
        patch.object(_ModalDirect, "start", AsyncMock()),
        patch.object(env, "_terminate_sandbox", AsyncMock()) as terminate,
        pytest.raises(type(failure)),
    ):
        await env.start(False)
    terminate.assert_awaited_once()
    assert env._sandbox is None and strategy.sidecars == {}


async def test_healthcheck_deadline_is_bounded(tmp_path: Path) -> None:
    """Repeated unhealthy exits stop at the service's configured readiness deadline."""
    strategy = strategy_for(make_environment(tmp_path))
    with (
        patch.object(
            strategy, "_run", AsyncMock(return_value=ExecResult(return_code=1))
        ),
        pytest.raises(RuntimeError, match="failed readiness"),
    ):
        await strategy._wait_ready("database", strategy.config.sidecars["database"])


async def test_provider_startup_stall_respects_build_deadline(tmp_path: Path) -> None:
    """Bound a provider's hanging startup call and terminate any known sandbox."""
    env = make_environment(tmp_path)
    env.task_env_config.build_timeout_sec = 0.01
    attach_mock_sandbox(env)

    async def stalled_start(force_build: bool) -> None:
        """Represent a provider call that never finishes before cancellation."""
        await asyncio.Event().wait()

    with (
        patch.object(_ModalDirect, "start", side_effect=stalled_start),
        patch.object(env, "_terminate_sandbox", AsyncMock()) as terminate,
        pytest.raises(TimeoutError),
    ):
        await env.start(False)
    terminate.assert_awaited_once()
    assert env._sandbox is None


async def test_service_exec_does_not_merge_main_credentials(tmp_path: Path) -> None:
    """Per-service commands receive only explicitly supplied overrides."""
    env = make_environment(tmp_path)
    strategy = strategy_for(env)
    with patch.object(
        strategy, "_run", AsyncMock(return_value=ExecResult(return_code=0))
    ) as run:
        await env.service_exec("true", service="database", env={"COMMAND_ONLY": "yes"})
    assert run.call_args.kwargs["env"] == {"COMMAND_ONLY": "yes"}


async def test_download_targets_sidecar_filesystem(tmp_path: Path) -> None:
    """Artifact collection must not copy database files through the main container."""
    env = make_environment(tmp_path)
    _, sidecar = attach_mock_sandbox(env)
    sidecar.filesystem.copy_to_local.aio = AsyncMock()
    strategy_for(env).sidecars["database"] = cast(SidecarContainer, sidecar)
    await env.service_download_file("/db/data", tmp_path / "data", service="database")
    sidecar.filesystem.copy_to_local.aio.assert_awaited_once_with(
        "/db/data", tmp_path / "data"
    )


async def test_stop_service_keeps_main_running(tmp_path: Path) -> None:
    """Stopping Chroma removes its handle without terminating the main sandbox."""
    env = make_environment(tmp_path)
    sandbox, sidecar = attach_mock_sandbox(env)
    strategy = strategy_for(env)
    strategy.sidecars["database"] = cast(SidecarContainer, sidecar)
    await env.stop_service("database")
    sidecar.terminate.aio.assert_awaited_once()
    assert env._sandbox is sandbox and strategy.sidecars == {}


def test_fresh_environments_do_not_share_sidecar_state(tmp_path: Path) -> None:
    """Development and verification own different service handles and image maps."""
    development = strategy_for(make_environment(tmp_path / "development"))
    verification = strategy_for(make_environment(tmp_path / "verification"))
    development.sidecars["database"] = cast(
        SidecarContainer, MagicMock(spec=SidecarContainer)
    )
    assert verification.sidecars == {} and verification._images == {}


async def test_cleanup_failure_preserves_handle_for_retry(tmp_path: Path) -> None:
    """Keep the live resource identity when the termination request fails."""
    env = make_environment(tmp_path)
    sandbox, sidecar = attach_mock_sandbox(env)
    strategy = strategy_for(env)
    strategy.sidecars["database"] = cast(SidecarContainer, sidecar)
    with (
        patch.object(
            env,
            "_terminate_sandbox",
            AsyncMock(side_effect=RuntimeError("unavailable")),
        ),
        pytest.raises(RuntimeError, match="unavailable"),
    ):
        await env.stop(True)
    assert env._sandbox is sandbox and strategy.sidecars["database"] is sidecar
    with patch.object(env, "_terminate_sandbox", AsyncMock()):
        await env.stop(True)
    assert env._sandbox is None and strategy.sidecars == {}
