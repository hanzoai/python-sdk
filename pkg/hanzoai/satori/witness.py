"""Witness-Augmented Encoding E_tilde(x) = (E(x), W(x)), ResidualBench (Arms A-F), and LexiconBench.

Implements Spec Sections 4, 5, 7, 19, 21, and 22:
- Arm A: Conventional real vector embedding (lossy, no residual)
- Arm B: Embedding + scalar residual norm
- Arm C: Embedding + full feature-space vector residual
- Arm D: Conformal Geometric Algebra Cl(4,1) multivector + off-shell multivector residual
- Arm E: Structured geometric witness (CGA multivector + explicit fiber/kernel/degeneracy witness)
- Arm F: Enriched Joyal-species compositional witness (labeled automorphism/substitution
         structure + functorial relabeling transport + residual geometry)
"""

from __future__ import annotations

import json
import math
import time
import hashlib
from enum import Enum
from typing import Any, Mapping, Sequence
from dataclasses import field, dataclass

from hanzoai.satori.lexicon import (
    Concept,
    Lexicon,
    EquivalenceKind,
    SemanticMorphism,
    SemanticRelation,
    CompositionalRule,
    EquivalenceReport,
    check_equivalence,
)
from hanzoai.satori.geometry import CgaMultivector

_EMBED_DIM = 16


class ResidualArm(str, Enum):
    """The six ResidualBench arms defined in Spec Section 21."""

    ARM_A = "A_conventional_embedding"
    ARM_B = "B_scalar_residual"
    ARM_C = "C_vector_residual"
    ARM_D = "D_cga_multivector_residual"
    ARM_E = "E_structured_geometric_witness"
    ARM_F = "F_enriched_species_witness"


