"""Comprehensive Phase-2 test suite for `hanzoai.satori`.

Covers:
1. Categorical Pushout Knowledge Editing (L_1 |_|_L_0 L_2), universal property,
   non-trivial renaming spans, and INCOMPATIBLE_SEMANTIC_CONSTRAINTS obstructions
2. Exact F_2 Simplicial Homology (Betti numbers beta_0, beta_1 over d_1, d_2)
   and Open 2-Horn (Lambda_1^2) Knowledge Discovery
3. Campaign 05 Hopf/Mobius Z_2-twisted cocycle obstruction & Campaign 06 Cl(4,1)
   split-signature Witt isotropic null-cone diagnostics
4. Heterogeneous Federated Network Protocol Co-Evolution (v1 -> v2 -> v3) via
   witness-preserving natural transformations + RED-team adversarial E(x)-coupling
5. Closed-Loop 20-Generation EvolutionBench & deterministic SHA-256 Science Ledger receipt
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from hanzoai.satori import (
    Concept,
    Lexicon,
    ResidualArm,
    CgaMultivector,
    EquivalenceKind,
    ObstructionKind,
    SemanticMorphism,
    SemanticRelation,
    SubstrateVersion,
    NaturalTransformation,
    pushout_edit,
    decode_versioned,
    encode_versioned,
    check_equivalence,
    discover_open_horns,
    run_evolution_bench,
    compute_betti_numbers,
    verify_witt_null_cone,
    evolve_and_interoperate,
    verify_twisted_cocycle_obstruction,
)

# ---------------------------------------------------------------------------
# 1. Categorical Pushout Knowledge Editing (L_1 |_|_L_0 L_2)
# ---------------------------------------------------------------------------


def _make_simple_lexicon(
    lex_id: str,
    concept_ids: list[str],
    edges: list[tuple[str, str, str]],
) -> Lexicon:
    concepts = {
        cid: Concept(id=cid, label=cid.upper(), definition=f"Def of {cid}", domain="test")
        for cid in concept_ids
    }
    rels = tuple(SemanticRelation(source=u, relation=r, target=v, weight=1.0) for u, r, v in edges)
    return Lexicon(id=lex_id, version="1.0.0", concepts=concepts, relations=rels)


def test_pushout_edit_compatible_amalgamation_and_universal_property() -> None:
    base = Lexicon.canonical_research_lexicon()

    # Left adds a new concept + edits attributes on `cga_point`
    left_concepts = dict(base.concepts)
    c0 = left_concepts["cga_point"]
    left_concepts["cga_point"] = Concept(
        id=c0.id,
        label=c0.label,
        definition=c0.definition,
        domain=c0.domain,
        attributes={**c0.attributes, "witt_verified": True},
        tags=c0.tags + ("witt",),
        provenance="left-agent",
        uncertainty=c0.uncertainty,
    )
    left_concepts["witt_plane"] = Concept(
        id="witt_plane",
        label="Hyperbolic Witt Plane",
        definition="Split-signature plane H = span{e_0, e_inf}",
        domain="geometry",
        attributes={"witt_index": 1},
    )
    left = Lexicon(
        id="left-edit",
        version="1.0.1",
        concepts=left_concepts,
        relations=base.relations
        + (SemanticRelation(source="cga_point", relation="lives_on", target="witt_plane", weight=1.0),),
        rules=base.rules,
        contexts=base.contexts,
    )

    # Right adds a different concept + edits a disjoint attribute on `cga_point`
    right_concepts = dict(base.concepts)
    right_concepts["cga_point"] = Concept(
        id=c0.id,
        label=c0.label,
        definition=c0.definition,
        domain=c0.domain,
        attributes={**c0.attributes, "conformal_radius": 1.0},
        tags=c0.tags + ("conformal-sphere",),
        provenance="right-agent",
        uncertainty=c0.uncertainty,
    )
    right_concepts["mobius_bundle"] = Concept(
        id="mobius_bundle",
        label="Mobius Z2 Bundle",
        definition="Twisted real line bundle over S^1",
        domain="homotopy",
        attributes={"holonomy": -1},
    )
    right = Lexicon(
        id="right-edit",
        version="1.0.1",
        concepts=right_concepts,
        relations=base.relations
        + (SemanticRelation(source="mobius_bundle", relation="obstructs", target="horn_filler", weight=1.0),),
        rules=base.rules,
        contexts=base.contexts,
    )

    res = pushout_edit(base, left, right, amalgamated_id="amalgamated-v1")
    assert res.succeeded is True
    assert res.obstruction is None
    assert res.commutativity_verified is True
    assert res.universal_property_verified is True
    assert res.amalgamated is not None
    assert res.coprojection_left is not None
    assert res.coprojection_right is not None

    merged = res.amalgamated
    assert "witt_plane" in merged.concepts
    assert "mobius_bundle" in merged.concepts
    assert merged.concepts["cga_point"].attributes["witt_verified"] is True
    assert merged.concepts["cga_point"].attributes["conformal_radius"] == 1.0
    assert "witt" in merged.concepts["cga_point"].tags
    assert "conformal-sphere" in merged.concepts["cga_point"].tags
    assert "witt_plane" in res.added_concepts_left
    assert "mobius_bundle" in res.added_concepts_right
    assert "cga_point" in res.edited_concepts

    # Explicit universal-property mediating morphism test for an external cocone Z
    h_left = SemanticMorphism(
        name="h_left_to_Z",
        source_id=left.id,
        target_id="Z_target",
        concept_map={cid: f"z_{cid}" for cid in left.concepts},
    )
    h_right = SemanticMorphism(
        name="h_right_to_Z",
        source_id=right.id,
        target_id="Z_target",
        concept_map={cid: f"z_{cid}" for cid in right.concepts},
    )
    u = res.mediating_morphism(h_left, h_right, left_lexicon=left, right_lexicon=right)
    assert u.source_id == merged.id
    assert u.target_id == "Z_target"
    assert u.concept_map["witt_plane"] == "z_witt_plane"
    assert u.concept_map["mobius_bundle"] == "z_mobius_bundle"


def test_pushout_edit_renaming_span_and_conflict_obstruction() -> None:
    base = _make_simple_lexicon("L0", ["a", "b"], [("a", "rel", "b")])
    left = _make_simple_lexicon("L1", ["a_L", "b_L", "c_L"], [("a_L", "rel", "b_L"), ("b_L", "to", "c_L")])
    right = _make_simple_lexicon("L2", ["a_R", "b_R", "d_R"], [("a_R", "rel", "b_R"), ("a_R", "to", "d_R")])

    # Align concept definitions so renaming span is semantically consistent
    left = Lexicon(
        id="L1",
        version="1.0.0",
        concepts={
            "a_L": replace(base.concepts["a"], id="a_L"),
            "b_L": replace(base.concepts["b"], id="b_L"),
            "c_L": left.concepts["c_L"],
        },
        relations=left.relations,
    )
    right = Lexicon(
        id="L2",
        version="1.0.0",
        concepts={
            "a_R": replace(base.concepts["a"], id="a_R"),
            "b_R": replace(base.concepts["b"], id="b_R"),
            "d_R": right.concepts["d_R"],
        },
        relations=right.relations,
    )
    f = SemanticMorphism("f", "L0", "L1", {"a": "a_L", "b": "b_L"})
    g = SemanticMorphism("g", "L0", "L2", {"a": "a_R", "b": "b_R"})

    res = pushout_edit(base, left, right, left_morphism=f, right_morphism=g)
    assert res.succeeded is True
    assert res.commutativity_verified is True
    assert res.universal_property_verified is True
    assert res.amalgamated is not None
    assert set(res.amalgamated.concepts.keys()) == {"a", "b", "c_L", "d_R"}
    assert res.coprojection_left is not None and res.coprojection_right is not None
    assert f.compose(res.coprojection_left).concept_map["a"] == g.compose(res.coprojection_right).concept_map["a"]

    # Conflicting concurrent definition edit -> ObstructionWitness(INCOMPATIBLE_SEMANTIC_CONSTRAINTS)
    left_bad = Lexicon(
        id="L1_conflict",
        version="1.0.0",
        concepts={"a": replace(base.concepts["a"], definition="Version Alpha"), "b": base.concepts["b"]},
        relations=base.relations,
    )
    right_bad = Lexicon(
        id="L2_conflict",
        version="1.0.0",
        concepts={"a": replace(base.concepts["a"], definition="Version Beta"), "b": base.concepts["b"]},
        relations=base.relations,
    )
    obstructed = pushout_edit(base, left_bad, right_bad, horn_id="conflict-test")
    assert obstructed.succeeded is False
    assert obstructed.amalgamated is None
    assert obstructed.obstruction is not None
    assert obstructed.obstruction.kind == ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS
    assert "a" in obstructed.obstruction.overlap_keys
    assert len(obstructed.obstruction.digest) == 64


# ---------------------------------------------------------------------------
# 2. Exact F_2 Simplicial Homology (Betti Numbers) & Open 2-Horn Discovery
# ---------------------------------------------------------------------------


def test_betti_numbers_exact_f2_across_topologies() -> None:
    # 1. Canonical research lexicon: 8 vertices, 8 edges, 0 triangles -> 1 component, 1 5-cycle
    canonical = Lexicon.canonical_research_lexicon()
    b_can = compute_betti_numbers(canonical)
    assert b_can.chain_complex_valid is True
    assert b_can.vertices == 8
    assert b_can.edges == 8
    assert b_can.triangles == 0
    assert b_can.beta_0 == 1
    assert b_can.beta_1 == 1

    # 2. Filled triangle (3-clique): 2-simplex kills the 1-cycle -> beta_0=1, beta_1=0
    tri = _make_simple_lexicon("tri", ["a", "b", "c"], [("a", "r", "b"), ("b", "r", "c"), ("a", "r", "c")])
    b_tri = compute_betti_numbers(tri)
    assert b_tri.chain_complex_valid is True
    assert b_tri.triangles == 1
    assert b_tri.beta_0 == 1
    assert b_tri.beta_1 == 0

    # 3. Chordless 4-cycle: beta_0=1, beta_1=1
    sq = _make_simple_lexicon(
        "sq", ["a", "b", "c", "d"], [("a", "r", "b"), ("b", "r", "c"), ("c", "r", "d"), ("d", "r", "a")]
    )
    b_sq = compute_betti_numbers(sq)
    assert b_sq.chain_complex_valid is True
    assert b_sq.beta_0 == 1
    assert b_sq.beta_1 == 1

    # 4. Two disjoint 4-cycles + 1 isolated vertex: beta_0=3, beta_1=2
    disjoint = _make_simple_lexicon(
        "disjoint",
        ["a1", "b1", "c1", "d1", "a2", "b2", "c2", "d2", "iso"],
        [
            ("a1", "r", "b1"),
            ("b1", "r", "c1"),
            ("c1", "r", "d1"),
            ("d1", "r", "a1"),
            ("a2", "r", "b2"),
            ("b2", "r", "c2"),
            ("c2", "r", "d2"),
            ("d2", "r", "a2"),
        ],
    )
    b_dis = compute_betti_numbers(disjoint)
    assert b_dis.chain_complex_valid is True
    assert b_dis.beta_0 == 3
    assert b_dis.beta_1 == 2

    # 5. Complete graph K_4 (hollow tetrahedron boundary in 2-skeleton): 4v, 6e, 4t -> rank(d1)=3, rank(d2)=3 -> beta_1=0
    k4 = _make_simple_lexicon(
        "k4",
        ["v0", "v1", "v2", "v3"],
        [
            ("v0", "r", "v1"),
            ("v0", "r", "v2"),
            ("v0", "r", "v3"),
            ("v1", "r", "v2"),
            ("v1", "r", "v3"),
            ("v2", "r", "v3"),
        ],
    )
    b_k4 = compute_betti_numbers(k4)
    assert b_k4.chain_complex_valid is True
    assert b_k4.triangles == 4
    assert b_k4.rank_d1 == 3
    assert b_k4.rank_d2 == 3
    assert b_k4.beta_0 == 1
    assert b_k4.beta_1 == 0


def test_discover_open_horns_and_filling_reduces_open_horns() -> None:
    canonical = Lexicon.canonical_research_lexicon()
    horns = discover_open_horns(canonical)
    # Canonical research lexicon has 8 unfilled directed 2-horns A -> B -> C missing A -> C
    assert len(horns) == 8
    # Ranked descending by score
    scores = [h.score for h in horns]
    assert scores == sorted(scores, reverse=True)

    # Materialize top open horn and verify it disappears from open horns
    top = horns[0]
    filled = Lexicon(
        id=canonical.id,
        version=canonical.version,
        concepts=canonical.concepts,
        relations=canonical.relations + (top.to_relation(),),
        rules=canonical.rules,
        contexts=canonical.contexts,
    )
    after = discover_open_horns(filled)
    assert top.horn_id not in {h.horn_id for h in after}
    assert compute_betti_numbers(filled).triangles >= 1


# ---------------------------------------------------------------------------
# 3. Campaigns 05 & 06: Twisted-Cocycle Bundle Obstruction & Witt Null Cone
# ---------------------------------------------------------------------------


def test_campaign05_twisted_cocycle_and_campaign06_witt_null_cone() -> None:
    twisted = verify_twisted_cocycle_obstruction()
    assert twisted.verified is True
    assert twisted.local_sections_exist is True
    assert twisted.global_section_exists is False
    assert twisted.mobius_holonomy == -1
    assert twisted.mobius_valid_global_assignments == 0
    assert twisted.trivial_bundle_valid_assignments == 2
    assert twisted.hopf_chern_winding_number == 1
    assert twisted.obstruction.kind == ObstructionKind.TOPOLOGICAL_OBSTRUCTION
    assert twisted.obstruction.conflicting_patches == ("U_plus", "U_minus")

    witt = verify_witt_null_cone()
    assert witt.all_verified is True
    assert witt.signature == (4, 1)
    assert witt.witt_index == 1
    assert witt.e0_sq_norm == pytest.approx(0.0, abs=1e-12)
    assert witt.e_inf_sq_norm == pytest.approx(0.0, abs=1e-12)
    assert witt.e0_dot_e_inf == pytest.approx(-1.0, abs=1e-12)
    assert witt.hyperbolic_bivector_sq_error == pytest.approx(0.0, abs=1e-12)
    assert witt.idempotent_zero_divisor_error == pytest.approx(0.0, abs=1e-12)
    assert witt.anisotropic_orthogonality_error == pytest.approx(0.0, abs=1e-12)
    assert witt.max_null_cone_point_error == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 4. Heterogeneous Network Co-Evolution (v1 -> v2 -> v3) & RED-Team Coupling
# ---------------------------------------------------------------------------


def test_network_co_evolution_natural_transformations_and_adversarial_coupling() -> None:
    lex = Lexicon.canonical_research_lexicon()
    report = evolve_and_interoperate(lex)

    assert len(report.transfers) == 9  # all (v_i, v_j) in {v1, v2, v3}^2
    assert report.all_zero_loss is True
    assert report.max_numerical_error <= 1e-11
    assert report.cocycle_coherence_verified is True
    assert report.cocycle_coherence_error <= 1e-11
    assert report.roundtrip_invertibility_verified is True
    assert report.naturality_verified is True
    assert report.adversarial_coupling_verified is True

    # Decoding a v1 packet on a v2 node without natural transformation MUST fail
    p_v1 = encode_versioned(lex, SubstrateVersion.V1)
    with pytest.raises(ValueError, match="version mismatch"):
        decode_versioned(p_v1, expected_version=SubstrateVersion.V2)

    # Vertical composition & invertibility of NaturalTransformation
    eta_12 = NaturalTransformation(SubstrateVersion.V1, SubstrateVersion.V2)
    eta_23 = NaturalTransformation(SubstrateVersion.V2, SubstrateVersion.V3)
    eta_13 = eta_12.compose(eta_23)
    assert eta_13.source_version == SubstrateVersion.V1
    assert eta_13.target_version == SubstrateVersion.V3

    p_v3 = eta_13.transport(p_v1)
    p_back = eta_13.inverse().transport(p_v3)
    rec_back, err_back = decode_versioned(p_back, expected_version=SubstrateVersion.V1)
    assert err_back <= 1e-11
    assert check_equivalence(lex, rec_back, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent is True

    # RED-team adversarial E(x)-coupling check on ALL three substrate versions:
    # mutating E(x) (cga_state & embedding) MUST corrupt decoded output!
    for ver in (SubstrateVersion.V1, SubstrateVersion.V2, SubstrateVersion.V3):
        pkt = encode_versioned(lex, ver)
        corrupted = replace(
            pkt,
            encoding=replace(
                pkt.encoding,
                cga_state=CgaMultivector.zero(),
                embedding=(0.0,) * len(pkt.encoding.embedding),
            ),
        )
        rec_bad, err_bad = decode_versioned(corrupted, expected_version=ver)
        assert err_bad > 0.5
        assert check_equivalence(lex, rec_bad, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent is False


# ---------------------------------------------------------------------------
# 5. Closed-Loop 20-Generation EvolutionBench & Science Ledger Receipt
# ---------------------------------------------------------------------------


def test_evolution_bench_20_generations_and_receipt_determinism() -> None:
    r1 = run_evolution_bench(generations=20)
    r2 = run_evolution_bench(generations=20)

    assert r1.generations == 20
    assert len(r1.receipt_sha256) == 64
    assert r1.receipt_sha256 == r2.receipt_sha256

    s_a = r1.summary_for(ResidualArm.ARM_A)
    s_d = r1.summary_for(ResidualArm.ARM_D)
    s_e = r1.summary_for(ResidualArm.ARM_E)
    s_f = r1.summary_for(ResidualArm.ARM_F)

    # Arm A degrades severely, loses topology & horns, 0/20 Kai accepted
    assert s_a.final_semantic_drift > 0.5
    assert s_a.exact_reconstruction_rate == pytest.approx(0.0)
    assert s_a.mean_horn_discovery_recall < 0.1
    assert s_a.mean_cross_agent_transfer_fidelity < 0.25
    assert s_a.kai_accepted_generations == 0

    # Arm D retains relational topology & discovers open horns, but loses discrete attributes/rules
    assert s_d.mean_semantic_fidelity > s_a.mean_semantic_fidelity
    assert s_a.mean_cross_agent_transfer_fidelity < s_d.mean_cross_agent_transfer_fidelity < 1.0
    assert s_d.topology_retention_rate == pytest.approx(1.0)
    assert s_d.mean_horn_discovery_recall == pytest.approx(1.0)
    assert s_d.exact_reconstruction_rate == pytest.approx(0.0)
    assert s_d.kai_accepted_generations == 0

    # Arms E and F achieve 0.0 drift, 100% exact reconstruction, 100% topology retention,
    # 100% horn discovery, 100% cross-agent transfer, and 20/20 Kai accepted
    for s_full in (s_e, s_f):
        assert s_full.pushout_success_rate == pytest.approx(1.0)
        assert s_full.mean_horn_discovery_recall == pytest.approx(1.0)
        assert s_full.topology_retention_rate == pytest.approx(1.0)
        assert s_full.final_semantic_fidelity == pytest.approx(1.0)
        assert s_full.final_semantic_drift == pytest.approx(0.0, abs=1e-12)
        assert s_full.max_semantic_drift == pytest.approx(0.0, abs=1e-12)
        assert s_full.exact_reconstruction_rate == pytest.approx(1.0)
        assert s_full.mean_cross_agent_transfer_fidelity == pytest.approx(1.0)
        assert s_full.max_numerical_error <= 1e-10
        assert s_full.kai_accepted_generations == 20
        assert s_full.kai_acceptance_rate == pytest.approx(1.0)

    # All periodic conflict probes caught cleanly
    assert len(r1.conflict_probes) == 4  # generations 5, 10, 15, 20
    assert all(p.obstructed for p in r1.conflict_probes)

    # JSON serialization roundtrip + embedded Phase-2 diagnostics verified
    parsed = json.loads(r1.to_json())
    assert parsed["receipt_sha256"] == r1.receipt_sha256
    assert parsed["deterministic_payload"]["campaign_05_twisted_cocycle"]["verified"] is True
    assert parsed["deterministic_payload"]["campaign_06_witt_null_cone"]["all_verified"] is True
    assert parsed["deterministic_payload"]["network_co_evolution"]["all_zero_loss"] is True
    assert parsed["deterministic_payload"]["all_conflict_probes_caught"] is True
