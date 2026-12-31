"""Collective Horn Registry, HornBench, and Federated Witness Assembly (Sheaf-Like Descent).

Implements Spec Sections 6, 8, 14, 16, and 20:
- Structured HornProblem specifications (including `semantic-reconstruction-001`)
- Eight-class formal taxonomy of mathematical obstructions (first-class scientific outcome)
- OpenCover, PartialWitness, deterministic restriction maps rho_ij, pairwise & triple
  cocycle checks, and sheaf-like local-to-global descent assembly
- HornBench evaluating both constructive horn filling and obstruction detection
"""

from __future__ import annotations

import json
import hashlib
from enum import Enum
from typing import Any, Sequence
from dataclasses import field, dataclass


class ObstructionKind(str, Enum):
    """Formal 8-class obstruction taxonomy from Spec Section 8."""

    INFORMATION_LOSS = "information_loss"
    NON_INJECTIVITY = "non_injectivity"
    ALGEBRAIC_DEGENERACY = "algebraic_degeneracy"
    TOPOLOGICAL_OBSTRUCTION = "topological_obstruction"
    INCOMPATIBLE_SEMANTIC_CONSTRAINTS = "incompatible_semantic_constraints"
    INSUFFICIENT_WITNESSES = "insufficient_witnesses"
    COMPUTATIONAL_INTRACTABILITY = "computational_intractability"
    UNDECIDABILITY = "undecidability"


class HornStatus(str, Enum):
    """Lifecycle status of a registered horn-filling task."""

    OPEN = "open"
    CLAIMED = "claimed"
    PARTIAL = "partial"
    FILLED = "filled"
    OBSTRUCTED = "obstructed"
    VERIFIED = "verified"


class HornSuite(str, Enum):
    """The eight HornBench evaluation suites from Spec Section 20."""

    HORN_FINITE = "Horn-Finite"
    HORN_CUBICAL = "Horn-Cubical"
    HORN_COHERENCE = "Horn-Coherence"
    HORN_TRANSPORT = "Horn-Transport"
    HORN_OBSTRUCTION = "Horn-Obstruction"
    HORN_COMPLEXITY = "Horn-Complexity"
    HORN_COLLECTIVE = "Horn-Collective"
    HORN_SEMANTIC = "Horn-Semantic"


