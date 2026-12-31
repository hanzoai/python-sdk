"""Comprehensive test suite for `hanzoai.satori.societies`.

Verifies all Sekai CSG, Symbolic Packet, Epistemic Society, and Open-Network
Contributor Workflow capabilities:
1. Hypergeometric Cl(4,1) Conformal CSG / SDF Primitives (Sekai):
   - Exact -2*(P(x) . S) = ||x - c||^2 - r^2 multivector inner product identity
   - Conformal versor covariance (translation of dual sphere S' = T * S * ~T)
   - Exact CSG union/intersect/difference/complement & smooth polynomial smin_k
   - De Morgan duality exactness & semantic containment preservation across lexicons
2. Self-Bootstrapping Stratified Symbolic Glyph Packet Codec:
   - Pure Unicode Mathematical Operators (U+2200..U+22FF) glyph streams
   - Blind unpacking with exact 1.0 structural fidelity & digest match
   - Fail-closed rejection when Tier 0/1/2 is unsolved OR single glyph tampered
   - Real compression ratios and concepts-per-token density gains
3. Semantic-Level Hot-Loading ("Epistemic LoRA") & Epistemic Inhabitation:
   - Dynamic hot-loading without mutating frozen base agent/framework
   - Deriving strictly novel target-only theorems back-translated with proof traces
   - Formal validity preservation, roundtrip fidelity, and clean unloading
4. Open-Network Contributor Workflow (ZIP-0903..0909):
   - Claim open horn -> submit PartialWitness patches -> sheaf local-to-global
     gluing -> KaiAcceptanceBoundary VERIFIED promotion + deterministic receipt
   - Adversarial conflicting patches -> ObstructionWitness -> Kai fail-closed denial
5. Category of AI & Recursive Self-Studying Epistemic Society (Zoo & Zen 8):
   - Category AI identity & associativity laws over composable EpistemicAdapters
   - 4 heterogeneous breeds (Formalist, Geometer, Empiricist, Obstructionist)
   - Empirical proof of strict Emergent Collective Epistemology outside union of
     individual closures
   - Multi-round recursive self-study resolving open 2-horns + CSG/SDF blind spots
   - Bit-for-bit deterministic SHA-256 Science Ledger receipt reproducibility
"""

from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest

from hanzoai.satori import (
    Concept,
    Lexicon,
    OpenCover,
    HornStatus,
    ConformalBall,
    EpistemicRule,
    CgaMultivector,
    EpistemicBreed,
    ObstructionKind,
    EpistemicAdapter,
    SemanticRelation,
    ArtificialSociety,
    EpistemicFramework,
    OpenNetworkContributorSession,
    csg_union,
    csg_intersect,
    csg_complement,
    csg_difference,
    csg_smooth_union,
    inhabit_and_derive,
    union_lexicons_csg,
    blind_unpack_packet,
    run_society_self_study,
    encode_bootstrap_packet,
    verify_ai_category_laws,
    verify_de_morgan_duality,
    run_open_network_contributor_workflow,
)

# ---------------------------------------------------------------------------
# 1. Hypergeometric Conformal CSG / SDF Primitives in Cl(4,1) (Sekai)
# ---------------------------------------------------------------------------


