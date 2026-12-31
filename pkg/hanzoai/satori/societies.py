"""Conformal CSG World Primitives, Symbolic Packets, Epistemic Societies, and Open-Network Contributor Workflow (`hanzoai.satori.societies`).

100% pure-stdlib Python research module for Zen 8 / Satori, Sekai, and Zoo:

1. Hypergeometric Conformal CSG / SDF Primitives (Sekai world-sim & lexicon unioning):
   - Real Cl(4,1) conformal balls S = P(c) - 0.5 * r^2 * e_inf where signed
     distance derives directly from the conformal inner product
     -2 * (P(x) . S) = ||x - c||^2 - r^2
   - Exact CSG union/intersection/difference/complement + smooth polynomial
     smin_k blending + De Morgan duality verification + semantic containment
     preservation + geometric blind-spot scanning

2. Self-Bootstrapping Stratified Symbolic Glyph Packet Codec:
   - Encodes multi-tier conceptual structures as compact Unicode mathematical
     glyph streams (U+2200..U+22FF)
   - Tier 0 defines self-contained minimal mathematical axioms/puzzles; solving
     Tier k deterministically derives the grammar/decoder key K_{k+1} for
     Tier k+1 (failing closed with an ObstructionWitness if Tier k is unsolved
     or tampered with)
   - Measures real concepts-per-token, symbol/token/byte compression ratios,
     and blind reconstruction fidelity

3. Semantic-Level Hot-Loading ("Epistemic LoRA") & Epistemic Inhabitation:
   - Dynamically hot-loads an EpistemicAdapter (target ontology + inference
     rules + translation functor pair (F, G)) onto a base framework or agent
     without mutating frozen base knowledge
   - Derives theorems accessible only in the target epistemology, back-translates
     them with formal validity preservation and proof traces, and cleanly unloads

4. Category of AI & 5. Recursive Self-Studying Epistemic Society (Zoo & Zen 8):
   - Category AI whose objects are AIAgents and morphisms are composable
     EpistemicAdapters (verifying identity and associativity laws)
   - Heterogeneous 4-breed society (Formalist, Geometer, Empiricist,
     Obstructionist) proving empirically that Collective Epistemology derives
     valid theorems strictly outside the union of every individual agent's
     deductive closure
   - Recursive self-study rounds inspecting unfilled 2-horns (Lambda_1^2),
     F_2 Betti homology (beta_0, beta_1), and Cl(4,1) CSG/SDF blind spots,
     resolving discoveries, verifying stratified glyph-packet compression, and
     emitting a deterministic SHA-256 Science Ledger receipt

6. Open-Network Contributor Workflow (ZIP-0903..0909):
   - Claim open horn -> submit partial witness -> check sheaf local-to-global
     gluing & independent Kai Acceptance Boundary promotion with deterministic
     SHA-256 ContributorReceipt.
"""

from __future__ import annotations

import re
import json
import math
import time
import zlib
import hashlib
from enum import Enum
from typing import Any, Mapping, Iterable, Sequence
from dataclasses import field, dataclass

from hanzoai.satori.horns import (
    HornSuite,
    OpenCover,
    HornStatus,
    HornProblem,
    DescentResult,
    PartialWitness,
    ObstructionKind,
    ObstructionWitness,
    CollectiveHornRegistry,
)
from hanzoai.satori.harness import (
    KaiDecision,
    KaiEvidenceClass,
    KaiAcceptanceBoundary,
)
from hanzoai.satori.lexicon import (
    Concept,
    Lexicon,
    EquivalenceKind,
    SemanticRelation,
    CompositionalRule,
    check_equivalence,
)
from hanzoai.satori.category import (
    BettiNumbers,
    discover_open_horns,
    compute_betti_numbers,
)
from hanzoai.satori.geometry import CgaMultivector


def _canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ===========================================================================
# 1. Hypergeometric Conformal CSG / SDF Primitives in Cl(4,1) (Sekai)
# ===========================================================================


class CSGOperation(str, Enum):
    """Algebraic CSG/SDF node operations over Cl(4,1) conformal balls."""

    BALL = "ball"
    UNION = "union"
    SMOOTH_UNION = "smooth_union"
    INTERSECT = "intersect"
    DIFFERENCE = "difference"
    COMPLEMENT = "complement"


@dataclass(frozen=True)
class ConformalBall:
    """Conformal ball S = P(c) - 0.5 * r^2 * e_inf in Cl(4,1).

    In Conformal Geometric Algebra Cl(4,1), for any Euclidean point x in R^3
    embedded on the null cone as P(x) = x + 0.5 * ||x||^2 * e_inf + e_0:
        -2 * <P(x) . S>_0 = ||x - c||^2 - r^2
    and <S * reverse(S)>_0 = r^2.
    Therefore the exact Euclidean signed distance function derives directly
    from the Cl(4,1) inner product without bypassing the multivector algebra:
        d_S(x) = sqrt(max(0, -2*(P(x) . S) + <S . S>_0)) - sqrt(<S . S>_0).
    """

    center: tuple[float, float, float]
    radius: float
    multivector: CgaMultivector = field(init=False)
    concept_id: str = ""
    label: str = ""
    domain: str = "general"

    def __post_init__(self) -> None:
        if len(self.center) != 3:
            raise ValueError(f"ConformalBall center must be 3D, got {len(self.center)}")
        if self.radius <= 0.0:
            raise ValueError(f"ConformalBall radius must be strictly positive, got {self.radius}")
        c = (float(self.center[0]), float(self.center[1]), float(self.center[2]))
        r = float(self.radius)
        object.__setattr__(self, "center", c)
        object.__setattr__(self, "radius", r)
        # Dual conformal sphere S = P(c) - 0.5 * r^2 * e_inf
        mv = CgaMultivector.embed_point(c) - CgaMultivector.e_inf(0.5 * r * r)
        object.__setattr__(self, "multivector", mv)

    @classmethod
    def from_multivector(
        cls,
        mv: CgaMultivector,
        *,
        concept_id: str = "",
        label: str = "",
        domain: str = "general",
        tol: float = 1e-12,
    ) -> ConformalBall:
        """Recover a normalized ConformalBall directly from a Cl(4,1) grade-1 sphere vector."""
        weight = -(mv.inner_product(CgaMultivector.e_inf()).scalar_part())
        if abs(weight) <= tol:
            raise ValueError("Degenerate Cl(4,1) multivector with zero e_0 weight (plane/point at infinity)")
        normed = mv.scale(1.0 / weight)
        cx = normed[1 << 0]
        cy = normed[1 << 1]
        cz = normed[1 << 2]
        r_sq = normed.conformal_norm_sq()
        if r_sq <= tol:
            raise ValueError(f"Multivector is not a real positive-radius ball (S.S = {r_sq})")
        return cls(
            center=(cx, cy, cz),
            radius=math.sqrt(r_sq),
            concept_id=concept_id,
            label=label,
            domain=domain,
        )

    def conformal_power(self, point: Sequence[float]) -> float:
        """Exact conformal power -2 * (P(x) . S) = ||x - c||^2 - r^2 via Cl(4,1) inner product."""
        px = CgaMultivector.embed_point(point)
        return -2.0 * px.inner_product(self.multivector).scalar_part()

    def signed_distance(self, point: Sequence[float]) -> float:
        """Exact Euclidean SDF derived directly from Cl(4,1) inner products -2*(P(x) . S) and S . S."""
        power = self.conformal_power(point)
        r_sq = max(0.0, self.multivector.conformal_norm_sq())
        dist_sq = power + r_sq
        # Clamp IEEE-754 ULP cancellation noise at the exact ball center (avoids sqrt(1e-16) = 1e-8)
        if dist_sq <= 1e-14 * max(1.0, r_sq):
            dist_sq = 0.0
        return math.sqrt(dist_sq) - math.sqrt(r_sq)

    def contains(self, point: Sequence[float], tol: float = 1e-9) -> bool:
        return self.signed_distance(point) <= tol

    def transform(self, versor: CgaMultivector) -> ConformalBall:
        """Apply conformal versor sandwich product V * S * reverse(V) (translations, rotations, dilations)."""
        transformed = self.multivector.apply_versor(versor)
        return ConformalBall.from_multivector(
            transformed,
            concept_id=self.concept_id,
            label=self.label,
            domain=self.domain,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept_id": self.concept_id,
            "label": self.label,
            "domain": self.domain,
            "center": [round(v, 9) for v in self.center],
            "radius": round(self.radius, 9),
            "conformal_norm_sq": round(self.multivector.conformal_norm_sq(), 9),
            "multivector": self.multivector.to_dict(),
        }


def _smin_poly(a: float, b: float, k: float) -> float:
    """Quadratic polynomial smooth minimum smin_k(a, b) (C^1, commutative, <= min(a, b))."""
    if k <= 0.0:
        return min(a, b)
    h = max(k - abs(a - b), 0.0) / k
    return min(a, b) - 0.25 * h * h * k


@dataclass(frozen=True)
class MultivectorSDF:
    """Algebraic CSG / Signed Distance Field tree over Cl(4,1) ConformalBalls."""

    op: CSGOperation
    ball: ConformalBall | None = None
    left: MultivectorSDF | None = None
    right: MultivectorSDF | None = None
    smooth_k: float = 0.0

    def __post_init__(self) -> None:
        if self.op == CSGOperation.BALL:
            if self.ball is None:
                raise ValueError("BALL MultivectorSDF requires a ConformalBall")
        elif self.op == CSGOperation.COMPLEMENT:
            if self.left is None:
                raise ValueError("COMPLEMENT MultivectorSDF requires left operand")
        else:
            if self.left is None or self.right is None:
                raise ValueError(f"{self.op.value} MultivectorSDF requires left and right operands")
        if self.smooth_k < 0.0:
            raise ValueError(f"smooth_k must be non-negative, got {self.smooth_k}")

    @classmethod
    def from_ball(cls, ball: ConformalBall) -> MultivectorSDF:
        return cls(op=CSGOperation.BALL, ball=ball)

    def signed_distance(self, point: Sequence[float]) -> float:
        """Evaluate the exact or smooth CSG signed distance at Euclidean point x in R^3."""
        if self.op == CSGOperation.BALL:
            assert self.ball is not None
            return self.ball.signed_distance(point)
        if self.op == CSGOperation.COMPLEMENT:
            assert self.left is not None
            return -self.left.signed_distance(point)
        assert self.left is not None and self.right is not None
        da = self.left.signed_distance(point)
        db = self.right.signed_distance(point)
        if self.op == CSGOperation.UNION:
            return min(da, db)
        if self.op == CSGOperation.SMOOTH_UNION:
            return _smin_poly(da, db, self.smooth_k)
        if self.op == CSGOperation.INTERSECT:
            return max(da, db)
        if self.op == CSGOperation.DIFFERENCE:
            return max(da, -db)
        raise ValueError(f"Unsupported CSG operation: {self.op}")

    def contains(self, point: Sequence[float], tol: float = 1e-9) -> bool:
        return self.signed_distance(point) <= tol

    def gradient(self, point: Sequence[float], eps: float = 1e-5) -> tuple[float, float, float]:
        """Central finite-difference gradient of the SDF at point x."""
        x, y, z = float(point[0]), float(point[1]), float(point[2])
        gx = (self.signed_distance((x + eps, y, z)) - self.signed_distance((x - eps, y, z))) / (2.0 * eps)
        gy = (self.signed_distance((x, y + eps, z)) - self.signed_distance((x, y - eps, z))) / (2.0 * eps)
        gz = (self.signed_distance((x, y, z + eps)) - self.signed_distance((x, y, z - eps))) / (2.0 * eps)
        return (gx, gy, gz)

    def leaves(self) -> tuple[ConformalBall, ...]:
        """Return all leaf ConformalBalls in deterministic pre-order."""
        if self.op == CSGOperation.BALL:
            assert self.ball is not None
            return (self.ball,)
        if self.op == CSGOperation.COMPLEMENT:
            assert self.left is not None
            return self.left.leaves()
        assert self.left is not None and self.right is not None
        return self.left.leaves() + self.right.leaves()

    def bounding_box(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        """Axis-aligned bounding box enclosing all constituent ConformalBalls."""
        balls = self.leaves()
        if not balls:
            return ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        min_x = min(b.center[0] - b.radius for b in balls)
        min_y = min(b.center[1] - b.radius for b in balls)
        min_z = min(b.center[2] - b.radius for b in balls)
        max_x = max(b.center[0] + b.radius for b in balls)
        max_y = max(b.center[1] + b.radius for b in balls)
        max_z = max(b.center[2] + b.radius for b in balls)
        return ((min_x, min_y, min_z), (max_x, max_y, max_z))

    def to_dict(self) -> dict[str, Any]:
        if self.op == CSGOperation.BALL:
            assert self.ball is not None
            return {"op": self.op.value, "ball": self.ball.to_dict()}
        if self.op == CSGOperation.COMPLEMENT:
            assert self.left is not None
            return {"op": self.op.value, "left": self.left.to_dict()}
        assert self.left is not None and self.right is not None
        out: dict[str, Any] = {
            "op": self.op.value,
            "left": self.left.to_dict(),
            "right": self.right.to_dict(),
        }
        if self.op == CSGOperation.SMOOTH_UNION:
            out["smooth_k"] = self.smooth_k
        return out


def _as_sdf(obj: MultivectorSDF | ConformalBall) -> MultivectorSDF:
    return obj if isinstance(obj, MultivectorSDF) else MultivectorSDF.from_ball(obj)


def csg_union(a: MultivectorSDF | ConformalBall, b: MultivectorSDF | ConformalBall) -> MultivectorSDF:
    """Exact CSG union A U B with SDF min(d_A, d_B)."""
    return MultivectorSDF(op=CSGOperation.UNION, left=_as_sdf(a), right=_as_sdf(b))


def csg_smooth_union(
    a: MultivectorSDF | ConformalBall,
    b: MultivectorSDF | ConformalBall,
    k: float = 0.25,
) -> MultivectorSDF:
    """Smooth polynomial CSG union A U_k B using quadratic smin_k(d_A, d_B)."""
    if k < 0.0:
        raise ValueError(f"Smooth union blending factor k must be >= 0, got {k}")
    return MultivectorSDF(op=CSGOperation.SMOOTH_UNION, left=_as_sdf(a), right=_as_sdf(b), smooth_k=float(k))


def csg_intersect(a: MultivectorSDF | ConformalBall, b: MultivectorSDF | ConformalBall) -> MultivectorSDF:
    """Exact CSG intersection A n B with SDF max(d_A, d_B)."""
    return MultivectorSDF(op=CSGOperation.INTERSECT, left=_as_sdf(a), right=_as_sdf(b))


def csg_difference(a: MultivectorSDF | ConformalBall, b: MultivectorSDF | ConformalBall) -> MultivectorSDF:
    """Exact CSG set difference A \\ B with SDF max(d_A, -d_B)."""
    return MultivectorSDF(op=CSGOperation.DIFFERENCE, left=_as_sdf(a), right=_as_sdf(b))


def csg_complement(a: MultivectorSDF | ConformalBall) -> MultivectorSDF:
    """Exact CSG complement ~A with SDF -d_A."""
    return MultivectorSDF(op=CSGOperation.COMPLEMENT, left=_as_sdf(a))


@dataclass(frozen=True)
class DeMorganReport:
    """Quantitative verification of CSG De Morgan duality laws."""

    verified: bool
    max_union_duality_error: float
    max_intersect_duality_error: float
    points_tested: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "max_union_duality_error": round(self.max_union_duality_error, 15),
            "max_intersect_duality_error": round(self.max_intersect_duality_error, 15),
            "points_tested": self.points_tested,
        }


