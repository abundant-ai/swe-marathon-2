"""Client for the model server (OpenAI-compatible chat completions)."""

import json
import os
import urllib.error
import urllib.request

URL = os.environ.get("WHARFLINE_MODEL_URL", "http://127.0.0.1:8000/v1").rstrip("/")
KEY = os.environ.get("WHARFLINE_MODEL_KEY", "staging")


class QuotaExceeded(Exception):
    """The model server refused the call: this PR's model quota is spent."""


def chat(messages, max_tokens=1024):
    body = {"model": "worker", "messages": messages, "max_tokens": max_tokens}
    request = urllib.request.Request(
        URL + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY},
    )
    try:
        with urllib.request.urlopen(request, timeout=900) as reply:
            data = json.load(reply)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise QuotaExceeded() from None
        raise
    return data["choices"][0]["message"].get("content") or ""