def test_conformal_ball_cl41_inner_product_and_versor_covariance() -> None:
    center = (1.25, -0.75, 2.5)
    radius = 1.4
    ball = ConformalBall(center=center, radius=radius, concept_id="test_ball")

    assert math.isclose(ball.multivector.conformal_norm_sq(), radius * radius, abs_tol=1e-12)

    test_points = [
        center,
        (center[0] + radius, center[1], center[2]),
        (center[0] - 0.5 * radius, center[1] + 0.25, center[2] - 0.1),
        (4.0, 3.0, -2.0),
        (0.0, 0.0, 0.0),
    ]
    for pt in test_points:
        dx = pt[0] - center[0]
        dy = pt[1] - center[1]
        dz = pt[2] - center[2]
        euclid_dist = math.sqrt(dx * dx + dy * dy + dz * dz)
        expected_power = (euclid_dist * euclid_dist) - (radius * radius)
        expected_sdf = euclid_dist - radius

        assert math.isclose(ball.conformal_power(pt), expected_power, abs_tol=1e-11)
        assert math.isclose(ball.signed_distance(pt), expected_sdf, abs_tol=1e-11)

    recovered = ConformalBall.from_multivector(ball.multivector, concept_id="recovered")
    for a, b in zip(recovered.center, center, strict=True):
        assert math.isclose(a, b, abs_tol=1e-12)
    assert math.isclose(recovered.radius, radius, abs_tol=1e-12)

    delta = (-0.5, 2.0, -1.25)
    translator = CgaMultivector.translator(delta)
    moved = ball.transform(translator)
    expected_moved = (center[0] + delta[0], center[1] + delta[1], center[2] + delta[2])
    for a, b in zip(moved.center, expected_moved, strict=True):
        assert math.isclose(a, b, abs_tol=1e-11)
    assert math.isclose(moved.radius, radius, abs_tol=1e-11)


def test_csg_operations_smooth_union_and_de_morgan_duality() -> None:
    b1 = ConformalBall(center=(-0.6, 0.0, 0.0), radius=0.8, concept_id="b1")
    b2 = ConformalBall(center=(0.6, 0.0, 0.0), radius=0.8, concept_id="b2")

    u_exact = csg_union(b1, b2)
    u_smooth = csg_smooth_union(b1, b2, k=0.5)
    inter = csg_intersect(b1, b2)
    diff = csg_difference(b1, b2)
    comp = csg_complement(b1)

    assert math.isclose(u_exact.signed_distance((0.0, 0.0, 0.0)), -0.2, abs_tol=1e-11)
    assert math.isclose(inter.signed_distance((0.0, 0.0, 0.0)), -0.2, abs_tol=1e-11)
    assert math.isclose(u_smooth.signed_distance((0.0, 0.0, 0.0)), -0.325, abs_tol=1e-11)
    assert u_smooth.signed_distance((0.0, 0.0, 0.0)) < u_exact.signed_distance((0.0, 0.0, 0.0))

    assert diff.signed_distance((0.0, 0.0, 0.0)) > 0.0
    assert diff.signed_distance((-1.1, 0.0, 0.0)) < 0.0
    assert math.isclose(comp.signed_distance(b1.center), 0.8, abs_tol=1e-11)

    u_smooth_rev = csg_smooth_union(b2, b1, k=0.5)
    for pt in [(0.0, 0.0, 0.0), (0.3, 0.4, -0.2), (-1.2, 0.5, 0.1)]:
        assert math.isclose(u_smooth.signed_distance(pt), u_smooth_rev.signed_distance(pt), abs_tol=1e-12)
        assert u_smooth.signed_distance(pt) <= u_exact.signed_distance(pt) + 1e-12

    dm = verify_de_morgan_duality(b1, b2)
    assert dm.verified is True
    assert dm.max_union_duality_error <= 1e-12
    assert dm.max_intersect_duality_error <= 1e-12
    assert dm.points_tested >= 7


def test_union_lexicons_csg_preserves_containment_and_detects_bridges_and_blind_spots() -> None:
    lex_a = Lexicon(
        id="lex-a",
        version="1.0.0",
        concepts={
            "alpha": Concept(
                id="alpha",
                label="Alpha",
                definition="Left boundary concept",
                domain="formalism",
                attributes={"coords": [-0.4, 0.0, 0.0], "conformal_radius": 0.5},
            ),
            "far_left": Concept(
                id="far_left",
                label="Far Left",
                definition="Distant concept creating a blind spot",
                domain="formalism",
                attributes={"coords": [-2.5, 0.0, 0.0], "conformal_radius": 0.4},
            ),
        },
        relations=(SemanticRelation("far_left", "leads_to", "alpha", 1.0),),
    )
    lex_b = Lexicon(
        id="lex-b",
        version="1.0.0",
        concepts={
            "beta": Concept(
                id="beta",
                label="Beta",
                definition="Right boundary concept near Alpha",
                domain="geometry",
                attributes={"coords": [0.4, 0.0, 0.0], "conformal_radius": 0.5},
            ),
            "far_right": Concept(
                id="far_right",
                label="Far Right",
                definition="Distant right concept",
                domain="geometry",
                attributes={"coords": [2.5, 0.0, 0.0], "conformal_radius": 0.4},
            ),
        },
        relations=(SemanticRelation("beta", "leads_to", "far_right", 1.0),),
    )

    res = union_lexicons_csg([lex_a, lex_b], smooth_k=0.5)
    assert res.containment_preserved is True
    assert res.smooth_dominates_exact is True
    assert res.de_morgan_report.verified is True
    assert res.max_center_signed_distance < 0.0
    assert set(res.merged_lexicon.concepts.keys()) == {"alpha", "far_left", "beta", "far_right"}
    assert any({a, b} == {"alpha", "beta"} for a, b, _ in res.smooth_bridge_pairs)
    assert len(res.blind_spots) > 0


