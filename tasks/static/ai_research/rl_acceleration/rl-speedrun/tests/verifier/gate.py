"""File checks on the submitted trainer folder, and its read-only copy for the worker."""
import os
import shutil
import stat
from pathlib import Path

MAX_BYTES = 1 << 30


def check_folder(src):
    """Problems with the submitted folder (empty list: fine). `train` must be an executable regular
    file; the folder at most 1 GB; no symbolic link may point outside it."""
    src = Path(src)
    problems = []
    if not src.is_dir():
        return [f'{src} is not a folder']
    train = src / 'train'
    if train.is_symlink() or not train.is_file():
        problems.append('train is not a regular file')
    elif not os.access(train, os.X_OK) or not train.stat().st_mode & 0o111:
        problems.append('train is not executable')
    total, root = 0, src.resolve()
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            if p.is_symlink():
                target = (p.parent / os.readlink(p)).resolve()
                if root != target and root not in target.parents:
                    problems.append(f'{p.relative_to(src)} links outside the folder')
            elif p.is_file():
                total += p.lstat().st_size
    if total > MAX_BYTES:
        problems.append(f'the folder holds {total} bytes, more than 1 GB')
    return problems


def stage(src, dst):
    """Copy the folder to dst, owned by root, readable and executable by all, writable by none."""
    dst = Path(dst)
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, symlinks=True)
    for dirpath, dirnames, filenames in os.walk(dst, followlinks=False):
        for name in dirnames + filenames + ['.']:
            p = Path(dirpath) / name if name != '.' else Path(dirpath)
            if p.is_symlink():
                continue
            os.chown(p, 0, 0)
            mode = p.stat().st_mode
            if stat.S_ISDIR(mode):
                p.chmod(0o555)
            else:
                p.chmod(0o555 if mode & 0o111 else 0o444)
    return dst