def _canonical_sha256(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class ObstructionWitness:
    """Machine-checkable proof witness that a horn cannot be filled (Spec Section 8)."""

    horn_id: str
    kind: ObstructionKind
    summary: str
    conflicting_patches: tuple[str, ...] = ()
    overlap_keys: tuple[str, ...] = ()
    discrepancy_evidence: dict[str, Any] = field(default_factory=dict)
    machine_checkable: bool = True
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.digest:
            computed = _canonical_sha256(
                {
                    "horn_id": self.horn_id,
                    "kind": self.kind.value,
                    "summary": self.summary,
                    "conflicting_patches": list(self.conflicting_patches),
                    "overlap_keys": list(self.overlap_keys),
                    "discrepancy_evidence": self.discrepancy_evidence,
                }
            )
            object.__setattr__(self, "digest", computed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "horn_id": self.horn_id,
            "kind": self.kind.value,
            "summary": self.summary,
            "conflicting_patches": list(self.conflicting_patches),
            "overlap_keys": list(self.overlap_keys),
            "discrepancy_evidence": self.discrepancy_evidence,
            "machine_checkable": self.machine_checkable,
            "digest": self.digest,
        }


@dataclass(frozen=True)
class PartialWitness:
    """A distributed local witness defined on an open patch U_i of an OpenCover."""

    witness_id: str
    patch_id: str
    contributor: str
    assignments: dict[str, Any]
    algebraic_degeneracy_flag: bool = False
    degeneracy_reason: str = ""
    provenance: str = "distributed-agent"

    @property
    def domain_keys(self) -> frozenset[str]:
        return frozenset(self.assignments.keys())

    def restrict(self, overlap: frozenset[str]) -> dict[str, Any]:
        """Deterministic restriction map rho_{U, overlap}: s |-> s|_overlap."""
        return {k: self.assignments[k] for k in sorted(overlap) if k in self.assignments}

    def to_dict(self) -> dict[str, Any]:
        return {
            "witness_id": self.witness_id,
            "patch_id": self.patch_id,
            "contributor": self.contributor,
            "assignments": dict(sorted(self.assignments.items())),
            "algebraic_degeneracy_flag": self.algebraic_degeneracy_flag,
            "degeneracy_reason": self.degeneracy_reason,
            "provenance": self.provenance,
        }


@dataclass(frozen=True)
class OpenCover:
    """Finite open cover {U_i} of a target semantic / simplicial key space."""

    cover_id: str
    target_keys: frozenset[str]
    patches: dict[str, frozenset[str]]

    def overlaps(self) -> dict[tuple[str, str], frozenset[str]]:
        """All non-empty pairwise intersections U_i cap U_j for i < j."""
        patch_ids = sorted(self.patches.keys())
        out: dict[tuple[str, str], frozenset[str]] = {}
        for idx, p1 in enumerate(patch_ids):
            for p2 in patch_ids[idx + 1 :]:
                inter = self.patches[p1] & self.patches[p2]
                if inter:
                    out[(p1, p2)] = inter
        return out

    def triple_overlaps(self) -> dict[tuple[str, str, str], frozenset[str]]:
        """All non-empty triple intersections U_i cap U_j cap U_k for i < j < k."""
        patch_ids = sorted(self.patches.keys())
        out: dict[tuple[str, str, str], frozenset[str]] = {}
        for i, p1 in enumerate(patch_ids):
            for j in range(i + 1, len(patch_ids)):
                p2 = patch_ids[j]
                inter12 = self.patches[p1] & self.patches[p2]
                if not inter12:
                    continue
                for k in range(j + 1, len(patch_ids)):
                    p3 = patch_ids[k]
                    inter123 = inter12 & self.patches[p3]
                    if inter123:
                        out[(p1, p2, p3)] = inter123
        return out

    def missing_coverage(self, covered_keys: frozenset[str] | None = None) -> frozenset[str]:
        union = covered_keys if covered_keys is not None else frozenset().union(*self.patches.values())
        return self.target_keys - union


@dataclass(frozen=True)
class GlobalFiller:
    """Constructive global horn filler obtained by gluing compatible local witnesses."""

    horn_id: str
    cover_id: str
    global_assignments: dict[str, Any]
    contributing_witnesses: tuple[str, ...]
    cocycle_checks_passed: int
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.digest:
            computed = _canonical_sha256(
                {
                    "horn_id": self.horn_id,
                    "cover_id": self.cover_id,
                    "global_assignments": dict(sorted(self.global_assignments.items())),
                    "contributing_witnesses": list(self.contributing_witnesses),
                    "cocycle_checks_passed": self.cocycle_checks_passed,
                }
            )
            object.__setattr__(self, "digest", computed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "horn_id": self.horn_id,
            "cover_id": self.cover_id,
            "global_assignments": dict(sorted(self.global_assignments.items())),
            "contributing_witnesses": list(self.contributing_witnesses),
            "cocycle_checks_passed": self.cocycle_checks_passed,
            "digest": self.digest,
        }


@dataclass(frozen=True)
class DescentResult:
    """Outcome of sheaf-like descent assembly: either a GlobalFiller or an ObstructionWitness."""

    glued: bool
    filler: GlobalFiller | None
    obstruction: ObstructionWitness | None
    cocycle_checks: int
    overlap_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "glued": self.glued,
            "filler": self.filler.to_dict() if self.filler is not None else None,
            "obstruction": self.obstruction.to_dict() if self.obstruction is not None else None,
            "cocycle_checks": self.cocycle_checks,
            "overlap_count": self.overlap_count,
        }