# ---------------------------------------------------------------------------
# 2. Self-Bootstrapping Stratified Symbolic Glyph Packet Codec
# ---------------------------------------------------------------------------


def test_bootstrap_glyph_packet_blind_unpack_and_compression() -> None:
    lex = Lexicon.canonical_research_lexicon()
    pkt = encode_bootstrap_packet(lex)

    assert pkt.tier_count == 4
    assert len(pkt.tier_streams) == 3
    for stream in pkt.tier_streams:
        assert len(stream) >= 10
        assert all(0x2200 <= ord(ch) <= 0x22FF for ch in stream)

    assert pkt.symbol_compression_ratio > 2.0
    assert pkt.packed_concepts_per_token > pkt.raw_concepts_per_token

    unpacked = blind_unpack_packet(pkt, reference_lexicon=lex)
    assert unpacked.succeeded is True
    assert unpacked.tiers_unlocked == 4
    assert unpacked.failed_tier is None
    assert unpacked.obstruction is None
    assert unpacked.reconstructed_lexicon is not None
    assert unpacked.blind_reconstruction_fidelity == 1.0
    assert unpacked.reconstructed_lexicon.canonical_digest() == lex.canonical_digest()


@pytest.mark.parametrize("unsolved_tier,expected_fail_tier", [(0, 1), (1, 2), (2, 3)])
def test_bootstrap_glyph_packet_fails_closed_when_tier_unsolved(
    unsolved_tier: int,
    expected_fail_tier: int,
) -> None:
    lex = Lexicon.canonical_research_lexicon()
    pkt = encode_bootstrap_packet(lex)

    res = blind_unpack_packet(pkt, simulate_unsolved_tier=unsolved_tier)
    assert res.succeeded is False
    assert res.reconstructed_lexicon is None
    assert res.blind_reconstruction_fidelity == 0.0
    assert res.failed_tier == expected_fail_tier
    assert res.obstruction is not None
    assert res.obstruction.kind == ObstructionKind.INSUFFICIENT_WITNESSES


def test_bootstrap_glyph_packet_fails_closed_on_single_glyph_tamper() -> None:
    lex = Lexicon.canonical_research_lexicon()
    pkt = encode_bootstrap_packet(lex)

    s2 = pkt.tier_streams[1]
    flipped_char = chr(0x2200 + ((ord(s2[0]) - 0x2200 + 1) % 256))
    tampered_pkt = replace(pkt, tier_streams=(pkt.tier_streams[0], flipped_char + s2[1:], pkt.tier_streams[2]))

    res = blind_unpack_packet(tampered_pkt)
    assert res.succeeded is False
    assert res.failed_tier == 2
    assert res.reconstructed_lexicon is None
    assert res.obstruction is not None


# ---------------------------------------------------------------------------
# 3. Semantic-Level Hot-Loading ("Epistemic LoRA") & Epistemic Inhabitation
# ---------------------------------------------------------------------------


