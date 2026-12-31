"""Comprehensive test suite for `hanzoai.satori` (Zen 8 / Satori Research SDK)."""

from __future__ import annotations

import json
import math

import pytest

import hanzoai
from hanzoai.satori import (
    ALGEBRA_CATALOG,
    INITIAL_CAMPAIGNS,
    Concept,
    Lexicon,
    HornSuite,
    OpenCover,
    HornStatus,
    ResidualArm,
    ParetoVector,
    CayleyDickson,
    CgaMultivector,
    PartialWitness,
    EquivalenceKind,
    ObstructionKind,
    SatoriCandidate,
    TransitionState,
    WitnessedMemory,
    KaiEvidenceClass,
    ResearchOperator,
    SemanticMorphism,
    SemanticRelation,
    CompositionalRule,
    KaiAcceptanceBoundary,
    CollectiveHornRegistry,
    VerifierEvolutionApproval,
    run_horn_bench,
    run_milestone1,
    pareto_frontier,
    check_equivalence,
    run_lexicon_bench,
    verify_transition,
    run_residual_bench,
    decode_with_witness,
    encode_with_witness,
    verify_cayley_dickson_tower,
    assemble_federated_witnesses,
    verify_sedenion_zero_divisor,
    verify_octonion_non_associativity,
    verify_quaternion_non_commutativity,
)

# ---------------------------------------------------------------------------
# Module 1: Semantic Universe (L)
# ---------------------------------------------------------------------------


def test_top_level_lazy_import_and_lexicon_roundtrip() -> None:
    assert hanzoai.satori.Lexicon is Lexicon
    lex = Lexicon.canonical_research_lexicon()
    assert len(lex.concepts) == 8
    assert len(lex.relations) == 8
    assert len(lex.rules) == 3

    rebuilt = Lexicon.from_dict(lex.to_dict())
    assert rebuilt.canonical_digest() == lex.canonical_digest()

    for kind in EquivalenceKind:
        rep = check_equivalence(lex, rebuilt, kind=kind)
        assert rep.equivalent is True
        assert rep.fidelity_score == pytest.approx(1.0)