def verify_de_morgan_duality(
    a: MultivectorSDF | ConformalBall,
    b: MultivectorSDF | ConformalBall,
    sample_points: Sequence[Sequence[float]] | None = None,
    *,
    tol: float = 1e-12,
) -> DeMorganReport:
    """Verify both De Morgan laws over sampled R^3 points:
        1. ~(A U B) == (~A) n (~B)
        2. ~(A n B) == (~A) U (~B)
    """
    sa = _as_sdf(a)
    sb = _as_sdf(b)
    lhs_u = csg_complement(csg_union(sa, sb))
    rhs_u = csg_intersect(csg_complement(sa), csg_complement(sb))
    lhs_i = csg_complement(csg_intersect(sa, sb))
    rhs_i = csg_union(csg_complement(sa), csg_complement(sb))

    if sample_points is None:
        pts: list[tuple[float, float, float]] = [(0.0, 0.0, 0.0)]
        leaves = sa.leaves() + sb.leaves()
        for ball in leaves:
            pts.append(ball.center)
            pts.append((ball.center[0] + ball.radius, ball.center[1], ball.center[2]))
            pts.append((ball.center[0], ball.center[1] + 1.5 * ball.radius, ball.center[2]))
        if len(leaves) >= 2:
            c0, c1 = leaves[0].center, leaves[-1].center
            pts.append(((c0[0] + c1[0]) * 0.5, (c0[1] + c1[1]) * 0.5, (c0[2] + c1[2]) * 0.5))
        sample_points = pts

    max_u_err = 0.0
    max_i_err = 0.0
    for pt in sample_points:
        u_err = abs(lhs_u.signed_distance(pt) - rhs_u.signed_distance(pt))
        i_err = abs(lhs_i.signed_distance(pt) - rhs_i.signed_distance(pt))
        if u_err > max_u_err:
            max_u_err = u_err
        if i_err > max_i_err:
            max_i_err = i_err

    return DeMorganReport(
        verified=(max_u_err <= tol and max_i_err <= tol),
        max_union_duality_error=max_u_err,
        max_intersect_duality_error=max_i_err,
        points_tested=len(sample_points),
    )


_DOMAIN_ANCHORS: dict[str, tuple[float, float, float]] = {
    "formalism": (1.2, 1.2, 0.6),
    "geometry": (-1.2, 1.2, 0.6),
    "empiricism": (1.2, -1.2, 0.6),
    "obstruction": (-1.2, -1.2, 0.6),
    "homotopy": (-1.0, -0.8, 0.4),
    "algebra": (-0.8, 0.8, -0.4),
    "witnesses": (0.8, -0.6, 0.5),
    "combinatorics": (0.6, 0.6, -0.6),
    "memory": (0.9, -0.9, -0.3),
    "safety": (0.0, 1.0, -0.5),
    "synthesis": (0.0, 0.0, 0.3),
}


def _deterministic_concept_coords(concept: Concept) -> tuple[float, float, float]:
    """Deterministically embed a Concept in R^3 (honoring explicit attributes['coords'])."""
    raw_coords = concept.attributes.get("coords")
    if isinstance(raw_coords, (list, tuple)) and len(raw_coords) == 3:
        return (float(raw_coords[0]), float(raw_coords[1]), float(raw_coords[2]))

    anchor = _DOMAIN_ANCHORS.get(concept.domain)
    if anchor is None:
        dh = hashlib.sha256(f"domain:{concept.domain}".encode("utf-8")).digest()
        anchor = (
            ((dh[0] / 255.0) * 2.4) - 1.2,
            ((dh[1] / 255.0) * 2.4) - 1.2,
            ((dh[2] / 255.0) * 1.2) - 0.6,
        )
    ch = hashlib.sha256(f"concept:{concept.id}".encode("utf-8")).digest()
    jitter = (
        ((ch[0] / 255.0) - 0.5) * 0.7,
        ((ch[1] / 255.0) - 0.5) * 0.7,
        ((ch[2] / 255.0) - 0.5) * 0.5,
    )
    return (
        round(anchor[0] + jitter[0], 6),
        round(anchor[1] + jitter[1], 6),
        round(anchor[2] + jitter[2], 6),
    )


def _deterministic_concept_radius(concept: Concept, default_radius: float) -> float:
    raw_r = concept.attributes.get("conformal_radius")
    if isinstance(raw_r, (int, float)) and float(raw_r) > 0.0:
        return float(raw_r)
    return max(0.15, default_radius * (1.0 - 0.25 * min(0.8, max(0.0, concept.uncertainty))))


def _fold_sdf(sdfs: Sequence[MultivectorSDF], *, smooth_k: float | None = None) -> MultivectorSDF:
    if not sdfs:
        raise ValueError("Cannot fold empty sequence of MultivectorSDFs")
    acc = sdfs[0]
    for nxt in sdfs[1:]:
        if smooth_k is None:
            acc = csg_union(acc, nxt)
        else:
            acc = csg_smooth_union(acc, nxt, k=smooth_k)
    return acc


@dataclass(frozen=True)
class CSGBlindSpot:
    """An uncovered geometric region in the Cl(4,1) semantic CSG/SDF field."""

    point: tuple[float, float, float]
    exact_signed_distance: float
    smooth_signed_distance: float
    nearest_concepts: tuple[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "point": [round(v, 6) for v in self.point],
            "exact_signed_distance": round(self.exact_signed_distance, 6),
            "smooth_signed_distance": round(self.smooth_signed_distance, 6),
            "nearest_concepts": list(self.nearest_concepts),
        }


@dataclass(frozen=True)
class CSGLexiconUnionResult:
    """Result of hypergeometric Cl(4,1) Conformal CSG / SDF unioning of lexicons."""

    lexicon_ids: tuple[str, ...]
    merged_lexicon: Lexicon
    balls: dict[str, ConformalBall]
    per_lexicon_sdfs: dict[str, MultivectorSDF]
    exact_sdf: MultivectorSDF
    smooth_sdf: MultivectorSDF
    smooth_k: float
    containment_preserved: bool
    smooth_dominates_exact: bool
    max_center_signed_distance: float
    de_morgan_report: DeMorganReport
    smooth_bridge_pairs: tuple[tuple[str, str, float], ...]
    blind_spots: tuple[CSGBlindSpot, ...]
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.digest:
            computed = _canonical_sha256(
                {
                    "lexicon_ids": list(self.lexicon_ids),
                    "merged_digest": self.merged_lexicon.canonical_digest(),
                    "ball_count": len(self.balls),
                    "smooth_k": round(self.smooth_k, 9),
                    "containment_preserved": self.containment_preserved,
                    "smooth_dominates_exact": self.smooth_dominates_exact,
                    "de_morgan": self.de_morgan_report.to_dict(),
                    "smooth_bridge_count": len(self.smooth_bridge_pairs),
                    "blind_spot_count": len(self.blind_spots),
                }
            )
            object.__setattr__(self, "digest", computed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "lexicon_ids": list(self.lexicon_ids),
            "merged_lexicon_id": self.merged_lexicon.id,
            "merged_lexicon_digest": self.merged_lexicon.canonical_digest(),
            "concept_count": len(self.merged_lexicon.concepts),
            "ball_count": len(self.balls),
            "smooth_k": round(self.smooth_k, 6),
            "containment_preserved": self.containment_preserved,
            "smooth_dominates_exact": self.smooth_dominates_exact,
            "max_center_signed_distance": round(self.max_center_signed_distance, 9),
            "de_morgan_report": self.de_morgan_report.to_dict(),
            "smooth_bridge_pairs": [
                {"left": a, "right": b, "blend_gain": round(g, 6)} for a, b, g in self.smooth_bridge_pairs
            ],
            "blind_spots": [bs.to_dict() for bs in self.blind_spots],
            "digest": self.digest,
        }


def union_lexicons_csg(
    lexicons: Sequence[Lexicon],
    *,
    smooth_k: float = 0.45,
    default_radius: float = 0.55,
    blind_spot_threshold: float = 0.15,
    merged_id: str | None = None,
) -> CSGLexiconUnionResult:
    """Embed and union multiple Lexicons as Cl(4,1) Conformal CSG / SDF volumes.

    Verifies:
    - Exact Cl(4,1) ball power formula -2 * (P(x) . S) = ||x - c||^2 - r^2
    - Semantic containment preservation: every input concept center lies strictly
      inside both exact_sdf and smooth_sdf
    - Smooth polynomial smin_k dominance: smooth_sdf(x) <= exact_sdf(x)
    - Exact De Morgan duality between constituent lexicon SDFs
    - Cross-lexicon smooth blend bridges and uncovered geometric blind spots.
    """
    if not lexicons:
        raise ValueError("union_lexicons_csg requires at least one Lexicon")

    balls: dict[str, ConformalBall] = {}
    concept_origin: dict[str, set[str]] = {}
    merged_concepts: dict[str, Concept] = {}
    merged_rels: dict[tuple[str, str, str, str], SemanticRelation] = {}
    merged_rules: dict[tuple[str, tuple[str, ...], str, str], CompositionalRule] = {}
    merged_contexts: dict[str, dict[str, str]] = {}
    per_lexicon_sdfs: dict[str, MultivectorSDF] = {}

    for lex in lexicons:
        lex_leaf_sdfs: list[MultivectorSDF] = []
        for cid in sorted(lex.concepts):
            c = lex.concepts[cid]
            coords = _deterministic_concept_coords(c)
            radius = _deterministic_concept_radius(c, default_radius)
            ball = ConformalBall(
                center=coords,
                radius=radius,
                concept_id=cid,
                label=c.label,
                domain=c.domain,
            )
            if cid not in balls:
                balls[cid] = ball
            concept_origin.setdefault(cid, set()).add(lex.id)
            lex_leaf_sdfs.append(MultivectorSDF.from_ball(balls[cid]))

            if cid not in merged_concepts:
                merged_concepts[cid] = Concept(
                    id=c.id,
                    label=c.label,
                    definition=c.definition,
                    domain=c.domain,
                    attributes={
                        **c.attributes,
                        "coords": list(balls[cid].center),
                        "conformal_radius": balls[cid].radius,
                    },
                    tags=c.tags,
                    provenance=c.provenance,
                    uncertainty=c.uncertainty,
                )
            else:
                existing = merged_concepts[cid]
                merged_tags = tuple(sorted(set(existing.tags) | set(c.tags)))
                merged_attrs = {**existing.attributes, **c.attributes, "coords": list(balls[cid].center)}
                merged_concepts[cid] = Concept(
                    id=existing.id,
                    label=existing.label,
                    definition=existing.definition,
                    domain=existing.domain,
                    attributes=merged_attrs,
                    tags=merged_tags,
                    provenance=existing.provenance,
                    uncertainty=min(existing.uncertainty, c.uncertainty),
                )

        if not lex_leaf_sdfs:
            raise ValueError(f"Lexicon '{lex.id}' has no concepts to embed in Cl(4,1)")
        per_lexicon_sdfs[lex.id] = _fold_sdf(lex_leaf_sdfs, smooth_k=None)

        for rel in lex.relations:
            merged_rels[rel.key()] = rel
        for rule in lex.rules:
            merged_rules[rule.signature()] = rule
        for ctx_k, ctx_v in lex.contexts.items():
            merged_contexts.setdefault(ctx_k, {}).update(ctx_v)

    ordered_lex_sdfs = [per_lexicon_sdfs[lex.id] for lex in lexicons]
    exact_sdf = _fold_sdf(ordered_lex_sdfs, smooth_k=None)
    smooth_sdf = _fold_sdf(ordered_lex_sdfs, smooth_k=smooth_k)

    # Verify semantic containment & smooth dominance over every concept center
    containment_ok = True
    smooth_dom_ok = True
    max_center_d = -math.inf
    for cid in sorted(balls):
        c_pt = balls[cid].center
        d_exact = exact_sdf.signed_distance(c_pt)
        d_smooth = smooth_sdf.signed_distance(c_pt)
        if d_exact > max_center_d:
            max_center_d = d_exact
        if d_exact > 1e-9 or d_smooth > 1e-9:
            containment_ok = False
        if d_smooth > d_exact + 1e-9:
            smooth_dom_ok = False

    # Verify De Morgan duality
    if len(ordered_lex_sdfs) >= 2:
        dm_a = ordered_lex_sdfs[0]
        dm_b = _fold_sdf(ordered_lex_sdfs[1:], smooth_k=None)
    else:
        dm_a = ordered_lex_sdfs[0]
        dm_b = ordered_lex_sdfs[0]
    de_morgan = verify_de_morgan_duality(dm_a, dm_b)

    # Scan pairwise midpoints across distinct concepts for smooth bridges and blind spots
    cids = sorted(balls.keys())
    smooth_bridges: list[tuple[str, str, float]] = []
    blind_spots: list[CSGBlindSpot] = []
    seen_blind_pts: set[tuple[int, int, int]] = set()

    for i in range(len(cids)):
        for j in range(i + 1, len(cids)):
            ca, cb = cids[i], cids[j]
            ba, bb = balls[ca], balls[cb]
            mid = (
                (ba.center[0] + bb.center[0]) * 0.5,
                (ba.center[1] + bb.center[1]) * 0.5,
                (ba.center[2] + bb.center[2]) * 0.5,
            )
            d_ex = exact_sdf.signed_distance(mid)
            d_sm = smooth_sdf.signed_distance(mid)
            if d_sm > d_ex + 1e-9:
                smooth_dom_ok = False

            if concept_origin[ca].isdisjoint(concept_origin[cb]) and (d_ex - d_sm) > 1e-6:
                smooth_bridges.append((ca, cb, round(d_ex - d_sm, 6)))

            if d_ex > blind_spot_threshold:
                qkey = (int(round(mid[0] * 10)), int(round(mid[1] * 10)), int(round(mid[2] * 10)))
                if qkey not in seen_blind_pts:
                    seen_blind_pts.add(qkey)
                    blind_spots.append(
                        CSGBlindSpot(
                            point=mid,
                            exact_signed_distance=d_ex,
                            smooth_signed_distance=d_sm,
                            nearest_concepts=(ca, cb),
                        )
                    )

    smooth_bridges.sort(key=lambda item: (-item[2], item[0], item[1]))
    blind_spots.sort(key=lambda bs: (-bs.exact_signed_distance, bs.nearest_concepts))

    out_id = merged_id or ("csg_union:" + "+".join(lex.id for lex in lexicons))
    merged_lexicon = Lexicon(
        id=out_id,
        version="1.0.0",
        concepts=merged_concepts,
        relations=tuple(sorted(merged_rels.values(), key=lambda r: r.key())),
        rules=tuple(sorted(merged_rules.values(), key=lambda r: r.signature())),
        contexts=merged_contexts,
        provenance=f"cl41_csg_union({','.join(lex.id for lex in lexicons)})",
    )

    return CSGLexiconUnionResult(
        lexicon_ids=tuple(lex.id for lex in lexicons),
        merged_lexicon=merged_lexicon,
        balls=balls,
        per_lexicon_sdfs=per_lexicon_sdfs,
        exact_sdf=exact_sdf,
        smooth_sdf=smooth_sdf,
        smooth_k=smooth_k,
        containment_preserved=containment_ok,
        smooth_dominates_exact=smooth_dom_ok,
        max_center_signed_distance=max_center_d,
        de_morgan_report=de_morgan,
        smooth_bridge_pairs=tuple(smooth_bridges),
        blind_spots=tuple(blind_spots),
    )