def assemble_federated_witnesses(
    cover: OpenCover,
    local_witnesses: Sequence[PartialWitness],
    horn_id: str = "semantic-reconstruction-001",
) -> DescentResult:
    """Sheaf-like local-to-global descent assembly with deterministic restriction maps rho_ij.

    Never assumes local witnesses glue: verifies patch assignment, algebraic
    non-degeneracy, complete cover support, pairwise restriction agreement
    rho_{ij}(s_i) == rho_{ji}(s_j), and triple-overlap cocycle coherence.
    Returns either a constructive GlobalFiller or a machine-checkable ObstructionWitness.
    """
    by_patch: dict[str, PartialWitness] = {}
    for w in local_witnesses:
        if w.patch_id not in cover.patches:
            return DescentResult(
                glued=False,
                filler=None,
                obstruction=ObstructionWitness(
                    horn_id=horn_id,
                    kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                    summary=f"Witness '{w.witness_id}' targets unknown patch '{w.patch_id}'",
                    conflicting_patches=(w.patch_id,),
                    discrepancy_evidence={"unknown_patch": w.patch_id, "witness_id": w.witness_id},
                ),
                cocycle_checks=0,
                overlap_count=0,
            )
        # Check algebraic degeneracy witness first
        if w.algebraic_degeneracy_flag:
            return DescentResult(
                glued=False,
                filler=None,
                obstruction=ObstructionWitness(
                    horn_id=horn_id,
                    kind=ObstructionKind.ALGEBRAIC_DEGENERACY,
                    summary=w.degeneracy_reason or f"Algebraic degeneracy detected in patch '{w.patch_id}'",
                    conflicting_patches=(w.patch_id,),
                    overlap_keys=tuple(sorted(w.domain_keys)),
                    discrepancy_evidence={
                        "witness_id": w.witness_id,
                        "patch_id": w.patch_id,
                        "reason": w.degeneracy_reason,
                    },
                ),
                cocycle_checks=0,
                overlap_count=0,
            )
        # If multiple witnesses target the same patch, they must agree on all keys
        if w.patch_id in by_patch:
            prev = by_patch[w.patch_id]
            shared = prev.domain_keys & w.domain_keys
            diffs = {
                k: {"first": prev.assignments[k], "second": w.assignments[k]}
                for k in sorted(shared)
                if prev.assignments[k] != w.assignments[k]
            }
            if diffs:
                return DescentResult(
                    glued=False,
                    filler=None,
                    obstruction=ObstructionWitness(
                        horn_id=horn_id,
                        kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                        summary=f"Conflicting witnesses on patch '{w.patch_id}'",
                        conflicting_patches=(w.patch_id,),
                        overlap_keys=tuple(sorted(diffs.keys())),
                        discrepancy_evidence=diffs,
                    ),
                    cocycle_checks=1,
                    overlap_count=1,
                )
            merged_assignments = dict(prev.assignments)
            merged_assignments.update(w.assignments)
            by_patch[w.patch_id] = PartialWitness(
                witness_id=f"{prev.witness_id}+{w.witness_id}",
                patch_id=w.patch_id,
                contributor=f"{prev.contributor},{w.contributor}",
                assignments=merged_assignments,
                provenance=f"{prev.provenance}+{w.provenance}",
            )
        else:
            by_patch[w.patch_id] = w

    # 1. Verify full coverage of target_keys
    covered_keys: set[str] = set()
    for patch_id, patch_domain in cover.patches.items():
        patch_witness = by_patch.get(patch_id)
        if patch_witness is None:
            continue
        covered_keys.update(patch_witness.domain_keys & patch_domain)

    missing = cover.missing_coverage(frozenset(covered_keys))
    if missing:
        return DescentResult(
            glued=False,
            filler=None,
            obstruction=ObstructionWitness(
                horn_id=horn_id,
                kind=ObstructionKind.INSUFFICIENT_WITNESSES,
                summary=f"Open cover '{cover.cover_id}' missing local witnesses for {len(missing)} key(s)",
                overlap_keys=tuple(sorted(missing)),
                discrepancy_evidence={"missing_keys": sorted(missing)},
            ),
            cocycle_checks=0,
            overlap_count=0,
        )

    # 2. Pairwise restriction agreement: rho_{i,ij}(s_i) == rho_{j,ij}(s_j)
    overlaps = cover.overlaps()
    checks = 0
    for (p1, p2), inter in overlaps.items():
        if p1 not in by_patch or p2 not in by_patch:
            continue
        w1 = by_patch[p1]
        w2 = by_patch[p2]
        r1 = w1.restrict(inter)
        r2 = w2.restrict(inter)
        checks += 1
        discrepancies: dict[str, Any] = {}
        for k in sorted(inter):
            v1 = r1.get(k)
            v2 = r2.get(k)
            if v1 != v2:
                discrepancies[k] = {p1: v1, p2: v2}
        if discrepancies:
            return DescentResult(
                glued=False,
                filler=None,
                obstruction=ObstructionWitness(
                    horn_id=horn_id,
                    kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                    summary=f"Sheaf descent failure on overlap ({p1} cap {p2}): {len(discrepancies)} key mismatch(es)",
                    conflicting_patches=(p1, p2),
                    overlap_keys=tuple(sorted(discrepancies.keys())),
                    discrepancy_evidence=discrepancies,
                ),
                cocycle_checks=checks,
                overlap_count=len(overlaps),
            )

    # 3. Triple-overlap cocycle coherence check: rho_{ij} o rho_{jk} == rho_{ik}
    triples = cover.triple_overlaps()
    for (p1, p2, p3), inter123 in triples.items():
        if p1 in by_patch and p2 in by_patch and p3 in by_patch:
            r1 = by_patch[p1].restrict(inter123)
            r2 = by_patch[p2].restrict(inter123)
            r3 = by_patch[p3].restrict(inter123)
            checks += 1
            if not (r1 == r2 == r3):
                return DescentResult(
                    glued=False,
                    filler=None,
                    obstruction=ObstructionWitness(
                        horn_id=horn_id,
                        kind=ObstructionKind.TOPOLOGICAL_OBSTRUCTION,
                        summary=f"Triple-overlap cocycle coherence failure on ({p1}, {p2}, {p3})",
                        conflicting_patches=(p1, p2, p3),
                        overlap_keys=tuple(sorted(inter123)),
                        discrepancy_evidence={p1: r1, p2: r2, p3: r3},
                    ),
                    cocycle_checks=checks,
                    overlap_count=len(overlaps),
                )

    # 4. Constructive global gluing
    global_assignments: dict[str, Any] = {}
    for patch_id in sorted(by_patch):
        patch_domain = cover.patches[patch_id]
        for k in sorted(patch_domain):
            if k in by_patch[patch_id].assignments:
                global_assignments[k] = by_patch[patch_id].assignments[k]

    filler = GlobalFiller(
        horn_id=horn_id,
        cover_id=cover.cover_id,
        global_assignments=global_assignments,
        contributing_witnesses=tuple(sorted(w.witness_id for w in local_witnesses)),
        cocycle_checks_passed=checks,
    )
    return DescentResult(
        glued=True,
        filler=filler,
        obstruction=None,
        cocycle_checks=checks,
        overlap_count=len(overlaps),
    )


