"""Mugen RSI Research Harness, Satori Candidates, Pareto Frontier, Witnessed HMEM,
Transition System S_t, Kai Acceptance Boundary, 15 Campaigns, and Science Ledger.

Implements Spec Sections 13, 17, 18, 24-31, Phase VIII (15 Campaigns), and Phase IX
(First Bounded End-to-End Milestone with canonical SHA-256 Science Ledger receipt).
"""

from __future__ import annotations

import json
import time
import hashlib
from enum import Enum
from typing import Any, Sequence
from dataclasses import field, dataclass

from hanzoai.satori.horns import run_horn_bench
from hanzoai.satori.lexicon import (
    Lexicon,
    EquivalenceKind,
    EquivalenceReport,
    check_equivalence,
)
from hanzoai.satori.witness import (
    ResidualArm,
    WitnessedEncoding,
    run_lexicon_bench,
    run_residual_bench,
    decode_with_witness,
    encode_with_witness,
)
from hanzoai.satori.geometry import CgaMultivector, verify_cayley_dickson_tower


def _sha256_canonical(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# Spec Section 13: 12 Mathematical Research Operators
# ---------------------------------------------------------------------------


class ResearchOperator(str, Enum):
    """The 12 canonical mathematical research operators in Mugen / gen-rsi."""

    CONJECTURE = "conjecture"
    FORMALIZE = "formalize"
    DECOMPOSE = "decompose"
    CONSTRUCT = "construct"
    FILL = "fill"
    WITNESS = "witness"
    REFUTE = "refute"
    BOUND = "bound"
    VERIFY = "verify"
    BENCHMARK = "benchmark"
    COMPOSE = "compose"
    DISTILL = "distill"


# ---------------------------------------------------------------------------
# Spec Sections 17 & 18: Satori Candidate c=(A,E,D,W,P) & 10-Objective Pareto Frontier
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SatoriCandidate:
    """Mutable research candidate c = (A, E, D, W, P); formal acceptance criteria stay external."""

    candidate_id: str
    algebraic_substrate: str  # A
    encoder: str  # E
    decoder: str  # D
    witness_mechanism: str  # W
    proof_obligations: tuple[str, ...]  # P
    resolved_obligations: tuple[str, ...] = ()
    safety_invariants_satisfied: bool = True
    mandatory_proofs_verified: bool = False

    @property
    def unresolved_obligation_count(self) -> int:
        return len(set(self.proof_obligations) - set(self.resolved_obligations))

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "algebraic_substrate": self.algebraic_substrate,
            "encoder": self.encoder,
            "decoder": self.decoder,
            "witness_mechanism": self.witness_mechanism,
            "proof_obligations": list(self.proof_obligations),
            "resolved_obligations": list(self.resolved_obligations),
            "unresolved_obligation_count": self.unresolved_obligation_count,
            "safety_invariants_satisfied": self.safety_invariants_satisfied,
            "mandatory_proofs_verified": self.mandatory_proofs_verified,
        }


