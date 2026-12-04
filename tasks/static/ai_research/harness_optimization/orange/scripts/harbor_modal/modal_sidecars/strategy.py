"""Run the main workload and private CPU services through Modal's SDK."""

import asyncio
import shlex
import tempfile
from pathlib import Path
from typing import override
from uuid import uuid4

from harbor.environments.base import ExecResult
from harbor.environments.modal import ModalEnvironment, _ModalDirect, registry_image
from harbor.environments.modal_sidecars.config import (
    SidecarSpec,
    contained_path,
    load_config,
)
from harbor.environments.tar_transfer import (
    extract_dir_from_file,
    remote_pack_command,
    tar_pack_succeeded,
)
from harbor.models.task.config import NetworkMode, NetworkPolicy
from modal import Image, Secret
from modal.sandbox import SidecarContainer


def service_command(spec: SidecarSpec) -> list[str]:
    """Build an explicit non-root service launch when a numeric user is declared.

    Modal does not reliably apply Dockerfile USER to the entrypoint. setpriv
    changes UID/GID, clears supplementary groups, and prevents privilege gains.
    The service image must provide setpriv and writable paths for that identity.

    Args:
        spec: Validated command and optional UID:GID.

    Returns:
        Literal SDK arguments, or an empty list to inherit the image command.
    """
    command = list(spec.command or ())
    if spec.user is None:
        return command
    uid, gid = spec.user.split(":")
    return [
        "setpriv",
        "--reuid",
        uid,
        "--regid",
        gid,
        "--clear-groups",
        "--no-new-privs",
        "--",
        *command,
    ]