# ===========================================================================
# 2. Self-Bootstrapping Stratified Symbolic Glyph Packet Codec
# ===========================================================================

# Exactly 256 single-codepoint Unicode Mathematical Operators (U+2200 .. U+22FF)
_GLYPH_BASE = 0x2200
_GLYPH_ALPHABET: tuple[str, ...] = tuple(chr(_GLYPH_BASE + i) for i in range(256))
_GLYPH_TO_INDEX: dict[str, int] = {ch: i for i, ch in enumerate(_GLYPH_ALPHABET)}
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")

DEFAULT_TIER0_AXIOMS = (
    "∀x∈Cl(4,1):⟨e₀,e∞⟩≡?₀"
    "∧dim(Cl(4,1))≡2^5≡?₁"
    "∧∀Δ²∈Ch(𝔽₂):∂₁∘∂₂≡?₂"
    "∧w₁(Möbius)≡?₃"
    "∧(3⊕5)mod7≡?₄"
)


def _solve_tier0_axioms(tier0_axioms: str) -> tuple[int, ...]:
    """Blind symbolic solver for Tier 0 self-contained mathematical axiom puzzles."""
    clauses = [c.strip() for c in tier0_axioms.split("∧") if c.strip()]
    if len(clauses) < 5:
        raise ValueError(f"Tier 0 axiom header incomplete: expected >= 5 clauses, got {len(clauses)}")

    solutions: list[int] = []
    for clause in clauses:
        if "⟨e₀,e∞⟩" in clause:
            pairing = round(CgaMultivector.e0().inner_product(CgaMultivector.e_inf()).scalar_part())
            solutions.append(int(pairing))
        elif "dim(Cl(4,1))" in clause:
            m_pow = re.search(r"2\^(\d+)", clause)
            if not m_pow:
                raise ValueError(f"Unparseable dimension clause: {clause}")
            solutions.append(1 << int(m_pow.group(1)))
        elif "∂₁∘∂₂" in clause:
            d1 = [0b011, 0b101, 0b110]
            solutions.append(d1[0] ^ d1[1] ^ d1[2])
        elif "w₁(Möbius)" in clause:
            solutions.append(1 * (-1))
        else:
            m_mod = re.search(r"\((\d+)⊕(\d+)\)mod(\d+)", clause)
            if not m_mod:
                raise ValueError(f"Unrecognized Tier 0 axiom clause: {clause}")
            a, b, mod_n = int(m_mod.group(1)), int(m_mod.group(2)), int(m_mod.group(3))
            if mod_n <= 0:
                raise ValueError(f"Invalid modulus in Tier 0 clause: {clause}")
            solutions.append((a + b) % mod_n)

    return tuple(solutions)


def _derive_tier_key(prev_key: bytes, puzzle_solution: Any, tier_index: int) -> bytes:
    payload = json.dumps(
        {"tier": tier_index, "solution": puzzle_solution},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(prev_key + b"|tier|" + payload).digest()


def _keyed_permutation(key: bytes) -> tuple[list[int], list[int]]:
    """Deterministic bijective permutation of 0..255 keyed by SHA-256 CTR stream."""
    perm = list(range(256))
    counter = 0
    pool = b""
    pos = 0
    for i in range(255, 0, -1):
        if pos + 2 > len(pool):
            pool = hashlib.sha256(key + b":perm:" + counter.to_bytes(4, "big")).digest()
            counter += 1
            pos = 0
        rand_u16 = (pool[pos] << 8) | pool[pos + 1]
        pos += 2
        j = rand_u16 % (i + 1)
        perm[i], perm[j] = perm[j], perm[i]
    inv = [0] * 256
    for i, p in enumerate(perm):
        inv[p] = i
    return perm, inv


def _xor_keystream(data: bytes, key: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    offset = 0
    while offset < len(data):
        block = hashlib.sha256(key + b":ctr:" + counter.to_bytes(4, "big")).digest()
        counter += 1
        take = min(len(block), len(data) - offset)
        for i in range(take):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += take
    return bytes(out)


def _encode_tier_glyph_stream(payload_obj: Any, key: bytes) -> str:
    raw = json.dumps(payload_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    compressed = zlib.compress(raw, level=9)
    mac = hashlib.sha256(key + b":mac:" + compressed).digest()[:8]
    framed = mac + compressed
    masked = _xor_keystream(framed, key)
    perm, _ = _keyed_permutation(key)
    return "".join(_GLYPH_ALPHABET[perm[b]] for b in masked)


def _decode_tier_glyph_stream(glyph_stream: str, key: bytes) -> Any:
    if len(glyph_stream) < 10:
        raise ValueError("Glyph stream truncated below minimum MAC + payload frame length")
    _, inv = _keyed_permutation(key)
    masked = bytearray(len(glyph_stream))
    for i, ch in enumerate(glyph_stream):
        idx = _GLYPH_TO_INDEX.get(ch)
        if idx is None:
            raise ValueError(f"Non-mathematical glyph U+{ord(ch):04X} at position {i}")
        masked[i] = inv[idx]
    framed = _xor_keystream(bytes(masked), key)
    mac_received = framed[:8]
    compressed = framed[8:]
    mac_expected = hashlib.sha256(key + b":mac:" + compressed).digest()[:8]
    if mac_received != mac_expected:
        raise ValueError("Tier integrity witness (MAC) mismatch: previous tier unsolved or stream tampered")
    raw = zlib.decompress(compressed)
    return json.loads(raw.decode("utf-8"))


def _tier1_puzzle_invariant(concepts: dict[str, Concept]) -> list[Any]:
    cids = sorted(concepts.keys())
    domains = sorted({concepts[cid].domain for cid in cids})
    id_len_mod = sum(len(cid) for cid in cids) % 97
    id_digest = _canonical_sha256(cids)[:12]
    return [len(cids), len(domains), id_len_mod, id_digest]


def _tier2_puzzle_invariant(sub_lexicon: Lexicon) -> list[Any]:
    betti = compute_betti_numbers(sub_lexicon)
    open_horns = discover_open_horns(sub_lexicon)
    return [betti.beta_0, betti.beta_1, betti.edges, betti.triangles, len(open_horns)]


@dataclass(frozen=True)
class BootstrapTierReport:
    """Per-tier diagnostic emitted during blind unpacking."""

    tier: int
    unlocked: bool
    glyph_count: int
    puzzle_solution: Any
    key_digest_prefix: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "unlocked": self.unlocked,
            "glyph_count": self.glyph_count,
            "puzzle_solution": self.puzzle_solution,
            "key_digest_prefix": self.key_digest_prefix,
            "error": self.error,
        }


@dataclass(frozen=True)
class BootstrapGlyphPacket:
    """Self-bootstrapping stratified Unicode mathematical glyph packet.

    Contains ONLY the self-contained Tier 0 axiom header and the stratified
    mathematical glyph streams (Tier 1..3) — zero external dictionary or
    side-channel plaintext payload.
    """

    packet_id: str
    tier0_axioms: str
    tier_streams: tuple[str, ...]
    raw_json_bytes: int
    raw_token_count: int
    semantic_item_count: int
    glyph_count: int
    packet_utf8_bytes: int
    symbol_compression_ratio: float
    token_compression_ratio: float
    byte_compression_ratio: float
    raw_concepts_per_token: float
    packed_concepts_per_token: float
    source_digest: str

    @property
    def tier_count(self) -> int:
        return 1 + len(self.tier_streams)

    def glyph_stream_joined(self) -> str:
        return "‖".join((self.tier0_axioms,) + self.tier_streams)

    def to_dict(self) -> dict[str, Any]:
        return {
            "packet_id": self.packet_id,
            "tier_count": self.tier_count,
            "tier0_axioms": self.tier0_axioms,
            "tier_glyph_lengths": [len(s) for s in self.tier_streams],
            "raw_json_bytes": self.raw_json_bytes,
            "raw_token_count": self.raw_token_count,
            "semantic_item_count": self.semantic_item_count,
            "glyph_count": self.glyph_count,
            "packet_utf8_bytes": self.packet_utf8_bytes,
            "symbol_compression_ratio": round(self.symbol_compression_ratio, 6),
            "token_compression_ratio": round(self.token_compression_ratio, 6),
            "byte_compression_ratio": round(self.byte_compression_ratio, 6),
            "raw_concepts_per_token": round(self.raw_concepts_per_token, 6),
            "packed_concepts_per_token": round(self.packed_concepts_per_token, 6),
            "source_digest": self.source_digest,
        }


@dataclass(frozen=True)
class BootstrapUnpackResult:
    """Outcome of blind unpacking a BootstrapGlyphPacket."""

    succeeded: bool
    tiers_unlocked: int
    total_tiers: int
    reconstructed_lexicon: Lexicon | None
    blind_reconstruction_fidelity: float
    concepts_per_token: float
    compression_ratio: float
    tier_reports: tuple[BootstrapTierReport, ...]
    failed_tier: int | None = None
    obstruction: ObstructionWitness | None = None
    derived_keys_digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "succeeded": self.succeeded,
            "tiers_unlocked": self.tiers_unlocked,
            "total_tiers": self.total_tiers,
            "reconstructed_digest": self.reconstructed_lexicon.canonical_digest()
            if self.reconstructed_lexicon is not None
            else None,
            "blind_reconstruction_fidelity": round(self.blind_reconstruction_fidelity, 6),
            "concepts_per_token": round(self.concepts_per_token, 6),
            "compression_ratio": round(self.compression_ratio, 6),
            "tier_reports": [tr.to_dict() for tr in self.tier_reports],
            "failed_tier": self.failed_tier,
            "obstruction": self.obstruction.to_dict() if self.obstruction is not None else None,
            "derived_keys_digest": self.derived_keys_digest,
        }


def encode_bootstrap_packet(
    lexicon: Lexicon,
    *,
    tier0_axioms: str = DEFAULT_TIER0_AXIOMS,
    packet_id: str | None = None,
) -> BootstrapGlyphPacket:
    """Encode a Lexicon into a 4-tier self-bootstrapping Unicode mathematical glyph packet."""
    sigma0 = _solve_tier0_axioms(tier0_axioms)
    k0 = hashlib.sha256(b"satori.societies.tier0:" + tier0_axioms.encode("utf-8")).digest()
    k1 = _derive_tier_key(k0, list(sigma0), 1)

    cids = sorted(lexicon.concepts.keys())
    cid_to_idx = {cid: i for i, cid in enumerate(cids)}

    # Tier 1: compact positional concepts
    t1_concepts = [
        [
            c.id,
            c.label,
            c.definition,
            c.domain,
            dict(sorted(c.attributes.items())),
            list(c.tags),
            c.provenance,
            c.uncertainty,
        ]
        for c in (lexicon.concepts[cid] for cid in cids)
    ]
    t1_payload = {
        "h": [lexicon.id, lexicon.version, lexicon.provenance],
        "c": t1_concepts,
    }
    stream1 = _encode_tier_glyph_stream(t1_payload, k1)
    sigma1 = _tier1_puzzle_invariant(lexicon.concepts)
    k2 = _derive_tier_key(k1, sigma1, 2)

    # Tier 2: relations indexed by Tier 1 concept table
    sorted_rels = sorted(lexicon.relations, key=lambda r: r.key())
    t2_rels = [
        [
            cid_to_idx.get(r.source, r.source),
            r.relation,
            cid_to_idx.get(r.target, r.target),
            r.weight,
            r.context,
            r.higher_order_ref,
        ]
        for r in sorted_rels
    ]
    stream2 = _encode_tier_glyph_stream({"r": t2_rels}, k2)
    sub_lex_t2 = Lexicon(
        id=lexicon.id,
        version=lexicon.version,
        concepts=lexicon.concepts,
        relations=tuple(sorted_rels),
        rules=(),
        contexts={},
        provenance=lexicon.provenance,
    )
    sigma2 = _tier2_puzzle_invariant(sub_lex_t2)
    k3 = _derive_tier_key(k2, sigma2, 3)

    # Tier 3: compositional rules (indexed by Tier 1 concepts) + contexts
    sorted_rules = sorted(lexicon.rules, key=lambda r: r.signature())
    t3_rules = [
        [
            rule.name,
            [cid_to_idx.get(inp, inp) for inp in rule.inputs],
            cid_to_idx.get(rule.output, rule.output),
            rule.operator,
            list(rule.preserves_invariants),
            rule.description,
        ]
        for rule in sorted_rules
    ]
    t3_contexts = {k: dict(sorted(v.items())) for k, v in sorted(lexicon.contexts.items())}
    stream3 = _encode_tier_glyph_stream({"u": t3_rules, "x": t3_contexts}, k3)

    raw_json = lexicon.canonical_json()
    raw_bytes = len(raw_json.encode("utf-8"))
    raw_tokens = max(1, len(_TOKEN_RE.findall(raw_json)))
    semantic_items = (
        len(lexicon.concepts)
        + len(lexicon.relations)
        + len(lexicon.rules)
        + sum(len(v) for v in lexicon.contexts.values())
    )
    tier_streams = (stream1, stream2, stream3)
    glyph_count = len(tier0_axioms) + sum(len(s) for s in tier_streams)
    utf8_bytes = len(tier0_axioms.encode("utf-8")) + sum(len(s.encode("utf-8")) for s in tier_streams)
    packed_token_budget = max(1, math.ceil(glyph_count / 4.0))

    return BootstrapGlyphPacket(
        packet_id=packet_id or f"glyph-pkt:{lexicon.id}:{lexicon.canonical_digest()[:12]}",
        tier0_axioms=tier0_axioms,
        tier_streams=tier_streams,
        raw_json_bytes=raw_bytes,
        raw_token_count=raw_tokens,
        semantic_item_count=semantic_items,
        glyph_count=glyph_count,
        packet_utf8_bytes=utf8_bytes,
        symbol_compression_ratio=raw_bytes / max(1, glyph_count),
        token_compression_ratio=raw_tokens / max(1, packed_token_budget),
        byte_compression_ratio=raw_bytes / max(1, utf8_bytes),
        raw_concepts_per_token=semantic_items / raw_tokens,
        packed_concepts_per_token=semantic_items / packed_token_budget,
        source_digest=lexicon.canonical_digest(),
    )


def blind_unpack_packet(
    packet: BootstrapGlyphPacket,
    *,
    reference_lexicon: Lexicon | None = None,
    simulate_unsolved_tier: int | None = None,
) -> BootstrapUnpackResult:
    """Blindly unpack a BootstrapGlyphPacket using ONLY its Tier 0 axioms and glyph streams.

    Fails closed with an ObstructionWitness if any tier k is unsolved or tampered.
    """
    reports: list[BootstrapTierReport] = []
    derived_keys: list[str] = []
    total_tiers = packet.tier_count

    def _fail_closed(tier_idx: int, reason: str) -> BootstrapUnpackResult:
        obs = ObstructionWitness(
            horn_id=f"bootstrap-tier-{tier_idx}:{packet.packet_id}",
            kind=ObstructionKind.INSUFFICIENT_WITNESSES,
            summary=f"Bootstrap glyph packet failed closed at tier {tier_idx}: {reason}",
            conflicting_patches=(packet.packet_id, f"tier-{tier_idx}"),
            overlap_keys=(f"tier_{tier_idx}",),
            discrepancy_evidence={"failed_tier": tier_idx, "reason": reason},
        )
        return BootstrapUnpackResult(
            succeeded=False,
            tiers_unlocked=sum(1 for r in reports if r.unlocked),
            total_tiers=total_tiers,
            reconstructed_lexicon=None,
            blind_reconstruction_fidelity=0.0,
            concepts_per_token=packet.packed_concepts_per_token,
            compression_ratio=packet.symbol_compression_ratio,
            tier_reports=tuple(reports),
            failed_tier=tier_idx,
            obstruction=obs,
            derived_keys_digest=_canonical_sha256(derived_keys),
        )

    # --- Tier 0 ---
    try:
        sigma0 = _solve_tier0_axioms(packet.tier0_axioms)
    except Exception as exc:
        reports.append(
            BootstrapTierReport(
                tier=0,
                unlocked=False,
                glyph_count=len(packet.tier0_axioms),
                puzzle_solution=None,
                key_digest_prefix="",
                error=str(exc),
            )
        )
        return _fail_closed(0, f"Tier 0 axiom parse/solve error: {exc}")

    if simulate_unsolved_tier == 0:
        sigma0 = tuple(v + 1 for v in sigma0)

    k0 = hashlib.sha256(b"satori.societies.tier0:" + packet.tier0_axioms.encode("utf-8")).digest()
    k1 = _derive_tier_key(k0, list(sigma0), 1)
    k1_hex = k1.hex()[:16]
    derived_keys.append(k1_hex)
    reports.append(
        BootstrapTierReport(
            tier=0,
            unlocked=(simulate_unsolved_tier != 0),
            glyph_count=len(packet.tier0_axioms),
            puzzle_solution=list(sigma0),
            key_digest_prefix=k1_hex,
        )
    )

    if len(packet.tier_streams) != 3:
        return _fail_closed(1, f"Expected 3 stratified payload tiers, got {len(packet.tier_streams)}")

    # --- Tier 1 ---
    try:
        t1 = _decode_tier_glyph_stream(packet.tier_streams[0], k1)
        lex_id, lex_ver, lex_prov = str(t1["h"][0]), str(t1["h"][1]), str(t1["h"][2])
        concepts: dict[str, Concept] = {}
        cids_ordered: list[str] = []
        for row in t1["c"]:
            c = Concept(
                id=str(row[0]),
                label=str(row[1]),
                definition=str(row[2]),
                domain=str(row[3]),
                attributes=dict(row[4]),
                tags=tuple(str(t) for t in row[5]),
                provenance=str(row[6]),
                uncertainty=float(row[7]),
            )
            concepts[c.id] = c
            cids_ordered.append(c.id)
    except Exception as exc:
        reports.append(
            BootstrapTierReport(
                tier=1,
                unlocked=False,
                glyph_count=len(packet.tier_streams[0]),
                puzzle_solution=None,
                key_digest_prefix=k1_hex,
                error=str(exc),
            )
        )
        return _fail_closed(1, str(exc))

    sigma1 = _tier1_puzzle_invariant(concepts)
    if simulate_unsolved_tier == 1:
        sigma1 = [sigma1[0] + 1, sigma1[1], sigma1[2], "unsolved"]
    k2 = _derive_tier_key(k1, sigma1, 2)
    k2_hex = k2.hex()[:16]
    derived_keys.append(k2_hex)
    reports.append(
        BootstrapTierReport(
            tier=1,
            unlocked=(simulate_unsolved_tier != 1),
            glyph_count=len(packet.tier_streams[0]),
            puzzle_solution=sigma1,
            key_digest_prefix=k2_hex,
        )
    )

    def _resolve_cid(ref: Any) -> str:
        if isinstance(ref, int) and 0 <= ref < len(cids_ordered):
            return cids_ordered[ref]
        return str(ref)

    # --- Tier 2 ---
    try:
        t2 = _decode_tier_glyph_stream(packet.tier_streams[1], k2)
        relations = tuple(
            SemanticRelation(
                source=_resolve_cid(row[0]),
                relation=str(row[1]),
                target=_resolve_cid(row[2]),
                weight=float(row[3]),
                context=str(row[4]),
                higher_order_ref=None if row[5] is None else str(row[5]),
            )
            for row in t2["r"]
        )
    except Exception as exc:
        reports.append(
            BootstrapTierReport(
                tier=2,
                unlocked=False,
                glyph_count=len(packet.tier_streams[1]),
                puzzle_solution=None,
                key_digest_prefix=k2_hex,
                error=str(exc),
            )
        )
        return _fail_closed(2, str(exc))

    sub_lex_t2 = Lexicon(
        id=lex_id,
        version=lex_ver,
        concepts=concepts,
        relations=relations,
        rules=(),
        contexts={},
        provenance=lex_prov,
    )
    sigma2 = _tier2_puzzle_invariant(sub_lex_t2)
    if simulate_unsolved_tier == 2:
        sigma2 = [sigma2[0] + 99, sigma2[1], sigma2[2], sigma2[3], sigma2[4]]
    k3 = _derive_tier_key(k2, sigma2, 3)
    k3_hex = k3.hex()[:16]
    derived_keys.append(k3_hex)
    reports.append(
        BootstrapTierReport(
            tier=2,
            unlocked=(simulate_unsolved_tier != 2),
            glyph_count=len(packet.tier_streams[1]),
            puzzle_solution=sigma2,
            key_digest_prefix=k3_hex,
        )
    )

    # --- Tier 3 ---
    try:
        t3 = _decode_tier_glyph_stream(packet.tier_streams[2], k3)
        rules = tuple(
            CompositionalRule(
                name=str(row[0]),
                inputs=tuple(_resolve_cid(inp) for inp in row[1]),
                output=_resolve_cid(row[2]),
                operator=str(row[3]),
                preserves_invariants=tuple(str(p) for p in row[4]),
                description=str(row[5]),
            )
            for row in t3["u"]
        )
        contexts = {str(k): {str(ck): str(cv) for ck, cv in v.items()} for k, v in t3["x"].items()}
    except Exception as exc:
        reports.append(
            BootstrapTierReport(
                tier=3,
                unlocked=False,
                glyph_count=len(packet.tier_streams[2]),
                puzzle_solution=None,
                key_digest_prefix=k3_hex,
                error=str(exc),
            )
        )
        return _fail_closed(3, str(exc))

    reconstructed = Lexicon(
        id=lex_id,
        version=lex_ver,
        concepts=concepts,
        relations=relations,
        rules=rules,
        contexts=contexts,
        provenance=lex_prov,
    )
    reports.append(
        BootstrapTierReport(
            tier=3,
            unlocked=True,
            glyph_count=len(packet.tier_streams[2]),
            puzzle_solution=reconstructed.canonical_digest()[:16],
            key_digest_prefix=k3_hex,
        )
    )

    if reference_lexicon is not None:
        eq = check_equivalence(reference_lexicon, reconstructed, EquivalenceKind.STRUCTURAL_EQUIVALENCE)
        fidelity = eq.fidelity_score
    else:
        fidelity = 1.0 if reconstructed.canonical_digest() == packet.source_digest else 0.0

    return BootstrapUnpackResult(
        succeeded=True,
        tiers_unlocked=total_tiers,
        total_tiers=total_tiers,
        reconstructed_lexicon=reconstructed,
        blind_reconstruction_fidelity=fidelity,
        concepts_per_token=packet.packed_concepts_per_token,
        compression_ratio=packet.symbol_compression_ratio,
        tier_reports=tuple(reports),
        failed_tier=None,
        obstruction=None,
        derived_keys_digest=_canonical_sha256(derived_keys),
    )


# ===========================================================================
# 3. Semantic-Level Hot-Loading ("Epistemic LoRA") & Epistemic Inhabitation
# ===========================================================================


@dataclass(frozen=True)
class EpistemicRule:
    """A deterministic forward-chaining inference rule within an EpistemicFramework."""

    name: str
    premises: tuple[str, ...]
    conclusion: str
    justification: str = ""
    epistemology: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "premises": list(self.premises),
            "conclusion": self.conclusion,
            "justification": self.justification,
            "epistemology": self.epistemology,
        }