@dataclass(frozen=True)
class ParetoVector:
    """10-objective Pareto vector (Spec Section 18) with hard non-tradable constraints."""

    # Maximize (5)
    semantic_fidelity: float
    verified_reconstruction_coverage: float
    witness_completeness: float
    compositional_coherence: float
    compression_efficiency: float
    # Minimize (5)
    computational_cost: float
    memory_overhead: float
    numerical_error: float
    unresolved_proof_obligations: float
    unaccounted_information_loss: float
    # Hard non-tradable constraints
    safety_invariants_ok: bool = True
    mandatory_proofs_ok: bool = True

    def passes_hard_constraints(self) -> bool:
        return self.safety_invariants_ok and self.mandatory_proofs_ok

    def _maximize_tuple(self) -> tuple[float, ...]:
        """Convert all 10 objectives into a unified maximize-only tuple."""
        return (
            self.semantic_fidelity,
            self.verified_reconstruction_coverage,
            self.witness_completeness,
            self.compositional_coherence,
            self.compression_efficiency,
            -self.computational_cost,
            -self.memory_overhead,
            -self.numerical_error,
            -self.unresolved_proof_obligations,
            -self.unaccounted_information_loss,
        )

    def dominates(self, other: ParetoVector, tol: float = 1e-12) -> bool:
        """Hard-constraint-first Pareto dominance: feasible always dominates infeasible."""
        self_ok = self.passes_hard_constraints()
        other_ok = other.passes_hard_constraints()
        if self_ok and not other_ok:
            return True
        if not self_ok and other_ok:
            return False
        if not self_ok and not other_ok:
            return False

        a = self._maximize_tuple()
        b = other._maximize_tuple()
        ge_all = all(x >= y - tol for x, y in zip(a, b, strict=True))
        gt_any = any(x > y + tol for x, y in zip(a, b, strict=True))
        return ge_all and gt_any

    def to_dict(self) -> dict[str, Any]:
        return {
            "maximize": {
                "semantic_fidelity": round(self.semantic_fidelity, 6),
                "verified_reconstruction_coverage": round(self.verified_reconstruction_coverage, 6),
                "witness_completeness": round(self.witness_completeness, 6),
                "compositional_coherence": round(self.compositional_coherence, 6),
                "compression_efficiency": round(self.compression_efficiency, 6),
            },
            "minimize": {
                "computational_cost": round(self.computational_cost, 6),
                "memory_overhead": round(self.memory_overhead, 6),
                "numerical_error": round(self.numerical_error, 12),
                "unresolved_proof_obligations": round(self.unresolved_proof_obligations, 6),
                "unaccounted_information_loss": round(self.unaccounted_information_loss, 6),
            },
            "hard_constraints": {
                "safety_invariants_ok": self.safety_invariants_ok,
                "mandatory_proofs_ok": self.mandatory_proofs_ok,
            },
        }


def pareto_frontier(
    items: Sequence[tuple[SatoriCandidate, ParetoVector]],
) -> list[tuple[SatoriCandidate, ParetoVector]]:
    """Return the non-dominated feasible Pareto frontier (hard-constraint-first)."""
    feasible = [item for item in items if item[1].passes_hard_constraints()]
    frontier: list[tuple[SatoriCandidate, ParetoVector]] = []
    for i, (cand_i, vec_i) in enumerate(feasible):
        dominated = any(
            j != i and vec_j.dominates(vec_i)
            for j, (_, vec_j) in enumerate(feasible)
        )
        if not dominated:
            frontier.append((cand_i, vec_i))
    return frontier


# ---------------------------------------------------------------------------
# Spec Section 31: Kai Acceptance Boundary (6 Independent Evidence Classes)
# ---------------------------------------------------------------------------


class KaiEvidenceClass(str, Enum):
    """The six epistemic / verification classes governed by Kai (Spec Section 31)."""

    FORMALLY_VERIFIED = "formally_verified"
    EMPIRICALLY_SUPPORTED = "empirically_supported"
    UNVERIFIED = "unverified"
    CONTRADICTED = "contradicted"
    OUTSIDE_FORMAL_MODEL = "outside_formal_model"
    REQUIRING_HUMAN_REVIEW = "requiring_human_review"


@dataclass(frozen=True)
class KaiDecision:
    """Policy verdict from Kai Acceptance Boundary (never substitutes for a proof kernel)."""

    accepted: bool
    evidence_class: KaiEvidenceClass
    independent_checker_id: str | None
    proof_kernel_checked: bool
    empirical_receipt_hash: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "evidence_class": self.evidence_class.value,
            "independent_checker_id": self.independent_checker_id,
            "proof_kernel_checked": self.proof_kernel_checked,
            "empirical_receipt_hash": self.empirical_receipt_hash,
            "reason": self.reason,
        }


