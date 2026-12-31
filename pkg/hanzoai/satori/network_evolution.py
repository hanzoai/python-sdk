"""Heterogeneous Federated Network Protocol Co-Evolution (v1 -> v2 -> v3).

Implements witness-preserving natural transformations across evolving Satori
algebraic substrate versions so that federated nodes running mixed substrate
versions simultaneously achieve exact zero-loss semantic reconstruction:

    D_{v_j} o eta_tilde_{v_i -> v_j} o E_tilde_{v_i}  ~=  id_L

Strictly preserves RED-team adversarial E(x)-coupling across every substrate
version and every transport step: witness fields store ONLY residual deltas
relative to the active version's geometric carrier (embedding, cga_state),
so mutating E(x) before or after transport always corrupts decoding.
"""

from __future__ import annotations

import json
import math
import hashlib
from enum import Enum
from typing import Any, Sequence
from dataclasses import replace, dataclass

from hanzoai.satori.lexicon import (
    Lexicon,
    EquivalenceKind,
    SemanticMorphism,
    check_equivalence,
)
from hanzoai.satori.witness import (
    ResidualArm,
    WitnessedEncoding,
    JoyalSpeciesWitness,
    decode_with_witness,
    encode_with_witness,
)
from hanzoai.satori.geometry import CgaMultivector


def _canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class SubstrateVersion(str, Enum):
    """Co-evolving algebraic substrate protocol versions in a heterogeneous Satori fleet."""

    V1 = "v1_cga_cl41_structured"
    V2 = "v2_cga_versor_species"
    V3 = "v3_conformal_enriched_species"