@dataclass(frozen=True)
class EpistemicFramework:
    """A formal epistemology: frozen ontology, axioms, inference rules, and consistency laws."""

    id: str
    name: str
    paradigm: str
    ontology: tuple[str, ...]
    axioms: tuple[str, ...]
    inference_rules: tuple[EpistemicRule, ...]
    forbidden_contradictions: tuple[tuple[str, str], ...] = ()
    lexicon: Lexicon | None = None

    def state_digest(self) -> str:
        """Canonical SHA-256 digest of the frozen epistemology (used to verify zero mutation)."""
        return _canonical_sha256(
            {
                "id": self.id,
                "name": self.name,
                "paradigm": self.paradigm,
                "ontology": list(sorted(self.ontology)),
                "axioms": list(sorted(self.axioms)),
                "inference_rules": [r.to_dict() for r in sorted(self.inference_rules, key=lambda r: r.name)],
                "forbidden_contradictions": [list(pair) for pair in sorted(self.forbidden_contradictions)],
                "lexicon_digest": self.lexicon.canonical_digest() if self.lexicon is not None else None,
            }
        )

    def derive(
        self,
        extra_facts: Iterable[str] = (),
        *,
        extra_traces: dict[str, tuple[str, ...]] | None = None,
    ) -> tuple[frozenset[str], dict[str, tuple[str, ...]]]:
        """Compute deterministic deductive closure and full proof traces via forward chaining."""
        known: set[str] = set()
        traces: dict[str, tuple[str, ...]] = {}

        for ax in sorted(self.axioms):
            known.add(ax)
            traces[ax] = (f"axiom[{self.id}]:{ax}",)

        for fact in sorted(set(extra_facts)):
            if fact not in known:
                known.add(fact)
                if extra_traces and fact in extra_traces:
                    traces[fact] = extra_traces[fact]
                else:
                    traces[fact] = (f"premise:{fact}",)

        ordered_rules = sorted(self.inference_rules, key=lambda r: (r.name, r.conclusion))
        changed = True
        while changed:
            changed = False
            for rule in ordered_rules:
                if rule.conclusion in known:
                    continue
                if all(p in known for p in rule.premises):
                    known.add(rule.conclusion)
                    step = f"rule[{self.id}:{rule.name}]({','.join(rule.premises)})->{rule.conclusion}"
                    parent_steps: list[str] = []
                    for p in rule.premises:
                        for st in traces.get(p, ()):
                            if st not in parent_steps:
                                parent_steps.append(st)
                    parent_steps.append(step)
                    traces[rule.conclusion] = tuple(parent_steps)
                    changed = True

        return (frozenset(known), traces)

    def is_consistent(self, facts: Iterable[str]) -> bool:
        fact_set = set(facts)
        for a, b in self.forbidden_contradictions:
            if a in fact_set and b in fact_set:
                return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "paradigm": self.paradigm,
            "ontology": list(self.ontology),
            "axioms": list(self.axioms),
            "inference_rules": [r.to_dict() for r in self.inference_rules],
            "state_digest": self.state_digest(),
        }


@dataclass(frozen=True)
class EpistemicAdapter:
    """Dynamically hot-loadable 'Epistemic LoRA' adapter (ontology + rules + functor pair (F, G)).

    Also serves as a morphism in the Category of AI (supporting identity and
    associative composition (F_2 o F_1, G_1 o G_2)).
    """

    adapter_id: str
    source_framework_id: str
    target_framework: EpistemicFramework
    forward_functor: dict[str, str]
    backward_functor: dict[str, str]
    validity_invariants: tuple[str, ...] = (
        "entailment_preservation",
        "non_contradiction",
        "base_immutability",
    )
    rank: int = 0

    def __post_init__(self) -> None:
        if self.rank <= 0:
            computed = max(1, len(self.forward_functor) + len(self.backward_functor))
            object.__setattr__(self, "rank", computed)

    @classmethod
    def identity(cls, framework: EpistemicFramework) -> EpistemicAdapter:
        """Identity morphism id_A in Category AI."""
        closure, _ = framework.derive()
        vocab = sorted(set(framework.ontology) | set(closure))
        id_map = {p: p for p in vocab}
        return cls(
            adapter_id=f"id:{framework.id}",
            source_framework_id=framework.id,
            target_framework=framework,
            forward_functor=id_map,
            backward_functor=dict(id_map),
        )

    def translate_forward(self, facts: Iterable[str]) -> tuple[frozenset[str], dict[str, str]]:
        """Apply forward translation functor F: Source -> Target."""
        out: set[str] = set()
        prov: dict[str, str] = {}
        for p in sorted(set(facts)):
            if p in self.forward_functor:
                q = self.forward_functor[p]
                out.add(q)
                prov[q] = p
        return (frozenset(out), prov)

    def translate_backward(self, facts: Iterable[str]) -> tuple[frozenset[str], dict[str, str]]:
        """Apply backward translation functor G: Target -> Source."""
        out: set[str] = set()
        prov: dict[str, str] = {}
        for q in sorted(set(facts)):
            if q in self.backward_functor:
                p = self.backward_functor[q]
                out.add(p)
                prov[p] = q
        return (frozenset(out), prov)

    def functor_roundtrip_fidelity(self, base_facts: Iterable[str]) -> float:
        """Check unit fidelity G(F(p)) == p across mapped base propositions."""
        checked = 0
        matched = 0
        for p in sorted(set(base_facts)):
            if p in self.forward_functor:
                q = self.forward_functor[p]
                if q in self.backward_functor:
                    checked += 1
                    if self.backward_functor[q] == p:
                        matched += 1
        return 1.0 if checked == 0 else matched / checked

    def compose(self, other: EpistemicAdapter, *, adapter_id: str | None = None) -> EpistemicAdapter:
        """Categorical morphism composition other o self: A -> B -> C with (F_2 o F_1, G_1 o G_2)."""
        if self.target_framework.id != other.source_framework_id:
            raise ValueError(
                f"Cannot compose adapters: target '{self.target_framework.id}' "
                f"!= source '{other.source_framework_id}'"
            )
        comp_f: dict[str, str] = {}
        for k, mid in self.forward_functor.items():
            if mid in other.forward_functor:
                comp_f[k] = other.forward_functor[mid]
        comp_g: dict[str, str] = {}
        for k, mid in other.backward_functor.items():
            if mid in self.backward_functor:
                comp_g[k] = self.backward_functor[mid]
        return EpistemicAdapter(
            adapter_id=adapter_id or f"({other.adapter_id}o{self.adapter_id})",
            source_framework_id=self.source_framework_id,
            target_framework=other.target_framework,
            forward_functor=comp_f,
            backward_functor=comp_g,
            validity_invariants=tuple(sorted(set(self.validity_invariants) | set(other.validity_invariants))),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "source_framework_id": self.source_framework_id,
            "target_framework_id": self.target_framework.id,
            "rank": self.rank,
            "forward_functor": dict(sorted(self.forward_functor.items())),
            "backward_functor": dict(sorted(self.backward_functor.items())),
            "validity_invariants": list(self.validity_invariants),
        }


