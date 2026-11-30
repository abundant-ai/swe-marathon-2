# twin.py

`/app/twin.py` is a single file that imports on its own and uses only numpy and the Python
standard library. It defines

```python
def predict(q0, w0, T): ...
```

- `q0`: array of shape (n, 2), the starting angles (q1, q2) in radians.
- `w0`: array of shape (n, 2), the starting angular velocities (q1', q2') in rad/s.
- `T`: horizon in seconds.
- Returns a float array of shape (n, round(T * 30), 2): (q1, q2) at 30 frames per second, in
  radians. Angles that differ by a multiple of 2 pi mean the same pose, so wrapping is optional.
  Frame 0 is `q0`, frame k is the state at t = k / 30 s.

Angles: `q1` is the angle of the upper link from straight down, `q2` the angle of the lower link
relative to the upper link. Positive angles turn the same way for both, counter-clockwise as seen
in the footage.

The function must be deterministic: the same inputs give the same output, bit for bit. It must
finish n = 40, T = 4 in under 60 seconds on one CPU core and use at most 2 GB of memory while
doing so. The file is at most 4 MB. It must not read or write files, start processes, send
signals, use the network, or load native code of its own (no `ctypes`).
