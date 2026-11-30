# Build a forward model of our bench pendulum from its footage

We are taking down a bench double pendulum that a world-model group used as a reference
system. They still need its dynamics: they will start it from many energetic states and want to
know where the tip of the lower link goes, as accurately and as far ahead as possible. The
bench itself will be gone, so we need a numpy forward model of it that they can run in its place.

All that is left of the bench is video. `/app/clips/` has ten clips from one fixed camera and a
short `notes.md` on the camera and the bench. Nobody tracked the clips, so the joint angles have
to be recovered from the frames.

`/app/twin.py` is a placeholder: the textbook model of a compound double pendulum with a rough
parameter guess. The real bench is hardware and need not match the textbook model exactly.
Build the model the footage supports and fit it to what the clips show.

## What to deliver

Replace `/app/twin.py` with your model. `/app/INTERFACE.md` defines `predict(q0, w0, T)`, its
array shapes, angle convention and output frame rate; follow it exactly. In short:

- `twin.py` is one self-contained file that imports only numpy and the Python standard library.
  scipy and the video tools in the container are there for your own analysis, not for the
  model.
- It is deterministic and finishes 40 starting states over 4 s in under a minute on one core.
- Keep the model modular: the equations of motion and the integrator in separate functions,
  and the fitted constants as named values near the top of the file.

## Time

You have 2 hours. Run `bash /app/timer.sh` to see how much time is left. The `/app/twin.py`
that is there when the time runs out is what we use, so keep it working as you go.