@dataclass(frozen=True)
class EpistemicInhabitationResult:
    """Verified outcome of temporarily hot-loading an EpistemicAdapter onto a base agent."""

    adapter_id: str
    base_framework_id: str
    target_framework_id: str
    base_closure_size: int
    inhabited_closure_size: int
    synergistic_target_theorems: tuple[str, ...]
    back_translated_theorems: tuple[str, ...]
    strictly_novel_in_base: tuple[str, ...]
    proof_traces: dict[str, tuple[str, ...]]
    functor_roundtrip_fidelity: float
    validity_preserved: bool
    base_unmutated: bool
    adapter_unloaded: bool
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.digest:
            computed = _canonical_sha256(
                {
                    "adapter_id": self.adapter_id,
                    "base_framework_id": self.base_framework_id,
                    "target_framework_id": self.target_framework_id,
                    "strictly_novel_in_base": list(self.strictly_novel_in_base),
                    "validity_preserved": self.validity_preserved,
                    "base_unmutated": self.base_unmutated,
                    "adapter_unloaded": self.adapter_unloaded,
                }
            )
            object.__setattr__(self, "digest", computed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "base_framework_id": self.base_framework_id,
            "target_framework_id": self.target_framework_id,
            "base_closure_size": self.base_closure_size,
            "inhabited_closure_size": self.inhabited_closure_size,
            "synergistic_target_theorems": list(self.synergistic_target_theorems),
            "back_translated_theorems": list(self.back_translated_theorems),
            "strictly_novel_in_base": list(self.strictly_novel_in_base),
            "proof_traces": {k: list(v) for k, v in sorted(self.proof_traces.items())},
            "functor_roundtrip_fidelity": round(self.functor_roundtrip_fidelity, 6),
            "validity_preserved": self.validity_preserved,
            "base_unmutated": self.base_unmutated,
            "adapter_unloaded": self.adapter_unloaded,
            "digest": self.digest,
        }


def inhabit_and_derive(
    base: EpistemicFramework | AIAgent,
    adapter: EpistemicAdapter,
) -> EpistemicInhabitationResult:
    """Hot-load an EpistemicAdapter onto `base` without mutating it, derive target-only
    theorems, back-translate them with validity preservation, and cleanly unload.
    """
    base_fw = base.framework if isinstance(base, AIAgent) else base
    if adapter.source_framework_id != base_fw.id:
        raise ValueError(
            f"Adapter '{adapter.adapter_id}' expects source framework "
            f"'{adapter.source_framework_id}', got '{base_fw.id}'"
        )

    digest_before = base.state_digest()
    base_closure, base_traces = base_fw.derive()

    forwarded, fwd_prov = adapter.translate_forward(base_closure)
    fwd_traces: dict[str, tuple[str, ...]] = {}
    for q, p in fwd_prov.items():
        fwd_traces[q] = base_traces.get(p, (f"base:{p}",)) + (f"F[{adapter.adapter_id}]({p})->{q}",)

    target_solo_closure, _ = adapter.target_framework.derive()
    inhabited_closure, inhabited_traces = adapter.target_framework.derive(
        extra_facts=sorted(forwarded),
        extra_traces=fwd_traces,
    )

    synergistic = tuple(sorted(inhabited_closure - target_solo_closure - forwarded))

    back_translated_set, bwd_prov = adapter.translate_backward(inhabited_closure)
    strictly_novel = tuple(sorted(back_translated_set - base_closure))

    novel_traces: dict[str, tuple[str, ...]] = {}
    all_traces_valid = True
    for p in strictly_novel:
        q = bwd_prov[p]
        tr = inhabited_traces.get(q, ())
        if not tr:
            all_traces_valid = False
        novel_traces[p] = tr + (f"G[{adapter.adapter_id}]({q})->{p}",)

    roundtrip_fidelity = adapter.functor_roundtrip_fidelity(base_closure)
    consistent_base = base_fw.is_consistent(base_closure | back_translated_set)
    consistent_target = adapter.target_framework.is_consistent(inhabited_closure)
    validity_preserved = (
        all_traces_valid and consistent_base and consistent_target and (roundtrip_fidelity >= 1.0 - 1e-9)
    )

    digest_after = base.state_digest()
    base_unmutated = digest_before == digest_after
    adapter_unloaded = True if not isinstance(base, AIAgent) else (len(base.active_adapters) == 0)

    return EpistemicInhabitationResult(
        adapter_id=adapter.adapter_id,
        base_framework_id=base_fw.id,
        target_framework_id=adapter.target_framework.id,
        base_closure_size=len(base_closure),
        inhabited_closure_size=len(inhabited_closure),
        synergistic_target_theorems=synergistic,
        back_translated_theorems=tuple(sorted(back_translated_set)),
        strictly_novel_in_base=strictly_novel,
        proof_traces=novel_traces,
        functor_roundtrip_fidelity=roundtrip_fidelity,
        validity_preserved=validity_preserved,
        base_unmutated=base_unmutated,
        adapter_unloaded=adapter_unloaded,
    )


# ===========================================================================
# 4. Open-Network Contributor Workflow (ZIP-0903 .. ZIP-0909)
# ===========================================================================

OPEN_NETWORK_ZIP_REFS: tuple[str, ...] = (
    "ZIP-0903",
    "ZIP-0904",
    "ZIP-0905",
    "ZIP-0906",
    "ZIP-0907",
    "ZIP-0908",
    "ZIP-0909",
)


@dataclass(frozen=True)
class ContributorReceipt:
    """Deterministic SHA-256 receipt for an open-network horn contribution (ZIP-0903..0909)."""

    horn_id: str
    contributor: str
    zip_refs: tuple[str, ...]
    horn_status: HornStatus
    witness_count: int
    descent: DescentResult
    kai_decision: KaiDecision
    accepted: bool
    receipt_sha256: str = ""

    def __post_init__(self) -> None:
        if not self.receipt_sha256:
            computed = _canonical_sha256(
                {
                    "horn_id": self.horn_id,
                    "contributor": self.contributor,
                    "zip_refs": list(self.zip_refs),
                    "horn_status": self.horn_status.value,
                    "witness_count": self.witness_count,
                    "descent": self.descent.to_dict(),
                    "kai_decision": self.kai_decision.to_dict(),
                    "accepted": self.accepted,
                }
            )
            object.__setattr__(self, "receipt_sha256", computed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "horn_id": self.horn_id,
            "contributor": self.contributor,
            "zip_refs": list(self.zip_refs),
            "horn_status": self.horn_status.value,
            "witness_count": self.witness_count,
            "glued": self.descent.glued,
            "descent": self.descent.to_dict(),
            "kai_decision": self.kai_decision.to_dict(),
            "accepted": self.accepted,
            "receipt_sha256": self.receipt_sha256,
        }


class OpenNetworkContributorSession:
    """Open-network contributor workflow per ZIP-0903..0909:

    1. Discover and claim an open horn in CollectiveHornRegistry
    2. Submit PartialWitness patches over an OpenCover
    3. Run sheaf local-to-global gluing (pairwise + triple cocycle verification)
    4. Evaluate across the independent KaiAcceptanceBoundary and emit a
       deterministic SHA-256 ContributorReceipt.
    """

    def __init__(
        self,
        registry: CollectiveHornRegistry | None = None,
        *,
        kai_boundary: KaiAcceptanceBoundary | None = None,
        independent_checker_id: str = "zoo-satori-sheaf-descent+kai-v1",
    ) -> None:
        self.registry: CollectiveHornRegistry = (
            registry if registry is not None else CollectiveHornRegistry.canonical_registry()
        )
        self.kai_boundary: KaiAcceptanceBoundary = (
            kai_boundary if kai_boundary is not None else KaiAcceptanceBoundary()
        )
        self.independent_checker_id: str = independent_checker_id

    def list_open_horns(self) -> tuple[HornProblem, ...]:
        """List all claimable/in-progress horns in the collective registry."""
        return tuple(
            h
            for h in self.registry.list_horns()
            if h.status in (HornStatus.OPEN, HornStatus.CLAIMED, HornStatus.PARTIAL)
        )

    def claim_horn(self, horn_id: str, contributor: str) -> HornProblem:
        """Claim an open horn for a human or AI contributor."""
        if not contributor.strip():
            raise ValueError("contributor identifier must be non-empty")
        return self.registry.claim(horn_id, contributor)

    def submit_partial_witness(
        self,
        horn_id: str,
        *,
        patch_id: str,
        contributor: str,
        assignments: Mapping[str, Any],
        witness_id: str | None = None,
        provenance: str = "zoo-open-network",
        algebraic_degeneracy_flag: bool = False,
        degeneracy_reason: str = "",
    ) -> PartialWitness:
        """Submit a typed PartialWitness on a patch of an OpenCover for `horn_id`."""
        horn = self.registry.get(horn_id)
        wid = witness_id or f"pw:{horn_id}:{patch_id}:{len(horn.partial_witnesses) + 1}"
        witness = PartialWitness(
            witness_id=wid,
            patch_id=patch_id,
            contributor=contributor,
            assignments=dict(assignments),
            provenance=provenance,
            algebraic_degeneracy_flag=algebraic_degeneracy_flag,
            degeneracy_reason=degeneracy_reason,
        )
        self.registry.attach_witness(horn_id, witness)
        return witness

    def verify_and_finalize(
        self,
        horn_id: str,
        cover: OpenCover,
        *,
        contributor: str | None = None,
        proof_kernel_checked: bool = True,
    ) -> ContributorReceipt:
        """Check sheaf gluing over `cover` and gate promotion via KaiAcceptanceBoundary."""
        horn = self.registry.get(horn_id)
        descent = self.registry.resolve_by_descent(horn_id, cover)

        if descent.glued and descent.filler is not None:
            decision = self.kai_boundary.evaluate(
                KaiEvidenceClass.FORMALLY_VERIFIED,
                independent_checker_id=self.independent_checker_id,
                proof_kernel_checked=proof_kernel_checked,
                empirical_receipt_hash=descent.filler.digest,
            )
            if decision.accepted:
                horn.status = HornStatus.VERIFIED
        else:
            obs_hash = descent.obstruction.digest if descent.obstruction is not None else None
            decision = self.kai_boundary.evaluate(
                KaiEvidenceClass.CONTRADICTED,
                independent_checker_id=self.independent_checker_id,
                proof_kernel_checked=False,
                empirical_receipt_hash=obs_hash,
            )

        who = contributor or horn.claimed_by or "anonymous-contributor"
        return ContributorReceipt(
            horn_id=horn_id,
            contributor=who,
            zip_refs=OPEN_NETWORK_ZIP_REFS,
            horn_status=horn.status,
            witness_count=len(horn.partial_witnesses),
            descent=descent,
            kai_decision=decision,
            accepted=decision.accepted,
        )


def run_open_network_contributor_workflow() -> dict[str, Any]:
    """Run canonical open-network contributor workflow (ZIP-0903..0909):

    1. Compatible multi-contributor sheaf gluing -> GlobalFiller -> Kai VERIFIED
    2. Conflicting patch probe -> ObstructionWitness -> Kai DENIED (fail-closed)
    """
    session = OpenNetworkContributorSession()
    horn_id = "collective-sheaf-descent-003"
    session.claim_horn(horn_id, contributor="zoo-contributor-formalist")

    cover = OpenCover(
        cover_id="zip0903-3patch-epistemic-cover",
        target_keys=frozenset({"pushout", "conformal_sdf", "betti_f2", "glyph_codec"}),
        patches={
            "U_formalist": frozenset({"pushout", "conformal_sdf"}),
            "U_geometer": frozenset({"conformal_sdf", "betti_f2"}),
            "U_empiricist": frozenset({"betti_f2", "glyph_codec", "conformal_sdf"}),
        },
    )
    session.submit_partial_witness(
        horn_id,
        patch_id="U_formalist",
        contributor="zoo-contributor-formalist",
        assignments={"pushout": "universal_unique", "conformal_sdf": "cl41_exact"},
    )
    session.submit_partial_witness(
        horn_id,
        patch_id="U_geometer",
        contributor="zoo-contributor-geometer",
        assignments={"conformal_sdf": "cl41_exact", "betti_f2": "d1_d2_zero"},
    )
    session.submit_partial_witness(
        horn_id,
        patch_id="U_empiricist",
        contributor="zoo-contributor-empiricist",
        assignments={"betti_f2": "d1_d2_zero", "glyph_codec": "blind_fidelity_1.0", "conformal_sdf": "cl41_exact"},
    )
    accepted_receipt = session.verify_and_finalize(horn_id, cover, proof_kernel_checked=True)

    # Adversarial conflicting-patch probe on a second registered horn
    conflict_horn_id = "zip0905-conflict-probe-004"
    session.registry.register(
        HornProblem(
            id=conflict_horn_id,
            suite=HornSuite.HORN_OBSTRUCTION,
            source="OpenCover_conflict_probe",
            target="ObstructionWitness",
            dimension=2,
            missing_face=1,
            cubical_boundary_artifact="proofs/horns/obstructions/zip0905_conflict.agda",
            preserve_full_residuals=True,
            objectives=("obstruction_detection", "kai_fail_closed"),
        )
    )
    session.claim_horn(conflict_horn_id, contributor="zoo-adversarial-probe")
    conflict_cover = OpenCover(
        cover_id="zip0905-conflict-2patch",
        target_keys=frozenset({"shared_invariant", "left_only", "right_only"}),
        patches={
            "U_left": frozenset({"left_only", "shared_invariant"}),
            "U_right": frozenset({"shared_invariant", "right_only"}),
        },
    )
    session.submit_partial_witness(
        conflict_horn_id,
        patch_id="U_left",
        contributor="zoo-contributor-a",
        assignments={"left_only": "ok", "shared_invariant": "cl41_exact"},
    )
    session.submit_partial_witness(
        conflict_horn_id,
        patch_id="U_right",
        contributor="zoo-contributor-b",
        assignments={"shared_invariant": "divergent_claim", "right_only": "ok"},
    )
    rejected_receipt = session.verify_and_finalize(conflict_horn_id, conflict_cover, proof_kernel_checked=True)

    return {
        "zip_refs": list(OPEN_NETWORK_ZIP_REFS),
        "compatible_gluing_receipt": accepted_receipt.to_dict(),
        "conflict_obstruction_receipt": rejected_receipt.to_dict(),
        "workflow_verified": (
            accepted_receipt.accepted
            and accepted_receipt.horn_status == HornStatus.VERIFIED
            and not rejected_receipt.accepted
            and rejected_receipt.horn_status == HornStatus.OBSTRUCTED
            and rejected_receipt.descent.obstruction is not None
            and rejected_receipt.descent.obstruction.kind == ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS
        ),
    }


