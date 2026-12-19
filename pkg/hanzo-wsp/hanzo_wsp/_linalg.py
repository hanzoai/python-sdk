"""Lightweight linear algebra helpers (pure Python stdlib with optional NumPy acceleration).

All public functions accept either plain nested Python sequences or ``numpy.ndarray``
instances and return JSON-friendly Python ``list[list[float]]`` / ``list[float]`` /
``float`` values so downstream code stays 100% dependency-free and deterministic.
"""

from __future__ import annotations

import json
import math
import hashlib
from typing import Any, Sequence

try:
    import numpy as _np  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional dependency
    _np = None

Matrix = list[list[float]]
Vector = list[float]


def has_numpy() -> bool:
    """Return True when optional NumPy acceleration is importable."""
    return _np is not None


def to_vector(v: Sequence[float] | Any) -> Vector:
    """Convert any 1D sequence or ndarray to a fresh list of finite floats."""
    if hasattr(v, "tolist"):
        v = v.tolist()
    out = [float(x) for x in v]
    for x in out:
        if not math.isfinite(x):
            raise ValueError(f"Vector contains non-finite value: {x}")
    return out


def to_matrix(m: Sequence[Sequence[float]] | Any) -> Matrix:
    """Convert any 2D sequence or ndarray to a fresh rectangular list[list[float]]."""
    if hasattr(m, "tolist"):
        m = m.tolist()
    rows = [to_vector(r) for r in m]
    if not rows:
        raise ValueError("Matrix must have at least one row")
    cols = len(rows[0])
    if cols == 0:
        raise ValueError("Matrix must have at least one column")
    for idx, row in enumerate(rows):
        if len(row) != cols:
            raise ValueError(f"Ragged matrix: row {idx} has length {len(row)}, expected {cols}")
    return rows


def shape(m: Matrix) -> tuple[int, int]:
    return len(m), len(m[0])


def zeros(rows: int, cols: int) -> Matrix:
    return [[0.0] * cols for _ in range(rows)]


def eye(n: int) -> Matrix:
    return [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]


def clone_matrix(m: Matrix) -> Matrix:
    return [row[:] for row in m]


def transpose(m: Matrix) -> Matrix:
    rows, cols = shape(m)
    return [[m[i][j] for i in range(rows)] for j in range(cols)]


def dot(u: Vector, v: Vector) -> float:
    if len(u) != len(v):
        raise ValueError(f"Vector length mismatch: {len(u)} vs {len(v)}")
    return math.fsum(a * b for a, b in zip(u, v, strict=True))


def vec_norm(v: Vector) -> float:
    return math.sqrt(math.fsum(x * x for x in v))


def frobenius_norm(m: Matrix) -> float:
    return math.sqrt(math.fsum(x * x for row in m for x in row))


def outer(u: Vector, v: Vector) -> Matrix:
    return [[ui * vj for vj in v] for ui in u]


def matvec(m: Matrix, v: Vector) -> Vector:
    _, cols = shape(m)
    if cols != len(v):
        raise ValueError(f"matvec dimension mismatch: ({len(m)}, {cols}) @ ({len(v)},)")
    if _np is not None and len(m) * cols >= 4096:
        arr = _np.asarray(m, dtype=_np.float64) @ _np.asarray(v, dtype=_np.float64)
        return [float(x) for x in arr.tolist()]
    return [math.fsum(a * b for a, b in zip(row, v, strict=True)) for row in m]


def matmul(a: Matrix, b: Matrix) -> Matrix:
    ra, ca = shape(a)
    rb, cb = shape(b)
    if ca != rb:
        raise ValueError(f"matmul dimension mismatch: ({ra}, {ca}) @ ({rb}, {cb})")
    if _np is not None and ra * ca * cb >= 4096:
        arr = _np.asarray(a, dtype=_np.float64) @ _np.asarray(b, dtype=_np.float64)
        return [[float(x) for x in row] for row in arr.tolist()]
    bt = transpose(b)
    return [[math.fsum(x * y for x, y in zip(row, col, strict=True)) for col in bt] for row in a]


