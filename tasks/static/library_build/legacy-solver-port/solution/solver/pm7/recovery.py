"""Orbital interpolation and Pulay extrapolation for the recovery stage of ordinary PM7 single points."""

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Pulay:
    """Independent ten-matrix history for one spin, reset with every SCF job."""

    focks: list[np.ndarray] = field(default_factory=list)
    errors: list[np.ndarray] = field(default_factory=list)

    def step(self, fock: np.ndarray, density: np.ndarray) -> tuple[np.ndarray, float]:
        """Minimize the commutator norm under the affine mixing constraint.

        Match PULAY's normalization, singularity test and packed-matrix mean
        square error. The history is discarded after a nearly singular mix.

        Args:
            fock: Current spin Hamiltonian in eV, retained without mutation.
            density: Occupation matrix for this spin before diagonalization.

        Returns:
            Mixed operator for the next diagonalization and mean square
            commutator of the current operator for ITER's density test.
        """
        residual = (fock @ density - density @ fock)[np.triu_indices(len(fock))]
        self.errors.append(residual)
        self.focks.append(fock)
        if len(self.errors) > 10:
            self.focks.pop(0)
            self.errors.pop(0)
        n = len(self.errors)
        scale = float(residual @ residual)
        error = scale / len(residual)
        if n == 1 or scale < 1.0e-20:
            return fock, error
        system = np.full((n + 1, n + 1), -1.0)
        errors = np.stack(self.errors)
        system[:-1, :-1] = (errors @ errors.T) / scale
        system[-1, -1] = 0.0
        if abs(np.linalg.det(system)) < 1.0e-6:
            self.focks.clear()
            self.errors.clear()
            return fock, error
        rhs = np.zeros(n + 1)
        rhs[-1] = -1.0
        weights = np.linalg.solve(system, rhs)[:-1]
        return np.tensordot(weights, np.stack(self.focks), axes=1), error


def _spline(samples: list[tuple[float, float, float]], limit: float) -> float:
    """Minimize the piecewise cubic model for a Camp–King orbital rotation.

    Args:
        samples: Triplets of position, energy in eV and directional derivative.
        limit: Rotation parameter for the first principal angle to reach pi/2.

    Returns:
        Position of the best bounded stationary point or extrapolated endpoint.
    """
    target, best, _ = samples[-1]
    data = sorted(samples, key=lambda row: row[0])
    last = len(data) - 2
    for i, ((x, f, g), (y, h, j)) in enumerate(zip(data, data[1:])):
        if f < best:
            target, best = x, f
        dx = y - x
        if dx <= 1.0e-8:
            continue
        lower = max((-2 if g > 0 else -1) * dx, -0.5 * limit - x) if i == 0 else 0.0
        upper = min((2 if j > 0 else 3) * dx, limit - x) if i == last else dx
        slope = (h - f) / dx
        a = (g + j - 2 * slope) / dx**2
        b = (3 * slope - 2 * g - j) / dx
        candidates = []
        disc = b * b - 3 * a * g
        if disc >= 0:
            if b > 0 and b * b > 500 * abs(3 * a * g):
                r = 3 * a * g / (b * b)
                root = -(((0.039063 * r + 0.0625) * r + 0.125) * r + 0.5) * g / b
                candidates.append(root)
            elif a != 0 and (b > 0 or abs(b) <= 1e10 * abs(a)):
                candidates.append((np.sqrt(disc) - b) / (3 * a))
        if i == 0:
            candidates.append(lower)
        if i == last:
            candidates.append(upper)
        for step in candidates:
            if lower <= step <= upper:
                trial = ((a * step + b) * step + g) * step + f
                if trial <= best:
                    target, best = x + step, trial
    return float(target)


def _schmidt(matrix: np.ndarray, reverse: bool = False) -> np.ndarray:
    """Orthonormalize columns, preserving their orientation and priority.

    Args:
        matrix: Real orbital overlap matrix.
        reverse: Prioritize columns from right to left as in SCHMIB.

    Returns:
        Column-orthonormal basis with the same ordering as the input.
    """
    items = matrix[:, ::-1] if reverse else matrix
    q, r = np.linalg.qr(items)
    q *= np.where(np.diag(r) < 0.0, -1.0, 1.0)
    return q[:, ::-1] if reverse else q