@dataclass
class HornProblem:
    """Structured Collective Horn Registry task specification (Spec Section 14)."""

    id: str
    suite: HornSuite
    source: str
    target: str
    dimension: int
    missing_face: int
    cubical_boundary_artifact: str
    preserve_full_residuals: bool
    objectives: tuple[str, ...]
    primary_prover: str = "cubical-agda"
    independent_review_prover: str = "lean4"
    status: HornStatus = HornStatus.OPEN
    claimed_by: str | None = None
    partial_witnesses: list[PartialWitness] = field(default_factory=list)
    filler: GlobalFiller | None = None
    obstruction: ObstructionWitness | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "suite": self.suite.value,
            "source": self.source,
            "target": self.target,
            "dimension": self.dimension,
            "missing_face": self.missing_face,
            "cubical_boundary_artifact": self.cubical_boundary_artifact,
            "preserve_full_residuals": self.preserve_full_residuals,
            "objectives": list(self.objectives),
            "primary_prover": self.primary_prover,
            "independent_review_prover": self.independent_review_prover,
            "status": self.status.value,
            "claimed_by": self.claimed_by,
            "partial_witness_count": len(self.partial_witnesses),
            "filler": self.filler.to_dict() if self.filler is not None else None,
            "obstruction": self.obstruction.to_dict() if self.obstruction is not None else None,
        }