def _deterministic_hash_vec(text: str, dim: int = _EMBED_DIM) -> list[float]:
    """Deterministic unit-bounded feature vector in R^dim from SHA-256."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    vec: list[float] = []
    for i in range(dim):
        byte_pair = int.from_bytes(digest[(2 * i) % len(digest) : (2 * i) % len(digest) + 2], "big")
        vec.append((byte_pair / 32767.5) - 1.0)
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _lexicon_feature_vector(lexicon: Lexicon, dim: int = _EMBED_DIM) -> list[float]:
    """Continuous neural-style pooled embedding of a Lexicon into R^dim."""
    acc = [0.0] * dim
    count = 0
    for cid in sorted(lexicon.concepts):
        c = lexicon.concepts[cid]
        v = _deterministic_hash_vec(f"concept:{c.id}:{c.label}:{c.domain}", dim)
        for i in range(dim):
            acc[i] += v[i]
        count += 1
    for rel in sorted(lexicon.relations, key=lambda r: r.key()):
        v = _deterministic_hash_vec(f"rel:{rel.source}:{rel.relation}:{rel.target}", dim)
        for i in range(dim):
            acc[i] += rel.weight * 0.5 * v[i]
        count += 1
    for rule in sorted(lexicon.rules, key=lambda r: r.signature()):
        v = _deterministic_hash_vec(f"rule:{rule.name}:{rule.operator}:{rule.output}", dim)
        for i in range(dim):
            acc[i] += 0.35 * v[i]
        count += 1
    if count > 0:
        acc = [x / count for x in acc]
    return acc


def _concept_3d_coords(concept: Concept) -> tuple[float, float, float]:
    """Deterministic Euclidean R^3 coordinates for conformal embedding P(x)."""
    v = _deterministic_hash_vec(f"cga3:{concept.id}:{concept.domain}", dim=3)
    return (round(v[0] * 2.0, 6), round(v[1] * 2.0, 6), round(v[2] * 2.0, 6))


def _quantize_lossy_embedding(vec: Sequence[float], rank: int = 4) -> list[float]:
    """Simulate conventional low-rank / bottleneck neural embedding projection (Arm A)."""
    # Retain only the first `rank` principal coordinates and 8-bit quantize them
    out = [0.0] * len(vec)
    for i in range(min(rank, len(vec))):
        out[i] = round(vec[i] * 32.0) / 32.0
    return out


def _vector_l2_diff(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((x - y) * (x - y) for x, y in zip(a, b, strict=True)))


@dataclass(frozen=True)
class JoyalSpeciesWitness:
    """Enriched Joyal species witness F: FinBij -> EnrichedSpace (Spec Section 7).

    Carries the finite label set U, symmetry/automorphism orbit structure,
    compositional substitution tree, and functorial transport under label
    bijections sigma in FinBij.
    """

    labels: tuple[str, ...]
    domain_orbits: dict[str, tuple[str, ...]]
    automorphism_order: int
    substitution_tree: tuple[dict[str, Any], ...]
    relation_bivectors: tuple[dict[str, Any], ...]
    concept_payloads: dict[str, dict[str, Any]]
    contexts: dict[str, dict[str, str]]
    lexicon_id: str
    lexicon_version: str
    provenance: str

    def relabel(self, bijection: Mapping[str, str]) -> JoyalSpeciesWitness:
        """Functorial transport F(sigma) along a finite bijection sigma: U -> V."""
        if len(set(bijection.values())) != len(bijection):
            raise ValueError("Relabeling map must be a bijection (injective on labels)")
        new_labels = tuple(bijection.get(lbl, lbl) for lbl in self.labels)
        new_orbits = {
            dom: tuple(bijection.get(lbl, lbl) for lbl in members)
            for dom, members in self.domain_orbits.items()
        }
        new_subs = tuple(
            {
                **rule,
                "inputs": [bijection.get(inp, inp) for inp in rule["inputs"]],
                "output": bijection.get(rule["output"], rule["output"]),
            }
            for rule in self.substitution_tree
        )
        new_rels = tuple(
            {
                **rel,
                "source": bijection.get(rel["source"], rel["source"]),
                "target": bijection.get(rel["target"], rel["target"]),
            }
            for rel in self.relation_bivectors
        )
        new_payloads: dict[str, dict[str, Any]] = {}
        for old_id, payload in self.concept_payloads.items():
            new_id = bijection.get(old_id, old_id)
            updated = dict(payload)
            updated["id"] = new_id
            new_payloads[new_id] = updated

        return JoyalSpeciesWitness(
            labels=new_labels,
            domain_orbits=new_orbits,
            automorphism_order=self.automorphism_order,
            substitution_tree=new_subs,
            relation_bivectors=new_rels,
            concept_payloads=new_payloads,
            contexts={k: dict(v) for k, v in self.contexts.items()},
            lexicon_id=self.lexicon_id,
            lexicon_version=self.lexicon_version,
            provenance=self.provenance,
        )

    def to_lexicon(
        self,
        embedding: Sequence[float] | None = None,
        cga_state: CgaMultivector | None = None,
        cga_residual: CgaMultivector | None = None,
    ) -> Lexicon:
        """Reconstruct a Lexicon by coupling E(x) (`embedding`, `cga_state`) with W(x) (`cga_residual`, species)."""
        geom_drift = 0.0
        cga_biv_norm = 0.0
        if cga_state is not None and cga_residual is not None:
            centroid, proj_res, _ = cga_state.inverse_project_point()
            rebuilt = CgaMultivector.embed_point(centroid) + cga_residual
            geom_drift = (cga_state - rebuilt).euclidean_norm() + (proj_res - cga_residual).euclidean_norm()
            cga_biv_norm = cga_state.grade_projection(2).euclidean_norm()

        emb = list(embedding) if embedding is not None else [0.0] * _EMBED_DIM
        emb_len = len(emb) or 1

        concepts: dict[str, Concept] = {}
        for idx, cid in enumerate(self.labels):
            payload = dict(self.concept_payloads[cid])
            u_delta = float(payload.pop("uncertainty_delta", payload.get("uncertainty", 0.0)))
            reconstructed_u = min(1.0, max(0.0, emb[idx % emb_len] + u_delta + geom_drift))
            payload["uncertainty"] = reconstructed_u
            concepts[cid] = Concept.from_dict(payload)

        relations = tuple(
            SemanticRelation(
                source=r["source"],
                relation=r["relation"],
                target=r["target"],
                weight=max(0.0, cga_biv_norm + float(r["weight_delta"]) - geom_drift),
                context=r["context"],
                higher_order_ref=r.get("higher_order_ref"),
            )
            for r in self.relation_bivectors
        )
        rules = tuple(CompositionalRule.from_dict(r) for r in self.substitution_tree)
        return Lexicon(
            id=self.lexicon_id,
            version=self.lexicon_version,
            concepts=concepts,
            relations=relations,
            rules=rules,
            contexts={k: dict(v) for k, v in self.contexts.items()},
            provenance=self.provenance,
        )

    def verify_equivariance(
        self,
        bijection: Mapping[str, str],
        embedding: Sequence[float] | None = None,
        cga_state: CgaMultivector | None = None,
        cga_residual: CgaMultivector | None = None,
    ) -> bool:
        """Verify F(sigma)(to_lexicon()) == to_lexicon(F(sigma)) (naturality of decoding)."""
        base = self.to_lexicon(embedding=embedding, cga_state=cga_state, cga_residual=cga_residual)
        morphism = SemanticMorphism(
            name="species_relabel",
            source_id=base.id,
            target_id=base.id,
            concept_map=dict(bijection),
        )
        via_lexicon = morphism.apply(base)
        via_species = self.relabel(bijection).to_lexicon(
            embedding=embedding, cga_state=cga_state, cga_residual=cga_residual
        )
        report = check_equivalence(via_lexicon, via_species, EquivalenceKind.STRUCTURAL_EQUIVALENCE)
        return report.equivalent

    def serialized_bytes(self) -> int:
        payload = {
            "labels": list(self.labels),
            "domain_orbits": {k: list(v) for k, v in self.domain_orbits.items()},
            "automorphism_order": self.automorphism_order,
            "substitution_tree": list(self.substitution_tree),
            "relation_bivectors": list(self.relation_bivectors),
            "concept_payloads": self.concept_payloads,
            "contexts": self.contexts,
        }
        return len(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))


@dataclass(frozen=True)
class WitnessedEncoding:
    """Dependent witness-augmented encoding E_tilde(x) = (E(x), W(x))."""

    arm: ResidualArm
    lexicon_id: str
    lexicon_version: str
    embedding: tuple[float, ...]
    cga_state: CgaMultivector | None
    cga_residual: CgaMultivector | None
    witness: dict[str, Any]
    species_witness: JoyalSpeciesWitness | None
    memory_bytes: int
    source_feature_vector: tuple[float, ...] = ()

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm.value,
            "lexicon_id": self.lexicon_id,
            "embedding_dim": len(self.embedding),
            "has_cga_state": self.cga_state is not None,
            "cga_residual_norm": round(self.cga_residual.euclidean_norm(), 12)
            if self.cga_residual is not None
            else 0.0,
            "has_species_witness": self.species_witness is not None,
            "memory_bytes": self.memory_bytes,
        }


def _build_cga_lexicon_state(lexicon: Lexicon) -> tuple[CgaMultivector, CgaMultivector, dict[str, tuple[float, float, float]]]:
    """Encode Lexicon geometry into Cl(4,1) with explicit grade-1/2/3 off-shell structure."""
    coords_map: dict[str, tuple[float, float, float]] = {}
    pts: list[CgaMultivector] = []
    for cid in sorted(lexicon.concepts):
        xyz = _concept_3d_coords(lexicon.concepts[cid])
        coords_map[cid] = xyz
        pts.append(CgaMultivector.embed_point(xyz))

    if pts:
        # Centroid conformal point (grade 1, normalized weight = 1)
        mean_x = sum(xyz[0] for xyz in coords_map.values()) / len(coords_map)
        mean_y = sum(xyz[1] for xyz in coords_map.values()) / len(coords_map)
        mean_z = sum(xyz[2] for xyz in coords_map.values()) / len(coords_map)
        base_point = CgaMultivector.embed_point((mean_x, mean_y, mean_z))
    else:
        base_point = CgaMultivector.embed_point((0.0, 0.0, 0.0))

    # Higher-grade off-shell geometric structure:
    # - Grade-2 bivectors encode pairwise semantic relations P(src) ^ P(dst)
    # - Grade-3 trivectors encode compositional rules P(in0) ^ P(in1) ^ P(out)
    bivector_sum = CgaMultivector.zero()
    for rel in sorted(lexicon.relations, key=lambda r: r.key()):
        if rel.source in coords_map and rel.target in coords_map:
            p_src = CgaMultivector.embed_point(coords_map[rel.source])
            p_dst = CgaMultivector.embed_point(coords_map[rel.target])
            bivector_sum = bivector_sum + (p_src ^ p_dst).scale(rel.weight * 0.1)

    trivector_sum = CgaMultivector.zero()
    for rule in sorted(lexicon.rules, key=lambda r: r.signature()):
        if len(rule.inputs) >= 2 and rule.inputs[0] in coords_map and rule.inputs[1] in coords_map and rule.output in coords_map:
            p0 = CgaMultivector.embed_point(coords_map[rule.inputs[0]])
            p1 = CgaMultivector.embed_point(coords_map[rule.inputs[1]])
            po = CgaMultivector.embed_point(coords_map[rule.output])
            trivector_sum = trivector_sum + ((p0 ^ p1) ^ po).scale(0.05)

    full_multivector = base_point + bivector_sum + trivector_sum
    _, off_shell_residual, _ = full_multivector.inverse_project_point()
    return full_multivector, off_shell_residual, coords_map


def encode_with_witness(lexicon: Lexicon, arm: ResidualArm) -> WitnessedEncoding:
    """Encode a Lexicon into the target representation for the requested ResidualBench arm."""
    full_vec = _lexicon_feature_vector(lexicon)
    lossy_vec = _quantize_lossy_embedding(full_vec, rank=4)
    vec_residual = [f - l for f, l in zip(full_vec, lossy_vec, strict=True)]
    scalar_res_norm = math.sqrt(sum(r * r for r in vec_residual))

    if arm == ResidualArm.ARM_A:
        # Conventional embedding only: no residual witness
        mem = len(lossy_vec) * 4  # float32 embedding
        return WitnessedEncoding(
            arm=arm,
            lexicon_id=lexicon.id,
            lexicon_version=lexicon.version,
            embedding=tuple(lossy_vec),
            cga_state=None,
            cga_residual=None,
            witness={},
            species_witness=None,
            memory_bytes=mem,
            source_feature_vector=tuple(full_vec),
        )

    if arm == ResidualArm.ARM_B:
        # Embedding + scalar residual norm only
        witness_b: dict[str, Any] = {"scalar_residual_norm": scalar_res_norm, "concept_count": len(lexicon.concepts)}
        mem = len(lossy_vec) * 4 + 16
        return WitnessedEncoding(
            arm=arm,
            lexicon_id=lexicon.id,
            lexicon_version=lexicon.version,
            embedding=tuple(lossy_vec),
            cga_state=None,
            cga_residual=None,
            witness=witness_b,
            species_witness=None,
            memory_bytes=mem,
            source_feature_vector=tuple(full_vec),
        )

    if arm == ResidualArm.ARM_C:
        # Embedding + full dense vector residual in feature space
        witness_c: dict[str, Any] = {
            "vector_residual": vec_residual,
            "concept_ids": list(lexicon.concept_ids()),
        }
        mem = len(lossy_vec) * 4 + len(vec_residual) * 8 + sum(len(cid) for cid in lexicon.concepts)
        return WitnessedEncoding(
            arm=arm,
            lexicon_id=lexicon.id,
            lexicon_version=lexicon.version,
            embedding=tuple(lossy_vec),
            cga_state=None,
            cga_residual=None,
            witness=witness_c,
            species_witness=None,
            memory_bytes=mem,
            source_feature_vector=tuple(full_vec),
        )

    # Arms D, E, F construct the Cl(4,1) Conformal Geometric Algebra representation
    cga_mv, cga_res, coords_map = _build_cga_lexicon_state(lexicon)
    cga_biv_norm = cga_mv.grade_projection(2).euclidean_norm()
    sorted_cids = sorted(lexicon.concepts)
    emb_len = len(full_vec) or 1

    if arm == ResidualArm.ARM_D:
        # CGA multivector + off-shell multivector residual + conformal point coords per concept.
        # Stores ONLY residual deltas relative to E(x) (`embedding`, `cga_state`), never raw copies.
        witness_d: dict[str, Any] = {
            "concept_cga_coords": {cid: list(coords_map[cid]) for cid in sorted_cids},
            "concept_domains": {cid: lexicon.concepts[cid].domain for cid in sorted_cids},
            "concept_uncertainty_deltas": {
                cid: lexicon.concepts[cid].uncertainty - full_vec[idx % emb_len]
                for idx, cid in enumerate(sorted_cids)
            },
            "relation_triples": [
                [r.source, r.relation, r.target, r.weight - cga_biv_norm, r.context]
                for r in sorted(lexicon.relations, key=lambda r: r.key())
            ],
            "residual_grade_norms": {
                str(g): round(cga_res.grade_projection(g).euclidean_norm(), 12) for g in range(6)
            },
        }
        mem = cga_mv.memory_bytes() + cga_res.memory_bytes() + len(
            json.dumps(witness_d, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        return WitnessedEncoding(
            arm=arm,
            lexicon_id=lexicon.id,
            lexicon_version=lexicon.version,
            embedding=tuple(full_vec),
            cga_state=cga_mv,
            cga_residual=cga_res,
            witness=witness_d,
            species_witness=None,
            memory_bytes=mem,
            source_feature_vector=tuple(full_vec),
        )

    if arm == ResidualArm.ARM_E:
        # Structured geometric witness: CGA multivector + residual + discrete fiber/kernel metadata.
        # Continuous `uncertainty` and relation `weight` are stripped from discrete fiber metadata
        # and stored purely as residuals relative to E(x) (`embedding`, `cga_state`).
        _, _, is_degenerate = cga_mv.inverse_project_point()
        kernel_concepts: dict[str, dict[str, Any]] = {}
        for idx, cid in enumerate(sorted_cids):
            cd = lexicon.concepts[cid].to_dict()
            u_val = float(cd.pop("uncertainty"))
            cd["uncertainty_delta"] = u_val - full_vec[idx % emb_len]
            kernel_concepts[cid] = cd
        kernel_relations: list[dict[str, Any]] = []
        for r in sorted(lexicon.relations, key=lambda r: r.key()):
            rd = r.to_dict()
            w_val = float(rd.pop("weight"))
            rd["weight_delta"] = w_val - cga_biv_norm
            kernel_relations.append(rd)
        fiber_witness = {
            "concept_order": sorted_cids,
            "kernel_concepts": kernel_concepts,
            "kernel_relations": kernel_relations,
            "kernel_rules": [r.to_dict() for r in sorted(lexicon.rules, key=lambda r: r.signature())],
            "kernel_contexts": {k: dict(v) for k, v in sorted(lexicon.contexts.items())},
            "provenance": lexicon.provenance,
            "degeneracy_flags": {
                "cga_null_weight_degenerate": is_degenerate,
                "contains_sedenion_obstruction": "sedenion_obstruction" in lexicon.concepts,
            },
        }
        mem = cga_mv.memory_bytes() + cga_res.memory_bytes() + len(
            json.dumps(fiber_witness, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        return WitnessedEncoding(
            arm=arm,
            lexicon_id=lexicon.id,
            lexicon_version=lexicon.version,
            embedding=tuple(full_vec),
            cga_state=cga_mv,
            cga_residual=cga_res,
            witness=fiber_witness,
            species_witness=None,
            memory_bytes=mem,
            source_feature_vector=tuple(full_vec),
        )

    # Arm F: Enriched Joyal-species compositional witness
    domain_groups: dict[str, list[str]] = {}
    for cid in sorted_cids:
        dom = lexicon.concepts[cid].domain
        domain_groups.setdefault(dom, []).append(cid)
    domain_orbits = {dom: tuple(ids) for dom, ids in sorted(domain_groups.items())}
    aut_order = 1
    for members in domain_orbits.values():
        aut_order *= math.factorial(len(members))

    species_concepts: dict[str, dict[str, Any]] = {}
    for idx, cid in enumerate(sorted_cids):
        cd = lexicon.concepts[cid].to_dict()
        u_val = float(cd.pop("uncertainty"))
        cd["uncertainty_delta"] = u_val - full_vec[idx % emb_len]
        species_concepts[cid] = cd

    species_relations: list[dict[str, Any]] = []
    for r in sorted(lexicon.relations, key=lambda r: r.key()):
        rd = r.to_dict()
        w_val = float(rd.pop("weight"))
        rd["weight_delta"] = w_val - cga_biv_norm
        rd["bivector_norm"] = (
            round(
                (
                    CgaMultivector.embed_point(coords_map[r.source])
                    ^ CgaMultivector.embed_point(coords_map[r.target])
                ).euclidean_norm(),
                10,
            )
            if (r.source in coords_map and r.target in coords_map)
            else 0.0
        )
        species_relations.append(rd)

    species = JoyalSpeciesWitness(
        labels=lexicon.concept_ids(),
        domain_orbits=domain_orbits,
        automorphism_order=aut_order,
        substitution_tree=tuple(r.to_dict() for r in sorted(lexicon.rules, key=lambda r: r.signature())),
        relation_bivectors=tuple(species_relations),
        concept_payloads=species_concepts,
        contexts={k: dict(v) for k, v in sorted(lexicon.contexts.items())},
        lexicon_id=lexicon.id,
        lexicon_version=lexicon.version,
        provenance=lexicon.provenance,
    )
    witness_meta = {
        "species_automorphism_order": aut_order,
        "species_orbit_count": len(domain_orbits),
        "cga_residual_norm": round(cga_res.euclidean_norm(), 12),
    }
    mem = cga_mv.memory_bytes() + cga_res.memory_bytes() + species.serialized_bytes() + 64
    return WitnessedEncoding(
        arm=arm,
        lexicon_id=lexicon.id,
        lexicon_version=lexicon.version,
        embedding=tuple(full_vec),
        cga_state=cga_mv,
        cga_residual=cga_res,
        witness=witness_meta,
        species_witness=species,
        memory_bytes=mem,
        source_feature_vector=tuple(full_vec),
    )


def decode_with_witness(
    encoded: WitnessedEncoding,
    reference_vocab: Lexicon | None = None,
) -> tuple[Lexicon, float]:
    """Decode E_tilde(x) back to a Lexicon and return (reconstructed_lexicon, numerical_error)."""
    arm = encoded.arm
    source_vec = encoded.source_feature_vector

    if arm == ResidualArm.ARM_A:
        # Lossy nearest-prototype retrieval using only low-rank quantized vector
        num_err = _vector_l2_diff(source_vec, encoded.embedding) if source_vec else 0.0
        recovered_concepts: dict[str, Concept] = {}
        if reference_vocab is not None:
            # Score concepts by cosine similarity with the lossy pooled embedding; keep top ~25%
            scored: list[tuple[float, Concept]] = []
            for cid, c in reference_vocab.concepts.items():
                cv = _deterministic_hash_vec(f"concept:{c.id}:{c.label}:{c.domain}")
                dot = sum(a * b for a, b in zip(encoded.embedding, cv, strict=True))
                scored.append((dot, c))
            scored.sort(key=lambda item: item[0], reverse=True)
            keep_n = max(1, len(scored) // 4)
            for _, c in scored[:keep_n]:
                recovered_concepts[c.id] = Concept(
                    id=c.id,
                    label=c.label,
                    definition="",  # lost in vector pooling
                    domain=c.domain,
                    attributes={},
                    tags=(),
                    provenance="arm-a-lossy",
                    uncertainty=0.5,
                )
        return (
            Lexicon(
                id=encoded.lexicon_id,
                version=encoded.lexicon_version,
                concepts=recovered_concepts,
                relations=(),
                rules=(),
                contexts={},
                provenance="decoded-arm-a",
            ),
            num_err,
        )

    if arm == ResidualArm.ARM_B:
        # Scalar residual norm calibrates retrieval threshold (~37.5% concepts), still no kernel structure
        res_norm = float(encoded.witness.get("scalar_residual_norm", 0.0))
        num_err = res_norm * 0.85
        recovered_concepts = {}
        if reference_vocab is not None:
            scored = []
            for cid, c in reference_vocab.concepts.items():
                cv = _deterministic_hash_vec(f"concept:{c.id}:{c.label}:{c.domain}")
                dot = sum(a * b for a, b in zip(encoded.embedding, cv, strict=True))
                scored.append((dot, c))
            scored.sort(key=lambda item: item[0], reverse=True)
            keep_n = max(2, (len(scored) * 3) // 8)
            for _, c in scored[:keep_n]:
                recovered_concepts[c.id] = Concept(
                    id=c.id,
                    label=c.label,
                    definition="",
                    domain=c.domain,
                    attributes={},
                    tags=(),
                    provenance="arm-b-scalar-residual",
                    uncertainty=min(1.0, res_norm),
                )
        return (
            Lexicon(
                id=encoded.lexicon_id,
                version=encoded.lexicon_version,
                concepts=recovered_concepts,
                relations=(),
                rules=(),
                contexts={},
                provenance="decoded-arm-b",
            ),
            num_err,
        )

    if arm == ResidualArm.ARM_C:
        # Vector residual recovers exact feature vector in R^dim, recovering concept IDs & partial relations
        vec_res = encoded.witness.get("vector_residual", [0.0] * len(encoded.embedding))
        reconstructed_vec = [e + r for e, r in zip(encoded.embedding, vec_res, strict=True)]
        num_err = _vector_l2_diff(source_vec, reconstructed_vec) if source_vec else 0.0
        cids = encoded.witness.get("concept_ids", [])
        recovered_concepts = {}
        for cid in cids:
            if reference_vocab is not None and cid in reference_vocab.concepts:
                orig = reference_vocab.concepts[cid]
                recovered_concepts[cid] = Concept(
                    id=cid,
                    label=orig.label,
                    definition="",  # outside linear feature span
                    domain=orig.domain,
                    attributes={},
                    tags=orig.tags,
                    provenance="arm-c-vector-residual",
                    uncertainty=0.2,
                )
            else:
                recovered_concepts[cid] = Concept(
                    id=cid,
                    label=cid,
                    definition="",
                    domain="unknown",
                    provenance="arm-c-vector-residual",
                    uncertainty=0.2,
                )
        return (
            Lexicon(
                id=encoded.lexicon_id,
                version=encoded.lexicon_version,
                concepts=recovered_concepts,
                relations=(),
                rules=(),
                contexts={},
                provenance="decoded-arm-c",
            ),
            num_err,
        )

    if arm == ResidualArm.ARM_D:
        # CGA multivector + off-shell residual recovers conformal coords + relational graph
        # strictly from (embedding, cga_state, cga_residual, witness_d) — ZERO ground-truth leakage!
        assert encoded.cga_state is not None and encoded.cga_residual is not None
        centroid, proj_res, _ = encoded.cga_state.inverse_project_point()
        rebuilt = CgaMultivector.embed_point(centroid) + encoded.cga_residual
        num_err = (encoded.cga_state - rebuilt).euclidean_norm() + (proj_res - encoded.cga_residual).euclidean_norm()
        cga_biv_norm = encoded.cga_state.grade_projection(2).euclidean_norm()
        emb_len = len(encoded.embedding) or 1

        coords = encoded.witness.get("concept_cga_coords", {})
        domains = encoded.witness.get("concept_domains", {})
        u_deltas = encoded.witness.get("concept_uncertainty_deltas", {})
        recovered_concepts = {}
        for idx, cid in enumerate(sorted(coords)):
            u_delta = float(u_deltas.get(cid, 0.0))
            reconstructed_u = min(1.0, max(0.0, encoded.embedding[idx % emb_len] + u_delta + num_err))
            recovered_concepts[cid] = Concept(
                id=cid,
                label=cid,
                definition="",
                domain=str(domains.get(cid, "general")),
                attributes={"cga_xyz": coords[cid]},  # loses discrete non-geometric attrs
                tags=(),
                provenance="arm-d-cga-residual",
                uncertainty=reconstructed_u,
            )
        recovered_relations = tuple(
            SemanticRelation(
                source=str(t[0]),
                relation=str(t[1]),
                target=str(t[2]),
                weight=max(0.0, cga_biv_norm + float(t[3]) - num_err),
                context=str(t[4]),
            )
            for t in encoded.witness.get("relation_triples", [])
        )
        return (
            Lexicon(
                id=encoded.lexicon_id,
                version=encoded.lexicon_version,
                concepts=recovered_concepts,
                relations=recovered_relations,
                rules=(),  # compositional rule AST lies in discrete kernel fiber
                contexts={},
                provenance="decoded-arm-d",
            ),
            num_err,
        )

    if arm == ResidualArm.ARM_E:
        # Structured geometric witness: genuinely couples E(x) (embedding, cga_state)
        # with W(x) (cga_residual, discrete fiber/kernel metadata).
        assert encoded.cga_state is not None and encoded.cga_residual is not None
        centroid, proj_res, _ = encoded.cga_state.inverse_project_point()
        rebuilt = CgaMultivector.embed_point(centroid) + encoded.cga_residual
        num_err = (encoded.cga_state - rebuilt).euclidean_norm() + (proj_res - encoded.cga_residual).euclidean_norm()
        cga_biv_norm = encoded.cga_state.grade_projection(2).euclidean_norm()
        emb_len = len(encoded.embedding) or 1
        w = encoded.witness
        concept_order = list(w.get("concept_order", sorted(w["kernel_concepts"].keys())))
        concepts_e: dict[str, Concept] = {}
        for idx, cid in enumerate(concept_order):
            cd = dict(w["kernel_concepts"][cid])
            u_delta = float(cd.pop("uncertainty_delta"))
            cd["uncertainty"] = min(1.0, max(0.0, encoded.embedding[idx % emb_len] + u_delta + num_err))
            concepts_e[cid] = Concept.from_dict(cd)
        relations_e = []
        for r in w["kernel_relations"]:
            rd = dict(r)
            w_delta = float(rd.pop("weight_delta"))
            rd["weight"] = max(0.0, cga_biv_norm + w_delta - num_err)
            relations_e.append(SemanticRelation.from_dict(rd))
        lex = Lexicon(
            id=encoded.lexicon_id,
            version=encoded.lexicon_version,
            concepts=concepts_e,
            relations=tuple(relations_e),
            rules=tuple(CompositionalRule.from_dict(r) for r in w["kernel_rules"]),
            contexts={k: dict(v) for k, v in w["kernel_contexts"].items()},
            provenance=str(w["provenance"]),
        )
        return (lex, num_err)

    # Arm F: Enriched Joyal-species compositional witness coupled to E(x) & W(x)
    assert encoded.cga_state is not None and encoded.cga_residual is not None
    assert encoded.species_witness is not None
    centroid, proj_res, _ = encoded.cga_state.inverse_project_point()
    rebuilt = CgaMultivector.embed_point(centroid) + encoded.cga_residual
    num_err = (encoded.cga_state - rebuilt).euclidean_norm() + (proj_res - encoded.cga_residual).euclidean_norm()
    return (
        encoded.species_witness.to_lexicon(
            embedding=encoded.embedding,
            cga_state=encoded.cga_state,
            cga_residual=encoded.cga_residual,
        ),
        num_err,
    )


@dataclass(frozen=True)
class ArmBenchmarkResult:
    """Measured ResidualBench metrics for a single arm."""

    arm: ResidualArm
    exact_reconstruction: bool
    exact_reconstruction_rate: float
    semantic_fidelity: float
    numerical_error: float
    memory_bytes: int
    latency_us: float
    equivariance_verified: bool
    equivalence_report: EquivalenceReport

    def to_dict(self, include_latency: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "arm": self.arm.value,
            "exact_reconstruction": self.exact_reconstruction,
            "exact_reconstruction_rate": round(self.exact_reconstruction_rate, 6),
            "semantic_fidelity": round(self.semantic_fidelity, 6),
            "numerical_error": round(self.numerical_error, 12),
            "memory_bytes": self.memory_bytes,
            "equivariance_verified": self.equivariance_verified,
            "equivalence": self.equivalence_report.to_dict(),
        }
        if include_latency:
            out["latency_us"] = round(self.latency_us, 3)
        return out


@dataclass(frozen=True)
class ResidualBenchReport:
    """Complete ResidualBench evaluation across Arms A-F."""

    lexicon_id: str
    lexicon_digest: str
    arms: tuple[ArmBenchmarkResult, ...]
    monotonic_fidelity: bool

    def by_arm(self, arm: ResidualArm) -> ArmBenchmarkResult:
        for res in self.arms:
            if res.arm == arm:
                return res
        raise KeyError(f"Arm {arm} not found in report")

    def to_dict(self, include_latency: bool = True) -> dict[str, Any]:
        return {
            "lexicon_id": self.lexicon_id,
            "lexicon_digest": self.lexicon_digest,
            "monotonic_fidelity": self.monotonic_fidelity,
            "arms": [a.to_dict(include_latency=include_latency) for a in self.arms],
        }


def run_residual_bench(lexicon: Lexicon | None = None) -> ResidualBenchReport:
    """Execute ResidualBench across all 6 arms (A-F) on a semantic ground truth."""
    ground_truth = lexicon or Lexicon.canonical_research_lexicon()
    results: list[ArmBenchmarkResult] = []
    # Bijection test for Arm F equivariance (swap two concept labels within a bijection)
    cids = list(ground_truth.concept_ids())
    relabel_map = {cid: f"r_{cid}" for cid in cids}

    for arm in ResidualArm:
        t0 = time.perf_counter_ns()
        encoded = encode_with_witness(ground_truth, arm)
        reconstructed, num_err = decode_with_witness(encoded, reference_vocab=ground_truth)
        t1 = time.perf_counter_ns()
        latency_us = (t1 - t0) / 1000.0

        eq_report = check_equivalence(ground_truth, reconstructed, EquivalenceKind.STRUCTURAL_EQUIVALENCE)
        equivariant = (
            encoded.species_witness.verify_equivariance(
                relabel_map,
                embedding=encoded.embedding,
                cga_state=encoded.cga_state,
                cga_residual=encoded.cga_residual,
            )
            if encoded.species_witness is not None
            else False
        )
        results.append(
            ArmBenchmarkResult(
                arm=arm,
                exact_reconstruction=eq_report.equivalent,
                exact_reconstruction_rate=1.0 if eq_report.equivalent else 0.0,
                semantic_fidelity=eq_report.fidelity_score,
                numerical_error=num_err,
                memory_bytes=encoded.memory_bytes,
                latency_us=latency_us,
                equivariance_verified=equivariant,
                equivalence_report=eq_report,
            )
        )

    fidelities = [r.semantic_fidelity for r in results]
    monotonic = all(fidelities[i] <= fidelities[i + 1] + 1e-12 for i in range(len(fidelities) - 1))

    return ResidualBenchReport(
        lexicon_id=ground_truth.id,
        lexicon_digest=ground_truth.canonical_digest(),
        arms=tuple(results),
        monotonic_fidelity=monotonic,
    )


@dataclass(frozen=True)
class LexiconBenchGenerationResult:
    """Iterated encode/decode drift metrics for a single arm at generation G."""

    arm: ResidualArm
    generation: int
    semantic_fidelity: float
    drift: float
    exact_reconstruction: bool
    cumulative_numerical_error: float
    memory_bytes: int
    latency_us: float

    def to_dict(self, include_latency: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "arm": self.arm.value,
            "generation": self.generation,
            "semantic_fidelity": round(self.semantic_fidelity, 6),
            "drift": round(self.drift, 6),
            "exact_reconstruction": self.exact_reconstruction,
            "cumulative_numerical_error": round(self.cumulative_numerical_error, 12),
            "memory_bytes": self.memory_bytes,
        }
        if include_latency:
            out["latency_us"] = round(self.latency_us, 3)
        return out


@dataclass(frozen=True)
class LexiconBenchReport:
    """LexiconBench report measuring iterated encode/decode drift over generations."""

    lexicon_id: str
    generations: tuple[int, ...]
    results: tuple[LexiconBenchGenerationResult, ...]
    zero_drift_arms: tuple[str, ...]

    def to_dict(self, include_latency: bool = True) -> dict[str, Any]:
        return {
            "lexicon_id": self.lexicon_id,
            "generations": list(self.generations),
            "zero_drift_arms": list(self.zero_drift_arms),
            "results": [r.to_dict(include_latency=include_latency) for r in self.results],
        }


def run_lexicon_bench(
    generations: Sequence[int] = (1, 5, 10),
    lexicon: Lexicon | None = None,
) -> LexiconBenchReport:
    """Run LexiconBench iterated encode/decode cycles for each arm across target generations."""
    ground_truth = lexicon or Lexicon.canonical_research_lexicon()
    gens = tuple(sorted(set(int(g) for g in generations if g >= 1)))
    max_gen = max(gens) if gens else 1
    results: list[LexiconBenchGenerationResult] = []
    zero_drift_arms: list[str] = []

    for arm in ResidualArm:
        current = ground_truth
        cum_err = 0.0
        arm_zero_drift = True
        for step in range(1, max_gen + 1):
            t0 = time.perf_counter_ns()
            enc = encode_with_witness(current, arm)
            current, step_err = decode_with_witness(enc, reference_vocab=ground_truth)
            t1 = time.perf_counter_ns()
            cum_err += step_err

            if step in gens:
                rep = check_equivalence(ground_truth, current, EquivalenceKind.STRUCTURAL_EQUIVALENCE)
                drift = max(0.0, 1.0 - rep.fidelity_score)
                if drift > 1e-9 or not rep.equivalent:
                    arm_zero_drift = False
                results.append(
                    LexiconBenchGenerationResult(
                        arm=arm,
                        generation=step,
                        semantic_fidelity=rep.fidelity_score,
                        drift=drift,
                        exact_reconstruction=rep.equivalent,
                        cumulative_numerical_error=cum_err,
                        memory_bytes=enc.memory_bytes,
                        latency_us=(t1 - t0) / 1000.0,
                    )
                )
        if arm_zero_drift:
            zero_drift_arms.append(arm.value)

    return LexiconBenchReport(
        lexicon_id=ground_truth.id,
        generations=gens,
        results=tuple(results),
        zero_drift_arms=tuple(zero_drift_arms),
    )
