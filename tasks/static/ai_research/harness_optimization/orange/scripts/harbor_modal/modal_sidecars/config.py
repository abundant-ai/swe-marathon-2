"""Validate the provider-specific definition before creating cloud resources."""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class HealthCheck(BaseModel):
    """Command readiness probe executed by the controller inside one sidecar."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    command: list[str] = Field(min_length=1)
    timeout_sec: float = Field(default=120.0, gt=0)
    interval_sec: float = Field(default=1.0, gt=0)
    command_timeout_sec: int = Field(default=10, gt=0)


class SidecarSpec(BaseModel):
    """A CPU service with private ephemeral storage and explicit outbound access.

    Paths are relative to environment/. Docker resource and security options are
    deliberately absent: native sidecars share the main sandbox's CPU/memory
    budget and do not expose those Docker controls.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    image: str | None = None
    build: str | None = None
    dockerfile: str = "Dockerfile"
    command: list[str] | None = None
    user: str | None = Field(default=None, pattern=r"^[0-9]+:[0-9]+$")
    environment: dict[str, str] = Field(default_factory=dict)
    workdir: str | None = None
    allowed_hosts: list[str] = Field(default_factory=list)
    healthcheck: HealthCheck

    @model_validator(mode="after")
    def validate_source(self) -> "SidecarSpec":
        """Require one image source and reject ambiguous command/path settings.

        Returns:
            This validated service definition.

        Raises:
            ValueError: Image selection, command, or workdir is invalid.
        """
        if bool(self.image) == bool(self.build):
            raise ValueError("Specify exactly one of image or build for each sidecar")
        if self.command == []:
            raise ValueError("Omit command to inherit the image command; [] is invalid")
        if self.user is not None and not self.command:
            raise ValueError(
                "A sidecar user requires an explicit command to launch under that identity"
            )
        if self.workdir is not None and not self.workdir.startswith("/"):
            raise ValueError("Sidecar workdir must be absolute")
        if self.image and self.dockerfile != "Dockerfile":
            raise ValueError("dockerfile only applies to a build source")
        return self


class NativeSidecarsConfig(BaseModel):
    """Explicit native definition, replacing Compose for the selected provider."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    main_environment: dict[str, str] = Field(default_factory=dict)
    sidecars: dict[str, SidecarSpec] = Field(min_length=1)
    transfer_timeout_sec: int = Field(default=600, gt=0)
    cleanup_timeout_sec: float = Field(default=30.0, gt=0)

    @model_validator(mode="after")
    def validate_names(self) -> "NativeSidecarsConfig":
        """Reject invalid DNS labels and Modal's reserved main-container name.

        Returns:
            This validated native definition.

        Raises:
            ValueError: A sidecar name cannot be used as an internal hostname.
        """
        for name in self.sidecars:
            if (
                name == "main"
                or not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", name)
                or name.endswith("-")
            ):
                raise ValueError(f"Invalid native sidecar name: {name!r}")
        return self


def contained_path(root: Path, relative: str) -> Path:
    """Resolve a definition or build input without escaping its owning directory.

    Args:
        root: Directory allowed to supply the input.
        relative: Relative input path, including any symlinks to resolve.

    Returns:
        The resolved path within root.

    Raises:
        ValueError: An absolute path or symlink escapes root.
    """
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError(f"Native sidecar path must stay inside {root}: {relative}")
    return path


def load_config(environment_dir: Path, filename: str) -> NativeSidecarsConfig:
    """Read and validate all service inputs before any Modal API call.

    Args:
        environment_dir: Task's trusted environment build directory.
        filename: Native definition path relative to that directory.

    Returns:
        A validated native definition; unknown fields are rejected.

    Raises:
        ValueError: The YAML schema, network targets, or paths are invalid.
        FileNotFoundError: A definition or Dockerfile is missing.
    """
    config = NativeSidecarsConfig.model_validate(
        yaml.safe_load(contained_path(environment_dir, filename).read_text())
    )
    for service in config.sidecars.values():
        if service.build:
            context = contained_path(environment_dir, service.build)
            dockerfile = contained_path(context, service.dockerfile)
            if not context.is_dir() or not dockerfile.is_file():
                raise FileNotFoundError(
                    f"Missing native sidecar build input: {dockerfile}"
                )
    return config