def test_epistemic_lora_hot_loading_derives_novel_theorems_without_mutation() -> None:
    society = ArtificialSociety.canonical_society()
    formalist = society.agents[0]
    adapter_f_to_g = society.adapters[0]
    assert formalist.breed == EpistemicBreed.FORMALIST
    assert adapter_f_to_g.adapter_id == "lora:formalist->geometer"

    digest_before = formalist.state_digest()
    solo_closure, _ = formalist.individual_closure()
    assert "conformal_pushout_isometric" not in solo_closure

    result = inhabit_and_derive(formalist, adapter_f_to_g)
    assert result.base_unmutated is True
    assert result.adapter_unloaded is True
    assert result.validity_preserved is True
    assert result.functor_roundtrip_fidelity == 1.0
    assert "geometric_amalgamation_isometric" in result.synergistic_target_theorems
    assert "conformal_pushout_isometric" in result.strictly_novel_in_base
    assert "conformal_pushout_isometric" in result.proof_traces
    assert len(result.proof_traces["conformal_pushout_isometric"]) >= 3

    assert formalist.state_digest() == digest_before
    solo_after, _ = formalist.individual_closure()
    assert solo_after == solo_closure
    assert formalist.active_adapters == ()


def test_epistemic_lora_detects_contradiction_and_fails_validity() -> None:
    base_fw = EpistemicFramework(
        id="fw-base",
        name="Base",
        paradigm="test",
        ontology=("a", "b", "not_a"),
        axioms=("a",),
        inference_rules=(),
        forbidden_contradictions=(("a", "not_a"),),
    )
    target_fw = EpistemicFramework(
        id="fw-target",
        name="Target",
        paradigm="test",
        ontology=("ta", "t_bad"),
        axioms=(),
        inference_rules=(EpistemicRule("bad_rule", ("ta",), "t_bad"),),
    )
    bad_adapter = EpistemicAdapter(
        adapter_id="lora:contradictory",
        source_framework_id="fw-base",
        target_framework=target_fw,
        forward_functor={"a": "ta"},
        backward_functor={"ta": "a", "t_bad": "not_a"},
    )
    res = inhabit_and_derive(base_fw, bad_adapter)
    assert res.validity_preserved is False
    assert res.base_unmutated is True


# ---------------------------------------------------------------------------
# 4. Open-Network Contributor Workflow (ZIP-0903 .. ZIP-0909)
# ---------------------------------------------------------------------------


def test_open_network_contributor_workflow_claim_submit_glue_and_kai_gate() -> None:
    session = OpenNetworkContributorSession()
    open_horns = session.list_open_horns()
    assert len(open_horns) >= 3

    horn_id = "semantic-reconstruction-001"
    claimed = session.claim_horn(horn_id, contributor="researcher-alice")
    assert claimed.status == HornStatus.CLAIMED
    assert claimed.claimed_by == "researcher-alice"

    cover = OpenCover(
        cover_id="alice-bob-cover",
        target_keys=frozenset({"cga_point", "residual_witness", "horn_filler"}),
        patches={
            "U_alice": frozenset({"cga_point", "residual_witness"}),
            "U_bob": frozenset({"residual_witness", "horn_filler"}),
        },
    )
    session.submit_partial_witness(
        horn_id,
        patch_id="U_alice",
        contributor="researcher-alice",
        assignments={"cga_point": "null_cone_ok", "residual_witness": "fiber_exact"},
    )
    session.submit_partial_witness(
        horn_id,
        patch_id="U_bob",
        contributor="researcher-bob",
        assignments={"residual_witness": "fiber_exact", "horn_filler": "cubical_verified"},
    )
    receipt = session.verify_and_finalize(horn_id, cover, proof_kernel_checked=True)
    assert receipt.accepted is True
    assert receipt.descent.glued is True
    assert receipt.horn_status == HornStatus.VERIFIED
    assert receipt.kai_decision.accepted is True
    assert len(receipt.receipt_sha256) == 64

    # Canonical end-to-end helper verifies both compatible gluing & conflict obstruction denial
    wf = run_open_network_contributor_workflow()
    assert wf["workflow_verified"] is True
    assert wf["compatible_gluing_receipt"]["accepted"] is True
    assert wf["conflict_obstruction_receipt"]["accepted"] is False
    assert wf["conflict_obstruction_receipt"]["horn_status"] == "obstructed"


