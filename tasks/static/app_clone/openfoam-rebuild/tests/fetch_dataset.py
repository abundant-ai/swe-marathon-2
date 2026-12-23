"""Materialize the pinned HuggingFace OpenFOAM test dataset via Git + Xet CAS.

Plain git blobs (records/, tests.jsonl, metadata) come from a single shallow
git fetch with GIT_LFS_SKIP_SMUDGE=1. LFS/Xet blobs under files/ are resolved
via directory-level tree listing (256 buckets) and downloaded in resumable
batches directly from Xet CAS, avoiding ~86k per-file /resolve/ HEAD requests
that hit unauthenticated HuggingFace 429/504 limits.
"""

from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import hf_xet
from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.utils._headers import build_hf_headers
from huggingface_hub.utils._xet import (
    XetFileData,
    XetTokenType,
    refresh_xet_connection_info,
    xet_connection_info_refresh_url,
)

LFS_PREFIX = b"version https://git-lfs.github.com/spec/v1\noid sha256:"


def is_lfs_pointer(path: str) -> bool:
    try:
        if os.path.getsize(path) > 512:
            return False
        with open(path, "rb") as f:
            return f.read(len(LFS_PREFIX)) == LFS_PREFIX
    except OSError:
        return False


def find_pointers(root: str) -> dict[str, set[str]]:
    by_dir: dict[str, set[str]] = {}
    for dirpath, _, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            if is_lfs_pointer(full):
                rel = f"{rel_dir}/{fn}" if rel_dir else fn
                by_dir.setdefault(rel_dir, set()).add(rel)
    return by_dir


def main() -> int:
    dataset = os.environ["DATASET"]
    rev = os.environ["DATASET_REVISION"]
    root = os.environ.get("DATASET_DIR", "/data/openfoam-tests")

    by_dir = find_pointers(root)
    total_ptrs = sum(len(v) for v in by_dir.values())
    print(
        f"Found {total_ptrs} LFS pointer files across {len(by_dir)} directories",
        flush=True,
    )
    if total_ptrs == 0:
        return 0

    api = HfApi()

    def list_dir(rel_dir: str) -> list[tuple[str, str | None, int]]:
        wanted = by_dir[rel_dir]
        for attempt in range(1, 7):
            try:
                out: list[tuple[str, str | None, int]] = []
                for item in api.list_repo_tree(
                    dataset,
                    path_in_repo=rel_dir or None,
                    repo_type="dataset",
                    revision=rev,
                ):
                    if item.path in wanted:
                        out.append(
                            (item.path, getattr(item, "xet_hash", None), int(item.size))
                        )
                if len(out) != len(wanted):
                    raise RuntimeError(
                        f"{rel_dir}: listed {len(out)}/{len(wanted)} pointer files"
                    )
                return out
            except Exception as exc:
                if attempt == 6:
                    raise
                print(
                    f"list_repo_tree({rel_dir}) attempt {attempt} failed: {exc}",
                    flush=True,
                )
                time.sleep(attempt * 5)
        raise AssertionError("unreachable")

    xet_entries: list[tuple[str, str, int]] = []
    non_xet_entries: list[tuple[str, int]] = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for rows in ex.map(list_dir, sorted(by_dir)):
            for rel, xhash, size in rows:
                if xhash:
                    xet_entries.append((rel, xhash, size))
                else:
                    non_xet_entries.append((rel, size))

    print(
        f"Resolved {len(xet_entries)} Xet files and {len(non_xet_entries)} non-Xet files",
        flush=True,
    )
    if len(xet_entries) + len(non_xet_entries) != total_ptrs:
        raise RuntimeError("Pointer resolution count mismatch")

    if xet_entries:
        refresh_url = xet_connection_info_refresh_url(
            token_type=XetTokenType.READ,
            repo_id=dataset,
            repo_type="dataset",
            revision=rev,
        )
        headers = build_hf_headers()
        first_hash = xet_entries[0][1]

        def get_conn():
            for attempt in range(1, 7):
                try:
                    return refresh_xet_connection_info(
                        file_data=XetFileData(
                            file_hash=first_hash, refresh_route=refresh_url
                        ),
                        headers=headers,
                    )
                except Exception as exc:
                    if attempt == 6:
                        raise
                    print(f"refresh_xet attempt {attempt} failed: {exc}", flush=True)
                    time.sleep(attempt * 5)
            raise AssertionError("unreachable")

        conn = get_conn()

        def refresher():
            c = get_conn()
            return (c.access_token, c.expiration_unix_epoch)

        batch_size = 2000
        for start in range(0, len(xet_entries), batch_size):
            batch = xet_entries[start : start + batch_size]
            for attempt in range(1, 7):
                pending = [
                    hf_xet.PyXetDownloadInfo(
                        destination_path=os.path.join(root, rel),
                        hash=xhash,
                        file_size=size,
                    )
                    for rel, xhash, size in batch
                    if is_lfs_pointer(os.path.join(root, rel))
                    or not os.path.exists(os.path.join(root, rel))
                    or os.path.getsize(os.path.join(root, rel)) != size
                ]
                if not pending:
                    break
                try:
                    if time.time() + 300 >= conn.expiration_unix_epoch:
                        conn = get_conn()
                    hf_xet.download_files(
                        pending,
                        endpoint=conn.endpoint,
                        token_info=(conn.access_token, conn.expiration_unix_epoch),
                        token_refresher=refresher,
                        progress_updater=None,
                    )
                except Exception as exc:
                    if attempt == 6:
                        raise
                    print(
                        f"Xet batch {start}..{start + len(batch)} attempt {attempt} failed: {exc}",
                        flush=True,
                    )
                    time.sleep(attempt * 10)
                    conn = get_conn()
            done = min(start + len(batch), len(xet_entries))
            print(f"Downloaded {done}/{len(xet_entries)} Xet files", flush=True)

    for rel, _size in non_xet_entries:
        for attempt in range(1, 6):
            try:
                hf_hub_download(
                    dataset,
                    filename=rel,
                    repo_type="dataset",
                    revision=rev,
                    local_dir=root,
                )
                break
            except Exception as exc:
                if attempt == 5:
                    raise
                print(
                    f"hf_hub_download({rel}) attempt {attempt} failed: {exc}",
                    flush=True,
                )
                time.sleep(attempt * 5)

    remaining = find_pointers(root)
    if remaining:
        raise RuntimeError(
            f"Unresolved LFS pointers remain: {sum(len(v) for v in remaining.values())}"
        )
    for rel, _, size in xet_entries:
        p = os.path.join(root, rel)
        actual = os.path.getsize(p)
        if actual != size:
            raise RuntimeError(f"Size mismatch for {rel}: {actual} != {size}")
    print(f"Verified all {total_ptrs} materialized files cleanly.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