@dataclass
class CampKing:
    """Orbital interpolation state for one restricted SCF recovery."""

    previous: np.ndarray | None = None
    prior_fock: np.ndarray | None = None
    prior_energy: float = 0.0
    active: bool = False
    samples: list[tuple[float, float, float]] = field(default_factory=list)
    angles: np.ndarray | None = None
    position: float = 0.0

    def step(
        self, c: np.ndarray, fock: np.ndarray, energy: float, occ: int
    ) -> np.ndarray | None:
        """Interpolate on principal rotations of the occupied subspace.

        The eigenvalues of the occupied-to-virtual overlap Gram matrix
        are squared sines of the principal angles. Construct corresponding
        orbital bases by projecting in both directions and normalizing.

        Args:
            c: Molecular orbitals that produced the current density.
            fock: Fock matrix in eV for this density.
            energy: Current total heat of formation in eV.
            occ: Number of doubly occupied orbitals.

        Returns:
            Trial orbitals for re-evaluation, or None to diagonalize normally.
        """
        if self.previous is None:
            self.previous = c.copy()
            self.prior_fock = fock
            self.prior_energy = energy
            return None
        k = min(occ, len(c) - occ)
        if k == 0:
            return None
        if not self.active:
            occupied = c[:, :occ]
            virtual = c[:, occ:]
            old_virtual = self.previous[:, occ:]
            overlap = occupied.T @ old_virtual
            gram = overlap @ overlap.T
            if occ > 1:
                # RSP delegates to eigenvectors_LAPACK, whose diagonal
                # tie-break is significant for near-coincident orbitals.
                gram[np.diag_indices(occ)] += np.arange(1, occ + 1) * 1.0e-10
            values, basis = np.linalg.eigh(gram)
            basis = basis[:, ::-1]
            self.angles = np.arcsin(np.sqrt(np.clip(values[::-1][:k], 0.0, 1.0)))
            if self.angles[0] < 1e-14:
                self.previous = c.copy()
                self.prior_energy = energy
                self.prior_fock = fock
                return None
            virtual_basis = self.previous[: len(c) - occ, occ:].copy()
            virtual_basis[:, :k] = overlap.T @ basis[:, :k]
            virtual_basis = _schmidt(virtual_basis)
            old_occupied = self.previous[:, :occ]
            old_first = (
                old_occupied
                @ _schmidt(old_occupied.T @ occupied @ basis, reverse=True)[:, :k]
            )
            old_second = old_virtual @ virtual_basis
            first = occupied @ basis
            second = virtual @ _schmidt(virtual.T @ old_second, reverse=True)
            self.previous = np.column_stack((first, second))
            slope = -4.0 * np.dot(
                self.angles, np.diag(old_first.T @ self.prior_fock @ old_second[:, :k])
            )
            self.samples = [(1.0, self.prior_energy, float(slope))]
            self.position = 0.0
        first = self.previous[:, :k]
        second = self.previous[:, occ : occ + k]
        current = c if self.active else self.previous
        slope = -4.0 * np.dot(
            self.angles, np.diag(current[:, :k].T @ fock @ current[:, occ : occ + k])
        )
        self.samples.append((self.position, energy, float(slope)))
        # INTERP compares the improvement with a fixed zero-energy baseline.
        if (
            self.prior_energy - energy <= 0.9 * self.prior_energy
            and len(self.samples) <= 10
        ):
            self.position = _spline(self.samples, np.pi / (2 * self.angles[0]))
            theta = self.position * self.angles
            result = self.previous.copy()
            result[:, :k] = first * np.cos(theta) - second * np.sin(theta)
            result[:, occ : occ + k] = second * np.cos(theta) + first * np.sin(theta)
            self.active = True
            return result
        if self.active:
            self.previous = c.copy()
        self.active = False
        self.prior_fock = fock
        self.prior_energy = energy
        return None
