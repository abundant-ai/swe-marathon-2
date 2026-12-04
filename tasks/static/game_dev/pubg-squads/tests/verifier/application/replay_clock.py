"""Read the duration of a recognized Unreal Local File replay to schedule screen capture."""

from pathlib import Path

# The UE 5.8 local-file header from the native recording has a file version and
# a serialized GUID/version pair before the little-endian duration in milliseconds.
LOCAL_FILE_V7 = bytes.fromhex(
    "7fe2a21c 07000000 01000000 3ef0a495 e4490b7e 56d343ba d987ff94 07000000"
)


def replay_duration(path: Path) -> float | None:
    """Read a recognized file's duration as a sampling hint for the ordinary player.

    Args:
        path: The actual submitted replay selected by the supervisor.

    Returns:
        Duration in seconds for a known local-file header, or None for other formats.
        The rendered screens supply the evidence for scoring.
    """
    with path.open("rb") as stream:
        if stream.read(len(LOCAL_FILE_V7)) != LOCAL_FILE_V7:
            return None
        field = stream.read(4)
    if len(field) != 4:
        return None
    seconds = int.from_bytes(field, "little", signed=True) / 1000
    return seconds if 0 < seconds <= 1800 else None