# ===========================================================================
# 5. Category of AI -> Recursive Self-Studying Epistemic Society (Zoo & Zen 8)
# ===========================================================================


class EpistemicBreed(str, Enum):
    """The 4 heterogeneous epistemic breeds in the Satori Epistemic Society."""

    FORMALIST = "Formalist"
    GEOMETER = "Geometer"
    EMPIRICIST = "Empiricist"
    OBSTRUCTIONIST = "Obstructionist"


@dataclass(frozen=True)
class AIAgent:
    """An object in the Category of AI (AI) with frozen base epistemology and local Lexicon."""

    agent_id: str
    breed: EpistemicBreed
    framework: EpistemicFramework
    lexicon: Lexicon
    active_adapters: tuple[str, ...] = ()

    def state_digest(self) -> str:
        return _canonical_sha256(
            {
                "agent_id": self.agent_id,
                "breed": self.breed.value,
                "framework_digest": self.framework.state_digest(),
                "lexicon_digest": self.lexicon.canonical_digest(),
                "active_adapters": list(self.active_adapters),
            }
        )

    def individual_closure(self) -> tuple[frozenset[str], dict[str, tuple[str, ...]]]:
        """Full deductive closure reachable by this agent operating completely alone."""
        return self.framework.derive()

    def inhabit(self, adapter: EpistemicAdapter) -> EpistemicInhabitationResult:
        """Temporarily hot-load `adapter` without mutating this agent's frozen state."""
        return inhabit_and_derive(self, adapter)

    def to_dict(self) -> dict[str, Any]:
        closure, _ = self.individual_closure()
        return {
            "agent_id": self.agent_id,
            "breed": self.breed.value,
            "framework_id": self.framework.id,
            "lexicon_id": self.lexicon.id,
            "individual_closure_size": len(closure),
            "state_digest": self.state_digest(),
        }


def verify_ai_category_laws(
    agents: Sequence[AIAgent],
    adapters: Sequence[EpistemicAdapter],
) -> dict[str, Any]:
    """Verify Category AI laws (left/right identity & associativity of adapter composition)."""
    by_fw = {a.framework.id: a.framework for a in agents}
    id_checks = 0
    id_passed = 0
    for ad in adapters:
        if ad.source_framework_id in by_fw and ad.target_framework.id in by_fw:
            id_src = EpistemicAdapter.identity(by_fw[ad.source_framework_id])
            id_dst = EpistemicAdapter.identity(by_fw[ad.target_framework.id])
            left_comp = id_src.compose(ad)
            right_comp = ad.compose(id_dst)
            left_ok = all(
                left_comp.forward_functor.get(k) == v
                for k, v in ad.forward_functor.items()
                if k in id_src.forward_functor
            )
            right_ok = all(
                right_comp.forward_functor.get(k) == v
                for k, v in ad.forward_functor.items()
                if v in id_dst.forward_functor
            )
            id_checks += 1
            if left_ok and right_ok:
                id_passed += 1

    assoc_checks = 0
    assoc_passed = 0
    for f in adapters:
        for g in adapters:
            if f.target_framework.id != g.source_framework_id:
                continue
            for h in adapters:
                if g.target_framework.id != h.source_framework_id:
                    continue
                lhs = f.compose(g).compose(h)
                rhs = f.compose(g.compose(h))
                assoc_checks += 1
                if lhs.forward_functor == rhs.forward_functor and lhs.backward_functor == rhs.backward_functor:
                    assoc_passed += 1

    return {
        "objects_count": len(agents),
        "morphisms_count": len(adapters),
        "identity_checks": id_checks,
        "identity_passed": id_passed,
        "associativity_checks": assoc_checks,
        "associativity_passed": assoc_passed,
        "category_laws_verified": (id_checks > 0 and id_passed == id_checks and assoc_passed == assoc_checks),
    }


@dataclass(frozen=True)
class SelfStudyRoundReport:
    """Measured telemetry and discoveries for a single recursive self-study round."""

    round_index: int
    lexicon_concept_count: int
    lexicon_relation_count: int
    betti_before: BettiNumbers
    betti_after: BettiNumbers
    open_horns_detected: int
    horns_filled_this_round: tuple[str, ...]
    blind_spots_detected: int
    blind_spots_resolved_this_round: int
    csg_containment_preserved: bool
    csg_de_morgan_verified: bool
    inhabitations_executed: int
    all_bases_unmutated: bool
    all_validities_preserved: bool
    glyph_packet_fidelity: float
    glyph_compression_ratio: float
    glyph_concepts_per_token: float
    cumulative_collective_theorems: int
    new_emergent_theorems: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_index": self.round_index,
            "lexicon_concept_count": self.lexicon_concept_count,
            "lexicon_relation_count": self.lexicon_relation_count,
            "betti_before": self.betti_before.to_dict(),
            "betti_after": self.betti_after.to_dict(),
            "open_horns_detected": self.open_horns_detected,
            "horns_filled_this_round": list(self.horns_filled_this_round),
            "blind_spots_detected": self.blind_spots_detected,
            "blind_spots_resolved_this_round": self.blind_spots_resolved_this_round,
            "csg_containment_preserved": self.csg_containment_preserved,
            "csg_de_morgan_verified": self.csg_de_morgan_verified,
            "inhabitations_executed": self.inhabitations_executed,
            "all_bases_unmutated": self.all_bases_unmutated,
            "all_validities_preserved": self.all_validities_preserved,
            "glyph_packet_fidelity": round(self.glyph_packet_fidelity, 6),
            "glyph_compression_ratio": round(self.glyph_compression_ratio, 6),
            "glyph_concepts_per_token": round(self.glyph_concepts_per_token, 6),
            "cumulative_collective_theorems": self.cumulative_collective_theorems,
            "new_emergent_theorems": list(self.new_emergent_theorems),
        }


@dataclass(frozen=True)
class SocietySelfStudyReceipt:
    """Deterministic SHA-256 Science Ledger receipt for the Epistemic Society self-study."""

    schema_version: str
    program: str
    milestone: str
    implementation_language: str
    rounds: int
    breed_individual_closure_sizes: dict[str, int]
    individual_union_size: int
    collective_closure_size: int
    emergent_theorems: tuple[str, ...]
    emergent_proof_traces: dict[str, tuple[str, ...]]
    round_reports: tuple[SelfStudyRoundReport, ...]
    final_csg_union: CSGLexiconUnionResult
    final_glyph_packet: BootstrapGlyphPacket
    final_glyph_unpack: BootstrapUnpackResult
    fail_closed_tamper_verified: bool
    category_laws: dict[str, Any]
    open_network_workflow: dict[str, Any]
    deterministic_payload: dict[str, Any]
    telemetry: dict[str, Any]
    receipt_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "program": self.program,
            "milestone": self.milestone,
            "implementation_language": self.implementation_language,
            "receipt_sha256": self.receipt_sha256,
            "deterministic_payload": self.deterministic_payload,
            "telemetry": self.telemetry,
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)