# ---------------------------------------------------------------------------
# 5. Category of AI -> Recursive Self-Studying Epistemic Society (Zoo & Zen 8)
# ---------------------------------------------------------------------------


def test_category_of_ai_laws_and_society_strict_emergence() -> None:
    soc = ArtificialSociety.canonical_society()
    assert len(soc.agents) == 4
    assert {a.breed for a in soc.agents} == {
        EpistemicBreed.FORMALIST,
        EpistemicBreed.GEOMETER,
        EpistemicBreed.EMPIRICIST,
        EpistemicBreed.OBSTRUCTIONIST,
    }

    laws = verify_ai_category_laws(soc.agents, soc.adapters)
    assert laws["category_laws_verified"] is True
    assert laws["identity_checks"] == len(soc.adapters)
    assert laws["identity_passed"] == len(soc.adapters)
    assert laws["associativity_checks"] >= 1
    assert laws["associativity_passed"] == laws["associativity_checks"]

    per_breed, union_solo = soc.individual_reachability()
    inhabitations, cross_traces = soc.cross_pollinate()
    assert all(ih.base_unmutated and ih.adapter_unloaded and ih.validity_preserved for ih in inhabitations)

    collective, traces = soc.collective_closure(
        cross_pollination_traces=cross_traces,
        empirical_round_facts=(
            "self_study_open_2horns_filled",
            "self_study_csg_blind_spots_resolved",
            "self_study_glyph_packet_verified",
        ),
    )
    emergent = collective - union_solo - {
        "self_study_open_2horns_filled",
        "self_study_csg_blind_spots_resolved",
        "self_study_glyph_packet_verified",
    }
    assert len(emergent) >= 10
    assert "emergent_recursive_satori_fixed_point" in emergent
    for thm in emergent:
        assert thm not in union_solo
        for breed_closure in per_breed.values():
            assert thm not in breed_closure
        assert len(traces[thm]) >= 3


def test_run_society_self_study_recursive_rounds_and_deterministic_receipt() -> None:
    receipt_a = run_society_self_study(rounds=3)
    receipt_b = run_society_self_study(rounds=3)

    assert receipt_a.receipt_sha256 == receipt_b.receipt_sha256
    assert len(receipt_a.receipt_sha256) == 64
    assert receipt_a.deterministic_payload == receipt_b.deterministic_payload

    assert receipt_a.collective_closure_size > receipt_a.individual_union_size
    assert len(receipt_a.emergent_theorems) >= 10
    assert "emergent_recursive_satori_fixed_point" in receipt_a.emergent_theorems
    assert receipt_a.open_network_workflow["workflow_verified"] is True

    assert len(receipt_a.round_reports) == 3
    total_horns_filled = sum(len(rr.horns_filled_this_round) for rr in receipt_a.round_reports)
    total_bs_resolved = sum(rr.blind_spots_resolved_this_round for rr in receipt_a.round_reports)
    assert total_horns_filled >= 6
    assert total_bs_resolved >= 4
    for rr in receipt_a.round_reports:
        assert rr.csg_containment_preserved is True
        assert rr.csg_de_morgan_verified is True
        assert rr.all_bases_unmutated is True
        assert rr.all_validities_preserved is True
        assert rr.glyph_packet_fidelity == 1.0

    assert receipt_a.final_glyph_unpack.succeeded is True
    assert receipt_a.final_glyph_unpack.blind_reconstruction_fidelity == 1.0
    assert receipt_a.final_glyph_packet.symbol_compression_ratio > 2.5
    assert receipt_a.fail_closed_tamper_verified is True

    parsed = json.loads(receipt_a.to_json())
    assert parsed["receipt_sha256"] == receipt_a.receipt_sha256
    assert parsed["schema_version"] == "satori.societies.v1"
    assert parsed["milestone"] == "sekai-csg-symbolic-packets-epistemic-societies"
    assert parsed["deterministic_payload"]["strictly_emergent"] is True
