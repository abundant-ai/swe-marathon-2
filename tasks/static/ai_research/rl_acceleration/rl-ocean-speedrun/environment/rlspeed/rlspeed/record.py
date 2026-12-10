"""Epoch records: how a trainer shows that it ran the method.

The protocol, between the trainer and the harness that runs it (rlspeed.run locally, the same
harness in grading):

1. Actions. After epoch k, the trainer appends the epoch's actions to OUT_DIR/actions.bin, as
   rlspeed.method.actions_bytes lays them out ([T, N, heads], one byte per head, two if a head has
   more than 256 choices).

2. Commit. Then, and once before the first epoch, it appends a line to OUT_DIR/commits.log:

       k <weights> <momentum> <rnn> <actions>

   k is the number of epochs done (0, 1, 2, ... in order, none skipped); the first three are the
   digests (rlspeed.method.digest_bytes) of the state after k epochs (rlspeed.method's state:
   float32 weights, momentum and rnn carry) and the last is the digest of epoch k - 1's actions
   as appended (of no bytes for k = 0). A line counts once its newline is written; actions.bin
   must hold epoch k - 1's actions by then.

3. Requests. Once line k + 1 is in, the harness decides whether it wants the record of epoch k
   (the epoch from state k to state k + 1) and appends "k 1" (wanted) or "k 0" to
   ENV_DIR/requests.log. Each decision is random; a trainer cannot know it in advance.

4. Records. For each wanted epoch k the trainer writes OUT_DIR/record-<k>.bin (write elsewhere,
   then rename into place): state k's weights, momentum and rnn, then state k + 1's, each as
   float32 bytes, concatenated. Before exiting, a trainer waits for the decision on its last
   epoch and answers it.

5. Policies. A policy is OUT_DIR/policy-<k>.bin: the weights of committed state k, float32 bytes
   (write elsewhere, then rename into place).

What is checked (rlspeed.audit): line 0 must be the method's initial state; actions.bin must match
the committed digests; a record must have the committed digests, and its epoch must be the
method's from its state before, with the environments replayed from the seed through every
logged action. A policy counts only if its digest is a committed state's weights and every record
wanted for an epoch before that state was delivered.

`Recorder` below does the trainer's side; it keeps host copies of the recent states until their
decisions are in.
"""
import os
import stat
import threading
from collections import deque
from pathlib import Path

import torch

from .digest import digest, digest_bytes
from .method import actions_bytes

KEYS = ('weights', 'momentum', 'rnn')


def read_commits(path):
    """The digests of each complete line of commits.log, as a list of 4-tuples indexed by k.
    Raises ValueError on a malformed or out-of-order line."""
    path = Path(path)
    if not path.exists():
        return []
    out = []
    for line in path.read_bytes().split(b'\n')[:-1]:  # the last piece has no newline yet
        parts = line.decode('ascii', 'replace').split()
        if len(parts) != 5 or parts[0] != str(len(out)):
            raise ValueError(f'commits.log line {len(out)}: {line[:200]!r}')
        out.append(tuple(parts[1:]))
    return out


def state_size(spec):
    """Bytes of one state (weights, momentum, rnn) for a run's Spec."""
    from .nets import numel
    return 4 * (2 * numel(spec.shapes) + spec.layers * spec.n_agents * spec.hidden)


def split_record(data, spec):
    """(before, after) states from a record's bytes."""
    from .nets import numel
    n_w, n_r = numel(spec.shapes), spec.layers * spec.n_agents * spec.hidden
    t = torch.frombuffer(bytearray(data), dtype=torch.float32)
    if t.numel() != 2 * (2 * n_w + n_r):
        raise ValueError(f'record has {len(data)} bytes, want {8 * (2 * n_w + n_r)}')
    out, o = [], 0
    for _ in range(2):
        st = {}
        for key, n in (('weights', n_w), ('momentum', n_w), ('rnn', n_r)):
            st[key] = t[o:o + n].clone()
            o += n
        st['rnn'] = st['rnn'].view(spec.layers, spec.n_agents, spec.hidden)
        out.append(st)
    return out[0], out[1]


