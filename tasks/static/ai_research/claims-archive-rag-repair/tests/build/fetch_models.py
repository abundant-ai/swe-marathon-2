"""Fetch the approved models into /models from their publishers and check them.

Usage: fetch_models.py [ROOT] [--tessdata-only]

Model weights and each model's card (README.md, which states its licence) come from the Hugging Face hub at pinned
revisions (git commits), and each large file is checked against its sha256. The Tesseract language data comes from the tesseract-ocr repositories at pinned commits, and
each file is checked against its sha256, its git object id and its size. A mismatch stops the build. With
--tessdata-only, only the language data is fetched (into ROOT/tessdata).
"""

import hashlib
import os
import shutil
import sys
import time
import urllib.request

MODELS = [
    (
        "Qwen/Qwen3-VL-4B-Instruct",
        "ebb281ec70b05090aa6165b016eac8ec08e71b17",
        "qwen3-vl-4b-instruct",
        ["*.json", "*.safetensors", "merges.txt", "vocab.json", "README.md"],
        {
            "model-00001-of-00002.safetensors": "30a01a0556622645a3cce87b655bbbbbc1f170c196099f1b666c93202c3339a9",
            "model-00002-of-00002.safetensors": "046296a2a387efb43b0c997d5833c789604d168834f6e0d3064bf7bb13d002a6",
        },
    ),
    (
        "vidore/colqwen2-v1.0-hf",
        "ddc07d2317c80f75fc742b7362ee9ad1912908f9",
        "colqwen2-v1.0-hf",
        ["*.json", "*.safetensors", "vocab.json", "README.md"],
        {
            "model.safetensors": "2f6dbf32fc2db5b045d74ae73b148425d6e03cc1106a047cdcc7e72b6dc53aba",
            "tokenizer.json": "091aa7594dc2fcfbfa06b9e3c22a5f0562ac14f30375c13af7309407a0e67b8a",
        },
    ),
    (
        "BAAI/bge-small-en-v1.5",
        "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
        "bge-small-en-v1.5",
        [
            "*.json",
            "model.safetensors",
            "vocab.txt",
            "1_Pooling/config.json",
            "README.md",
        ],
        {
            "model.safetensors": "3c9f31665447c8911517620762200d2245a2518d6e7208acc78cd9db317e21ad"
        },
    ),
]

# (repository, commit, file in the repository, destination under /models/tessdata, git object id, size, sha256)
TESSDATA = [
    (
        "tesseract-ocr/tessdata_fast",
        "923915d4ced2a7235221788285785a29c4a42d4a",
        "eng.traineddata",
        "fast/eng.traineddata",
        "bbef4675053b5b468cdb477053e28b1c698ba08e",
        4113088,
        "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    ),
    (
        "tesseract-ocr/tessdata_best",
        "9ddc24e750eec0994223a9edc3fcb434a2244f3b",
        "eng.traineddata",
        "best/eng.traineddata",
        "176dc3220de7db34d3b3aecbfa42043a6038348b",
        15400601,
        "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba",
    ),
    (
        "tesseract-ocr/tessdata_best",
        "f1d12682c0f1afe61db892f4b2bfaa7909ad7a59",
        "osd.traineddata",
        "best/osd.traineddata",
        "527457ca8f8fe1fda7c2f88bce3c0e4be12be9d0",
        10562727,
        "9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff",
    ),
]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def git_blob_sha(path):
    with open(path, "rb") as fh:
        data = fh.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def fetch(url, dest, tries=5):
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "model-fetch"})
            with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as fh:
                shutil.copyfileobj(r, fh, 1 << 20)
            return
        except OSError as exc:
            if attempt == tries:
                raise
            print(f"retrying {url} after {exc}", file=sys.stderr)
            time.sleep(15 * attempt)


def main(root="/models", tessdata_only=False):
    for repo, rev, name, patterns, hashes in [] if tessdata_only else MODELS:
        dest = os.path.join(root, name)
        from huggingface_hub import snapshot_download  # only the model weights need it

        snapshot_download(
            repo_id=repo, revision=rev, local_dir=dest, allow_patterns=patterns
        )
        for f, want in hashes.items():
            got = sha256(os.path.join(dest, f))
            if got != want:
                sys.exit(f"sha256 mismatch for {repo}/{f}: {got}")
        cache = os.path.join(dest, ".cache")
        if os.path.isdir(cache):
            shutil.rmtree(cache)
        print("ok", repo, rev)
    for repo, commit, src, rel, blob, size, digest in TESSDATA:
        dest = os.path.join(root, "tessdata", rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        fetch(f"https://raw.githubusercontent.com/{repo}/{commit}/{src}", dest)
        if (
            os.path.getsize(dest) != size
            or git_blob_sha(dest) != blob
            or sha256(dest) != digest
        ):
            sys.exit(f"tessdata mismatch for {rel}")
        print("ok", repo, rel)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--tessdata-only"]
    main(*args, tessdata_only="--tessdata-only" in sys.argv[1:])