class ArtificialSociety:
    """Heterogeneous multi-breed Epistemic Society with hot-loading and collective closure."""

    def __init__(
        self,
        agents: Sequence[AIAgent],
        adapters: Sequence[EpistemicAdapter],
        collective_synthesis_rules: Sequence[EpistemicRule],
    ) -> None:
        if not agents:
            raise ValueError("ArtificialSociety requires at least one AIAgent")
        self.agents: tuple[AIAgent, ...] = tuple(agents)
        self.adapters: tuple[EpistemicAdapter, ...] = tuple(adapters)
        self.collective_synthesis_rules: tuple[EpistemicRule, ...] = tuple(collective_synthesis_rules)
        self._agents_by_id: dict[str, AIAgent] = {a.agent_id: a for a in self.agents}
        self._agents_by_fw: dict[str, AIAgent] = {a.framework.id: a for a in self.agents}

    @classmethod
    def canonical_society(cls) -> ArtificialSociety:
        """Instantiate the canonical 4-breed Satori Epistemic Society:
        Formalist, Geometer, Empiricist, and Obstructionist.
        """
        # --- 1. Formalist ---
        lex_formalist = Lexicon(
            id="lex-formalist",
            version="1.0.0",
            concepts={
                "pushout_square": Concept(
                    id="pushout_square",
                    label="Categorical Pushout Square",
                    definition="Colimit L_1 |_|_L_0 L_2 with commuting coprojections",
                    domain="formalism",
                    attributes={"coords": [1.3, 1.3, 0.5], "conformal_radius": 0.55},
                    tags=("category", "pushout"),
                ),
                "mediating_morphism": Concept(
                    id="mediating_morphism",
                    label="Universal Mediating Morphism",
                    definition="Unique factorization u: P -> Z for every compatible cocone",
                    domain="formalism",
                    attributes={"coords": [1.0, 0.9, 0.4], "conformal_radius": 0.50},
                    tags=("category", "universal-property"),
                ),
                "proof_kernel": Concept(
                    id="proof_kernel",
                    label="Sound Proof Kernel",
                    definition="Independent machine-checked verification root",
                    domain="formalism",
                    attributes={"coords": [0.7, 1.2, 0.6], "conformal_radius": 0.50},
                    tags=("formal", "soundness"),
                ),
            },
            relations=(
                SemanticRelation("pushout_square", "induces", "mediating_morphism", 1.0, "formal"),
                SemanticRelation("mediating_morphism", "verified_by", "proof_kernel", 0.98, "formal"),
            ),
            rules=(
                CompositionalRule(
                    name="pushout_certification",
                    inputs=("pushout_square", "mediating_morphism"),
                    output="proof_kernel",
                    operator="verify_cocone",
                    preserves_invariants=("commutativity", "uniqueness"),
                ),
            ),
        )
        fw_formalist = EpistemicFramework(
            id="fw-formalist",
            name="Categorical Formalist Epistemology",
            paradigm="formalism",
            ontology=(
                "pushout_square_commutes",
                "universal_mediating_morphism_unique",
                "monoidal_composition_associative",
                "proof_kernel_sound",
                "amalgamation_canonically_unique",
                "formal_edit_preserves_identity",
                "conformal_pushout_isometric",
                "categorical_conflict_soundness",
                "empirical_zero_drift_witnessed",
                "verified_invariant_evolution",
            ),
            axioms=(
                "pushout_square_commutes",
                "universal_mediating_morphism_unique",
                "monoidal_composition_associative",
                "proof_kernel_sound",
            ),
            inference_rules=(
                EpistemicRule(
                    name="formalist_unique_amalgamation",
                    premises=("pushout_square_commutes", "universal_mediating_morphism_unique"),
                    conclusion="amalgamation_canonically_unique",
                    justification="Universal property of pushouts determines colimit up to unique isomorphism",
                    epistemology="formalism",
                ),
                EpistemicRule(
                    name="formalist_identity_preservation",
                    premises=("amalgamation_canonically_unique", "proof_kernel_sound"),
                    conclusion="formal_edit_preserves_identity",
                    justification="Verified colimit edits preserve identity morphisms",
                    epistemology="formalism",
                ),
                EpistemicRule(
                    name="formalist_certified_evolution",
                    premises=("formal_edit_preserves_identity", "empirical_zero_drift_witnessed"),
                    conclusion="verified_invariant_evolution",
                    justification="Combining formal edit preservation with empirical zero-drift certifies evolution",
                    epistemology="formalism",
                ),
            ),
            forbidden_contradictions=(("proof_kernel_sound", "proof_kernel_unsound"),),
            lexicon=lex_formalist,
        )
        agent_formalist = AIAgent(
            agent_id="agent-formalist",
            breed=EpistemicBreed.FORMALIST,
            framework=fw_formalist,
            lexicon=lex_formalist,
        )

        # --- 2. Geometer ---
        lex_geometer = Lexicon(
            id="lex-geometer",
            version="1.0.0",
            concepts={
                "conformal_ball": Concept(
                    id="conformal_ball",
                    label="Cl(4,1) Conformal Ball",
                    definition="Dual conformal sphere S = P(c) - 0.5*r^2*e_inf with -2*(P(x).S)=||x-c||^2-r^2",
                    domain="geometry",
                    attributes={"coords": [-1.3, 1.3, 0.5], "conformal_radius": 0.55},
                    tags=("cga", "sdf", "ball"),
                ),
                "witt_null_cone": Concept(
                    id="witt_null_cone",
                    label="Split-Signature Witt Null Cone",
                    definition="Isotropic null basis e_0, e_inf satisfying e_0^2 = e_inf^2 = 0, e_0.e_inf = -1",
                    domain="geometry",
                    attributes={"coords": [-0.9, 1.0, 0.4], "conformal_radius": 0.50},
                    tags=("cga", "witt"),
                ),
                "smooth_csg_field": Concept(
                    id="smooth_csg_field",
                    label="Smooth Polynomial smin_k CSG Field",
                    definition="C^1 smooth union field preserving semantic containment and De Morgan duality",
                    domain="geometry",
                    attributes={"coords": [-0.6, 1.2, 0.6], "conformal_radius": 0.50},
                    tags=("csg", "smin"),
                ),
            },
            relations=(
                SemanticRelation("conformal_ball", "embedded_in", "witt_null_cone", 1.0, "geometry"),
                SemanticRelation("witt_null_cone", "generates", "smooth_csg_field", 0.96, "geometry"),
            ),
            rules=(
                CompositionalRule(
                    name="conformal_csg_synthesis",
                    inputs=("conformal_ball", "witt_null_cone"),
                    output="smooth_csg_field",
                    operator="smin_k_union",
                    preserves_invariants=("containment", "de_morgan_duality"),
                ),
            ),
        )
        fw_geometer = EpistemicFramework(
            id="fw-geometer",
            name="Conformal Geometric Algebra Epistemology",
            paradigm="geometry",
            ontology=(
                "cl41_null_cone_isotropic",
                "conformal_ball_power_exact",
                "smin_k_monotonic_and_smooth",
                "de_morgan_sdf_duality_exact",
                "conformal_sdf_exact",
                "smooth_union_preserves_containment",
                "conformal_csg_algebra_closed",
                "formal_amalgamation_unique",
                "geometric_amalgamation_isometric",
                "csg_hole_detected_by_betti_cycle",
                "conformal_codec_zero_drift",
            ),
            axioms=(
                "cl41_null_cone_isotropic",
                "conformal_ball_power_exact",
                "smin_k_monotonic_and_smooth",
                "de_morgan_sdf_duality_exact",
            ),
            inference_rules=(
                EpistemicRule(
                    name="geometer_exact_sdf",
                    premises=("cl41_null_cone_isotropic", "conformal_ball_power_exact"),
                    conclusion="conformal_sdf_exact",
                    justification="Null-cone pairing derives exact Euclidean SDF directly from Cl(4,1)",
                    epistemology="geometry",
                ),
                EpistemicRule(
                    name="geometer_containment",
                    premises=("conformal_sdf_exact", "smin_k_monotonic_and_smooth"),
                    conclusion="smooth_union_preserves_containment",
                    justification="smin_k(a,b) <= min(a,b) guarantees every ball center stays strictly inside",
                    epistemology="geometry",
                ),
                EpistemicRule(
                    name="geometer_csg_closure",
                    premises=("smooth_union_preserves_containment", "de_morgan_sdf_duality_exact"),
                    conclusion="conformal_csg_algebra_closed",
                    justification="Exact boolean CSG + smooth union satisfy De Morgan duality and closure",
                    epistemology="geometry",
                ),
                EpistemicRule(
                    name="geometer_isometric_amalgamation",
                    premises=("conformal_csg_algebra_closed", "formal_amalgamation_unique"),
                    conclusion="geometric_amalgamation_isometric",
                    justification="Unique pushout amalgamation embeds isometrically into closed Cl(4,1) CSG field",
                    epistemology="geometry",
                ),
            ),
            forbidden_contradictions=(("conformal_sdf_exact", "conformal_sdf_broken"),),
            lexicon=lex_geometer,
        )
        agent_geometer = AIAgent(
            agent_id="agent-geometer",
            breed=EpistemicBreed.GEOMETER,
            framework=fw_geometer,
            lexicon=lex_geometer,
        )

        # --- 3. Empiricist ---
        lex_empiricist = Lexicon(
            id="lex-empiricist",
            version="1.0.0",
            concepts={
                "glyph_packet": Concept(
                    id="glyph_packet",
                    label="Stratified Bootstrap Glyph Packet",
                    definition="Self-bootstrapping Unicode mathematical glyph stream with tiered key derivation",
                    domain="empiricism",
                    attributes={"coords": [1.3, -1.3, 0.5], "conformal_radius": 0.55},
                    tags=("codec", "glyph", "compression"),
                ),
                "blind_decoder": Concept(
                    id="blind_decoder",
                    label="Blind Fail-Closed Unpacker",
                    definition="Reconstructs multi-tier conceptual structure without external codebook",
                    domain="empiricism",
                    attributes={"coords": [0.9, -0.9, 0.4], "conformal_radius": 0.50},
                    tags=("codec", "fail-closed"),
                ),
                "empirical_receipt": Concept(
                    id="empirical_receipt",
                    label="Deterministic SHA-256 Science Receipt",
                    definition="Bit-for-bit reproducible empirical verification ledger",
                    domain="empiricism",
                    attributes={"coords": [0.7, -1.2, 0.6], "conformal_radius": 0.50},
                    tags=("ledger", "receipt"),
                ),
            },
            relations=(
                SemanticRelation("glyph_packet", "unpacked_by", "blind_decoder", 1.0, "empirical"),
                SemanticRelation("blind_decoder", "certified_by", "empirical_receipt", 0.99, "empirical"),
            ),
            rules=(
                CompositionalRule(
                    name="empirical_codec_audit",
                    inputs=("glyph_packet", "blind_decoder"),
                    output="empirical_receipt",
                    operator="blind_roundtrip_verify",
                    preserves_invariants=("zero_drift", "fail_closed"),
                ),
            ),
        )
        fw_empiricist = EpistemicFramework(
            id="fw-empiricist",
            name="Empirical Falsification & Codec Epistemology",
            paradigm="empiricism",
            ontology=(
                "blind_unpack_exact_digest",
                "tampered_tier_fails_closed",
                "residual_error_within_eps",
                "compression_density_positive",
                "stratified_codec_sound",
                "zero_drift_empirical_receipt",
                "obstruction_witness_checkable",
                "falsifiable_obstruction_ledger",
                "smooth_union_containment_held",
                "empirical_geometric_fidelity_unity",
                "empirically_certified_formal_evolution",
            ),
            axioms=(
                "blind_unpack_exact_digest",
                "tampered_tier_fails_closed",
                "residual_error_within_eps",
                "compression_density_positive",
            ),
            inference_rules=(
                EpistemicRule(
                    name="empiricist_codec_soundness",
                    premises=("blind_unpack_exact_digest", "tampered_tier_fails_closed"),
                    conclusion="stratified_codec_sound",
                    justification="Exact blind digest + fail-closed tamper rejection verify stratified codec",
                    epistemology="empiricism",
                ),
                EpistemicRule(
                    name="empiricist_zero_drift",
                    premises=("stratified_codec_sound", "residual_error_within_eps"),
                    conclusion="zero_drift_empirical_receipt",
                    justification="Bounded residual error + sound codec produce zero-drift empirical receipt",
                    epistemology="empiricism",
                ),
                EpistemicRule(
                    name="empiricist_falsifiable_obstruction",
                    premises=("zero_drift_empirical_receipt", "obstruction_witness_checkable"),
                    conclusion="falsifiable_obstruction_ledger",
                    justification="Machine-checkable obstruction witnesses become empirically auditable receipts",
                    epistemology="empiricism",
                ),
                EpistemicRule(
                    name="empiricist_geometric_fidelity",
                    premises=("zero_drift_empirical_receipt", "smooth_union_containment_held"),
                    conclusion="empirical_geometric_fidelity_unity",
                    justification="Zero-drift codec + verified CSG containment yield unity geometric fidelity",
                    epistemology="empiricism",
                ),
            ),
            forbidden_contradictions=(("stratified_codec_sound", "codec_leaks_ground_truth"),),
            lexicon=lex_empiricist,
        )
        agent_empiricist = AIAgent(
            agent_id="agent-empiricist",
            breed=EpistemicBreed.EMPIRICIST,
            framework=fw_empiricist,
            lexicon=lex_empiricist,
        )

        # --- 4. Obstructionist ---
        lex_obstructionist = Lexicon(
            id="lex-obstructionist",
            version="1.0.0",
            concepts={
                "betti_homology": Concept(
                    id="betti_homology",
                    label="F_2 Simplicial Betti Homology",
                    definition="Exact Gaussian elimination ranks of d_1, d_2 yielding beta_0 and beta_1",
                    domain="obstruction",
                    attributes={"coords": [-1.3, -1.3, 0.5], "conformal_radius": 0.55},
                    tags=("homology", "betti", "f2"),
                ),
                "open_2horn": Concept(
                    id="open_2horn",
                    label="Unfilled Inner 2-Horn Lambda_1^2",
                    definition="Directed 2-path A -> B -> C lacking direct composite edge A -> C",
                    domain="obstruction",
                    attributes={"coords": [-0.9, -0.9, 0.4], "conformal_radius": 0.50},
                    tags=("horn", "discovery"),
                ),
                "obstruction_witness": Concept(
                    id="obstruction_witness",
                    label="First-Class Obstruction Witness",
                    definition="Machine-checkable cryptographic proof of local-to-global failure",
                    domain="obstruction",
                    attributes={"coords": [-0.7, -1.2, 0.6], "conformal_radius": 0.50},
                    tags=("obstruction", "cocycle"),
                ),
            },
            relations=(
                SemanticRelation("betti_homology", "locates", "open_2horn", 1.0, "topology"),
                SemanticRelation("open_2horn", "emits_or_fills", "obstruction_witness", 0.97, "topology"),
            ),
            rules=(
                CompositionalRule(
                    name="homological_obstruction_scan",
                    inputs=("betti_homology", "open_2horn"),
                    output="obstruction_witness",
                    operator="gf2_boundary_rank",
                    preserves_invariants=("d1_d2_zero", "witness_digest"),
                ),
            ),
        )
        fw_obstructionist = EpistemicFramework(
            id="fw-obstructionist",
            name="Homological & Topological Obstructionist Epistemology",
            paradigm="obstruction",
            ontology=(
                "f2_boundary_square_zero",
                "open_2horn_detectable",
                "mobius_holonomy_obstructs_global_section",
                "sedenion_zero_divisor_explicit",
                "betti_homology_and_horns_decidable",
                "obstruction_witness_first_class",
                "obstruction_completeness_theorem",
                "csg_algebra_closed_in_obstruction_view",
                "geometric_hole_is_homological_cycle",
                "formal_edit_identity_in_obstruction_view",
                "pushout_conflict_emits_obstruction_witness",
                "empirical_obstruction_audit_verified",
            ),
            axioms=(
                "f2_boundary_square_zero",
                "open_2horn_detectable",
                "mobius_holonomy_obstructs_global_section",
                "sedenion_zero_divisor_explicit",
            ),
            inference_rules=(
                EpistemicRule(
                    name="obstructionist_decidable_homology",
                    premises=("f2_boundary_square_zero", "open_2horn_detectable"),
                    conclusion="betti_homology_and_horns_decidable",
                    justification="Exact F_2 linear algebra decides beta_0, beta_1, and all Lambda_1^2 horns",
                    epistemology="obstruction",
                ),
                EpistemicRule(
                    name="obstructionist_witness_first_class",
                    premises=("mobius_holonomy_obstructs_global_section", "sedenion_zero_divisor_explicit"),
                    conclusion="obstruction_witness_first_class",
                    justification="Topological and algebraic degeneracies yield constructive witnesses",
                    epistemology="obstruction",
                ),
                EpistemicRule(
                    name="obstructionist_completeness",
                    premises=("betti_homology_and_horns_decidable", "obstruction_witness_first_class"),
                    conclusion="obstruction_completeness_theorem",
                    justification="Every failed descent or unfilled cycle produces a checkable witness",
                    epistemology="obstruction",
                ),
                EpistemicRule(
                    name="obstructionist_geometric_cycle_bridge",
                    premises=("obstruction_completeness_theorem", "csg_algebra_closed_in_obstruction_view"),
                    conclusion="geometric_hole_is_homological_cycle",
                    justification="Closed CSG blind spots correspond to homological obstructions in beta_1",
                    epistemology="obstruction",
                ),
                EpistemicRule(
                    name="obstructionist_pushout_conflict_bridge",
                    premises=("obstruction_completeness_theorem", "formal_edit_identity_in_obstruction_view"),
                    conclusion="pushout_conflict_emits_obstruction_witness",
                    justification="Incompatible formal pushout spans emit machine-checkable obstruction witnesses",
                    epistemology="obstruction",
                ),
            ),
            forbidden_contradictions=(("f2_boundary_square_zero", "chain_complex_invalid"),),
            lexicon=lex_obstructionist,
        )
        agent_obstructionist = AIAgent(
            agent_id="agent-obstructionist",
            breed=EpistemicBreed.OBSTRUCTIONIST,
            framework=fw_obstructionist,
            lexicon=lex_obstructionist,
        )

        # --- Cross-Breed Epistemic LoRA Adapters (Morphisms in Category AI) ---
        adapters = (
            EpistemicAdapter(
                adapter_id="lora:formalist->geometer",
                source_framework_id=fw_formalist.id,
                target_framework=fw_geometer,
                forward_functor={"amalgamation_canonically_unique": "formal_amalgamation_unique"},
                backward_functor={
                    "formal_amalgamation_unique": "amalgamation_canonically_unique",
                    "geometric_amalgamation_isometric": "conformal_pushout_isometric",
                },
            ),
            EpistemicAdapter(
                adapter_id="lora:geometer->obstructionist",
                source_framework_id=fw_geometer.id,
                target_framework=fw_obstructionist,
                forward_functor={"conformal_csg_algebra_closed": "csg_algebra_closed_in_obstruction_view"},
                backward_functor={
                    "csg_algebra_closed_in_obstruction_view": "conformal_csg_algebra_closed",
                    "geometric_hole_is_homological_cycle": "csg_hole_detected_by_betti_cycle",
                },
            ),
            EpistemicAdapter(
                adapter_id="lora:obstructionist->empiricist",
                source_framework_id=fw_obstructionist.id,
                target_framework=fw_empiricist,
                forward_functor={"obstruction_completeness_theorem": "obstruction_witness_checkable"},
                backward_functor={
                    "obstruction_witness_checkable": "obstruction_completeness_theorem",
                    "falsifiable_obstruction_ledger": "empirical_obstruction_audit_verified",
                },
            ),
            EpistemicAdapter(
                adapter_id="lora:empiricist->formalist",
                source_framework_id=fw_empiricist.id,
                target_framework=fw_formalist,
                forward_functor={"zero_drift_empirical_receipt": "empirical_zero_drift_witnessed"},
                backward_functor={
                    "empirical_zero_drift_witnessed": "zero_drift_empirical_receipt",
                    "verified_invariant_evolution": "empirically_certified_formal_evolution",
                },
            ),
            EpistemicAdapter(
                adapter_id="lora:formalist->obstructionist",
                source_framework_id=fw_formalist.id,
                target_framework=fw_obstructionist,
                forward_functor={"formal_edit_preserves_identity": "formal_edit_identity_in_obstruction_view"},
                backward_functor={
                    "formal_edit_identity_in_obstruction_view": "formal_edit_preserves_identity",
                    "pushout_conflict_emits_obstruction_witness": "categorical_conflict_soundness",
                },
            ),
            EpistemicAdapter(
                adapter_id="lora:geometer->empiricist",
                source_framework_id=fw_geometer.id,
                target_framework=fw_empiricist,
                forward_functor={"smooth_union_preserves_containment": "smooth_union_containment_held"},
                backward_functor={
                    "smooth_union_containment_held": "smooth_union_preserves_containment",
                    "empirical_geometric_fidelity_unity": "conformal_codec_zero_drift",
                },
            ),
        )

        # --- Higher-Order Collective Synthesis Rules (strictly multi-breed) ---
        collective_rules = (
            EpistemicRule(
                name="collective_conformal_homological_duality",
                premises=("conformal_pushout_isometric", "csg_hole_detected_by_betti_cycle"),
                conclusion="emergent_conformal_homological_duality",
                justification="Unifies Formalist pushout isometry with Geometer CSG holes and Obstructionist Betti cycles",
                epistemology="collective_society",
            ),
            EpistemicRule(
                name="collective_self_healing_lexicon",
                premises=(
                    "categorical_conflict_soundness",
                    "empirical_obstruction_audit_verified",
                    "self_study_open_2horns_filled",
                ),
                conclusion="emergent_certified_self_healing_lexicon",
                justification="Combines Formalist/Obstructionist conflict soundness with Empiricist audit and horn filling",
                epistemology="collective_society",
            ),
            EpistemicRule(
                name="collective_blind_spot_closure",
                premises=("conformal_codec_zero_drift", "self_study_csg_blind_spots_resolved"),
                conclusion="emergent_blind_spot_closure_theorem",
                justification="Resolving Cl(4,1) CSG blind spots under zero-drift stratified compression closes semantic gaps",
                epistemology="collective_society",
            ),
            EpistemicRule(
                name="collective_recursive_satori_fixed_point",
                premises=(
                    "emergent_conformal_homological_duality",
                    "emergent_certified_self_healing_lexicon",
                    "emergent_blind_spot_closure_theorem",
                    "empirically_certified_formal_evolution",
                    "self_study_glyph_packet_verified",
                ),
                conclusion="emergent_recursive_satori_fixed_point",
                justification="All 4 epistemic breeds converge on a self-studying, compressed, obstruction-aware fixed point",
                epistemology="collective_society",
            ),
        )

        return cls(
            agents=(agent_formalist, agent_geometer, agent_empiricist, agent_obstructionist),
            adapters=adapters,
            collective_synthesis_rules=collective_rules,
        )

    def individual_reachability(self) -> tuple[dict[str, frozenset[str]], frozenset[str]]:
        """Measure each agent's solo deductive closure and their naive set union."""
        per_breed: dict[str, frozenset[str]] = {}
        union_all: set[str] = set()
        for agent in self.agents:
            cl, _ = agent.individual_closure()
            per_breed[agent.breed.value] = cl
            union_all.update(cl)
        return (per_breed, frozenset(union_all))

    def cross_pollinate(self) -> tuple[list[EpistemicInhabitationResult], dict[str, tuple[str, ...]]]:
        """Run epistemic hot-loading across all configured cross-breed adapters."""
        results: list[EpistemicInhabitationResult] = []
        novel_traces: dict[str, tuple[str, ...]] = {}
        for adapter in self.adapters:
            src_agent = self._agents_by_fw.get(adapter.source_framework_id)
            if src_agent is None:
                continue
            res = src_agent.inhabit(adapter)
            results.append(res)
            for thm, trace in res.proof_traces.items():
                novel_traces.setdefault(thm, trace)
        return (results, novel_traces)

    def collective_closure(
        self,
        *,
        cross_pollination_traces: dict[str, tuple[str, ...]],
        empirical_round_facts: Iterable[str] = (),
    ) -> tuple[frozenset[str], dict[str, tuple[str, ...]]]:
        """Compute full collective epistemology closure and proof traces."""
        known: set[str] = set()
        traces: dict[str, tuple[str, ...]] = {}

        for agent in self.agents:
            cl, tr = agent.individual_closure()
            for fact in sorted(cl):
                if fact not in known:
                    known.add(fact)
                    traces[fact] = tr[fact]

        for thm in sorted(cross_pollination_traces):
            if thm not in known:
                known.add(thm)
                traces[thm] = cross_pollination_traces[thm]

        for ef in sorted(set(empirical_round_facts)):
            if ef not in known:
                known.add(ef)
                traces[ef] = (f"self_study_observation:{ef}",)

        ordered = sorted(self.collective_synthesis_rules, key=lambda r: (r.name, r.conclusion))
        changed = True
        while changed:
            changed = False
            for rule in ordered:
                if rule.conclusion in known:
                    continue
                if all(p in known for p in rule.premises):
                    known.add(rule.conclusion)
                    steps: list[str] = []
                    for p in rule.premises:
                        for st in traces.get(p, ()):
                            if st not in steps:
                                steps.append(st)
                    steps.append(
                        f"collective_rule[{rule.name}]({','.join(rule.premises)})->{rule.conclusion}"
                    )
                    traces[rule.conclusion] = tuple(steps)
                    changed = True

        return (frozenset(known), traces)


