"""Claims archive: typed question answering and table export over the claims book."""

import os

# The archive server has no network access; models are read from local directories only.
for _name, _value in (
    ("HF_HUB_OFFLINE", "1"),
    ("TRANSFORMERS_OFFLINE", "1"),
    ("TOKENIZERS_PARALLELISM", "false"),
    ("CUBLAS_WORKSPACE_CONFIG", ":4096:8"),
):
    os.environ.setdefault(_name, _value)

__version__ = "2.3.1"
