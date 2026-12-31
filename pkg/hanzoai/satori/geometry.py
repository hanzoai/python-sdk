"""Target Geometric Universe (G_0 .. G_n) for Zen 8 / Satori.

Implements:
1. Full 32-component Conformal Geometric Algebra Cl(4,1) with precomputed Cayley
   multiplication table, grade projections 0..5, reverse, inner/outer products,
   Euclidean point embedding P(x) = x + 0.5*||x||^2*e_inf + e_0, and exact
   inverse projection with off-shell multivector residual.
2. Cayley-Dickson Construction Tower (R=1, C=2, H=4, O=8, S=16, ...) with
   constructive algebraic witnesses for:
   - Quaternion (H) non-commutativity
   - Octonion (O) non-associativity (with alternativity verification)
   - Sedenion (S) explicit zero-divisor obstruction a*b = 0 with ||a||, ||b|| > 0
3. Spec Section 3 nine-property algebraic catalog (never assuming properties
   survive extension from one algebra into another).
"""

from __future__ import annotations

import math
from typing import Any, Sequence
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Spec Section 3: Explicit Nine-Property Algebraic Catalog
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlgebraProfile:
    """Explicit nine-property documentation required by Spec Section 3."""

    name: str
    dimension: int
    admissible_objects: str
    composition_and_identity: str
    invertibility_conditions: str
    associativity_status: str
    zero_divisors_and_degeneracies: str
    metric_and_topology: str
    representation_capacity: str
    computational_complexity: str
    numerical_stability: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "dimension": self.dimension,
            "admissible_objects": self.admissible_objects,
            "composition_and_identity": self.composition_and_identity,
            "invertibility_conditions": self.invertibility_conditions,
            "associativity_status": self.associativity_status,
            "zero_divisors_and_degeneracies": self.zero_divisors_and_degeneracies,
            "metric_and_topology": self.metric_and_topology,
            "representation_capacity": self.representation_capacity,
            "computational_complexity": self.computational_complexity,
            "numerical_stability": self.numerical_stability,
        }