def add_matrices(a: Matrix, b: Matrix) -> Matrix:
    ra, ca = shape(a)
    rb, cb = shape(b)
    if (ra, ca) != (rb, cb):
        raise ValueError(f"add_matrices shape mismatch: {(ra, ca)} vs {(rb, cb)}")
    return [[a[i][j] + b[i][j] for j in range(ca)] for i in range(ra)]


def sub_matrices(a: Matrix, b: Matrix) -> Matrix:
    ra, ca = shape(a)
    rb, cb = shape(b)
    if (ra, ca) != (rb, cb):
        raise ValueError(f"sub_matrices shape mismatch: {(ra, ca)} vs {(rb, cb)}")
    return [[a[i][j] - b[i][j] for j in range(ca)] for i in range(ra)]


def scale_matrix(a: Matrix, scalar: float) -> Matrix:
    return [[x * scalar for x in row] for row in a]


def orthonormal_basis_rows(c_mat: Matrix, tol: float = 1e-10) -> Matrix:
    """Compute an orthonormal basis Q (rows are unit orthogonal vectors) for row(C).

    Uses NumPy SVD when available; otherwise uses double-pass Modified Gram-Schmidt
    with row-norm pivoting for machine-precision orthogonality (< 1e-14).
    """
    rows, cols = shape(c_mat)
    if _np is not None:
        arr = _np.asarray(c_mat, dtype=_np.float64)
        _, s, vt = _np.linalg.svd(arr, full_matrices=False)
        if s.size == 0 or float(s[0]) == 0.0:
            return []
        cutoff = max(tol, float(s[0]) * 1e-12)
        keep = int(_np.sum(s > cutoff))
        return [[float(x) for x in vt[i].tolist()] for i in range(keep)]

    # Pure Python: row-norm pivoted Modified Gram-Schmidt with full re-orthogonalization.
    work = [row[:] for row in c_mat]
    basis: list[Vector] = []
    max_initial_norm = max((vec_norm(r) for r in work), default=0.0)
    if max_initial_norm == 0.0:
        return []
    cutoff = max(tol, max_initial_norm * 1e-12)

    for _ in range(min(rows, cols)):
        best_idx = -1
        best_norm = 0.0
        for idx, r in enumerate(work):
            nrm = vec_norm(r)
            if nrm > best_norm:
                best_norm = nrm
                best_idx = idx
        if best_idx < 0 or best_norm <= cutoff:
            break
        q = [x / best_norm for x in work[best_idx]]
        # Re-orthogonalize q against existing basis twice for < 1e-15 drift
        for _pass in range(2):
            for b in basis:
                proj = dot(q, b)
                q = [qi - proj * bi for qi, bi in zip(q, b, strict=True)]
            q_nrm = vec_norm(q)
            if q_nrm <= cutoff:
                q = []
                break
            q = [qi / q_nrm for qi in q]
        if not q:
            work[best_idx] = [0.0] * cols
            continue
        basis.append(q)
        # Deflate remaining rows against q
        for idx in range(rows):
            proj = dot(work[idx], q)
            if proj != 0.0:
                work[idx] = [work[idx][j] - proj * q[j] for j in range(cols)]
    return basis


def nullspace_projector(c_mat: Matrix, tol: float = 1e-10) -> tuple[Matrix, int]:
    """Build exact orthogonal projector P_null = I - Q^T Q onto null(C_align).

    Returns (P_null, preserved_rank) where P_null @ C_align^T == 0 to machine precision.
    """
    _, cols = shape(c_mat)
    basis = orthonormal_basis_rows(c_mat, tol=tol)
    rank = len(basis)
    proj = eye(cols)
    if rank == 0:
        return proj, 0
    for q in basis:
        for i in range(cols):
            qi = q[i]
            row_i = proj[i]
            for j in range(cols):
                row_i[j] -= qi * q[j]
    return proj, rank