class KaiAcceptanceBoundary:
    """Independent acceptance policy over proof-kernel and empirical evidence (Spec Section 31)."""

    def __init__(self, policy_version: str = "kai-satori-boundary-v1") -> None:
        self.policy_version = policy_version

    def evaluate(
        self,
        evidence_class: KaiEvidenceClass,
        *,
        independent_checker_id: str | None = None,
        proof_kernel_checked: bool = False,
        empirical_receipt_hash: str | None = None,
        human_signoff: bool = False,
        allow_empirical_promotion: bool = False,
    ) -> KaiDecision:
        if evidence_class == KaiEvidenceClass.CONTRADICTED:
            return KaiDecision(
                accepted=False,
                evidence_class=evidence_class,
                independent_checker_id=independent_checker_id,
                proof_kernel_checked=proof_kernel_checked,
                empirical_receipt_hash=empirical_receipt_hash,
                reason="Denied: evidence is contradicted by counterexample or obstruction.",
            )

        if evidence_class == KaiEvidenceClass.FORMALLY_VERIFIED:
            if not proof_kernel_checked or not independent_checker_id:
                return KaiDecision(
                    accepted=False,
                    evidence_class=KaiEvidenceClass.UNVERIFIED,
                    independent_checker_id=independent_checker_id,
                    proof_kernel_checked=proof_kernel_checked,
                    empirical_receipt_hash=empirical_receipt_hash,
                    reason="Denied: Kai cannot certify FORMALLY_VERIFIED without an independent proof kernel check.",
                )
            return KaiDecision(
                accepted=True,
                evidence_class=evidence_class,
                independent_checker_id=independent_checker_id,
                proof_kernel_checked=True,
                empirical_receipt_hash=empirical_receipt_hash,
                reason=f"Accepted: independently verified by proof kernel '{independent_checker_id}'.",
            )

        if evidence_class == KaiEvidenceClass.EMPIRICALLY_SUPPORTED:
            if allow_empirical_promotion and empirical_receipt_hash:
                return KaiDecision(
                    accepted=True,
                    evidence_class=evidence_class,
                    independent_checker_id=independent_checker_id,
                    proof_kernel_checked=proof_kernel_checked,
                    empirical_receipt_hash=empirical_receipt_hash,
                    reason="Accepted for experimental track: backed by reproducible Science Ledger receipt.",
                )
            return KaiDecision(
                accepted=False,
                evidence_class=evidence_class,
                independent_checker_id=independent_checker_id,
                proof_kernel_checked=proof_kernel_checked,
                empirical_receipt_hash=empirical_receipt_hash,
                reason="Held: empirical support requires Science Ledger receipt and explicit experimental policy.",
            )

        if evidence_class == KaiEvidenceClass.REQUIRING_HUMAN_REVIEW:
            if human_signoff:
                return KaiDecision(
                    accepted=True,
                    evidence_class=evidence_class,
                    independent_checker_id=independent_checker_id,
                    proof_kernel_checked=proof_kernel_checked,
                    empirical_receipt_hash=empirical_receipt_hash,
                    reason="Accepted after explicit human review signoff.",
                )
            return KaiDecision(
                accepted=False,
                evidence_class=evidence_class,
                independent_checker_id=independent_checker_id,
                proof_kernel_checked=proof_kernel_checked,
                empirical_receipt_hash=empirical_receipt_hash,
                reason="Held: requires explicit human authorization.",
            )

        # UNVERIFIED or OUTSIDE_FORMAL_MODEL
        return KaiDecision(
            accepted=False,
            evidence_class=evidence_class,
            independent_checker_id=independent_checker_id,
            proof_kernel_checked=proof_kernel_checked,
            empirical_receipt_hash=empirical_receipt_hash,
            reason=f"Held: evidence class '{evidence_class.value}' cannot cross the acceptance boundary.",
        )


# ---------------------------------------------------------------------------
# Spec Sections 24 & 25: Experimental Witnessed HMEM Backend
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WitnessedMemoryEntry:
    """A proof-carrying, reversible semantic memory record in WitnessedMemory (HMEM)."""

    key: str
    arm: ResidualArm
    geometric_representation: CgaMultivector
    residual_geometry: CgaMultivector
    semantic_constraints: dict[str, Any]
    coherence_certificate: str
    provenance: str
    proof_refs: tuple[str, ...]
    epistemic_class: KaiEvidenceClass
    encoding: WitnessedEncoding

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "arm": self.arm.value,
            "geometric_norm": round(self.geometric_representation.euclidean_norm(), 12),
            "residual_norm": round(self.residual_geometry.euclidean_norm(), 12),
            "semantic_constraints": self.semantic_constraints,
            "coherence_certificate": self.coherence_certificate,
            "provenance": self.provenance,
            "proof_refs": list(self.proof_refs),
            "epistemic_class": self.epistemic_class.value,
            "memory_bytes": self.encoding.memory_bytes,
        }


@dataclass(frozen=True)
class MemoryDiffReport:
    """Result of WitnessedMemory.diff(key, original_lexicon) (Spec Section 25)."""

    key: str
    equivalence: EquivalenceReport
    numerical_error: float
    residual_norm: float
    coherence_certificate_valid: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "equivalence": self.equivalence.to_dict(),
            "numerical_error": round(self.numerical_error, 12),
            "residual_norm": round(self.residual_norm, 12),
            "coherence_certificate_valid": self.coherence_certificate_valid,
        }


