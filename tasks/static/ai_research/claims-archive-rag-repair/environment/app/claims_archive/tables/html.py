"""HTML rendering of extracted tables for the finance export."""

from __future__ import annotations

from html import escape

from .extract import Table


def table_html(table: Table) -> str:
    """One ``<table>`` element: header rows in ``<thead>``, the rest in ``<tbody>``."""
    width = table.n_cols
    head = table.rows[: table.header_rows]
    body = table.rows[table.header_rows :]
    out = ["<table>"]
    if head:
        out.append("<thead>")
        for row in head:
            cells = [c.text for c in row] + [""] * (width - len(row))
            out.append(
                "<tr>" + "".join(f"<th>{escape(t)}</th>" for t in cells) + "</tr>"
            )
        out.append("</thead>")
    out.append("<tbody>")
    for row in body:
        cells = [c.text for c in row] + [""] * (width - len(row))
        out.append("<tr>" + "".join(f"<td>{escape(t)}</td>" for t in cells) + "</tr>")
    out.append("</tbody>")
    out.append("</table>")
    return "\n".join(out) + "\n"


def document_html(table: Table, title: str) -> str:
    return (
        '<!DOCTYPE html>\n<html>\n<head>\n<meta charset="utf-8">\n'
        f"<title>{escape(title)}</title>\n</head>\n<body>\n"
        + table_html(table)
        + "</body>\n</html>\n"
    )