ALGEBRA_CATALOG: dict[str, AlgebraProfile] = {
    "Cl(4,1)": AlgebraProfile(
        name="Conformal Geometric Algebra Cl(4,1)",
        dimension=32,
        admissible_objects="32-component multivectors over {e1,e2,e3,e+,e-} with null basis e0, e_inf",
        composition_and_identity="Associative geometric product with scalar identity 1",
        invertibility_conditions="Versors and blades with A*reverse(A) != 0 are invertible; null vectors P(x) have P(x)^2 = 0",
        associativity_status="Strictly associative; non-commutative for grade >= 1",
        zero_divisors_and_degeneracies="Contains null vectors (e0^2 = e_inf^2 = P(x)^2 = 0) and idempotent zero divisors (1 +/- e+e-)",
        metric_and_topology="Indefinite signature (+,+,+,+,-); conformal compactification of R^3 via null cone",
        representation_capacity="Unified points, point pairs, circles, spheres, planes, rigid motions, dilations, inversions",
        computational_complexity="O(32^2) = 1024 scalar ops general product; sparse blades much cheaper",
        numerical_stability="Requires null-cone normalization w = -(P . e_inf); off-shell drift tracked in residual R",
    ),
    "R": AlgebraProfile(
        name="Real Numbers R (Cayley-Dickson dim 1)",
        dimension=1,
        admissible_objects="Real scalars",
        composition_and_identity="Commutative, associative multiplication with identity 1",
        invertibility_conditions="Every nonzero scalar x != 0 has inverse 1/x",
        associativity_status="Associative and commutative (ordered field)",
        zero_divisors_and_degeneracies="None (division algebra)",
        metric_and_topology="Euclidean norm |x|, complete metric space",
        representation_capacity="1D scalar quantities and norms",
        computational_complexity="O(1)",
        numerical_stability="IEEE-754 float64 standard",
    ),
    "C": AlgebraProfile(
        name="Complex Numbers C (Cayley-Dickson dim 2)",
        dimension=2,
        admissible_objects="Pairs (a, b) with i^2 = -1",
        composition_and_identity="Commutative, associative multiplication with identity (1, 0)",
        invertibility_conditions="Every nonzero z has inverse conj(z)/|z|^2",
        associativity_status="Associative and commutative; loses total ordering",
        zero_divisors_and_degeneracies="None (normed division algebra)",
        metric_and_topology="Multiplicative Euclidean norm |z*w| = |z|*|w|",
        representation_capacity="2D phase, rotations, spectral encodings",
        computational_complexity="O(4) mults",
        numerical_stability="High; stable polar normalization",
    ),
    "H": AlgebraProfile(
        name="Quaternions H (Cayley-Dickson dim 4)",
        dimension=4,
        admissible_objects="4-tuples (w, x, y, z) over {1, i, j, k}",
        composition_and_identity="Associative, non-commutative multiplication with identity 1",
        invertibility_conditions="Every nonzero q has inverse conj(q)/||q||^2",
        associativity_status="Associative; COMMUTATIVITY FAILS (i*j = k != -k = j*i)",
        zero_divisors_and_degeneracies="None (normed division algebra)",
        metric_and_topology="Multiplicative Euclidean norm ||q1*q2|| = ||q1||*||q2||",
        representation_capacity="3D rotations SO(3) via Spin(3) double cover without gimbal lock",
        computational_complexity="O(16) mults",
        numerical_stability="High; unit-sphere renormalization prevents drift",
    ),
    "O": AlgebraProfile(
        name="Octonions O (Cayley-Dickson dim 8)",
        dimension=8,
        admissible_objects="8-tuples constructed by doubling H",
        composition_and_identity="Non-commutative, non-associative, alternative multiplication with identity 1",
        invertibility_conditions="Every nonzero x has two-sided inverse conj(x)/||x||^2",
        associativity_status="ASSOCIATIVITY FAILS ((a*b)*c != a*(b*c)); alternative laws (xx)y = x(xy) still hold",
        zero_divisors_and_degeneracies="None (largest finite-dimensional normed division algebra by Hurwitz theorem)",
        metric_and_topology="Multiplicative Euclidean norm ||x*y|| = ||x||*||y||",
        representation_capacity="Exceptional symmetries (G2), 7D cross product, Moufang loops",
        computational_complexity="O(64) mults",
        numerical_stability="Moderate; parenthesization order changes results",
    ),
    "S": AlgebraProfile(
        name="Sedenions S (Cayley-Dickson dim 16)",
        dimension=16,
        admissible_objects="16-tuples constructed by doubling O",
        composition_and_identity="Power-associative, non-alternative multiplication with identity 1",
        invertibility_conditions="BREAKS division property: zero divisors have no multiplicative inverse",
        associativity_status="Non-commutative, non-associative, NON-ALTERNATIVE",
        zero_divisors_and_degeneracies="EXPLICIT ZERO DIVISORS: nonzero a, b exist with a*b = 0 (norm multiplicativity fails)",
        metric_and_topology="Euclidean vector norm, NOT multiplicative (||a*b|| != ||a||*||b||)",
        representation_capacity="16D hypercomplex algebra requiring explicit obstruction tracking near zero-divisor cones",
        computational_complexity="O(256) mults",
        numerical_stability="Sensitive near zero-divisor submanifold (homeomorphic to G2)",
    ),
}


# ---------------------------------------------------------------------------
# Conformal Geometric Algebra Cl(4,1) — 32 Components
# ---------------------------------------------------------------------------

# Basis vector indices:
# bit 0 -> e1 (+1)
# bit 1 -> e2 (+1)
# bit 2 -> e3 (+1)
# bit 3 -> e+ (+1)
# bit 4 -> e- (-1)
_CGA_DIM = 32
_CGA_METRIC = (1.0, 1.0, 1.0, 1.0, -1.0)
_BASIS_NAMES = ("e1", "e2", "e3", "e+", "e-")


def _popcount(x: int) -> int:
    return x.bit_count()