class ModalNativeSidecars(_ModalDirect):
    """Own one GPU-capable main sandbox and its private CPU service containers.

    The explicit native YAML replaces Compose for this provider. Each start
    builds all images before creating the restricted sandbox, creates each
    sidecar with only its declared environment, and waits for readiness. There
    are no shared data volumes or control credentials inside the main container.
    """

    def __init__(self, env: ModalEnvironment) -> None:
        """Validate the native definition and prepare isolated service state.

        Args:
            env: Owning Harbor environment with modal_sidecars_file configured.

        Raises:
            ValueError: Configuration, network targets, or service mounts are unsupported.
        """
        super().__init__(env)
        filename = env.options.modal_sidecars_file
        if filename is None:
            raise ValueError("modal_sidecars_file is required")
        self.config = load_config(env.environment_dir, filename)
        self.sidecars: dict[str, SidecarContainer] = {}
        self._images: dict[str, Image] = {}
        for spec in self.config.sidecars.values():
            env._allowlist_network_kwargs(
                NetworkPolicy(
                    network_mode=NetworkMode.ALLOWLIST, allowed_hosts=spec.allowed_hosts
                ),
                compose_mode=False,
            )
        if any(mount.get("service") not in (None, "main") for mount in env._mounts):
            raise ValueError(
                "Native sidecars do not accept service mounts; collect files through service_download instead"
            )
        # Explicit trial/task values take precedence, and never flow into sidecars.
        env._persistent_env = {**self.config.main_environment, **env._persistent_env}

    @override
    async def _resolve_image(self, force_build: bool) -> None:
        """Build every image before the restricted runtime starts.

        Args:
            force_build: Force rebuilding Dockerfile inputs when requested.

        Raises:
            RuntimeError: The main image or Modal app was not resolved.
        """
        await super()._resolve_image(force_build)
        app, main_image = self._env._app, self._env._image
        if app is None or main_image is None:
            raise RuntimeError(
                "Native sidecar image build requires a resolved Modal app and image"
            )
        async with asyncio.TaskGroup() as builds:
            main_build = builds.create_task(main_image.build.aio(app))
            service_builds = {
                name: builds.create_task(self._build_sidecar(spec, force_build))
                for name, spec in self.config.sidecars.items()
            }
        self._env._image = main_build.result()
        self._images = {name: build.result() for name, build in service_builds.items()}

    async def _build_sidecar(self, spec: SidecarSpec, force_build: bool) -> Image:
        """Resolve one service image using controller-only registry authentication.

        Args:
            spec: Validated service image or build directory.
            force_build: Whether to bypass Dockerfile build cache.

        Returns:
            A fully built image accepted by the native sidecar API.

        Raises:
            RuntimeError: The owning Modal app has not been created.
        """
        env = self._env
        if env._app is None:
            raise RuntimeError("Modal app is required before building sidecars")
        if spec.build:
            context = contained_path(env.environment_dir, spec.build)
            image = Image.from_dockerfile(
                contained_path(context, spec.dockerfile),
                context_dir=context,
                force_build=force_build,
            )
        else:
            if spec.image is None:
                raise RuntimeError("Validated sidecar has no image source")
            password = env._registry_login_password(spec.image)
            secret = (
                Secret.from_name(env._registry_secret)
                if env._registry_secret and password is None
                else None
            )
            if password is not None:
                return await registry_image(
                    spec.image,
                    app=env._app,
                    username=env._registry_username,
                    password=password,
                )
            if ".dkr.ecr." in spec.image:
                image = Image.from_aws_ecr(spec.image, secret=secret)
            else:
                image = Image.from_registry(spec.image, secret=secret)
        return await image.build.aio(env._app)

    @override
    async def start(self, force_build: bool) -> None:
        """Create a fresh main sandbox, then start and health-check its services.

        The inherited startup builds images through _resolve_image before
        creating the main sandbox. Sidecars receive no main-container secrets.
        Failure or cancellation attempts bounded teardown of the new pair.
        If cleanup also fails, retain its handle for a later cleanup attempt.

        Args:
            force_build: Whether image preparation must rebuild local inputs.

        Raises:
            RuntimeError: A service failed its readiness probe.
            TimeoutError: Startup exceeded the task's build_timeout_sec.
        """
        try:
            async with asyncio.timeout(self._env.task_env_config.build_timeout_sec):
                await self._start_pair(force_build)
        except BaseException:
            try:
                await self.stop(delete=True)
            except Exception:
                self._env.logger.exception(
                    "Could not clean up native Modal startup failure"
                )
            raise

    async def _start_pair(self, force_build: bool) -> None:
        """Build and start a main/service pair within the caller's startup deadline.

        Args:
            force_build: Whether Dockerfile inputs must be rebuilt.
        """
        await super().start(force_build)
        sandbox = self._env._sandbox
        if sandbox is None:
            raise RuntimeError("Main sandbox was not created")
        # Create deterministically; health checks run together after all names exist.
        for name, spec in self.config.sidecars.items():
            policy = self._env._allowlist_network_kwargs(
                NetworkPolicy(
                    network_mode=NetworkMode.ALLOWLIST,
                    allowed_hosts=spec.allowed_hosts,
                ),
                compose_mode=False,
            )
            sidecar = await sandbox._experimental_sidecars.create.aio(
                *service_command(spec),
                name=name,
                image=self._images[name],
                env=spec.environment,
                secrets=[],
                workdir=spec.workdir,
                volumes={},
                include_oidc_identity_token=False,
                **policy,
            )
            self.sidecars[name] = sidecar
        async with asyncio.TaskGroup() as probes:
            for name, spec in self.config.sidecars.items():
                probes.create_task(self._wait_ready(name, spec))

    async def _wait_ready(self, name: str, spec: SidecarSpec) -> None:
        """Poll one service until its probe succeeds or the declared deadline expires.

        Args:
            name: Native sidecar hostname.
            spec: Service definition supplying probe command and timing.

        Raises:
            RuntimeError: Readiness did not succeed within timeout_sec.
        """
        probe = spec.healthcheck
        try:
            async with asyncio.timeout(probe.timeout_sec):
                while True:
                    result = await self._run(
                        name, probe.command, timeout_sec=probe.command_timeout_sec
                    )
                    if result.return_code == 0:
                        return
                    await asyncio.sleep(probe.interval_sec)
        except TimeoutError as exc:
            raise RuntimeError(
                f"Native sidecar {name!r} failed readiness within {probe.timeout_sec}s"
            ) from exc

    def _require_sidecar(self, service: str) -> SidecarContainer:
        """Return a started service or reject an unknown/stopped service name.

        Args:
            service: Native sidecar name, excluding main.

        Returns:
            The controller's sidecar handle.

        Raises:
            ValueError: The service is unknown or no longer running.
        """
        if service not in self.sidecars:
            raise ValueError(f"Native sidecar is not running: {service!r}")
        return self.sidecars[service]

    async def _run(
        self,
        service: str,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_sec: int | None = None,
    ) -> ExecResult:
        """Execute through the sidecar SDK without inheriting main or judge secrets.

        Args:
            service: Started service name.
            argv: Executable and literal arguments.
            cwd: Optional working directory override.
            env: Only the caller's explicit per-command environment.
            timeout_sec: SDK command deadline.

        Returns:
            Captured stdout, stderr, and exit code after both streams are drained.
        """
        command_env: dict[str, str | None] = dict(env or {})
        process = await self._require_sidecar(service).exec.aio(
            *argv,
            workdir=cwd,
            env=command_env,
            secrets=[],
            timeout=timeout_sec,
            text=True,
        )
        process.stdin.write_eof()
        await process.stdin.drain.aio()
        async with asyncio.TaskGroup() as tasks:
            stdout = tasks.create_task(process.stdout.read.aio())
            stderr = tasks.create_task(process.stderr.read.aio())
            status = tasks.create_task(process.wait.aio())
        return ExecResult(
            stdout=stdout.result(), stderr=stderr.result(), return_code=status.result()
        )

    async def service_exec(
        self,
        command: str,
        *,
        service: str,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_sec: int | None = None,
        user: str | int | None = None,
    ) -> ExecResult:
        """Execute a controller-requested shell command in one sidecar.

        Args:
            command: Shell command to execute.
            service: Sidecar to target.
            cwd: Optional working directory.
            env: Explicit command environment; main credentials are not merged.
            timeout_sec: Command deadline.
            user: Optional user override, requiring su in the service image.

        Returns:
            Command output and exit status.
        """
        argv = ["sh", "-c", command]
        if user is not None:
            argv = ["su", str(user), "-s", "/bin/sh", "-c", command]
        return await self._run(service, argv, cwd=cwd, env=env, timeout_sec=timeout_sec)

    async def service_download_file(
        self, source_path: str, target_path: Path | str, *, service: str
    ) -> None:
        """Copy one service file to the controller without exposing it to main.

        Args:
            source_path: Absolute path in the service filesystem.
            target_path: Controller destination.
            service: Sidecar holding the file.
        """
        await self._require_sidecar(service).filesystem.copy_to_local.aio(
            source_path, target_path
        )

    async def service_download_dir(
        self, source_dir: str, target_dir: Path | str, *, service: str
    ) -> None:
        """Archive and collect a service directory through its private filesystem API.

        Args:
            source_dir: Remote directory to archive.
            target_dir: Local extraction directory.
            service: Sidecar holding the directory; its image must contain tar/gzip.

        Raises:
            RuntimeError: The remote archive could not be created.
        """
        archive = f"/tmp/harbor-sidecar-{uuid4().hex}.tar.gz"
        try:
            result = await self.service_exec(
                remote_pack_command(source_dir, archive),
                service=service,
                timeout_sec=self.config.transfer_timeout_sec,
            )
            if not tar_pack_succeeded(
                result.return_code, stdout=result.stdout, stderr=result.stderr
            ):
                raise RuntimeError(
                    f"Could not archive {service}:{source_dir}: {result.stderr}"
                )
            with tempfile.TemporaryDirectory() as directory:
                local_archive = Path(directory) / "service.tar.gz"
                await self.service_download_file(
                    archive, local_archive, service=service
                )
                extract_dir_from_file(local_archive, target_dir)
        finally:
            await self.service_exec(
                f"rm -f {shlex.quote(archive)}",
                service=service,
                timeout_sec=self.config.transfer_timeout_sec,
            )

    async def stop_service(self, service: str) -> None:
        """Terminate one sidecar while preserving the main sandbox and other services.

        Args:
            service: Sidecar to terminate; its ephemeral filesystem is discarded.
        """
        await self._require_sidecar(service).terminate.aio()
        del self.sidecars[service]

    @override
    async def stop(self, delete: bool) -> None:
        """Terminate the parent sandbox and all its sidecars together.

        Keep resource handles if termination fails so a caller can retry cleanup.
        Clear them only after Modal confirms termination.

        Args:
            delete: Whether resources should be destroyed; false retains them.

        Raises:
            TimeoutError: Cleanup exceeded cleanup_timeout_sec.
        """
        if not delete:
            return
        sandbox = self._env._sandbox
        if sandbox is not None:
            async with asyncio.timeout(self.config.cleanup_timeout_sec):
                await self._env._terminate_sandbox()
                await sandbox.wait.aio(raise_on_termination=False)
        self._env._sandbox = None
        self._env._app = None
        self._env._image = None
        self.sidecars.clear()
        self._images.clear()