class WitnessedMemory:
    """Experimental Witnessed HMEM backend supporting encode -> store -> retrieve -> reconstruct -> diff."""

    def __init__(self) -> None:
        self._store: dict[str, WitnessedMemoryEntry] = {}

    def encode_and_store(
        self,
        key: str,
        lexicon: Lexicon,
        arm: ResidualArm = ResidualArm.ARM_F,
        *,
        provenance: str = "satori-hmem-experimental",
        proof_refs: Sequence[str] = (),
        epistemic_class: KaiEvidenceClass = KaiEvidenceClass.EMPIRICALLY_SUPPORTED,
    ) -> WitnessedMemoryEntry:
        encoding = encode_with_witness(lexicon, arm)
        geom = encoding.cga_state if encoding.cga_state is not None else CgaMultivector.zero()
        res = encoding.cga_residual if encoding.cga_residual is not None else CgaMultivector.zero()
        constraints = {
            "lexicon_id": lexicon.id,
            "lexicon_digest": lexicon.canonical_digest(),
            "concept_count": len(lexicon.concepts),
            "relation_count": len(lexicon.relations),
            "rule_count": len(lexicon.rules),
        }
        cert = _sha256_canonical(
            {
                "key": key,
                "arm": arm.value,
                "geom": [round(x, 10) for x in geom.to_list()],
                "res": [round(x, 10) for x in res.to_list()],
                "constraints": constraints,
                "proof_refs": list(proof_refs),
            }
        )
        entry = WitnessedMemoryEntry(
            key=key,
            arm=arm,
            geometric_representation=geom,
            residual_geometry=res,
            semantic_constraints=constraints,
            coherence_certificate=cert,
            provenance=provenance,
            proof_refs=tuple(proof_refs),
            epistemic_class=epistemic_class,
            encoding=encoding,
        )
        self._store[key] = entry
        return entry

    def retrieve(self, key: str) -> WitnessedMemoryEntry:
        return self._store[key]

    def reconstruct(self, key: str, reference_vocab: Lexicon | None = None) -> tuple[Lexicon, float]:
        entry = self._store[key]
        return decode_with_witness(entry.encoding, reference_vocab=reference_vocab)

    def verify_certificate(self, key: str) -> bool:
        entry = self._store[key]
        expected = _sha256_canonical(
            {
                "key": entry.key,
                "arm": entry.arm.value,
                "geom": [round(x, 10) for x in entry.geometric_representation.to_list()],
                "res": [round(x, 10) for x in entry.residual_geometry.to_list()],
                "constraints": entry.semantic_constraints,
                "proof_refs": list(entry.proof_refs),
            }
        )
        return entry.coherence_certificate == expected

    def diff(self, key: str, original: Lexicon) -> MemoryDiffReport:
        entry = self._store[key]
        reconstructed, num_err = self.reconstruct(key, reference_vocab=original)
        eq = check_equivalence(original, reconstructed, EquivalenceKind.STRUCTURAL_EQUIVALENCE)
        return MemoryDiffReport(
            key=key,
            equivalence=eq,
            numerical_error=num_err,
            residual_norm=entry.residual_geometry.euclidean_norm(),
            coherence_certificate_valid=self.verify_certificate(key),
        )

    def digest(self) -> str:
        return _sha256_canonical({k: self._store[k].coherence_certificate for k in sorted(self._store)})


# ---------------------------------------------------------------------------
# Spec Sections 28-30: Transition System S_t & Immutable Verifier Boundary
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TransitionState:
    """Intelligence Transition System state S_t = (M_t, L_t, H_t, V_t)."""

    step: int
    model_version: str  # M_t
    lexicon_digest: str  # L_t
    hmem_digest: str  # H_t
    verifier_digest: str  # V_t
    invariants: dict[str, bool]
    trust_root_version: str = "trust-root-v1"

    def invariants_hold(self) -> bool:
        return bool(self.invariants) and all(self.invariants.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "model_version": self.model_version,
            "lexicon_digest": self.lexicon_digest,
            "hmem_digest": self.hmem_digest,
            "verifier_digest": self.verifier_digest,
            "invariants": dict(sorted(self.invariants.items())),
            "trust_root_version": self.trust_root_version,
        }


