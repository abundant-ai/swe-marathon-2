"""Removes what legitimately differs between two runs of the same command: the run folder and
HOME. PROJ's programs print no dates or times of their own."""
from __future__ import annotations


def normalise(text: str, root: str, home: str | None = None) -> str:
    """`text` with the run folder `root` written as <ROOT> and HOME as <HOME>."""
    if root:
        text = text.replace(root, "<ROOT>")
    if home:
        text = text.replace(home, "<HOME>")
    return text