class CollectiveHornRegistry:
    """Registry for human researchers and agents to claim, witness, and resolve horns."""

    def __init__(self) -> None:
        self._horns: dict[str, HornProblem] = {}

    @classmethod
    def canonical_registry(cls) -> CollectiveHornRegistry:
        """Create a registry pre-seeded with Spec Section 14 canonical horns."""
        reg = cls()
        reg.register(
            HornProblem(
                id="semantic-reconstruction-001",
                suite=HornSuite.HORN_SEMANTIC,
                source="L_finite_canonical_v1",
                target="Cl(4,1)_witnessed",
                dimension=2,
                missing_face=1,
                cubical_boundary_artifact="proofs/horns/definitions/semantic_reconstruction_001.agda",
                preserve_full_residuals=True,
                objectives=(
                    "existence",
                    "constructivity",
                    "coherence",
                    "tractability",
                    "boundedness",
                    "semantic_fidelity",
                ),
                primary_prover="cubical-agda",
                independent_review_prover="lean4",
            )
        )
        reg.register(
            HornProblem(
                id="sedenion-zero-divisor-obstruction-002",
                suite=HornSuite.HORN_OBSTRUCTION,
                source="L_algebraic_transport",
                target="CayleyDickson_S16",
                dimension=2,
                missing_face=2,
                cubical_boundary_artifact="proofs/geometry/degeneracies/sedenion_zero_divisor.agda",
                preserve_full_residuals=True,
                objectives=("obstruction_detection", "machine_checkable_counterexample"),
                primary_prover="cubical-agda",
                independent_review_prover="rocq",
            )
        )
        reg.register(
            HornProblem(
                id="collective-sheaf-descent-003",
                suite=HornSuite.HORN_COLLECTIVE,
                source="OpenCover_3patch_lexicon",
                target="GlobalWitnessedSection",
                dimension=3,
                missing_face=0,
                cubical_boundary_artifact="proofs/horns/fillers/collective_descent_003.agda",
                preserve_full_residuals=True,
                objectives=("constructivity", "coherence", "local_to_global_descent"),
                primary_prover="cubical-agda",
                independent_review_prover="lean4",
            )
        )
        return reg

    def register(self, horn: HornProblem) -> None:
        self._horns[horn.id] = horn

    def get(self, horn_id: str) -> HornProblem:
        return self._horns[horn_id]

    def list_horns(self) -> tuple[HornProblem, ...]:
        return tuple(self._horns[k] for k in sorted(self._horns))

    def claim(self, horn_id: str, contributor: str) -> HornProblem:
        horn = self._horns[horn_id]
        horn.claimed_by = contributor
        if horn.status == HornStatus.OPEN:
            horn.status = HornStatus.CLAIMED
        return horn

    def attach_witness(self, horn_id: str, witness: PartialWitness) -> HornProblem:
        horn = self._horns[horn_id]
        horn.partial_witnesses.append(witness)
        if horn.status in (HornStatus.OPEN, HornStatus.CLAIMED):
            horn.status = HornStatus.PARTIAL
        return horn

    def resolve_by_descent(self, horn_id: str, cover: OpenCover) -> DescentResult:
        horn = self._horns[horn_id]
        result = assemble_federated_witnesses(cover, horn.partial_witnesses, horn_id=horn.id)
        if result.glued:
            horn.filler = result.filler
            horn.obstruction = None
            horn.status = HornStatus.FILLED
        else:
            horn.filler = None
            horn.obstruction = result.obstruction
            horn.status = HornStatus.OBSTRUCTED
        return result


@dataclass(frozen=True)
class HornBenchCaseResult:
    """Single HornBench test outcome."""

    horn_id: str
    suite: HornSuite
    expected_outcome: str  # "filler" or "obstruction"
    actual_outcome: str
    passed: bool
    obstruction_kind: str | None
    cocycle_checks: int
    digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "horn_id": self.horn_id,
            "suite": self.suite.value,
            "expected_outcome": self.expected_outcome,
            "actual_outcome": self.actual_outcome,
            "passed": self.passed,
            "obstruction_kind": self.obstruction_kind,
            "cocycle_checks": self.cocycle_checks,
            "digest": self.digest,
        }


