"""Run the oddish CLI with the Harbor source and commit pinned on submissions.

Oddish's default Harbor moved from abundant-ai/harbor-mainline to upstream on 2026-12-02 and GPU trials
then fail at start-up ('modal_exact_gpu_type'). The sweep API accepts harbor.source and harbor.ref; the
installed CLI has no flag for them, so this wrapper adds them to the POST /tasks/sweep payload.

usage: /root/.local/share/uv/tools/oddish/bin/python oddish_pin.py run ...   (same arguments as `oddish`)
"""
import os
import sys

import httpx

SOURCE = os.environ.get("HARBOR_SOURCE", "https://github.com/abundant-ai/harbor-mainline")
REF = os.environ.get("HARBOR_REF", "10e29ef6d3c4c5714ad2a8f09a221c4a1c209a9d")
_post = httpx.Client.post


def post(self, url, *args, **kwargs):
    payload = kwargs.get("json")
    if str(url).endswith("/tasks/sweep") and isinstance(payload, dict):
        payload.setdefault("harbor", {}).update(source=SOURCE, ref=REF)
    return _post(self, url, *args, **kwargs)


httpx.Client.post = post
from oddish.cli import app  # noqa: E402

sys.exit(app())