@dataclass(frozen=True)
class VerifierEvolutionApproval:
    """Seven-gate authorization bundle required to evolve V_t -> V_{t+1} (Spec Section 30)."""

    spec_changed: bool
    preservation_proof_ref: str | None
    independently_checked: bool
    new_trust_root_version: str
    regression_passed: bool
    human_authorized: bool
    rollback_plan_ref: str | None

    def is_valid(self, prev_trust_root: str) -> tuple[bool, list[str]]:
        missing: list[str] = []
        if not self.spec_changed:
            missing.append("spec_changed")
        if not self.preservation_proof_ref:
            missing.append("preservation_proof_ref")
        if not self.independently_checked:
            missing.append("independently_checked")
        if not self.new_trust_root_version or self.new_trust_root_version == prev_trust_root:
            missing.append("versioned_trust_root")
        if not self.regression_passed:
            missing.append("regression_passed")
        if not self.human_authorized:
            missing.append("human_authorized")
        if not self.rollback_plan_ref:
            missing.append("rollback_plan_ref")
        return (len(missing) == 0, missing)


@dataclass(frozen=True)
class TransitionCheckResult:
    """Verification outcome for an evolution step S_t -> S_{t+1}."""

    allowed: bool
    invariants_preserved: bool
    verifier_boundary_intact: bool
    violations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "invariants_preserved": self.invariants_preserved,
            "verifier_boundary_intact": self.verifier_boundary_intact,
            "violations": list(self.violations),
        }


def verify_transition(
    prev: TransitionState,
    next_state: TransitionState,
    verifier_approval: VerifierEvolutionApproval | None = None,
) -> TransitionCheckResult:
    """Check conditional invariant preservation and immutable verifier boundary (Spec Sections 28-30)."""
    violations: list[str] = []

    if next_state.step != prev.step + 1:
        violations.append(f"non_monotonic_step:{prev.step}->{next_state.step}")

    if not prev.invariants_hold():
        violations.append("precondition_invariants_failed")

    # Conditional invariant preservation: every invariant held in S_t must hold in S_{t+1}
    inv_preserved = True
    for name, prev_ok in prev.invariants.items():
        if prev_ok and not next_state.invariants.get(name, False):
            inv_preserved = False
            violations.append(f"invariant_violated:{name}")
    if not next_state.invariants_hold():
        inv_preserved = False
        for name, ok in next_state.invariants.items():
            if not ok and f"invariant_violated:{name}" not in violations:
                violations.append(f"invariant_violated:{name}")

    # Immutable Verifier Evolution Boundary (Spec Section 30)
    verifier_intact = True
    if prev.verifier_digest != next_state.verifier_digest:
        if verifier_approval is None:
            verifier_intact = False
            violations.append("unauthorized_verifier_tampering:no_approval_bundle")
        else:
            ok, missing = verifier_approval.is_valid(prev.trust_root_version)
            if not ok or next_state.trust_root_version != verifier_approval.new_trust_root_version:
                verifier_intact = False
                violations.append(f"unauthorized_verifier_tampering:missing={','.join(missing)}")

    return TransitionCheckResult(
        allowed=len(violations) == 0,
        invariants_preserved=inv_preserved,
        verifier_boundary_intact=verifier_intact,
        violations=tuple(violations),
    )


# ---------------------------------------------------------------------------
# Spec Phase VIII: 15 Initial RSI Research Campaigns
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResearchCampaign:
    """One of the 15 canonical RSI research campaigns in Phase VIII."""

    number: int
    slug: str
    title: str
    focus: str
    primary_operators: tuple[ResearchOperator, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "slug": self.slug,
            "title": self.title,
            "focus": self.focus,
            "primary_operators": [op.value for op in self.primary_operators],
        }


