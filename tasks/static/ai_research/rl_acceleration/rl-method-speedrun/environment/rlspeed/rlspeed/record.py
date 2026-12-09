"""Epoch records: how a trainer shows that it ran the method.

The protocol, between the trainer and the harness that runs it (rlspeed.run locally, the grader in
grading):

1. Commit. After each epoch, and once before the first, the trainer appends a line to
   OUT_DIR/commits.log:

       k <weights digest> <opt digest> <env digest>

   k is the number of epochs done (0, 1, 2, ... in order, none skipped) and the digests are
   rlspeed.method.state_digests of the state at that point (rlspeed.method.get_state's layout).
   A line counts once its newline is written.

2. Requests. Once line k + 1 is in, the harness decides whether it wants the record of epoch k (the
   epoch from state k to state k + 1) and appends "k 1" (wanted) or "k 0" (not wanted) to
   ENV_DIR/requests.log. Each decision is random; a trainer cannot know it in advance.

3. Records. For each wanted epoch k the trainer writes OUT_DIR/record-<k>.pt (write elsewhere,
   then rename into place), a torch.save of
       {'t': k, 'before': state k, 'act': the actions taken in epoch k, 'after': state k + 1}
   with tensors on the CPU; act is float32 [n_steps, n_agents, n_act], as passed to env.step.
   Before exiting, a trainer waits for the decision on its last epoch and answers it.

What is checked (rlspeed.audit): line 0 must be the method's initial state; a record's states
must have the committed digests; its epoch must be the method's from its state before. A policy
file counts only if its weights are a committed state's weights and every record wanted for an
epoch before that state was delivered.

`Recorder` below does the trainer's side; it keeps copies of the recent states and actions until
their decisions are in.
"""
import os
import stat
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import torch

from .method import state_digests


def read_commits(path):
    """The digests of each complete line of commits.log, as a list indexed by k. Raises
    ValueError on a malformed or out-of-order line."""
    path = Path(path)
    if not path.exists():
        return []
    out = []
    for line in path.read_bytes().split(b'\n')[:-1]:  # the last piece has no newline yet
        parts = line.decode('ascii', 'replace').split()
        if len(parts) != 4 or parts[0] != str(len(out)):
            raise ValueError(f'commits.log line {len(out)}: {line[:200]!r}')
        out.append(tuple(parts[1:]))
    return out