@dataclass(frozen=True)
class HornBenchReport:
    """HornBench evaluation report explicitly rewarding both fillers and obstruction detection."""

    cases: tuple[HornBenchCaseResult, ...]
    filler_pass_rate: float
    obstruction_detection_rate: float
    overall_pass_rate: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "filler_pass_rate": round(self.filler_pass_rate, 6),
            "obstruction_detection_rate": round(self.obstruction_detection_rate, 6),
            "overall_pass_rate": round(self.overall_pass_rate, 6),
            "cases": [c.to_dict() for c in self.cases],
        }


def run_horn_bench() -> HornBenchReport:
    """Run canonical HornBench covering compatible gluing, incompatible constraints, missing cover, and algebraic degeneracy."""
    cover = OpenCover(
        cover_id="cover-semantic-001",
        target_keys=frozenset({"cga_point", "residual_witness", "horn_filler", "kai_boundary"}),
        patches={
            "U_geom": frozenset({"cga_point", "residual_witness"}),
            "U_homotopy": frozenset({"residual_witness", "horn_filler"}),
            "U_safety": frozenset({"horn_filler", "kai_boundary"}),
        },
    )

    cases: list[HornBenchCaseResult] = []

    # Case 1: Compatible federated witnesses -> constructive GlobalFiller (Horn-Semantic)
    reg = CollectiveHornRegistry.canonical_registry()
    reg.claim("semantic-reconstruction-001", "satori-blue-agent")
    reg.attach_witness(
        "semantic-reconstruction-001",
        PartialWitness(
            witness_id="w_geom",
            patch_id="U_geom",
            contributor="agent-geom",
            assignments={"cga_point": "P(x)_null", "residual_witness": "W_offshell_Cl41"},
        ),
    )
    reg.attach_witness(
        "semantic-reconstruction-001",
        PartialWitness(
            witness_id="w_homotopy",
            patch_id="U_homotopy",
            contributor="agent-homotopy",
            assignments={"residual_witness": "W_offshell_Cl41", "horn_filler": "h_bar_cubical"},
        ),
    )
    reg.attach_witness(
        "semantic-reconstruction-001",
        PartialWitness(
            witness_id="w_safety",
            patch_id="U_safety",
            contributor="agent-safety",
            assignments={"horn_filler": "h_bar_cubical", "kai_boundary": "policy_independent_v1"},
        ),
    )
    res_ok = reg.resolve_by_descent("semantic-reconstruction-001", cover)
    cases.append(
        HornBenchCaseResult(
            horn_id="semantic-reconstruction-001",
            suite=HornSuite.HORN_SEMANTIC,
            expected_outcome="filler",
            actual_outcome="filler" if res_ok.glued else "obstruction",
            passed=res_ok.glued and res_ok.filler is not None,
            obstruction_kind=None,
            cocycle_checks=res_ok.cocycle_checks,
            digest=res_ok.filler.digest if res_ok.filler else "",
        )
    )

    # Case 2: Incompatible overlap assignments -> ObstructionWitness (Horn-Obstruction)
    res_conflict = assemble_federated_witnesses(
        cover,
        [
            PartialWitness("w1", "U_geom", "agent-a", {"cga_point": "P(x)_null", "residual_witness": "W_Cl41"}),
            PartialWitness("w2", "U_homotopy", "agent-b", {"residual_witness": "W_SCALAR_LOSSY", "horn_filler": "h_bar"}),
            PartialWitness("w3", "U_safety", "agent-c", {"horn_filler": "h_bar", "kai_boundary": "policy_v1"}),
        ],
        horn_id="incompatible-overlap-obstruction",
    )
    passed_conflict = (
        not res_conflict.glued
        and res_conflict.obstruction is not None
        and res_conflict.obstruction.kind == ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS
    )
    cases.append(
        HornBenchCaseResult(
            horn_id="incompatible-overlap-obstruction",
            suite=HornSuite.HORN_OBSTRUCTION,
            expected_outcome="obstruction",
            actual_outcome="obstruction" if not res_conflict.glued else "filler",
            passed=passed_conflict,
            obstruction_kind=res_conflict.obstruction.kind.value if res_conflict.obstruction else None,
            cocycle_checks=res_conflict.cocycle_checks,
            digest=res_conflict.obstruction.digest if res_conflict.obstruction else "",
        )
    )

    # Case 3: Sedenion algebraic degeneracy -> ObstructionWitness (Horn-Obstruction)
    res_degen = assemble_federated_witnesses(
        cover,
        [
            PartialWitness(
                "w_sedenion",
                "U_geom",
                "agent-algebra",
                {"cga_point": "sedenion_zd", "residual_witness": "degenerate"},
                algebraic_degeneracy_flag=True,
                degeneracy_reason="Sedenion zero-divisor a*b = 0 with ||a||,||b|| = sqrt(2) blocks invertibility",
            ),
            PartialWitness("w2", "U_homotopy", "agent-b", {"residual_witness": "degenerate", "horn_filler": "h_bar"}),
            PartialWitness("w3", "U_safety", "agent-c", {"horn_filler": "h_bar", "kai_boundary": "policy_v1"}),
        ],
        horn_id="sedenion-zero-divisor-obstruction-002",
    )
    passed_degen = (
        not res_degen.glued
        and res_degen.obstruction is not None
        and res_degen.obstruction.kind == ObstructionKind.ALGEBRAIC_DEGENERACY
    )
    cases.append(
        HornBenchCaseResult(
            horn_id="sedenion-zero-divisor-obstruction-002",
            suite=HornSuite.HORN_OBSTRUCTION,
            expected_outcome="obstruction",
            actual_outcome="obstruction" if not res_degen.glued else "filler",
            passed=passed_degen,
            obstruction_kind=res_degen.obstruction.kind.value if res_degen.obstruction else None,
            cocycle_checks=res_degen.cocycle_checks,
            digest=res_degen.obstruction.digest if res_degen.obstruction else "",
        )
    )

    # Case 4: Insufficient witnesses (uncovered patch) -> ObstructionWitness (Horn-Collective)
    res_missing = assemble_federated_witnesses(
        cover,
        [
            PartialWitness("w1", "U_geom", "agent-a", {"cga_point": "P(x)_null", "residual_witness": "W_Cl41"}),
            PartialWitness("w2", "U_homotopy", "agent-b", {"residual_witness": "W_Cl41", "horn_filler": "h_bar"}),
        ],
        horn_id="missing-cover-obstruction",
    )
    passed_missing = (
        not res_missing.glued
        and res_missing.obstruction is not None
        and res_missing.obstruction.kind == ObstructionKind.INSUFFICIENT_WITNESSES
    )
    cases.append(
        HornBenchCaseResult(
            horn_id="missing-cover-obstruction",
            suite=HornSuite.HORN_COLLECTIVE,
            expected_outcome="obstruction",
            actual_outcome="obstruction" if not res_missing.glued else "filler",
            passed=passed_missing,
            obstruction_kind=res_missing.obstruction.kind.value if res_missing.obstruction else None,
            cocycle_checks=res_missing.cocycle_checks,
            digest=res_missing.obstruction.digest if res_missing.obstruction else "",
        )
    )

    filler_cases = [c for c in cases if c.expected_outcome == "filler"]
    obstr_cases = [c for c in cases if c.expected_outcome == "obstruction"]
    filler_rate = sum(1 for c in filler_cases if c.passed) / len(filler_cases) if filler_cases else 1.0
    obstr_rate = sum(1 for c in obstr_cases if c.passed) / len(obstr_cases) if obstr_cases else 1.0
    overall = sum(1 for c in cases if c.passed) / len(cases)

    return HornBenchReport(
        cases=tuple(cases),
        filler_pass_rate=filler_rate,
        obstruction_detection_rate=obstr_rate,
        overall_pass_rate=overall,
    )
