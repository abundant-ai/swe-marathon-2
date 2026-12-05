"""Look up one source cell or enumerate all valid cells at a physical raster point."""

import argparse
import json
from pathlib import Path

from navigation_format import checked, contains, load_json


def select(catalogue, frames, navigation, cell_id=None, point=None):
    rows = checked(catalogue, frames, navigation)
    by_id = {cell["id"]: cell for cell in catalogue["cells"]}
    if cell_id is not None:
        if cell_id not in by_id:
            raise ValueError("unknown requested cell")
        matches = [cell_id] if cell_id in rows else []
    else:
        pg, x, y = point
        if (
            type(pg) is not int
            or not 1 <= pg <= len(frames)
            or not 0 <= x < frames[pg - 1]["width"]
            or not 0 <= y < frames[pg - 1]["height"]
        ):
            raise ValueError("point outside page")
        matches = [
            key
            for key, row in rows.items()
            if any(contains(b, pg, x, y) for b in row["regions"])
        ]
    result = []
    for key in matches:
        record = rows[key]
        cell = by_id[key]
        result.append(
            {
                "id": key,
                "table": cell["table"],
                "row": cell["row"],
                "column": cell["column"],
                "text": record["text"],
                "headers": None
                if record["headers"] is None
                else [by_id[k]["text"] for k in record["headers"]],
                "regions": record["regions"],
            }
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("publication", "navigation"):
        parser.add_argument(key, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--cell")
    group.add_argument("--point", nargs=3, metavar=("PAGE", "X", "Y"))
    a = parser.parse_args()
    point = (int(a.point[0]), float(a.point[1]), float(a.point[2])) if a.point else None
    print(
        json.dumps(
            select(
                load_json((a.publication / "catalogue.json").read_bytes()),
                load_json((a.publication / "pages.json").read_bytes()),
                load_json(a.navigation.read_bytes()),
                a.cell,
                point,
            ),
            ensure_ascii=False,
        )
    )