def symmetric_eigen(a: Matrix, max_iter: int = 250, tol: float = 1e-12) -> tuple[Vector, Matrix]:
    """Compute eigenvalues (descending) and eigenvectors (columns) of a symmetric matrix."""
    n, m = shape(a)
    if n != m:
        raise ValueError(f"Expected square matrix, got {(n, m)}")
    if _np is not None:
        arr = _np.asarray(a, dtype=_np.float64)
        arr = 0.5 * (arr + arr.T)
        vals, vecs = _np.linalg.eigh(arr)
        order = _np.argsort(vals)[::-1]
        vals = vals[order]
        vecs = vecs[:, order]
        return [float(x) for x in vals.tolist()], [[float(x) for x in r] for r in vecs.tolist()]

    # Pure-Python classical Jacobi rotation eigensolver (exact for small/medium matrices)
    mat = [[0.5 * (a[i][j] + a[j][i]) for j in range(n)] for i in range(n)]
    vecs = eye(n)
    if n == 1:
        return [mat[0][0]], vecs

    for _ in range(max_iter * n):
        # Find largest off-diagonal element
        p, q = 0, 1
        max_off = abs(mat[0][1])
        for i in range(n):
            for j in range(i + 1, n):
                val = abs(mat[i][j])
                if val > max_off:
                    max_off = val
                    p, q = i, j
        if max_off <= tol:
            break
        app = mat[p][p]
        aqq = mat[q][q]
        apq = mat[p][q]
        tau = (aqq - app) / (2.0 * apq)
        t = (1.0 / (tau + math.sqrt(1.0 + tau * tau))) if tau >= 0.0 else (-1.0 / (-tau + math.sqrt(1.0 + tau * tau)))
        c = 1.0 / math.sqrt(1.0 + t * t)
        s = t * c

        for k in range(n):
            if k != p and k != q:
                akp = mat[k][p]
                akq = mat[k][q]
                mat[k][p] = mat[p][k] = c * akp - s * akq
                mat[k][q] = mat[q][k] = s * akp + c * akq
        mat[p][p] = c * c * app - 2.0 * s * c * apq + s * s * aqq
        mat[q][q] = s * s * app + 2.0 * s * c * apq + c * c * aqq
        mat[p][q] = mat[q][p] = 0.0

        for k in range(n):
            vkp = vecs[k][p]
            vkq = vecs[k][q]
            vecs[k][p] = c * vkp - s * vkq
            vecs[k][q] = s * vkp + c * vkq

    order = sorted(range(n), key=lambda idx: mat[idx][idx], reverse=True)
    evals = [mat[i][i] for i in order]
    ordered_vecs = [[vecs[r][c] for c in order] for r in range(n)]
    return evals, ordered_vecs


def singular_values_and_top_left(a: Matrix) -> tuple[Vector, Vector]:
    """Return descending singular values and the leading unit left singular vector u_1."""
    rows, cols = shape(a)
    if _np is not None:
        arr = _np.asarray(a, dtype=_np.float64)
        u, s, _ = _np.linalg.svd(arr, full_matrices=False)
        u1 = [float(x) for x in u[:, 0].tolist()] if u.shape[1] > 0 else [0.0] * rows
        return [float(x) for x in s.tolist()], u1

    at = transpose(a)
    if rows <= cols:
        gram = matmul(a, at)
        evals, evecs = symmetric_eigen(gram)
        svals = [math.sqrt(max(ev, 0.0)) for ev in evals]
        u1 = [evecs[r][0] for r in range(rows)]
        return svals, u1

    gram = matmul(at, a)
    evals, evecs = symmetric_eigen(gram)
    svals = [math.sqrt(max(ev, 0.0)) for ev in evals]
    v1 = [evecs[r][0] for r in range(cols)]
    u1_raw = matvec(a, v1)
    u1_norm = vec_norm(u1_raw)
    u1 = [x / u1_norm for x in u1_raw] if u1_norm > 0.0 else [1.0 if i == 0 else 0.0 for i in range(rows)]
    return svals, u1


def canonical_digest(payload: Any) -> str:
    """Deterministic SHA-256 hex digest over canonical JSON serialization."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def matrix_digest(m: Matrix) -> str:
    """Deterministic SHA-256 hex digest of a matrix rounded to IEEE-754 repr."""
    return canonical_digest([[repr(float(x)) for x in row] for row in m])
