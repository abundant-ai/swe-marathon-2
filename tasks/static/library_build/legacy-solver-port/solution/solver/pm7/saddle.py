"""Stationary point search for PM7 transition-state calculations."""

from dataclasses import replace

import numpy as np

from .energy import evaluate
from .force import force_job
from .gradient import cartesian_gradient
from .scf import ScfState
from .system import Electrons, Job


def _modes(coords: np.ndarray) -> np.ndarray:
    """Build an orthonormal basis for internal Cartesian displacements.

    Args:
        coords: Atomic coordinates in Angstrom, shaped (atom count, 3).

    Returns:
        A matrix whose columns exclude rigid translations and rotations.
        A linear starting structure has only two independent rotations.
    """
    centered = coords - coords.mean(axis=0)
    rigid = np.vstack(
        [np.tile(np.eye(3), len(coords))]
        + [np.cross(axis, centered).ravel() for axis in np.eye(3)]
    )
    _, singular, axes = np.linalg.svd(rigid, full_matrices=True)
    return axes[int(np.count_nonzero(singular > 1.0e-8)) :].T


def _planar(job: Job) -> tuple[np.ndarray, float] | None:
    """Search the reflection plane of an inversion or torsional saddle.

    On a mirror-symmetric structure the energy is stationary normal to
    the plane. BFGS can minimize the other coordinates without crossing
    the saddle. A full Cartesian gradient and an independent Hessian must
    still confirm the stationary point before the caller accepts it.

    Args:
        job: Cartesian input, with all atoms free to move.

    Returns:
        Coordinates and energy at a stationary point, or None when the
        geometry is too far from planar or the full gradient stays large.
    """
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    state = ScfState()
    center = job.coords.mean(axis=0)
    _, singular, axes = np.linalg.svd(job.coords - center, full_matrices=False)
    if singular[-1] > 0.15 or singular[1] < 1e-6:
        return None
    plane = axes[:2]
    xy = ((job.coords - center) @ plane.T).ravel()
    normal = job.coords - center - xy.reshape(-1, 2) @ plane
    # Start from the input density. A fresh atomic guess on the exact
    # mirror plane can retain the wrong occupation by symmetry.
    evaluate(z, job.coords, el, state=state, precise=True)
    inverse = np.eye(len(xy)) / 500.0
    history = None
    for _ in range(60):
        # Approach the plane from the supplied side, retaining the SCF
        # branch until the full gradient meets the requested GNORM.
        normal *= 0.5
        pos = center + xy.reshape(-1, 2) @ plane + normal
        ev = evaluate(z, pos, el, state=state, precise=True, scfcrt=1e-9)
        full = cartesian_gradient(z, pos, el, ev.scf, precise=True)
        if np.linalg.norm(full) < job.gnorm_limit:
            return pos, ev.heat
        grad = (full @ plane.T).ravel()
        if history is not None:
            last_xy, last_grad = history
            move = xy - last_xy
            change = grad - last_grad
            curvature = float(change @ move)
            if curvature > 1e-14:
                update = np.eye(len(xy)) - np.outer(move, change) / curvature
                inverse = update @ inverse @ update.T + np.outer(move, move) / curvature
        step = -inverse @ grad
        history = xy, grad
        xy = xy + step / max(1.0, np.linalg.norm(step) / 0.1)
    return None


def locate(job: Job) -> dict[str, float | list[float]]:
    """Follow the unstable Hessian mode and measure the saddle's spectrum.

    Try the planar stationary point first and verify its Hessian index.
    Otherwise use a trust radius to limit Newton steps and rebuild the
    internal Hessian by differencing tight-SCF gradients. Follow the
    negative-curvature mode by overlap. Frequencies come from a fresh FORCE
    calculation at the converged geometry.

    Args:
        job: Cartesian, all-free TS input near a first-order saddle.

    Returns:
        Final heat in kcal/mol, flattened atomic positions in Angstrom and
        signed vibrational frequencies in inverse centimeters.

    Raises:
        RuntimeError: The search does not reach a first-order saddle.
    """
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    planar = _planar(job)
    if planar is not None:
        pos, heat = planar
        force_input = replace(job, coords=pos, ts=False, force=True, precise=True)
        spectrum = force_job(force_input)
        if abs(spectrum["heat_of_formation"] - heat) >= 1e-3:
            # A cold start at a symmetry plane can occupy a different
            # electronic state. Verify that FORCE follows the TS root.
            spectrum = force_job(force_input, initial_coords=job.coords)
        frequencies = spectrum["frequencies"]
        if (
            sum(x < 0 for x in frequencies) == 1
            and abs(spectrum["heat_of_formation"] - heat) < 1e-3
        ):
            return {
                "heat_of_formation": heat,
                "optimized_geometry": pos.ravel().tolist(),
                "frequencies": frequencies,
            }

    coords = job.coords.copy()
    state = ScfState()

    def gradient_at(point: np.ndarray) -> np.ndarray:
        """Return flattened PM7 forces' negatives at one trial geometry.

        Args:
            point: Cartesian coordinates in Angstrom.

        Returns:
            Energy gradient in kcal/mol/Angstrom, in atom order.
        """
        ev = evaluate(z, point, el, state=state, precise=True, scfcrt=1.0e-9)
        return cartesian_gradient(z, point, el, ev.scf, precise=True).ravel()

    previous = None
    step = 0.0005
    for _ in range(50):
        basis = _modes(coords)
        grad = basis.T @ gradient_at(coords)
        hessian = np.empty((grad.size, grad.size))
        for col, vector in enumerate(basis.T):
            delta = step * vector.reshape(coords.shape)
            difference = gradient_at(coords + delta) - gradient_at(coords - delta)
            hessian[:, col] = basis.T @ difference / (2 * step)
        curvature, axes = np.linalg.eigh((hessian + hessian.T) * 0.5)
        if np.linalg.norm(grad) < min(job.gnorm_limit, 0.0001):
            if np.count_nonzero(curvature < 0.0) != 1:
                raise RuntimeError("The stationary point is not a first-order saddle")
            break
        modes = basis @ axes
        selected = 0 if previous is None else int(np.argmax(np.abs(previous @ modes)))
        previous = modes[:, selected]
        slopes = axes.T @ grad
        denominator = np.maximum(np.abs(curvature), 0.1)
        denominator[selected] *= -1
        motion = -(modes @ (slopes / denominator))
        coords += motion.reshape(coords.shape) / max(1.0, np.linalg.norm(motion) / 0.15)
    else:
        raise RuntimeError("TS eigenvector following did not converge")
    final = evaluate(z, coords, el, state=state, precise=job.precise)
    spectrum = force_job(
        replace(job, coords=coords, ts=False, force=True, precise=True),
        initial_coords=job.coords,
    )
    return {
        "heat_of_formation": final.heat,
        "optimized_geometry": coords.ravel().tolist(),
        "frequencies": spectrum["frequencies"],
    }
