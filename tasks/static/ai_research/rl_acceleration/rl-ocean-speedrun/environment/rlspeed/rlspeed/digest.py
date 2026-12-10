"""The state digest (rlspeed.method.digest_bytes) of tensors, on the GPU when they live there.

    digest(t)          hex digest of a float32 tensor's bytes, on its device
    digest_bytes(b)    the same of bytes (CPU, hashlib)

The GPU path is csrc/digest.cu, compiled on first use into the rlspeed cache (or taken from
$RLSPEED_DIGEST_LIB). Both paths give the same digest.
"""
import ctypes as C
import hashlib
import os
import subprocess
from pathlib import Path

import torch

from .env import CACHE
from .method import digest_bytes, tensor_bytes

PKG = Path(__file__).resolve().parent
_lib = None


def nvcc():
    import shutil
    if path := shutil.which('nvcc'):
        return path
    found = sorted((Path(torch.__file__).parent.parent / 'nvidia').glob('cu*/bin/nvcc'))
    if not found:
        raise RuntimeError('nvcc not found')
    return str(found[-1])


def lib():
    global _lib
    if _lib is None:
        path = os.environ.get('RLSPEED_DIGEST_LIB')
        if not path:
            src = (PKG / 'csrc' / 'digest.cu').read_bytes() + (PKG / 'csrc' / 'digest.h').read_bytes()
            key = hashlib.sha256(src).hexdigest()[:24]
            path = CACHE / f'digest-{key}.so'
            if not path.exists():
                CACHE.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(f'.{os.getpid()}.so')
                cu = Path(nvcc()).resolve().parent.parent
                # the pip CUDA toolkit has libcudart.so.<major> without the unversioned link
                cudart = sorted(cu.glob('lib*/libcudart.so*'))
                link = ['-Xlinker', str(cudart[0])] if cudart else ['-lcudart']
                subprocess.run([nvcc(), '-O3', '-shared', '-Xcompiler', '-fPIC', f'-I{PKG / "csrc"}', f'-I{cu / "include"}',
                                str(PKG / 'csrc' / 'digest.cu'), '-o', str(tmp), *link], check=True)
                os.replace(tmp, path)
        _lib = C.CDLL(str(path))
        _lib.rl_digest_device.argtypes = [C.c_void_p, C.c_size_t, C.c_char_p, C.c_void_p]
        _lib.rl_digest_device.restype = C.c_int
    return _lib


def digest(t):
    """Digest of a tensor as float32 (contiguous); on the GPU for CUDA tensors, on the current
    stream, which it synchronises."""
    t = t.detach()
    if t.dtype != torch.float32:
        t = t.float()
    if not t.is_cuda:
        return digest_bytes(tensor_bytes(t))
    t = t.contiguous()
    out = C.create_string_buffer(32)
    rc = lib().rl_digest_device(t.data_ptr(), t.numel() * 4, out, torch.cuda.current_stream(t.device).cuda_stream)
    if rc:
        raise RuntimeError(f'rl_digest_device: CUDA error {rc}')
    return out.raw.hex()


def state_digests(state):
    """(weights, momentum, rnn) digests of a state (tensors on any device)."""
    return tuple(digest(state[k]) for k in ('weights', 'momentum', 'rnn'))


__all__ = ['digest', 'digest_bytes', 'state_digests']