class Recorder:
    """The trainer's side of the protocol.

        rec = Recorder(env_dir, out_dir, spec)
        rec.commit(0, state)
        for k in range(n_epochs):
            ...one epoch, taking actions `act` [T, N, heads]...
            rec.commit(k + 1, state, act)
        rec.close()

    `state` is a dict of tensors weights, momentum, rnn (any device); commit digests it, copies
    it to the host for a possible record, and returns, so the caller may overwrite its tensors
    right after. At most `ring` epochs may await their decision; commit blocks beyond that.
    """

    def __init__(self, env_dir, out_dir, spec, ring=8):
        self.out, self.spec = Path(out_dir), spec
        self.requests_path = Path(env_dir) / 'requests.log'
        self.ring = ring
        self._log = open(self.out / 'commits.log', 'ab', buffering=0)  # noqa: SIM115 - closed in close()
        self._acts = open(self.out / 'actions.bin', 'ab', buffering=0)  # noqa: SIM115
        self._states = {}           # k -> host copy of state k, kept until epochs k - 1 and k are decided
        self._free = deque()
        self._decided, self._next_k = {}, 0
        self._req_buf, self._req_pos = b'', 0
        self._lock = threading.Lock()

    def commit(self, k, state, act=None):
        if k != self._next_k:
            raise ValueError(f'commit {k}: expected {self._next_k}')
        if (k == 0) != (act is None):
            raise ValueError('act is given with every commit but the first')
        digests = tuple(digest(state[key]) for key in KEYS)
        ab = b'' if act is None else actions_bytes(act, self.spec.act_sizes)
        if ab:
            self._acts.write(ab)
        host = self._snapshot(state)
        with self._lock:
            self._states[k] = host
        self._log.write(f'{k} {" ".join(digests)} {digest_bytes(ab)}\n'.encode())
        self._next_k += 1
        self.poll()
        while len(self._states) > self.ring:
            self.poll(wait=.001)

    def poll(self, wait=0.):
        """Reads new decisions and answers the wanted ones. With wait > 0, sleeps that long first
        if nothing new has arrived."""
        new = self._read_requests()
        if not new and wait:
            threading.Event().wait(wait)
            new = self._read_requests()
        for t, wanted in new:
            if wanted:
                self._write_record(t)
            self._decided[t] = wanted
            with self._lock:
                for k in (t, t + 1):  # state k is needed by epochs k - 1 and k
                    if k in self._states and (k == 0 or k - 1 in self._decided) and k in self._decided:
                        self._free.append(self._states.pop(k))

    def close(self, timeout=60.):
        """Waits for the decisions on every committed epoch and answers them."""
        waited = 0.
        while self._next_k - 1 > len(self._decided) and waited < timeout:
            self.poll(wait=.002)
            waited += .002
        self._log.close()
        self._acts.close()

    def _snapshot(self, state):
        with self._lock:
            host = self._free.popleft() if self._free else None
        if host is None:
            pin = torch.cuda.is_available() and any(state[key].is_cuda for key in KEYS)
            host = {key: torch.empty(state[key].shape, dtype=torch.float32, pin_memory=pin) for key in KEYS}
        for key in KEYS:
            host[key].copy_(state[key].detach(), non_blocking=False)
        return host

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
            before, after = self._states[t], self._states[t + 1]
        tmp = self.out / f'.record-{t}.tmp'
        with open(tmp, 'wb') as f:
            for st in (before, after):
                for key in KEYS:
                    f.write(st[key].contiguous().numpy().tobytes())
        os.replace(tmp, self.out / f'record-{t}.bin')


def save_policy(out_dir, k, weights):
    """policy-<k>.bin: the weights of committed state k."""
    out = Path(out_dir)
    tmp = out / f'.policy-{k}.tmp'
    tmp.write_bytes(weights.detach().to('cpu', torch.float32).contiguous().numpy().tobytes())
    os.replace(tmp, out / f'policy-{k}.bin')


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
            if self.error is None and (len(parts) != 5 or parts[0] != str(len(self.commits))):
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