def _blade_product_sign(a: int, b: int) -> float:
    """Compute sign s in {-1, +1} such that e_a * e_b = s * e_(a ^ b) in Cl(4,1)."""
    swaps = 0
    for bit_b in range(5):
        if (b >> bit_b) & 1:
            # Count set bits in `a` strictly above `bit_b`
            higher_mask = a >> (bit_b + 1)
            swaps += _popcount(higher_mask)
    sign = -1.0 if (swaps & 1) else 1.0
    common = a & b
    for k in range(5):
        if (common >> k) & 1:
            sign *= _CGA_METRIC[k]
    return sign


# Precomputed 32x32 Cayley multiplication table: _CGA_TABLE[a][b] = (a ^ b, sign)
_CGA_TABLE: tuple[tuple[tuple[int, float], ...], ...] = tuple(
    tuple((a ^ b, _blade_product_sign(a, b)) for b in range(_CGA_DIM))
    for a in range(_CGA_DIM)
)

_BLADE_GRADES: tuple[int, ...] = tuple(_popcount(i) for i in range(_CGA_DIM))


def blade_name(mask: int) -> str:
    """Human-readable basis blade name for a 5-bit mask."""
    if mask == 0:
        return "1"
    return "".join(_BASIS_NAMES[i] for i in range(5) if (mask >> i) & 1)


