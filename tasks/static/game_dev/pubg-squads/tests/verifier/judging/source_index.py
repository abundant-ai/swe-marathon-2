"""Read-only, paged access to submitted gameplay source for the loot policy reader."""

from __future__ import annotations

from collections.abc import Mapping


class SourceIndex:
    """Keep document numbers and line numbers stable across successive model reads."""

    def __init__(self, lines: Mapping[str, list[str]]) -> None:
        """Index decoded source from the verifier's original file collection.

        Args:
            lines: Project-relative names and their complete source lines.
        """
        self.lines = lines
        self.names = sorted(lines)

    def list_documents(self, first: int = 1, name_contains: str = "") -> str:
        """List up to 60 source filenames and their line counts.

        Args:
            first: First one-based document number to consider.
            name_contains: Optional case-insensitive part of a filename.

        Returns:
            Numbered matching documents. Continue at the last number plus one.
        """
        rows = []
        needle = name_contains.casefold()
        for i in range(max(0, first - 1), len(self.names)):
            name = self.names[i]
            if needle in name.casefold():
                rows.append(f"{i + 1} {name} ({len(self.lines[name])} lines)")
            if len(rows) == 60:
                break
        return "\n".join(rows) or "No more matching documents."

    def search_source(
        self, text: str, first_document: int = 1, first_line: int = 1
    ) -> str:
        """Find literal text in source code, with line numbers and nearby original characters.

        Args:
            text: Literal identifier, operator, configuration name, or phrase to find.
            first_document: Document number where this search begins.
            first_line: One-based starting line in that first document.

        Returns:
            Up to 24 matches. Continue from the last location to see later matches.
        """
        if not text or len(text) > 160:
            return "Choose a nonempty search string at most 160 characters long."
        matches = []
        needle = text.casefold()
        start = max(0, first_document - 1)
        for i in range(start, len(self.names)):
            lines = self.lines[self.names[i]]
            offset = max(0, first_line - 1) if i == start else 0
            for j in range(offset, len(lines)):
                line = lines[j]
                column = line.casefold().find(needle)
                if column < 0:
                    continue
                nearby = line[max(0, column - 64) : column + len(text) + 100]
                matches.append(
                    f"Document {i + 1}, line {j + 1}, column {column + 1}: {nearby}"
                )
                if len(matches) >= 24:
                    return "\n".join(matches)
        return "\n".join(matches) or "No matching source lines."

    def read_source(self, document: int, first_line: int = 1, column: int = 1) -> str:
        """Read a window of original source code with one-based line numbers.

        Args:
            document: Document number from the index or search results.
            first_line: First line to include.
            column: Starting character on the first line, to page through very long lines.

        Returns:
            Up to 70 original lines or 8,000 characters, with continuation coordinates.
        """
        if not 1 <= document <= len(self.names) or first_line < 1 or column < 1:
            return "Choose a listed document and positive line and column numbers."
        lines = self.lines[self.names[document - 1]]
        rows = []
        remaining = 8000
        for index in range(first_line - 1, min(first_line + 69, len(lines))):
            start = column - 1 if index == first_line - 1 else 0
            line = lines[index][start : start + remaining]
            rows.append(f"{index + 1:04d} {line}")
            remaining -= len(line) + 7
            if len(lines[index]) > start + len(line):
                rows.append(
                    f"Continue at line {index + 1}, column {start + len(line) + 1}."
                )
                break
            if remaining < 64:
                rows.append(f"Continue at line {index + 2}.")
                break
        return "\n".join(rows) or "End of document."