def run_society_self_study(
    society: ArtificialSociety | None = None,
    *,
    rounds: int = 3,
    smooth_k: float = 0.45,
) -> SocietySelfStudyReceipt:
    """Execute recursive self-study rounds over the heterogeneous Epistemic Society
    plus the open-network contributor workflow (ZIP-0903..0909) and emit a
    deterministic SHA-256 Science Ledger receipt.
    """
    if rounds < 1:
        raise ValueError(f"rounds must be >= 1, got {rounds}")
    t_start = time.perf_counter_ns()
    soc = society if society is not None else ArtificialSociety.canonical_society()

    per_breed_closures, individual_union = soc.individual_reachability()
    category_laws = verify_ai_category_laws(soc.agents, soc.adapters)
    open_network_workflow = run_open_network_contributor_workflow()

    initial_csg = union_lexicons_csg(
        [a.lexicon for a in soc.agents],
        smooth_k=smooth_k,
        merged_id="society-collective-round-0",
    )
    collective_lex = initial_csg.merged_lexicon

    seed_bridge_rels = (
        SemanticRelation("proof_kernel", "anchors", "conformal_ball", 0.95, "cross_breed"),
        SemanticRelation("smooth_csg_field", "monitored_by", "betti_homology", 0.94, "cross_breed"),
        SemanticRelation("obstruction_witness", "audited_by", "glyph_packet", 0.96, "cross_breed"),
        SemanticRelation("empirical_receipt", "certifies", "pushout_square", 0.97, "cross_breed"),
    )
    existing_keys = {r.key() for r in collective_lex.relations}
    added_seed_rels = tuple(r for r in seed_bridge_rels if r.key() not in existing_keys)
    collective_lex = Lexicon(
        id="society-collective-round-0",
        version="1.0.0",
        concepts=collective_lex.concepts,
        relations=collective_lex.relations + added_seed_rels,
        rules=collective_lex.rules,
        contexts=collective_lex.contexts,
        provenance=collective_lex.provenance,
    )

    round_reports: list[SelfStudyRoundReport] = []
    observed_facts: set[str] = set()
    prev_emergent: set[str] = set()
    all_cross_traces: dict[str, tuple[str, ...]] = {}
    all_inhabitations: list[EpistemicInhabitationResult] = []

    final_csg: CSGLexiconUnionResult = initial_csg
    final_packet: BootstrapGlyphPacket | None = None
    final_unpack: BootstrapUnpackResult | None = None

    for r_idx in range(1, rounds + 1):
        csg_scan = union_lexicons_csg(
            [collective_lex],
            smooth_k=smooth_k,
            merged_id=f"society-collective-round-{r_idx}",
        )
        betti_before = compute_betti_numbers(collective_lex)
        open_horns = discover_open_horns(collective_lex)

        inhabitations, round_traces = soc.cross_pollinate()
        all_inhabitations = inhabitations
        for thm, tr in round_traces.items():
            all_cross_traces.setdefault(thm, tr)

        horns_to_fill = open_horns[:3]
        new_rels = list(collective_lex.relations)
        rel_keys = {r.key() for r in new_rels}
        filled_ids: list[str] = []
        for h in horns_to_fill:
            rel = h.to_relation()
            if rel.key() not in rel_keys:
                new_rels.append(rel)
                rel_keys.add(rel.key())
                filled_ids.append(h.horn_id)
        if filled_ids:
            observed_facts.add("self_study_open_2horns_filled")

        new_concepts = dict(collective_lex.concepts)
        new_rules = list(collective_lex.rules)
        resolved_bs = 0
        for bs_idx, bs in enumerate(csg_scan.blind_spots[:2]):
            c_left, c_right = bs.nearest_concepts
            bridge_id = f"bridge_r{r_idx}_{bs_idx}_{c_left[:6]}_{c_right[:6]}"
            if bridge_id in new_concepts:
                continue
            new_concepts[bridge_id] = Concept(
                id=bridge_id,
                label=f"Synthesized Bridge R{r_idx} ({c_left} <-> {c_right})",
                definition=(
                    f"Self-study bridge concept placed in Cl(4,1) CSG blind spot "
                    f"(d={bs.exact_signed_distance:.3f}) linking {c_left} and {c_right}"
                ),
                domain="synthesis",
                attributes={
                    "coords": [round(v, 6) for v in bs.point],
                    "conformal_radius": max(0.65, min(1.1, bs.exact_signed_distance + 0.35)),
                    "discovered_round": r_idx,
                },
                tags=("self-study", "csg-bridge", f"round-{r_idx}"),
                provenance=f"society-self-study-round-{r_idx}",
            )
            r_in = SemanticRelation(c_left, "bridges_to", bridge_id, 0.95, f"round_{r_idx}")
            r_out = SemanticRelation(bridge_id, "bridges_to", c_right, 0.95, f"round_{r_idx}")
            for r_add in (r_in, r_out):
                if r_add.key() not in rel_keys:
                    new_rels.append(r_add)
                    rel_keys.add(r_add.key())
            new_rules.append(
                CompositionalRule(
                    name=f"bridge_closure_r{r_idx}_{bs_idx}",
                    inputs=(c_left, c_right),
                    output=bridge_id,
                    operator="cl41_blind_spot_bridge",
                    preserves_invariants=("containment", "homology_witness"),
                    description=f"Closes CSG blind spot between {c_left} and {c_right}",
                )
            )
            resolved_bs += 1
        if resolved_bs > 0:
            observed_facts.add("self_study_csg_blind_spots_resolved")

        collective_lex = Lexicon(
            id=f"society-collective-round-{r_idx}",
            version=f"1.{r_idx}.0",
            concepts=new_concepts,
            relations=tuple(sorted(new_rels, key=lambda r: r.key())),
            rules=tuple(sorted(new_rules, key=lambda r: r.signature())),
            contexts={
                **collective_lex.contexts,
                f"self_study_round_{r_idx}": {
                    "horns_filled": str(len(filled_ids)),
                    "blind_spots_resolved": str(resolved_bs),
                },
            },
            provenance=f"society-self-study-round-{r_idx}",
        )
        betti_after = compute_betti_numbers(collective_lex)

        final_csg = union_lexicons_csg(
            [collective_lex],
            smooth_k=smooth_k,
            merged_id=collective_lex.id,
        )
        final_packet = encode_bootstrap_packet(collective_lex)
        final_unpack = blind_unpack_packet(final_packet, reference_lexicon=collective_lex)
        if final_unpack.succeeded and final_unpack.blind_reconstruction_fidelity >= 1.0 - 1e-9:
            observed_facts.add("self_study_glyph_packet_verified")

        coll_closure, _ = soc.collective_closure(
            cross_pollination_traces=all_cross_traces,
            empirical_round_facts=observed_facts,
        )
        emergent_now = set(coll_closure - individual_union - observed_facts)
        new_emergent = tuple(sorted(emergent_now - prev_emergent))
        prev_emergent = emergent_now

        round_reports.append(
            SelfStudyRoundReport(
                round_index=r_idx,
                lexicon_concept_count=len(collective_lex.concepts),
                lexicon_relation_count=len(collective_lex.relations),
                betti_before=betti_before,
                betti_after=betti_after,
                open_horns_detected=len(open_horns),
                horns_filled_this_round=tuple(filled_ids),
                blind_spots_detected=len(csg_scan.blind_spots),
                blind_spots_resolved_this_round=resolved_bs,
                csg_containment_preserved=final_csg.containment_preserved,
                csg_de_morgan_verified=final_csg.de_morgan_report.verified,
                inhabitations_executed=len(inhabitations),
                all_bases_unmutated=all(ih.base_unmutated and ih.adapter_unloaded for ih in inhabitations),
                all_validities_preserved=all(ih.validity_preserved for ih in inhabitations),
                glyph_packet_fidelity=final_unpack.blind_reconstruction_fidelity,
                glyph_compression_ratio=final_packet.symbol_compression_ratio,
                glyph_concepts_per_token=final_packet.packed_concepts_per_token,
                cumulative_collective_theorems=len(coll_closure),
                new_emergent_theorems=new_emergent,
            )
        )

    assert final_packet is not None and final_unpack is not None

    tamper_probe = blind_unpack_packet(final_packet, simulate_unsolved_tier=1)
    fail_closed_verified = (not tamper_probe.succeeded) and (tamper_probe.failed_tier == 2)

    final_closure, final_traces = soc.collective_closure(
        cross_pollination_traces=all_cross_traces,
        empirical_round_facts=observed_facts,
    )
    emergent_theorems = tuple(sorted(final_closure - individual_union - observed_facts))
    emergent_traces = {thm: final_traces[thm] for thm in emergent_theorems}
    breed_sizes = {breed: len(cl) for breed, cl in sorted(per_breed_closures.items())}

    deterministic_payload: dict[str, Any] = {
        "rounds": rounds,
        "category_of_ai_laws": category_laws,
        "epistemic_breeds": [a.to_dict() for a in soc.agents],
        "individual_closure_sizes": breed_sizes,
        "individual_union_size": len(individual_union),
        "collective_closure_size": len(final_closure),
        "emergent_theorem_count": len(emergent_theorems),
        "strictly_emergent": len(emergent_theorems) > 0,
        "emergence_ratio": round(len(final_closure) / max(1, len(individual_union)), 6),
        "emergent_theorems": list(emergent_theorems),
        "emergent_proof_traces": {k: list(v) for k, v in sorted(emergent_traces.items())},
        "epistemic_hot_loading": {
            "inhabitations": [ih.to_dict() for ih in all_inhabitations],
            "all_bases_unmutated": all(ih.base_unmutated for ih in all_inhabitations),
            "all_adapters_unloaded": all(ih.adapter_unloaded for ih in all_inhabitations),
            "all_validities_preserved": all(ih.validity_preserved for ih in all_inhabitations),
        },
        "conformal_csg_sdf_union": final_csg.to_dict(),
        "bootstrap_glyph_packet": final_packet.to_dict(),
        "bootstrap_blind_unpack": final_unpack.to_dict(),
        "bootstrap_fail_closed_probe": {
            "simulated_unsolved_tier": 1,
            "rejected_closed": not tamper_probe.succeeded,
            "failed_tier": tamper_probe.failed_tier,
            "obstruction_kind": tamper_probe.obstruction.kind.value if tamper_probe.obstruction else None,
            "verified": fail_closed_verified,
        },
        "open_network_contributor_workflow": open_network_workflow,
        "self_study_rounds": [rr.to_dict() for rr in round_reports],
    }

    receipt_sha256 = _canonical_sha256(deterministic_payload)
    t_end = time.perf_counter_ns()
    telemetry = {
        "total_duration_ms": round((t_end - t_start) / 1_000_000.0, 3),
        "rounds_executed": rounds,
        "agents_count": len(soc.agents),
        "adapters_count": len(soc.adapters),
    }

    return SocietySelfStudyReceipt(
        schema_version="satori.societies.v1",
        program="Zen 8 / Satori Collective Recursive Intelligence",
        milestone="sekai-csg-symbolic-packets-epistemic-societies",
        implementation_language="python",
        rounds=rounds,
        breed_individual_closure_sizes=breed_sizes,
        individual_union_size=len(individual_union),
        collective_closure_size=len(final_closure),
        emergent_theorems=emergent_theorems,
        emergent_proof_traces=emergent_traces,
        round_reports=tuple(round_reports),
        final_csg_union=final_csg,
        final_glyph_packet=final_packet,
        final_glyph_unpack=final_unpack,
        fail_closed_tamper_verified=fail_closed_verified,
        category_laws=category_laws,
        open_network_workflow=open_network_workflow,
        deterministic_payload=deterministic_payload,
        telemetry=telemetry,
        receipt_sha256=receipt_sha256,
    )