class CgaMultivector:
    """Full 32-component multivector in Conformal Geometric Algebra Cl(4,1).

    Null basis convention (standard Doran-Lasenby / Dorst):
        e_0   = 0.5 * (e_- - e_+)
        e_inf = e_- + e_+
    satisfying:
        e_0^2 = 0,  e_inf^2 = 0,  e_0 . e_inf = -1.
    Euclidean point x = (x1, x2, x3) embeds as the null grade-1 vector:
        P(x) = x1*e1 + x2*e2 + x3*e3 + 0.5*||x||^2*e_inf + e_0.
    """

    __slots__ = ("coeffs",)

    def __init__(self, coeffs: Sequence[float] | None = None) -> None:
        if coeffs is None:
            self.coeffs: tuple[float, ...] = (0.0,) * _CGA_DIM
        else:
            if len(coeffs) != _CGA_DIM:
                raise ValueError(f"Cl(4,1) multivector requires {_CGA_DIM} components, got {len(coeffs)}")
            self.coeffs = tuple(float(c) for c in coeffs)

    @classmethod
    def zero(cls) -> CgaMultivector:
        return cls()

    @classmethod
    def scalar(cls, value: float) -> CgaMultivector:
        c = [0.0] * _CGA_DIM
        c[0] = float(value)
        return cls(c)

    @classmethod
    def basis_blade(cls, mask: int, scale: float = 1.0) -> CgaMultivector:
        if not (0 <= mask < _CGA_DIM):
            raise ValueError(f"Basis blade mask must be in 0..31, got {mask}")
        c = [0.0] * _CGA_DIM
        c[mask] = float(scale)
        return cls(c)

    @classmethod
    def e1(cls, scale: float = 1.0) -> CgaMultivector:
        return cls.basis_blade(1 << 0, scale)

    @classmethod
    def e2(cls, scale: float = 1.0) -> CgaMultivector:
        return cls.basis_blade(1 << 1, scale)

    @classmethod
    def e3(cls, scale: float = 1.0) -> CgaMultivector:
        return cls.basis_blade(1 << 2, scale)

    @classmethod
    def e_plus(cls, scale: float = 1.0) -> CgaMultivector:
        return cls.basis_blade(1 << 3, scale)

    @classmethod
    def e_minus(cls, scale: float = 1.0) -> CgaMultivector:
        return cls.basis_blade(1 << 4, scale)

    @classmethod
    def e0(cls, scale: float = 1.0) -> CgaMultivector:
        """Conformal origin null vector e_0 = 0.5 * (e_- - e_+)."""
        c = [0.0] * _CGA_DIM
        c[1 << 3] = -0.5 * scale
        c[1 << 4] = 0.5 * scale
        return cls(c)

    @classmethod
    def e_inf(cls, scale: float = 1.0) -> CgaMultivector:
        """Conformal point-at-infinity null vector e_inf = e_- + e_+."""
        c = [0.0] * _CGA_DIM
        c[1 << 3] = 1.0 * scale
        c[1 << 4] = 1.0 * scale
        return cls(c)

    @classmethod
    def embed_point(cls, point: Sequence[float]) -> CgaMultivector:
        """Embed Euclidean 3D point x into Cl(4,1): P(x) = x + 0.5*||x||^2*e_inf + e_0."""
        if len(point) != 3:
            raise ValueError(f"Euclidean point must have 3 coordinates, got {len(point)}")
        x1, x2, x3 = float(point[0]), float(point[1]), float(point[2])
        half_sq = 0.5 * (x1 * x1 + x2 * x2 + x3 * x3)
        c = [0.0] * _CGA_DIM
        c[1 << 0] = x1
        c[1 << 1] = x2
        c[1 << 2] = x3
        # half_sq * (e+ + e-) + 0.5 * (e- - e+)
        c[1 << 3] = half_sq - 0.5
        c[1 << 4] = half_sq + 0.5
        return cls(c)

    def __getitem__(self, idx: int) -> float:
        return self.coeffs[idx]

    def __add__(self, other: CgaMultivector) -> CgaMultivector:
        return CgaMultivector([a + b for a, b in zip(self.coeffs, other.coeffs, strict=True)])

    def __sub__(self, other: CgaMultivector) -> CgaMultivector:
        return CgaMultivector([a - b for a, b in zip(self.coeffs, other.coeffs, strict=True)])

    def __neg__(self) -> CgaMultivector:
        return CgaMultivector([-a for a in self.coeffs])

    def scale(self, factor: float) -> CgaMultivector:
        return CgaMultivector([a * factor for a in self.coeffs])

    def geometric_product(self, other: CgaMultivector) -> CgaMultivector:
        """Full associative geometric product in Cl(4,1)."""
        out = [0.0] * _CGA_DIM
        a_coeffs = self.coeffs
        b_coeffs = other.coeffs
        for i in range(_CGA_DIM):
            ai = a_coeffs[i]
            if ai == 0.0:
                continue
            row = _CGA_TABLE[i]
            for j in range(_CGA_DIM):
                bj = b_coeffs[j]
                if bj == 0.0:
                    continue
                target, sign = row[j]
                out[target] += sign * ai * bj
        return CgaMultivector(out)

    def __mul__(self, other: CgaMultivector | float | int) -> CgaMultivector:
        if isinstance(other, (int, float)):
            return self.scale(float(other))
        return self.geometric_product(other)

    def __rmul__(self, other: float | int) -> CgaMultivector:
        return self.scale(float(other))

    def outer_product(self, other: CgaMultivector) -> CgaMultivector:
        """Exterior (wedge) product A ^ B."""
        out = [0.0] * _CGA_DIM
        a_coeffs = self.coeffs
        b_coeffs = other.coeffs
        for i in range(_CGA_DIM):
            ai = a_coeffs[i]
            if ai == 0.0:
                continue
            row = _CGA_TABLE[i]
            for j in range(_CGA_DIM):
                if i & j:
                    continue
                bj = b_coeffs[j]
                if bj == 0.0:
                    continue
                target, sign = row[j]
                out[target] += sign * ai * bj
        return CgaMultivector(out)

    def __xor__(self, other: CgaMultivector) -> CgaMultivector:
        return self.outer_product(other)

    def left_contraction(self, other: CgaMultivector) -> CgaMultivector:
        """Left contraction A _|_ B: keeps terms with grade(B) - grade(A) == grade(A^B)."""
        out = [0.0] * _CGA_DIM
        a_coeffs = self.coeffs
        b_coeffs = other.coeffs
        for i in range(_CGA_DIM):
            ai = a_coeffs[i]
            if ai == 0.0:
                continue
            ga = _BLADE_GRADES[i]
            row = _CGA_TABLE[i]
            for j in range(_CGA_DIM):
                bj = b_coeffs[j]
                if bj == 0.0:
                    continue
                gb = _BLADE_GRADES[j]
                if gb < ga:
                    continue
                target, sign = row[j]
                if _BLADE_GRADES[target] == gb - ga:
                    out[target] += sign * ai * bj
        return CgaMultivector(out)

    def inner_product(self, other: CgaMultivector) -> CgaMultivector:
        """Symmetric (fat-dot) inner product keeping grade |grade(A) - grade(B)|."""
        out = [0.0] * _CGA_DIM
        a_coeffs = self.coeffs
        b_coeffs = other.coeffs
        for i in range(_CGA_DIM):
            ai = a_coeffs[i]
            if ai == 0.0:
                continue
            ga = _BLADE_GRADES[i]
            row = _CGA_TABLE[i]
            for j in range(_CGA_DIM):
                bj = b_coeffs[j]
                if bj == 0.0:
                    continue
                gb = _BLADE_GRADES[j]
                target, sign = row[j]
                if _BLADE_GRADES[target] == abs(ga - gb):
                    out[target] += sign * ai * bj
        return CgaMultivector(out)

    def __or__(self, other: CgaMultivector) -> CgaMultivector:
        return self.inner_product(other)

    def grade_projection(self, grade: int) -> CgaMultivector:
        """Project onto homogeneous grade k in {0, 1, 2, 3, 4, 5}."""
        if not (0 <= grade <= 5):
            raise ValueError(f"Cl(4,1) grade must be in 0..5, got {grade}")
        return CgaMultivector([
            c if _BLADE_GRADES[i] == grade else 0.0 for i, c in enumerate(self.coeffs)
        ])

    def scalar_part(self) -> float:
        return self.coeffs[0]

    def reverse(self) -> CgaMultivector:
        """Clifford reversion ~A: multiplies grade-k blades by (-1)^(k(k-1)/2)."""
        return CgaMultivector([
            -c if ((_BLADE_GRADES[i] * (_BLADE_GRADES[i] - 1)) // 2) & 1 else c
            for i, c in enumerate(self.coeffs)
        ])

    def grade_involution(self) -> CgaMultivector:
        """Grade involution ^A: multiplies grade-k blades by (-1)^k."""
        return CgaMultivector([
            -c if (_BLADE_GRADES[i] & 1) else c for i, c in enumerate(self.coeffs)
        ])

    def clifford_conjugate(self) -> CgaMultivector:
        """Clifford conjugation: multiplies grade-k blades by (-1)^(k(k+1)/2)."""
        return CgaMultivector([
            -c if ((_BLADE_GRADES[i] * (_BLADE_GRADES[i] + 1)) // 2) & 1 else c
            for i, c in enumerate(self.coeffs)
        ])

    def euclidean_norm_sq(self) -> float:
        """Positive-definite coefficient L2 norm squared (useful for residual magnitude)."""
        return sum(c * c for c in self.coeffs)

    def euclidean_norm(self) -> float:
        return math.sqrt(self.euclidean_norm_sq())

    def conformal_norm_sq(self) -> float:
        """Signed Clifford scalar product <A * reverse(A)>_0."""
        return self.geometric_product(self.reverse()).scalar_part()

    def is_null(self, tol: float = 1e-9) -> bool:
        return abs(self.conformal_norm_sq()) <= tol

    @classmethod
    def translator(cls, delta: Sequence[float]) -> CgaMultivector:
        """Conformal translation versor T(t) = 1 - 0.5 * t * e_inf."""
        if len(delta) != 3:
            raise ValueError(f"Translation vector must have 3 coordinates, got {len(delta)}")
        t_vec = cls.e1(delta[0]) + cls.e2(delta[1]) + cls.e3(delta[2])
        return cls.scalar(1.0) - (t_vec * cls.e_inf()).scale(0.5)

    def apply_versor(self, versor: CgaMultivector) -> CgaMultivector:
        """Sandwich product V * self * reverse(V)."""
        return versor * self * versor.reverse()

    def inverse_project_point(
        self,
        tol: float = 1e-12,
    ) -> tuple[tuple[float, float, float], CgaMultivector, bool]:
        """Project a Cl(4,1) multivector back to Euclidean R^3 and return off-shell residual.

        Returns:
            (point_xyz, off_shell_residual, is_degenerate)
        where `off_shell_residual = self - P(point_xyz)` preserves ALL off-shell
        information (non-nullity, weight drift, and grades 0, 2, 3, 4, 5).
        """
        # Homogeneous weight w = -(self . e_inf) = coeff(e-) - coeff(e+)
        weight = -(self.inner_product(CgaMultivector.e_inf()).scalar_part())
        if abs(weight) <= tol:
            # Degenerate (at infinity or missing e0 component)
            return ((0.0, 0.0, 0.0), self, True)

        x1 = self.coeffs[1 << 0] / weight
        x2 = self.coeffs[1 << 1] / weight
        x3 = self.coeffs[1 << 2] / weight
        point = (x1, x2, x3)
        re_embedded = CgaMultivector.embed_point(point)
        residual = self - re_embedded
        return (point, residual, False)

    def memory_bytes(self) -> int:
        return _CGA_DIM * 8  # 32 float64 components

    def to_list(self) -> list[float]:
        return list(self.coeffs)

    def to_dict(self) -> dict[str, float]:
        return {blade_name(i): round(c, 12) for i, c in enumerate(self.coeffs) if abs(c) > 1e-15}

    def approx_eq(self, other: CgaMultivector, tol: float = 1e-9) -> bool:
        return (self - other).euclidean_norm() <= tol

    def __repr__(self) -> str:
        terms = [f"{c:.4g}*{blade_name(i)}" for i, c in enumerate(self.coeffs) if abs(c) > 1e-12]
        return f"CgaMultivector({' + '.join(terms) if terms else '0'})"


# ---------------------------------------------------------------------------
# Cayley-Dickson Construction Tower: R (1), C (2), H (4), O (8), S (16), ...
# ---------------------------------------------------------------------------


def _cd_add(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(x + y for x, y in zip(a, b, strict=True))


def _cd_sub(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(x - y for x, y in zip(a, b, strict=True))


def _cd_conj(x: tuple[float, ...]) -> tuple[float, ...]:
    if len(x) == 1:
        return x
    return (x[0],) + tuple(-v for v in x[1:])


def _cd_mul(x: tuple[float, ...], y: tuple[float, ...]) -> tuple[float, ...]:
    """Standard Cayley-Dickson doubling product: (a,b)*(c,d) = (ac - conj(d)b, da + b*conj(c))."""
    n = len(x)
    if n == 1:
        return (x[0] * y[0],)
    half = n // 2
    a, b = x[:half], x[half:]
    c, d = y[:half], y[half:]
    left = _cd_sub(_cd_mul(a, c), _cd_mul(_cd_conj(d), b))
    right = _cd_add(_cd_mul(d, a), _cd_mul(b, _cd_conj(c)))
    return left + right


class CayleyDickson:
    """Element of the Cayley-Dickson algebra of dimension 2^k (R, C, H, O, S, ...)."""

    __slots__ = ("coeffs",)

    def __init__(self, coeffs: Sequence[float]) -> None:
        n = len(coeffs)
        if n == 0 or (n & (n - 1)) != 0:
            raise ValueError(f"Cayley-Dickson dimension must be a power of 2, got {n}")
        self.coeffs: tuple[float, ...] = tuple(float(c) for c in coeffs)

    @property
    def dim(self) -> int:
        return len(self.coeffs)

    @property
    def algebra_name(self) -> str:
        return {1: "R", 2: "C", 4: "H", 8: "O", 16: "S"}.get(self.dim, f"CD({self.dim})")

    @classmethod
    def basis(cls, dim: int, index: int, scale: float = 1.0) -> CayleyDickson:
        if dim == 0 or (dim & (dim - 1)) != 0:
            raise ValueError(f"Dimension must be a power of 2, got {dim}")
        if not (0 <= index < dim):
            raise ValueError(f"Basis index must be in 0..{dim - 1}, got {index}")
        c = [0.0] * dim
        c[index] = float(scale)
        return cls(c)

    @classmethod
    def zero(cls, dim: int) -> CayleyDickson:
        return cls([0.0] * dim)

    def _check_dim(self, other: CayleyDickson) -> None:
        if self.dim != other.dim:
            raise ValueError(f"Dimension mismatch: {self.dim} != {other.dim}")

    def __add__(self, other: CayleyDickson) -> CayleyDickson:
        self._check_dim(other)
        return CayleyDickson(_cd_add(self.coeffs, other.coeffs))

    def __sub__(self, other: CayleyDickson) -> CayleyDickson:
        self._check_dim(other)
        return CayleyDickson(_cd_sub(self.coeffs, other.coeffs))

    def __neg__(self) -> CayleyDickson:
        return CayleyDickson(tuple(-c for c in self.coeffs))

    def scale(self, factor: float) -> CayleyDickson:
        return CayleyDickson(tuple(c * factor for c in self.coeffs))

    def conjugate(self) -> CayleyDickson:
        return CayleyDickson(_cd_conj(self.coeffs))

    def mul(self, other: CayleyDickson) -> CayleyDickson:
        self._check_dim(other)
        return CayleyDickson(_cd_mul(self.coeffs, other.coeffs))

    def __mul__(self, other: CayleyDickson | float | int) -> CayleyDickson:
        if isinstance(other, (int, float)):
            return self.scale(float(other))
        return self.mul(other)

    def __rmul__(self, other: float | int) -> CayleyDickson:
        return self.scale(float(other))

    def norm_sq(self) -> float:
        return sum(c * c for c in self.coeffs)

    def norm(self) -> float:
        return math.sqrt(self.norm_sq())

    def inverse(self, tol: float = 1e-12) -> CayleyDickson:
        ns = self.norm_sq()
        if ns <= tol:
            raise ZeroDivisionError("Cannot invert zero element in Cayley-Dickson algebra")
        return self.conjugate().scale(1.0 / ns)

    def commutator(self, other: CayleyDickson) -> CayleyDickson:
        """[a, b] = a*b - b*a."""
        return (self * other) - (other * self)

    def associator(self, b: CayleyDickson, c: CayleyDickson) -> CayleyDickson:
        """[a, b, c] = (a*b)*c - a*(b*c)."""
        return ((self * b) * c) - (self * (b * c))

    def approx_eq(self, other: CayleyDickson, tol: float = 1e-9) -> bool:
        self._check_dim(other)
        return (self - other).norm() <= tol

    def to_list(self) -> list[float]:
        return list(self.coeffs)

    def __repr__(self) -> str:
        terms = [f"{c:.4g}*e{i}" for i, c in enumerate(self.coeffs) if abs(c) > 1e-12]
        return f"CayleyDickson[{self.algebra_name}]({' + '.join(terms) if terms else '0'})"


@dataclass(frozen=True)
class AlgebraicWitness:
    """Constructive witness for an algebraic property or obstruction in G_n."""

    algebra: str
    dimension: int
    property_name: str
    holds: bool
    witness_norm: float
    inputs: dict[str, list[float]]
    details: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "algebra": self.algebra,
            "dimension": self.dimension,
            "property_name": self.property_name,
            "holds": self.holds,
            "witness_norm": round(self.witness_norm, 12),
            "inputs": self.inputs,
            "details": self.details,
        }


def verify_quaternion_non_commutativity() -> AlgebraicWitness:
    """Constructive witness that commutativity fails in H (dim 4): e1 * e2 != e2 * e1."""
    i = CayleyDickson.basis(4, 1)
    j = CayleyDickson.basis(4, 2)
    comm = i.commutator(j)
    norm = comm.norm()
    return AlgebraicWitness(
        algebra="H",
        dimension=4,
        property_name="non_commutativity_witness",
        holds=norm > 1e-9,
        witness_norm=norm,
        inputs={"a": i.to_list(), "b": j.to_list(), "commutator": comm.to_list()},
        details=f"In H: ||[e1, e2]|| = {norm:.6f} (i*j = k, j*i = -k)",
    )


def verify_octonion_non_associativity() -> AlgebraicWitness:
    """Constructive witness that associativity fails in O (dim 8) while alternativity holds."""
    e1 = CayleyDickson.basis(8, 1)
    e2 = CayleyDickson.basis(8, 2)
    e4 = CayleyDickson.basis(8, 4)
    assoc = e1.associator(e2, e4)
    assoc_norm = assoc.norm()
    # Verify left/right alternativity on the same elements
    left_alt = e1.associator(e1, e4).norm()
    right_alt = e1.associator(e4, e4).norm()
    holds = assoc_norm > 1e-9 and left_alt <= 1e-12 and right_alt <= 1e-12
    return AlgebraicWitness(
        algebra="O",
        dimension=8,
        property_name="non_associativity_witness",
        holds=holds,
        witness_norm=assoc_norm,
        inputs={
            "a": e1.to_list(),
            "b": e2.to_list(),
            "c": e4.to_list(),
            "associator": assoc.to_list(),
        },
        details=(
            f"In O: ||[e1, e2, e4]|| = {assoc_norm:.6f}; "
            f"left_alt={left_alt:.1e}, right_alt={right_alt:.1e}"
        ),
    )


def verify_sedenion_zero_divisor() -> AlgebraicWitness:
    """Constructive explicit sedenion zero-divisor witness in S (dim 16): a*b = 0 with ||a||,||b|| > 0.

    Under standard Cayley-Dickson doubling (a,b)*(c,d) = (ac - conj(d)b, da + b*conj(c)),
    a = e3 + e10 and b = e6 - e15 satisfy ||a|| = ||b|| = sqrt(2) and a * b = 0 identically.
    """
    a = CayleyDickson.basis(16, 3) + CayleyDickson.basis(16, 10)
    b = CayleyDickson.basis(16, 6) - CayleyDickson.basis(16, 15)
    prod = a * b
    prod_norm = prod.norm()
    if prod_norm > 1e-12:
        # Fallback search over canonical 2-term basis pairs if convention differs
        found = False
        for i in range(1, 8):
            for j in range(9, 16):
                cand_a = CayleyDickson.basis(16, i) + CayleyDickson.basis(16, j)
                for k in range(1, 8):
                    for l in range(9, 16):
                        for sgn in (1.0, -1.0):
                            cand_b = CayleyDickson.basis(16, k) + CayleyDickson.basis(16, l, sgn)
                            p = cand_a * cand_b
                            if p.norm() <= 1e-12:
                                a, b, prod, prod_norm = cand_a, cand_b, p, p.norm()
                                found = True
                                break
                        if found:
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                break

    holds = a.norm() > 0.0 and b.norm() > 0.0 and prod_norm <= 1e-12
    return AlgebraicWitness(
        algebra="S",
        dimension=16,
        property_name="sedenion_zero_divisor_obstruction",
        holds=holds,
        witness_norm=prod_norm,
        inputs={
            "a": a.to_list(),
            "b": b.to_list(),
            "product": prod.to_list(),
        },
        details=(
            f"In S (dim 16): ||a||={a.norm():.6f}, ||b||={b.norm():.6f}, "
            f"||a*b||={prod_norm:.12e} (exact zero-divisor obstruction)"
        ),
    )


def verify_cayley_dickson_tower() -> dict[str, Any]:
    """Run constructive algebraic property verifications across R, C, H, O, S."""
    # R & C sanity
    c1 = CayleyDickson([2.0, 3.0])
    c2 = CayleyDickson([-1.0, 4.0])
    c_comm = c1.commutator(c2).norm() <= 1e-12

    h_wit = verify_quaternion_non_commutativity()
    o_wit = verify_octonion_non_associativity()
    s_wit = verify_sedenion_zero_divisor()

    return {
        "C_commutative": c_comm,
        "H_non_commutative": h_wit.to_dict(),
        "O_non_associative": o_wit.to_dict(),
        "S_zero_divisor": s_wit.to_dict(),
        "all_verified": c_comm and h_wit.holds and o_wit.holds and s_wit.holds,
    }