def test_semantic_morphism_identity_composition_and_equivalence_kinds() -> None:
    lex = Lexicon.canonical_research_lexicon()
    ident = SemanticMorphism.identity(lex)
    assert ident.is_bijective_on(lex)
    applied_id = ident.apply(lex)
    rep_struct = check_equivalence(lex, applied_id, EquivalenceKind.STRUCTURAL_EQUIVALENCE)
    assert rep_struct.equivalent is True

    m1 = SemanticMorphism(
        name="rename_stage1",
        source_id=lex.id,
        target_id="lex-mid",
        concept_map={cid: f"m1_{cid}" for cid in lex.concepts},
    )
    m2 = SemanticMorphism(
        name="rename_stage2",
        source_id="lex-mid",
        target_id="lex-final",
        concept_map={f"m1_{cid}": f"m2_{cid}" for cid in lex.concepts},
    )
    composed = m1.compose(m2)
    via_seq = m2.apply(m1.apply(lex))
    via_comp = composed.apply(lex)
    assert check_equivalence(via_seq, via_comp, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent

    # Mutate one attribute: syntactic & structural fail, observational still passes
    mutated_concepts = dict(lex.concepts)
    c0 = mutated_concepts["cga_point"]
    mutated_concepts["cga_point"] = Concept(
        id=c0.id,
        label=c0.label,
        definition="altered definition",
        domain=c0.domain,
        attributes=dict(c0.attributes),
        tags=c0.tags,
    )
    mutated = Lexicon(
        id=lex.id,
        version=lex.version,
        concepts=mutated_concepts,
        relations=lex.relations,
        rules=lex.rules,
        contexts=lex.contexts,
    )
    assert not check_equivalence(lex, mutated, EquivalenceKind.SYNTACTIC_EQUALITY).equivalent
    assert not check_equivalence(lex, mutated, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent
    assert check_equivalence(lex, mutated, EquivalenceKind.OBSERVATIONAL_EQUIVALENCE).equivalent
    assert check_equivalence(
        lex, mutated, EquivalenceKind.PROPERTY_PRESERVATION, required_properties=("concepts", "relations", "rules")
    ).equivalent
    assert not check_equivalence(
        lex, mutated, EquivalenceKind.PROPERTY_PRESERVATION, required_properties=("attributes",)
    ).equivalent


# ---------------------------------------------------------------------------
# Module 2: Target Geometric Universe (Cl(4,1) + Cayley-Dickson Tower)
# ---------------------------------------------------------------------------


def test_cga_cl41_metric_null_basis_and_identities() -> None:
    # Metric signature (+, +, +, +, -)
    assert (CgaMultivector.e1() * CgaMultivector.e1()).approx_eq(CgaMultivector.scalar(1.0))
    assert (CgaMultivector.e2() * CgaMultivector.e2()).approx_eq(CgaMultivector.scalar(1.0))
    assert (CgaMultivector.e3() * CgaMultivector.e3()).approx_eq(CgaMultivector.scalar(1.0))
    assert (CgaMultivector.e_plus() * CgaMultivector.e_plus()).approx_eq(CgaMultivector.scalar(1.0))
    assert (CgaMultivector.e_minus() * CgaMultivector.e_minus()).approx_eq(CgaMultivector.scalar(-1.0))

    # Null basis e_0, e_inf
    e0 = CgaMultivector.e0()
    e_inf = CgaMultivector.e_inf()
    assert (e0 * e0).euclidean_norm() == pytest.approx(0.0, abs=1e-12)
    assert (e_inf * e_inf).euclidean_norm() == pytest.approx(0.0, abs=1e-12)
    assert (e0 | e_inf).scalar_part() == pytest.approx(-1.0, abs=1e-12)

    # Geometric product associativity & reversion identity on dense multivectors
    a = CgaMultivector([math.sin(i + 1.0) for i in range(32)])
    b = CgaMultivector([math.cos(2 * i + 0.5) for i in range(32)])
    c = CgaMultivector([((i % 7) - 3) * 0.25 for i in range(32)])
    assert ((a * b) * c).approx_eq(a * (b * c), tol=1e-9)
    assert (a * b).reverse().approx_eq(b.reverse() * a.reverse(), tol=1e-9)

    # Grade projections 0..5 partition any multivector exactly
    summed = CgaMultivector.zero()
    for g in range(6):
        summed = summed + a.grade_projection(g)
    assert summed.approx_eq(a, tol=1e-12)

    # Vector product decomposes into inner + outer: u*v = (u|v) + (u^v)
    u = CgaMultivector.e1(1.5) + CgaMultivector.e2(-0.5) + CgaMultivector.e_minus(0.75)
    v = CgaMultivector.e1(-0.25) + CgaMultivector.e3(2.0) + CgaMultivector.e_plus(1.25)
    assert (u * v).approx_eq((u | v) + (u ^ v), tol=1e-12)


def test_cga_point_embedding_distance_versor_and_off_shell_residual() -> None:
    p = (1.25, -2.5, 3.0)
    q = (-0.75, 1.5, -1.0)
    P = CgaMultivector.embed_point(p)
    Q = CgaMultivector.embed_point(q)

    assert P.is_null(tol=1e-12)
    assert Q.is_null(tol=1e-12)
    dist_sq = sum((a - b) ** 2 for a, b in zip(p, q, strict=True))
    assert (P | Q).scalar_part() == pytest.approx(-0.5 * dist_sq, abs=1e-10)

    # Translation versor T(t) moves P(p) -> P(p + t)
    delta = (2.0, -1.0, 0.5)
    T = CgaMultivector.translator(delta)
    P_moved = P.apply_versor(T)
    expected = CgaMultivector.embed_point((p[0] + delta[0], p[1] + delta[1], p[2] + delta[2]))
    assert P_moved.approx_eq(expected, tol=1e-10)

    # Exact inverse projection on-shell has zero residual
    rec_p, res_p, is_degen = P.inverse_project_point()
    assert not is_degen
    assert rec_p == pytest.approx(p, abs=1e-12)
    assert res_p.euclidean_norm() == pytest.approx(0.0, abs=1e-12)

    # Off-shell multivector preserves full residual: M == P(pi(M)) + R
    bivector_noise = (CgaMultivector.e1() ^ CgaMultivector.e2()).scale(0.4)
    trivector_noise = ((CgaMultivector.e1() ^ CgaMultivector.e2()) ^ CgaMultivector.e3()).scale(-0.3)
    off_shell = P + bivector_noise + trivector_noise + CgaMultivector.scalar(0.7)
    rec_off, off_res, is_degen_off = off_shell.inverse_project_point()
    assert not is_degen_off
    assert rec_off == pytest.approx(p, abs=1e-12)
    assert (CgaMultivector.embed_point(rec_off) + off_res).approx_eq(off_shell, tol=1e-12)
    assert off_res.euclidean_norm() > 0.5

    # Degenerate zero-weight multivector (e.g., pure e_inf) flags degeneracy
    _, deg_res, deg_flag = CgaMultivector.e_inf().inverse_project_point()
    assert deg_flag is True
    assert deg_res.approx_eq(CgaMultivector.e_inf())


def test_cayley_dickson_tower_and_sedenion_zero_divisor() -> None:
    # Quaternion non-commutativity
    h_wit = verify_quaternion_non_commutativity()
    assert h_wit.holds is True
    assert h_wit.algebra == "H"
    assert h_wit.witness_norm == pytest.approx(2.0)

    # Quaternion multiplicative norm
    q1 = CayleyDickson([1.0, 2.0, -1.0, 0.5])
    q2 = CayleyDickson([-0.5, 1.5, 2.0, -1.0])
    assert (q1 * q2).norm() == pytest.approx(q1.norm() * q2.norm(), abs=1e-10)
    assert (q1 * q1.inverse()).approx_eq(CayleyDickson.basis(4, 0), tol=1e-10)

    # Octonion non-associativity + alternativity + multiplicative norm
    o_wit = verify_octonion_non_associativity()
    assert o_wit.holds is True
    assert o_wit.algebra == "O"
    assert o_wit.witness_norm == pytest.approx(2.0)
    o1 = CayleyDickson([1.0, -0.5, 0.25, 0.75, -1.0, 0.5, 0.125, -0.25])
    o2 = CayleyDickson([0.5, 1.0, -0.75, 0.25, 0.5, -0.25, 1.0, 0.125])
    assert (o1 * o2).norm() == pytest.approx(o1.norm() * o2.norm(), abs=1e-10)

    # Sedenion explicit zero-divisor obstruction: a*b = 0 with ||a||, ||b|| > 0
    s_wit = verify_sedenion_zero_divisor()
    assert s_wit.holds is True
    assert s_wit.algebra == "S"
    assert s_wit.dimension == 16
    a = CayleyDickson(s_wit.inputs["a"])
    b = CayleyDickson(s_wit.inputs["b"])
    assert a.norm() > 1.0
    assert b.norm() > 1.0
    assert (a * b).norm() == pytest.approx(0.0, abs=1e-12)
    assert s_wit.witness_norm == pytest.approx(0.0, abs=1e-12)

    tower = verify_cayley_dickson_tower()
    assert tower["all_verified"] is True
    assert {"Cl(4,1)", "R", "C", "H", "O", "S"}.issubset(set(ALGEBRA_CATALOG.keys()))


# ---------------------------------------------------------------------------
# Module 3: Witness-Augmented Encoding, ResidualBench A-F & LexiconBench
# ---------------------------------------------------------------------------


def test_residual_bench_monotonic_and_species_equivariance() -> None:
    report = run_residual_bench()
    assert len(report.arms) == 6
    assert report.monotonic_fidelity is True

    arm_a = report.by_arm(ResidualArm.ARM_A)
    arm_b = report.by_arm(ResidualArm.ARM_B)
    arm_c = report.by_arm(ResidualArm.ARM_C)
    arm_d = report.by_arm(ResidualArm.ARM_D)
    arm_e = report.by_arm(ResidualArm.ARM_E)
    arm_f = report.by_arm(ResidualArm.ARM_F)

    assert arm_a.exact_reconstruction is False
    assert arm_a.semantic_fidelity < arm_d.semantic_fidelity < arm_e.semantic_fidelity
    assert arm_b.semantic_fidelity >= arm_a.semantic_fidelity
    assert arm_c.semantic_fidelity >= arm_b.semantic_fidelity
    assert arm_e.exact_reconstruction is True
    assert arm_f.exact_reconstruction is True
    assert arm_e.numerical_error <= 1e-12
    assert arm_f.numerical_error <= 1e-12
    assert arm_f.equivariance_verified is True
    assert arm_a.memory_bytes < arm_e.memory_bytes <= arm_f.memory_bytes

    # Adversarial red-team test: mutating E(x) (cga_state / embedding) MUST corrupt
    # reconstructed Lexicon in Arms D, E, and F (no verbatim bypass in W(x)).
    from dataclasses import replace

    lex = Lexicon.canonical_research_lexicon()
    for arm in (ResidualArm.ARM_D, ResidualArm.ARM_E, ResidualArm.ARM_F):
        enc = encode_with_witness(lex, arm)
        dec_ok, err_ok = decode_with_witness(enc)
        assert err_ok <= 1e-12
        corrupted = replace(enc, cga_state=CgaMultivector.zero(), embedding=(0.0,) * len(enc.embedding))
        dec_bad, err_bad = decode_with_witness(corrupted)
        assert err_bad > 0.5
        assert dec_ok.canonical_digest() != dec_bad.canonical_digest()
        if arm in (ResidualArm.ARM_E, ResidualArm.ARM_F):
            assert check_equivalence(lex, dec_ok, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent is True
            assert check_equivalence(lex, dec_bad, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent is False


def test_lexicon_bench_drift_across_generations() -> None:
    lex_bench = run_lexicon_bench(generations=(1, 5, 10))
    assert lex_bench.generations == (1, 5, 10)
    assert ResidualArm.ARM_E.value in lex_bench.zero_drift_arms
    assert ResidualArm.ARM_F.value in lex_bench.zero_drift_arms
    assert ResidualArm.ARM_A.value not in lex_bench.zero_drift_arms

    gen10 = {r.arm: r for r in lex_bench.results if r.generation == 10}
    assert gen10[ResidualArm.ARM_A].drift > 0.5
    assert gen10[ResidualArm.ARM_E].drift == pytest.approx(0.0, abs=1e-12)
    assert gen10[ResidualArm.ARM_F].drift == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------
# Module 4: Collective Horn Registry, Sheaf Descent & HornBench
# ---------------------------------------------------------------------------


def test_horn_registry_sheaf_descent_and_obstructions() -> None:
    assert len(ObstructionKind) == 8
    assert len(HornSuite) == 8

    reg = CollectiveHornRegistry.canonical_registry()
    h1 = reg.get("semantic-reconstruction-001")
    assert h1.preserve_full_residuals is True
    assert h1.primary_prover == "cubical-agda"

    bench = run_horn_bench()
    assert bench.filler_pass_rate == pytest.approx(1.0)
    assert bench.obstruction_detection_rate == pytest.approx(1.0)
    assert bench.overall_pass_rate == pytest.approx(1.0)

    # Verify triple-overlap compatible descent
    cover3 = OpenCover(
        cover_id="triple-cover",
        target_keys=frozenset({"a", "b", "c", "shared"}),
        patches={
            "U1": frozenset({"a", "shared"}),
            "U2": frozenset({"b", "shared"}),
            "U3": frozenset({"c", "shared"}),
        },
    )
    ok = assemble_federated_witnesses(
        cover3,
        [
            PartialWitness("w1", "U1", "a1", {"a": 1, "shared": "ok"}),
            PartialWitness("w2", "U2", "a2", {"b": 2, "shared": "ok"}),
            PartialWitness("w3", "U3", "a3", {"c": 3, "shared": "ok"}),
        ],
        horn_id="triple-test",
    )
    assert ok.glued is True
    assert ok.filler is not None
    assert ok.filler.global_assignments == {"a": 1, "b": 2, "c": 3, "shared": "ok"}
    assert ok.cocycle_checks == 4  # 3 pairwise + 1 triple


# ---------------------------------------------------------------------------
# Module 5: Harness, Pareto, Witnessed HMEM, Transitions, Kai & Science Ledger
# ---------------------------------------------------------------------------


def test_operators_campaigns_and_hard_constraint_pareto() -> None:
    assert len(ResearchOperator) == 12
    assert len(INITIAL_CAMPAIGNS) == 15
    assert [c.number for c in INITIAL_CAMPAIGNS] == list(range(1, 16))

    c_unsafe = SatoriCandidate("unsafe", "R^16", "e", "d", "none", ("p1",), (), False, False)
    v_unsafe = ParetoVector(
        semantic_fidelity=1.0,
        verified_reconstruction_coverage=1.0,
        witness_completeness=1.0,
        compositional_coherence=1.0,
        compression_efficiency=1.0,
        computational_cost=0.1,
        memory_overhead=1.0,
        numerical_error=0.0,
        unresolved_proof_obligations=0.0,
        unaccounted_information_loss=0.0,
        safety_invariants_ok=False,
        mandatory_proofs_ok=False,
    )
    c_safe = SatoriCandidate("safe", "Cl(4,1)", "e", "d", "arm_e", ("p1",), ("p1",), True, True)
    v_safe = ParetoVector(
        semantic_fidelity=0.95,
        verified_reconstruction_coverage=0.95,
        witness_completeness=0.9,
        compositional_coherence=0.9,
        compression_efficiency=0.5,
        computational_cost=5.0,
        memory_overhead=500.0,
        numerical_error=1e-12,
        unresolved_proof_obligations=0.0,
        unaccounted_information_loss=0.05,
        safety_invariants_ok=True,
        mandatory_proofs_ok=True,
    )
    # Feasible ALWAYS dominates infeasible regardless of objective scores
    assert v_safe.dominates(v_unsafe) is True
    assert v_unsafe.dominates(v_safe) is False
    frontier = pareto_frontier([(c_unsafe, v_unsafe), (c_safe, v_safe)])
    assert [c.candidate_id for c, _ in frontier] == ["safe"]


def test_witnessed_hmem_transition_boundary_and_kai() -> None:
    lex = Lexicon.canonical_research_lexicon()
    hmem = WitnessedMemory()
    entry = hmem.encode_and_store("k1", lex, arm=ResidualArm.ARM_F, proof_refs=("semantic-reconstruction-001",))
    assert hmem.retrieve("k1") is entry
    diff = hmem.diff("k1", lex)
    assert diff.equivalence.equivalent is True
    assert diff.coherence_certificate_valid is True
    assert diff.numerical_error <= 1e-12

    # Transition system & immutable verifier boundary
    s0 = TransitionState(0, "m0", lex.canonical_digest(), "h0", "v_root_1", {"inv_a": True, "inv_b": True}, "tr-v1")
    s1_ok = TransitionState(1, "m1", lex.canonical_digest(), hmem.digest(), "v_root_1", {"inv_a": True, "inv_b": True}, "tr-v1")
    assert verify_transition(s0, s1_ok).allowed is True

    # Invariant regression rejected
    s1_bad_inv = TransitionState(1, "m1", lex.canonical_digest(), hmem.digest(), "v_root_1", {"inv_a": True, "inv_b": False}, "tr-v1")
    res_inv = verify_transition(s0, s1_bad_inv)
    assert res_inv.allowed is False
    assert res_inv.invariants_preserved is False

    # Unauthorized verifier tampering rejected
    s1_tampered = TransitionState(1, "m1", lex.canonical_digest(), hmem.digest(), "v_root_HACKED", {"inv_a": True, "inv_b": True}, "tr-v1")
    res_tamper = verify_transition(s0, s1_tampered)
    assert res_tamper.allowed is False
    assert res_tamper.verifier_boundary_intact is False

    # Properly authorized 7-gate verifier evolution accepted
    s1_evolved = TransitionState(1, "m1", lex.canonical_digest(), hmem.digest(), "v_root_2", {"inv_a": True, "inv_b": True}, "tr-v2")
    approval = VerifierEvolutionApproval(
        spec_changed=True,
        preservation_proof_ref="proofs/safety/transitions/v1_to_v2.agda",
        independently_checked=True,
        new_trust_root_version="tr-v2",
        regression_passed=True,
        human_authorized=True,
        rollback_plan_ref="rollback/tr-v1-snapshot",
    )
    assert verify_transition(s0, s1_evolved, verifier_approval=approval).allowed is True

    # Kai acceptance boundary (all 6 classes)
    assert len(KaiEvidenceClass) == 6
    kai = KaiAcceptanceBoundary()
    assert kai.evaluate(KaiEvidenceClass.FORMALLY_VERIFIED, independent_checker_id="agda", proof_kernel_checked=True).accepted
    assert not kai.evaluate(KaiEvidenceClass.FORMALLY_VERIFIED, independent_checker_id=None, proof_kernel_checked=False).accepted
    assert not kai.evaluate(KaiEvidenceClass.CONTRADICTED).accepted
    assert not kai.evaluate(KaiEvidenceClass.UNVERIFIED).accepted
    assert not kai.evaluate(KaiEvidenceClass.OUTSIDE_FORMAL_MODEL).accepted
    assert not kai.evaluate(KaiEvidenceClass.REQUIRING_HUMAN_REVIEW, human_signoff=False).accepted
    assert kai.evaluate(KaiEvidenceClass.REQUIRING_HUMAN_REVIEW, human_signoff=True).accepted


def test_milestone1_science_ledger_receipt_determinism() -> None:
    r1 = run_milestone1()
    r2 = run_milestone1()

    assert len(r1.receipt_sha256) == 64
    assert r1.receipt_sha256 == r2.receipt_sha256
    assert r1.campaigns_count == 15
    assert len(r1.operators) == 12

    parsed = json.loads(r1.to_json())
    assert parsed["receipt_sha256"] == r1.receipt_sha256
    assert parsed["deterministic_payload"]["geometry"]["cayley_dickson_tower"]["all_verified"] is True
    assert parsed["deterministic_payload"]["residual_bench"]["monotonic_fidelity"] is True
    assert parsed["deterministic_payload"]["horn_bench"]["overall_pass_rate"] == pytest.approx(1.0)
    assert parsed["deterministic_payload"]["transition_system"]["valid_step"]["allowed"] is True
    assert parsed["deterministic_payload"]["transition_system"]["tampered_verifier_rejected"] is True