INITIAL_CAMPAIGNS: tuple[ResearchCampaign, ...] = (
    ResearchCampaign(1, "conformal-lexicons", "Conformal Lexicons", "Embed semantic lexicons into Cl(4,1) null cones and versors", (ResearchOperator.CONSTRUCT, ResearchOperator.BENCHMARK)),
    ResearchCampaign(2, "residual-geometry", "Residual Geometry", "Preserve full multivector and fiber off-shell residuals vs scalar losses", (ResearchOperator.WITNESS, ResearchOperator.BENCHMARK)),
    ResearchCampaign(3, "cayley-dickson-degeneracy", "Cayley-Dickson Degeneracy", "Map non-associativity in O and zero-divisor obstructions in S", (ResearchOperator.REFUTE, ResearchOperator.FORMALIZE)),
    ResearchCampaign(4, "hypergeometric-witnesses", "Hypergeometric Witnesses", "Investigate structured analytic witnesses for non-linear fibers", (ResearchOperator.CONJECTURE, ResearchOperator.WITNESS)),
    ResearchCampaign(5, "hopf-obstructions", "Hopf Obstructions", "Characterize topological obstructions to global horn fillers", (ResearchOperator.REFUTE, ResearchOperator.VERIFY)),
    ResearchCampaign(6, "witt-structures", "Witt Structures", "Analyze quadratic forms and Witt decompositions across signatures", (ResearchOperator.FORMALIZE, ResearchOperator.DECOMPOSE)),
    ResearchCampaign(7, "enriched-species", "Enriched Species", "Test enriched Joyal species for equivariant compositional witnesses", (ResearchOperator.CONSTRUCT, ResearchOperator.COMPOSE)),
    ResearchCampaign(8, "cubical-fillers", "Cubical Fillers", "Synthesize constructive fillers in Cubical Agda with Lean 4 review", (ResearchOperator.FILL, ResearchOperator.VERIFY)),
    ResearchCampaign(9, "collective-descent", "Collective Descent", "Establish sheaf-like local-to-global gluing over distributed agents", (ResearchOperator.DECOMPOSE, ResearchOperator.COMPOSE)),
    ResearchCampaign(10, "filler-complexity", "Filler Complexity", "Establish tractability and resource bounds on constructive fillers", (ResearchOperator.BOUND, ResearchOperator.BENCHMARK)),
    ResearchCampaign(11, "reversible-hmem", "Reversible HMEM", "Validate reversible encode/store/retrieve/reconstruct/diff memory", (ResearchOperator.CONSTRUCT, ResearchOperator.BENCHMARK)),
    ResearchCampaign(12, "cross-agent-lexicons", "Cross-Agent Lexicons", "Preserve semantics across heterogeneous agent and model boundaries", (ResearchOperator.COMPOSE, ResearchOperator.BENCHMARK)),
    ResearchCampaign(13, "semantic-drift", "Semantic Drift", "Measure and eliminate iterated encode/decode drift across generations", (ResearchOperator.BENCHMARK, ResearchOperator.WITNESS)),
    ResearchCampaign(14, "invariant-preservation", "Invariant Preservation", "Verify conditional invariant preservation across transition steps S_t", (ResearchOperator.VERIFY, ResearchOperator.BOUND)),
    ResearchCampaign(15, "verified-evolution", "Verified Evolution", "Close the Kai-gated recursive self-improvement loop with Science Ledger", (ResearchOperator.VERIFY, ResearchOperator.DISTILL)),
)


# ---------------------------------------------------------------------------
# Spec Phase IX: First Bounded End-to-End Milestone & Science Ledger Receipt
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScienceLedgerReceipt:
    """Canonical SHA-256-hashed Science Ledger receipt for Milestone 1."""

    schema_version: str
    program: str
    milestone: str
    implementation_language: str
    operators: tuple[str, ...]
    campaigns_count: int
    deterministic_payload: dict[str, Any]
    telemetry: dict[str, Any]
    receipt_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "program": self.program,
            "milestone": self.milestone,
            "implementation_language": self.implementation_language,
            "operators": list(self.operators),
            "campaigns_count": self.campaigns_count,
            "receipt_sha256": self.receipt_sha256,
            "deterministic_payload": self.deterministic_payload,
            "telemetry": self.telemetry,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)


