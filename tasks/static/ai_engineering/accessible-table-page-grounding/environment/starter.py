"""Serve source-supported semantics while page localization is under development."""

import argparse
import json
from pathlib import Path


def navigation(catalogue):
    return {
        "document": catalogue["document"],
        "cells": {
            cell["id"]: {
                "text": cell["text"],
                "headers": cell["headers"],
                "regions": [],
            }
            for cell in catalogue["cells"]
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--catalogue", type=Path, required=True)
    a = p.parse_args()
    print(
        json.dumps(navigation(json.loads(a.catalogue.read_bytes())), ensure_ascii=False)
    )