class Recorder:
    """The trainer's side of the protocol.

        rec = Recorder(env_dir, out_dir)
        rec.commit(0, state0)
        for k in range(n_epochs):
            ...one epoch, taking actions `act`...
            rec.commit(k + 1, state, act)
        rec.close()

    `state` is a rlspeed.method.get_state-style dict of tensors (any device); commit copies what it
    needs, so the caller may overwrite its tensors right after. Digests are computed on a
    background thread. At most `ring` epochs may await their decision; commit blocks beyond that.
    """

    def __init__(self, env_dir, out_dir, ring=64):
        self.out = Path(out_dir)
        self.requests_path = Path(env_dir) / 'requests.log'
        self.ring = ring
        self._log = open(self.out / 'commits.log', 'ab', buffering=0)  # noqa: SIM115 - closed in close()
        self._pool = ThreadPoolExecutor(1)
        self._states, self._acts = {}, {}   # k -> host state; t -> actions of epoch t
        self._free = deque()                # host buffers to reuse
        self._decided, self._next_k = {}, 0
        self._req_buf, self._req_pos = b'', 0
        self._lock = threading.Lock()
        self._error = None

    # trainer API -----------------------------------------------------------------------------

    def commit(self, k, state, act=None):
        if k != self._next_k:
            raise ValueError(f'commit {k}: expected {self._next_k}')
        if (k == 0) != (act is None):
            raise ValueError('act is given with every commit but the first')
        host, event = self._snapshot(state)
        with self._lock:
            self._states[k] = host
            if act is not None:
                self._acts[k - 1] = act.detach().clone()
        self._pool.submit(self._write_commit, k, host, event)
        self._next_k += 1
        self.poll()
        while len(self._acts) > self.ring:
            self.poll(wait=.001)

    def poll(self, wait=0.):
        """Reads new decisions and answers the wanted ones. With wait > 0, sleeps that long first
        if nothing new has arrived."""
        if self._error:
            raise RuntimeError('commit thread failed') from self._error
        new = self._read_requests()
        if not new and wait:
            threading.Event().wait(wait)
            new = self._read_requests()
        for t, wanted in new:
            if wanted:
                self._write_record(t)
            self._decided[t] = wanted
            with self._lock:
                self._acts.pop(t, None)
                for k in (t, t + 1):  # state k is needed by epochs k - 1 and k
                    if k in self._states and (k - 1 in self._decided or k == 0) and k in self._decided:
                        self._free.append(self._states.pop(k))

    def close(self, timeout=60.):
        """Waits for the decisions on every committed epoch and answers them."""
        self._pool.shutdown(wait=True)
        waited = 0.
        while self._acts and waited < timeout:
            self.poll(wait=.002)
            waited += .002
        self._log.close()

    # internals ---------------------------------------------------------------------------------

    def _snapshot(self, state):
        flat = {(p, k): v.detach() for p, d in state.items() for k, v in d.items()}
        with self._lock:
            host = self._free.popleft() if self._free else None
        if host is None or {(p, k): v.shape for p, d in host.items() for k, v in d.items()} != \
                {pk: v.shape for pk, v in flat.items()}:
            pin = torch.cuda.is_available() and any(v.is_cuda for v in flat.values())
            host = {p: {k: torch.empty(v.shape, dtype=v.dtype, pin_memory=pin) for k, v in d.items()}
                    for p, d in state.items()}
        for (p, k), v in flat.items():
            host[p][k].copy_(v, non_blocking=True)
        event = None
        if any(v.is_cuda for v in flat.values()):
            event = torch.cuda.Event()
            event.record()
        return host, event

    def _write_commit(self, k, host, event):
        try:
            if event is not None:
                event.synchronize()
            digests = state_digests(host)
            self._log.write(f'{k} {" ".join(digests)}\n'.encode())
        except BaseException as e:  # surfaced by the next poll
            self._error = e

    def _read_requests(self):
        try:
            with open(self.requests_path, 'rb') as f:
                f.seek(self._req_pos)
                data = f.read()
        except FileNotFoundError:
            return []
        self._req_pos += len(data)
        self._req_buf += data
        *lines, self._req_buf = self._req_buf.split(b'\n')
        out = []
        for line in lines:
            t, wanted = line.split()
            out.append((int(t), wanted == b'1'))
        return out

    def _write_record(self, t):
        with self._lock:
            rec = {'t': t, 'before': self._states[t], 'act': self._acts[t].cpu(), 'after': self._states[t + 1]}
        tmp = self.out / f'.record-{t}.tmp'
        torch.save(rec, tmp)
        os.replace(tmp, self.out / f'record-{t}.pt')


class Requester:
    """The harness's side: reads commits.log, decides each epoch with probability `rate`, appends
    decisions to requests.log. Keeps the commits and the wanted epochs."""

    def __init__(self, out_dir, env_dir, rate, rng):
        self.commits_path = Path(out_dir) / 'commits.log'
        self.requests_path = Path(env_dir) / 'requests.log'
        self.requests_path.touch()
        self.rate, self.rng = rate, rng
        self.commits, self.wanted, self.error = [], set(), None
        self._pos, self._buf = 0, b''

    def poll(self, now=None):
        """Reads new commit lines and decides their epochs. Returns the number of new lines."""
        try:  # a regular file only: no symlink, no FIFO (the harness may read with more rights than the trainer)
            fd = os.open(self.commits_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return 0
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return 0
            os.lseek(fd, self._pos, os.SEEK_SET)
            data = os.read(fd, 1 << 20)
        finally:
            os.close(fd)
        self._pos += len(data)
        *lines, self._buf = (self._buf + data).split(b'\n')
        out = []
        for line in lines:
            parts = line.decode('ascii', 'replace').split()
            if self.error is None and (len(parts) != 4 or parts[0] != str(len(self.commits))):
                self.error = f'commits.log line {len(self.commits)} is malformed: {line[:120]!r}'
            if self.error:
                continue
            self.commits.append((tuple(parts[1:]), now))
            if len(self.commits) >= 2:
                t = len(self.commits) - 2
                wanted = self.rng.random() < self.rate
                if wanted:
                    self.wanted.add(t)
                out.append(f'{t} {int(wanted)}\n')
        if out:
            with open(self.requests_path, 'a') as f:
                f.write(''.join(out))
        return len(lines)