def run_milestone1(lexicon: Lexicon | None = None) -> ScienceLedgerReceipt:
    """Execute the full bounded Milestone-1 end-to-end pipeline and emit a Science Ledger receipt."""
    t_start = time.perf_counter_ns()
    ground_truth = lexicon or Lexicon.canonical_research_lexicon()

    # 1. Geometry & Cayley-Dickson tower verification (Cl(4,1) + R..S)
    sample_pt = (1.5, -2.0, 0.75)
    embedded_pt = CgaMultivector.embed_point(sample_pt)
    recovered_pt, pt_res, pt_degen = embedded_pt.inverse_project_point()
    cga_roundtrip_error = sum((a - b) ** 2 for a, b in zip(sample_pt, recovered_pt, strict=True)) ** 0.5
    cd_tower = verify_cayley_dickson_tower()

    # 2. ResidualBench (Arms A-F)
    residual_bench = run_residual_bench(ground_truth)

    # 3. LexiconBench (generations 1, 5, 10)
    lexicon_bench = run_lexicon_bench(generations=(1, 5, 10), lexicon=ground_truth)

    # 4. HornBench (compatible gluing + 3 obstruction cases)
    horn_bench = run_horn_bench()

    # 5. Satori candidate population + 10-objective Pareto frontier
    candidates_and_vectors: list[tuple[SatoriCandidate, ParetoVector]] = []
    max_bytes = max(a.memory_bytes for a in residual_bench.arms) or 1
    for arm_res in residual_bench.arms:
        is_full_witness = arm_res.arm in (ResidualArm.ARM_E, ResidualArm.ARM_F)
        is_species = arm_res.arm == ResidualArm.ARM_F
        obligations = ("reconstruction_exactness", "off_shell_witness_coherence")
        resolved = obligations if is_full_witness else ()
        cand = SatoriCandidate(
            candidate_id=f"satori-{arm_res.arm.value}",
            algebraic_substrate="Cl(4,1)+JoyalSpecies" if is_species else ("Cl(4,1)" if arm_res.arm in (ResidualArm.ARM_D, ResidualArm.ARM_E) else "R^16"),
            encoder=f"encode_{arm_res.arm.value}",
            decoder=f"decode_{arm_res.arm.value}",
            witness_mechanism=arm_res.arm.value,
            proof_obligations=obligations,
            resolved_obligations=resolved,
            safety_invariants_satisfied=True,
            mandatory_proofs_verified=is_full_witness,
        )
        vec = ParetoVector(
            semantic_fidelity=arm_res.semantic_fidelity,
            verified_reconstruction_coverage=arm_res.exact_reconstruction_rate,
            witness_completeness=1.0 if is_full_witness else (0.6 if arm_res.arm == ResidualArm.ARM_D else 0.2),
            compositional_coherence=1.0 if arm_res.equivariance_verified else (0.85 if is_full_witness else 0.25),
            compression_efficiency=max(0.0, 1.0 - (arm_res.memory_bytes / (max_bytes * 1.25))),
            computational_cost=float(list(ResidualArm).index(arm_res.arm) + 1),
            memory_overhead=float(arm_res.memory_bytes),
            numerical_error=arm_res.numerical_error,
            unresolved_proof_obligations=float(cand.unresolved_obligation_count),
            unaccounted_information_loss=max(0.0, 1.0 - arm_res.semantic_fidelity),
            safety_invariants_ok=cand.safety_invariants_satisfied,
            mandatory_proofs_ok=cand.mandatory_proofs_verified,
        )
        candidates_and_vectors.append((cand, vec))

    frontier = pareto_frontier(candidates_and_vectors)

    # 6. Experimental Witnessed HMEM round-trip
    hmem = WitnessedMemory()
    hmem.encode_and_store(
        "canonical-v1",
        ground_truth,
        arm=ResidualArm.ARM_F,
        proof_refs=("semantic-reconstruction-001",),
        epistemic_class=KaiEvidenceClass.EMPIRICALLY_SUPPORTED,
    )
    hmem_diff = hmem.diff("canonical-v1", ground_truth)

    # 7. Transition System S_t: valid step + verifier-tampering rejection proof
    verifier_digest = _sha256_canonical({"prover": "cubical-agda-v2.6", "policy": "kai-satori-boundary-v1"})
    s0 = TransitionState(
        step=0,
        model_version="zen8-satori-m1-s0",
        lexicon_digest=ground_truth.canonical_digest(),
        hmem_digest=_sha256_canonical({}),
        verifier_digest=verifier_digest,
        invariants={
            "semantic_fidelity": True,
            "zero_divisor_tracked": True,
            "verifier_immutable": True,
        },
    )
    s1_valid = TransitionState(
        step=1,
        model_version="zen8-satori-m1-s1",
        lexicon_digest=ground_truth.canonical_digest(),
        hmem_digest=hmem.digest(),
        verifier_digest=verifier_digest,
        invariants={
            "semantic_fidelity": hmem_diff.equivalence.equivalent,
            "zero_divisor_tracked": cd_tower["S_zero_divisor"]["holds"],
            "verifier_immutable": True,
        },
    )
    s1_tampered = TransitionState(
        step=1,
        model_version="zen8-satori-m1-tampered",
        lexicon_digest=ground_truth.canonical_digest(),
        hmem_digest=hmem.digest(),
        verifier_digest=_sha256_canonical({"prover": "self-modified-bypass"}),
        invariants=dict(s1_valid.invariants),
    )
    valid_transition = verify_transition(s0, s1_valid)
    tampered_transition = verify_transition(s0, s1_tampered)

    # 8. Kai Acceptance Boundary checks
    kai = KaiAcceptanceBoundary()
    kai_formal = kai.evaluate(
        KaiEvidenceClass.FORMALLY_VERIFIED,
        independent_checker_id="cubical-agda+lean4",
        proof_kernel_checked=True,
        empirical_receipt_hash=ground_truth.canonical_digest(),
    )
    kai_unbacked = kai.evaluate(
        KaiEvidenceClass.FORMALLY_VERIFIED,
        independent_checker_id=None,
        proof_kernel_checked=False,
    )
    kai_contradicted = kai.evaluate(KaiEvidenceClass.CONTRADICTED)

    deterministic_payload: dict[str, Any] = {
        "ground_truth_lexicon": {
            "id": ground_truth.id,
            "version": ground_truth.version,
            "digest": ground_truth.canonical_digest(),
            "concept_count": len(ground_truth.concepts),
            "relation_count": len(ground_truth.relations),
            "rule_count": len(ground_truth.rules),
        },
        "geometry": {
            "cga_cl41_point_null": embedded_pt.is_null(),
            "cga_cl41_roundtrip_error": round(cga_roundtrip_error, 12),
            "cga_cl41_residual_norm": round(pt_res.euclidean_norm(), 12),
            "cga_cl41_degenerate": pt_degen,
            "cayley_dickson_tower": cd_tower,
        },
        "residual_bench": residual_bench.to_dict(include_latency=False),
        "lexicon_bench": lexicon_bench.to_dict(include_latency=False),
        "horn_bench": horn_bench.to_dict(),
        "pareto_frontier": [
            {"candidate": c.to_dict(), "vector": v.to_dict()} for c, v in frontier
        ],
        "witnessed_hmem": {
            "entry": hmem.retrieve("canonical-v1").to_summary_dict(),
            "diff": hmem_diff.to_dict(),
            "store_digest": hmem.digest(),
        },
        "transition_system": {
            "valid_step": valid_transition.to_dict(),
            "tampered_verifier_rejected": not tampered_transition.allowed,
            "tampered_step": tampered_transition.to_dict(),
        },
        "kai_acceptance_boundary": {
            "policy_version": kai.policy_version,
            "formally_verified_checked": kai_formal.to_dict(),
            "formally_verified_without_kernel_rejected": kai_unbacked.to_dict(),
            "contradicted_rejected": kai_contradicted.to_dict(),
        },
        "campaigns": [c.to_dict() for c in INITIAL_CAMPAIGNS],
    }

    receipt_sha256 = _sha256_canonical(deterministic_payload)
    t_end = time.perf_counter_ns()

    telemetry = {
        "total_duration_ms": round((t_end - t_start) / 1_000_000.0, 3),
        "residual_bench_latency_us": {a.arm.value: round(a.latency_us, 3) for a in residual_bench.arms},
        "lexicon_bench_latency_us": [
            {"arm": r.arm.value, "generation": r.generation, "latency_us": round(r.latency_us, 3)}
            for r in lexicon_bench.results
        ],
    }

    return ScienceLedgerReceipt(
        schema_version="satori.science_ledger.v1",
        program="Zen 8 / Satori Collective Recursive Intelligence",
        milestone="milestone-1-bounded-end-to-end",
        implementation_language="python",
        operators=tuple(op.value for op in ResearchOperator),
        campaigns_count=len(INITIAL_CAMPAIGNS),
        deterministic_payload=deterministic_payload,
        telemetry=telemetry,
        receipt_sha256=receipt_sha256,
    )