@dataclass(frozen=True)
class _SubstrateFrame:
    """Explicit invertible geometric frame (conformal versor + orthogonal embedding map)."""

    version: SubstrateVersion
    base_arm: ResidualArm
    translation_delta: tuple[float, float, float]
    embed_shift: int
    sign_mode: str  # "identity", "alt_odd", "pair_block"

    def apply_embed(self, vec: Sequence[float]) -> tuple[float, ...]:
        d = len(vec)
        if d == 0:
            return ()
        out: list[float] = []
        for k in range(d):
            val = float(vec[(k + self.embed_shift) % d])
            out.append(self._sign(k) * val)
        return tuple(out)

    def invert_embed(self, vec: Sequence[float]) -> tuple[float, ...]:
        d = len(vec)
        if d == 0:
            return ()
        out = [0.0] * d
        for k in range(d):
            src_idx = (k + self.embed_shift) % d
            out[src_idx] = self._sign(k) * float(vec[k])
        return tuple(out)

    def _sign(self, k: int) -> float:
        if self.sign_mode == "alt_odd":
            return -1.0 if (k & 1) else 1.0
        if self.sign_mode == "pair_block":
            return -1.0 if ((k // 2) & 1) else 1.0
        return 1.0

    def versor(self) -> CgaMultivector:
        return CgaMultivector.translator(self.translation_delta)


_FRAMES: dict[SubstrateVersion, _SubstrateFrame] = {
    SubstrateVersion.V1: _SubstrateFrame(
        version=SubstrateVersion.V1,
        base_arm=ResidualArm.ARM_E,
        translation_delta=(0.0, 0.0, 0.0),
        embed_shift=0,
        sign_mode="identity",
    ),
    SubstrateVersion.V2: _SubstrateFrame(
        version=SubstrateVersion.V2,
        base_arm=ResidualArm.ARM_F,
        translation_delta=(0.5, -0.25, 0.75),
        embed_shift=3,
        sign_mode="alt_odd",
    ),
    SubstrateVersion.V3: _SubstrateFrame(
        version=SubstrateVersion.V3,
        base_arm=ResidualArm.ARM_F,
        translation_delta=(-0.75, 1.0, 0.5),
        embed_shift=7,
        sign_mode="pair_block",
    ),
}


@dataclass(frozen=True)
class VersionedEncoding:
    """A witness-augmented encoding tagged with its active SubstrateVersion."""

    version: SubstrateVersion
    encoding: WitnessedEncoding
    transport_history: tuple[str, ...] = ()

    @property
    def digest(self) -> str:
        assert self.encoding.cga_state is not None and self.encoding.cga_residual is not None
        return _canonical_sha256(
            {
                "version": self.version.value,
                "arm": self.encoding.arm.value,
                "lexicon_id": self.encoding.lexicon_id,
                "embedding": [round(x, 10) for x in self.encoding.embedding],
                "cga_state": [round(x, 10) for x in self.encoding.cga_state.to_list()],
                "cga_residual": [round(x, 10) for x in self.encoding.cga_residual.to_list()],
                "transport_history": list(self.transport_history),
            }
        )


def _reanchor_encoding_frame(
    encoding: WitnessedEncoding,
    new_embedding: tuple[float, ...],
    new_cga_state: CgaMultivector,
    new_cga_residual: CgaMultivector,
    target_arm: ResidualArm,
) -> WitnessedEncoding:
    """Algebraically re-anchor E(x)-coupled witness deltas into a new geometric frame.

    Strictly preserves RED-team E(x)-coupling: never stores raw uncoupled uncertainties
    or relation weights; updates deltas solely via the frame shift (old_E - new_E).
    """
    assert encoding.cga_state is not None and encoding.cga_residual is not None
    old_emb = encoding.embedding
    old_len = len(old_emb) or 1
    new_len = len(new_embedding) or 1
    old_biv = encoding.cga_state.grade_projection(2).euclidean_norm()
    new_biv = new_cga_state.grade_projection(2).euclidean_norm()
    biv_shift = old_biv - new_biv

    # Extract canonical concept/relation/rule/context structures still expressed as DELTAS
    if encoding.arm == ResidualArm.ARM_E:
        w = encoding.witness
        concept_order = list(w.get("concept_order", sorted(w["kernel_concepts"].keys())))
        concepts_reanchored: dict[str, dict[str, Any]] = {}
        for idx, cid in enumerate(concept_order):
            cd = dict(w["kernel_concepts"][cid])
            cd["uncertainty_delta"] = (
                float(cd["uncertainty_delta"]) + old_emb[idx % old_len] - new_embedding[idx % new_len]
            )
            concepts_reanchored[cid] = cd
        rels_reanchored: list[dict[str, Any]] = []
        for r in w["kernel_relations"]:
            rd = dict(r)
            rd["weight_delta"] = float(rd["weight_delta"]) + biv_shift
            rels_reanchored.append(rd)
        rules_data = tuple(dict(r) for r in w["kernel_rules"])
        contexts_data = {k: dict(v) for k, v in w["kernel_contexts"].items()}
        provenance = str(w["provenance"])
    elif encoding.arm == ResidualArm.ARM_F:
        assert encoding.species_witness is not None
        sp = encoding.species_witness
        concept_order = list(sp.labels)
        concepts_reanchored = {}
        for idx, cid in enumerate(concept_order):
            cd = dict(sp.concept_payloads[cid])
            cd["uncertainty_delta"] = (
                float(cd["uncertainty_delta"]) + old_emb[idx % old_len] - new_embedding[idx % new_len]
            )
            concepts_reanchored[cid] = cd
        rels_reanchored = []
        for r in sp.relation_bivectors:
            rd = dict(r)
            rd["weight_delta"] = float(rd["weight_delta"]) + biv_shift
            rels_reanchored.append(rd)
        rules_data = tuple(dict(r) for r in sp.substitution_tree)
        contexts_data = {k: dict(v) for k, v in sp.contexts.items()}
        provenance = sp.provenance
    else:
        raise ValueError(f"Unsupported witness-preserving arm for network evolution: {encoding.arm.value}")

    if target_arm == ResidualArm.ARM_E:
        _, _, is_degen = new_cga_state.inverse_project_point()
        fiber_witness = {
            "concept_order": concept_order,
            "kernel_concepts": concepts_reanchored,
            "kernel_relations": rels_reanchored,
            "kernel_rules": list(rules_data),
            "kernel_contexts": contexts_data,
            "provenance": provenance,
            "degeneracy_flags": {
                "cga_null_weight_degenerate": is_degen,
                "contains_sedenion_obstruction": "sedenion_obstruction" in concepts_reanchored,
            },
        }
        mem = (
            new_cga_state.memory_bytes()
            + new_cga_residual.memory_bytes()
            + len(json.dumps(fiber_witness, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        )
        return WitnessedEncoding(
            arm=ResidualArm.ARM_E,
            lexicon_id=encoding.lexicon_id,
            lexicon_version=encoding.lexicon_version,
            embedding=new_embedding,
            cga_state=new_cga_state,
            cga_residual=new_cga_residual,
            witness=fiber_witness,
            species_witness=None,
            memory_bytes=mem,
            source_feature_vector=encoding.source_feature_vector,
        )

    # Target Arm F: Enriched Joyal-species compositional witness
    domain_groups: dict[str, list[str]] = {}
    for cid in concept_order:
        dom = str(concepts_reanchored[cid].get("domain", "general"))
        domain_groups.setdefault(dom, []).append(cid)
    domain_orbits = {dom: tuple(ids) for dom, ids in sorted(domain_groups.items())}
    aut_order = 1
    for members in domain_orbits.values():
        aut_order *= math.factorial(len(members))

    species = JoyalSpeciesWitness(
        labels=tuple(concept_order),
        domain_orbits=domain_orbits,
        automorphism_order=aut_order,
        substitution_tree=rules_data,
        relation_bivectors=tuple(rels_reanchored),
        concept_payloads=concepts_reanchored,
        contexts=contexts_data,
        lexicon_id=encoding.lexicon_id,
        lexicon_version=encoding.lexicon_version,
        provenance=provenance,
    )
    witness_meta = {
        "species_automorphism_order": aut_order,
        "species_orbit_count": len(domain_orbits),
        "cga_residual_norm": round(new_cga_residual.euclidean_norm(), 12),
    }
    mem = new_cga_state.memory_bytes() + new_cga_residual.memory_bytes() + species.serialized_bytes() + 64
    return WitnessedEncoding(
        arm=ResidualArm.ARM_F,
        lexicon_id=encoding.lexicon_id,
        lexicon_version=encoding.lexicon_version,
        embedding=new_embedding,
        cga_state=new_cga_state,
        cga_residual=new_cga_residual,
        witness=witness_meta,
        species_witness=species,
        memory_bytes=mem,
        source_feature_vector=encoding.source_feature_vector,
    )


def encode_versioned(lexicon: Lexicon, version: SubstrateVersion) -> VersionedEncoding:
    """Encode a Lexicon into the specified SubstrateVersion (v1, v2, or v3)."""
    frame = _FRAMES[version]
    base_enc = encode_with_witness(lexicon, frame.base_arm)
    assert base_enc.cga_state is not None and base_enc.cga_residual is not None

    if version == SubstrateVersion.V1:
        return VersionedEncoding(version=version, encoding=base_enc, transport_history=(version.value,))

    versor = frame.versor()
    new_cga = base_enc.cga_state.apply_versor(versor)
    new_res = base_enc.cga_residual.apply_versor(versor)
    new_emb = frame.apply_embed(base_enc.embedding)
    transformed = _reanchor_encoding_frame(
        base_enc,
        new_embedding=new_emb,
        new_cga_state=new_cga,
        new_cga_residual=new_res,
        target_arm=frame.base_arm,
    )
    return VersionedEncoding(version=version, encoding=transformed, transport_history=(version.value,))


def decode_versioned(
    packet: VersionedEncoding,
    *,
    expected_version: SubstrateVersion | None = None,
) -> tuple[Lexicon, float]:
    """Decode a VersionedEncoding on a node running `expected_version` (strictly E(x)-coupled)."""
    if expected_version is not None and packet.version != expected_version:
        raise ValueError(
            f"Node version mismatch: node runs '{expected_version.value}' but received "
            f"'{packet.version.value}' without natural-transformation transport"
        )
    # Zero ground-truth leakage: reference_vocab is always None.
    return decode_with_witness(packet.encoding, reference_vocab=None)


@dataclass(frozen=True)
class NaturalTransformation:
    """Witness-preserving natural transformation eta_tilde: E_tilde_{v_i} => E_tilde_{v_j}.

    Satisfies:
      - Exact identity: eta_{v -> v} = id
      - Composition coherence: eta_{v2 -> v3} o eta_{v1 -> v2} == eta_{v1 -> v3}
      - Naturality square for semantic relabeling morphisms sigma: L -> L'
      - Zero-loss semantic reconstruction: D_{v_j} o eta_{v_i -> v_j} o E_{v_i} ~= id_L
    """

    source_version: SubstrateVersion
    target_version: SubstrateVersion
    name: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            object.__setattr__(
                self, "name", f"eta_{self.source_version.name}_to_{self.target_version.name}"
            )

    @property
    def relative_translation(self) -> tuple[float, float, float]:
        src_d = _FRAMES[self.source_version].translation_delta
        dst_d = _FRAMES[self.target_version].translation_delta
        return (dst_d[0] - src_d[0], dst_d[1] - src_d[1], dst_d[2] - src_d[2])

    def relative_versor(self) -> CgaMultivector:
        return CgaMultivector.translator(self.relative_translation)

    def inverse(self) -> NaturalTransformation:
        return NaturalTransformation(
            source_version=self.target_version,
            target_version=self.source_version,
        )

    def compose(self, other: NaturalTransformation) -> NaturalTransformation:
        """Vertical composition (other o self): v_i -> v_j -> v_k."""
        if self.target_version != other.source_version:
            raise ValueError(
                f"Cannot compose natural transformations: "
                f"'{self.target_version.value}' != '{other.source_version.value}'"
            )
        return NaturalTransformation(
            source_version=self.source_version,
            target_version=other.target_version,
            name=f"{other.name}_o_{self.name}",
        )

    def transport(self, packet: VersionedEncoding) -> VersionedEncoding:
        """Apply eta_tilde to transport a VersionedEncoding from source_version to target_version."""
        if packet.version != self.source_version:
            raise ValueError(
                f"NaturalTransformation '{self.name}' expects '{self.source_version.value}', "
                f"got '{packet.version.value}'"
            )
        if self.source_version == self.target_version:
            return packet

        src_frame = _FRAMES[self.source_version]
        dst_frame = _FRAMES[self.target_version]
        enc = packet.encoding
        assert enc.cga_state is not None and enc.cga_residual is not None

        # Transport E(x) via exact relative conformal versor and orthogonal embedding map
        rel_versor = self.relative_versor()
        new_cga = enc.cga_state.apply_versor(rel_versor)
        new_res = enc.cga_residual.apply_versor(rel_versor)
        canonical_emb = src_frame.invert_embed(enc.embedding)
        new_emb = dst_frame.apply_embed(canonical_emb)

        reanchored = _reanchor_encoding_frame(
            enc,
            new_embedding=new_emb,
            new_cga_state=new_cga,
            new_cga_residual=new_res,
            target_arm=dst_frame.base_arm,
        )
        return VersionedEncoding(
            version=self.target_version,
            encoding=reanchored,
            transport_history=packet.transport_history + (self.target_version.value,),
        )


@dataclass(frozen=True)
class CrossVersionTransferResult:
    """Measured outcome of D_{v_j} o eta_tilde_{v_i -> v_j} o E_tilde_{v_i}(L)."""

    source_version: SubstrateVersion
    target_version: SubstrateVersion
    exact_reconstruction: bool
    semantic_fidelity: float
    numerical_error: float
    memory_bytes: int
    packet_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_version": self.source_version.value,
            "target_version": self.target_version.value,
            "exact_reconstruction": self.exact_reconstruction,
            "semantic_fidelity": round(self.semantic_fidelity, 6),
            "numerical_error": round(self.numerical_error, 12),
            "memory_bytes": self.memory_bytes,
            "packet_digest": self.packet_digest,
        }


@dataclass(frozen=True)
class NetworkEvolutionReport:
    """Complete heterogeneous federated network co-evolution verification report."""

    lexicon_id: str
    lexicon_digest: str
    fleet_versions: dict[str, str]
    transfers: tuple[CrossVersionTransferResult, ...]
    all_zero_loss: bool
    max_numerical_error: float
    cocycle_coherence_error: float
    cocycle_coherence_verified: bool
    roundtrip_invertibility_verified: bool
    naturality_verified: bool
    adversarial_coupling_verified: bool
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.digest:
            computed = _canonical_sha256(
                {
                    "lexicon_id": self.lexicon_id,
                    "lexicon_digest": self.lexicon_digest,
                    "fleet_versions": dict(sorted(self.fleet_versions.items())),
                    "transfers": [t.to_dict() for t in self.transfers],
                    "all_zero_loss": self.all_zero_loss,
                    "cocycle_coherence_verified": self.cocycle_coherence_verified,
                    "roundtrip_invertibility_verified": self.roundtrip_invertibility_verified,
                    "naturality_verified": self.naturality_verified,
                    "adversarial_coupling_verified": self.adversarial_coupling_verified,
                }
            )
            object.__setattr__(self, "digest", computed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "lexicon_id": self.lexicon_id,
            "lexicon_digest": self.lexicon_digest,
            "fleet_versions": dict(sorted(self.fleet_versions.items())),
            "transfers": [t.to_dict() for t in self.transfers],
            "all_zero_loss": self.all_zero_loss,
            "max_numerical_error": round(self.max_numerical_error, 12),
            "cocycle_coherence_error": round(self.cocycle_coherence_error, 12),
            "cocycle_coherence_verified": self.cocycle_coherence_verified,
            "roundtrip_invertibility_verified": self.roundtrip_invertibility_verified,
            "naturality_verified": self.naturality_verified,
            "adversarial_coupling_verified": self.adversarial_coupling_verified,
            "digest": self.digest,
        }


def evolve_and_interoperate(
    lexicon: Lexicon | None = None,
    fleet_versions: dict[str, SubstrateVersion] | None = None,
) -> NetworkEvolutionReport:
    """Verify heterogeneous federated co-evolution across mixed substrate versions v1 -> v2 -> v3.

    Proves:
      1. Exact zero-loss semantic reconstruction D_{v_j} o eta_{v_i->v_j} o E_{v_i} ~= id
         for all 9 ordered pairs (v_i, v_j) in {v1, v2, v3}^2.
      2. Cocycle composition coherence: eta_{v2->v3}(eta_{v1->v2}(p)) == eta_{v1->v3}(p)
         in Cl(4,1) multivector + R^16 embedding space.
      3. Round-trip invertibility: v1 -> v2 -> v3 -> v1 reconstructs L with zero loss.
      4. Naturality square under bijective concept relabeling morphisms sigma: L -> L'.
      5. RED-team adversarial E(x)-coupling: corrupting E(x) after transport destroys decoding.
    """
    ground_truth = lexicon or Lexicon.canonical_research_lexicon()
    fleet = fleet_versions or {
        "node-alpha": SubstrateVersion.V1,
        "node-beta": SubstrateVersion.V2,
        "node-gamma": SubstrateVersion.V3,
    }

    versions = (SubstrateVersion.V1, SubstrateVersion.V2, SubstrateVersion.V3)
    transfers: list[CrossVersionTransferResult] = []
    max_err = 0.0
    all_zero_loss = True

    for v_src in versions:
        encoded_src = encode_versioned(ground_truth, v_src)
        for v_dst in versions:
            eta = NaturalTransformation(v_src, v_dst)
            transported = eta.transport(encoded_src)
            reconstructed, num_err = decode_versioned(transported, expected_version=v_dst)
            eq = check_equivalence(ground_truth, reconstructed, EquivalenceKind.STRUCTURAL_EQUIVALENCE)
            max_err = max(max_err, num_err)
            if not eq.equivalent or num_err > 1e-10:
                all_zero_loss = False
            transfers.append(
                CrossVersionTransferResult(
                    source_version=v_src,
                    target_version=v_dst,
                    exact_reconstruction=eq.equivalent,
                    semantic_fidelity=eq.fidelity_score,
                    numerical_error=num_err,
                    memory_bytes=transported.encoding.memory_bytes,
                    packet_digest=transported.digest,
                )
            )

    # 2. Cocycle composition coherence: eta_{v2->v3} o eta_{v1->v2} vs direct eta_{v1->v3}
    p_v1 = encode_versioned(ground_truth, SubstrateVersion.V1)
    eta_12 = NaturalTransformation(SubstrateVersion.V1, SubstrateVersion.V2)
    eta_23 = NaturalTransformation(SubstrateVersion.V2, SubstrateVersion.V3)
    eta_13 = NaturalTransformation(SubstrateVersion.V1, SubstrateVersion.V3)
    stepwise_v3 = eta_23.transport(eta_12.transport(p_v1))
    direct_v3 = eta_13.transport(p_v1)

    assert stepwise_v3.encoding.cga_state is not None and direct_v3.encoding.cga_state is not None
    assert stepwise_v3.encoding.cga_residual is not None and direct_v3.encoding.cga_residual is not None
    cga_diff = (stepwise_v3.encoding.cga_state - direct_v3.encoding.cga_state).euclidean_norm()
    res_diff = (stepwise_v3.encoding.cga_residual - direct_v3.encoding.cga_residual).euclidean_norm()
    emb_diff = math.sqrt(
        sum(
            (a - b) * (a - b)
            for a, b in zip(stepwise_v3.encoding.embedding, direct_v3.encoding.embedding, strict=True)
        )
    )
    cocycle_err = cga_diff + res_diff + emb_diff
    cocycle_ok = cocycle_err <= 1e-10

    # 3. Full cycle round-trip invertibility: v1 -> v2 -> v3 -> v1
    eta_31 = NaturalTransformation(SubstrateVersion.V3, SubstrateVersion.V1)
    cycled_v1 = eta_31.transport(stepwise_v3)
    rec_cycle, cycle_err = decode_versioned(cycled_v1, expected_version=SubstrateVersion.V1)
    roundtrip_ok = (
        check_equivalence(ground_truth, rec_cycle, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent
        and cycle_err <= 1e-10
    )

    # 4. Naturality square under bijective concept relabeling sigma: L -> L'
    relabel_map = {cid: f"net_{cid}" for cid in ground_truth.concept_ids()}
    sigma = SemanticMorphism(
        name="federated_relabel",
        source_id=ground_truth.id,
        target_id=f"{ground_truth.id}_relabeled",
        concept_map=relabel_map,
    )
    relabeled_lex = sigma.apply(ground_truth)
    # Path A: encode relabeled in v1 -> transport v1->v3 -> decode in v3
    rec_path_a, err_a = decode_versioned(
        eta_13.transport(encode_versioned(relabeled_lex, SubstrateVersion.V1)),
        expected_version=SubstrateVersion.V3,
    )
    # Path B: encode base in v1 -> transport v1->v3 -> decode in v3 -> apply sigma
    rec_base_v3, err_b = decode_versioned(direct_v3, expected_version=SubstrateVersion.V3)
    rec_path_b = sigma.apply(rec_base_v3)
    naturality_ok = (
        err_a <= 1e-10
        and err_b <= 1e-10
        and check_equivalence(rec_path_a, rec_path_b, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent
    )

    # 5. Adversarial RED-team E(x)-coupling check on transported v3 packet
    corrupted_enc = replace(
        direct_v3.encoding,
        cga_state=CgaMultivector.zero(),
        embedding=(0.0,) * len(direct_v3.encoding.embedding),
    )
    corrupted_pkt = replace(direct_v3, encoding=corrupted_enc)
    dec_corrupt, corrupt_err = decode_versioned(corrupted_pkt, expected_version=SubstrateVersion.V3)
    adversarial_ok = (
        corrupt_err > 0.5
        and not check_equivalence(ground_truth, dec_corrupt, EquivalenceKind.STRUCTURAL_EQUIVALENCE).equivalent
    )

    return NetworkEvolutionReport(
        lexicon_id=ground_truth.id,
        lexicon_digest=ground_truth.canonical_digest(),
        fleet_versions={node: ver.value for node, ver in sorted(fleet.items())},
        transfers=tuple(transfers),
        all_zero_loss=all_zero_loss,
        max_numerical_error=max_err,
        cocycle_coherence_error=cocycle_err,
        cocycle_coherence_verified=cocycle_ok,
        roundtrip_invertibility_verified=roundtrip_ok,
        naturality_verified=naturality_ok,
        adversarial_coupling_verified=adversarial_ok,
    )
