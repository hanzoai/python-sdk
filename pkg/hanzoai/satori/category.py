"""Category-Theoretic Pushout Editing, Simplicial Betti/Horn Discovery,
and Hopf/Witt Obstruction Diagnostics for Zen 8 / Satori (Phase 2).

Implements:
1. Categorical Pushout Knowledge Editing (L_1 |_|_L_0 L_2) with explicit
   coprojections, square commutativity, universal-property mediating morphism
   verification, and first-class ObstructionWitness emission on conflicts.
2. Exact F_2 Simplicial Homology (Betti numbers beta_0, beta_1 via Gaussian
   elimination over boundary matrices d_1, d_2) and Open 2-Horn (Lambda_1^2)
   Knowledge-Discovery Hypothesis Ranking.
3. Campaigns 05 & 06 Diagnostics:
   - Hopf / Mobius Z_2-twisted cocycle bundle obstruction (local sections exist
     on U_+, U_- yet no global section exists -> TOPOLOGICAL_OBSTRUCTION)
   - Split-signature Witt isotropic null-cone diagnostics in Cl(4,1)
     (e_0^2 = e_inf^2 = 0, e_0 . e_inf = -1, hyperbolic idempotents).
"""

from __future__ import annotations

import json
import math
import hashlib
from typing import Any, Mapping, Sequence
from dataclasses import field, dataclass

from hanzoai.satori.horns import ObstructionKind, ObstructionWitness
from hanzoai.satori.lexicon import (
    Concept,
    Lexicon,
    SemanticMorphism,
    SemanticRelation,
    CompositionalRule,
)
from hanzoai.satori.geometry import CgaMultivector


def _canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# 1. Categorical Pushout Knowledge Editing: L_1 |_|_L_0 L_2
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PushoutResult:
    """Outcome of categorical pushout knowledge editing L_1 |_|_L_0 L_2."""

    succeeded: bool
    amalgamated: Lexicon | None
    coprojection_left: SemanticMorphism | None
    coprojection_right: SemanticMorphism | None
    commutativity_verified: bool
    universal_property_verified: bool
    obstruction: ObstructionWitness | None
    added_concepts_left: tuple[str, ...] = ()
    added_concepts_right: tuple[str, ...] = ()
    edited_concepts: tuple[str, ...] = ()
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.digest:
            computed = _canonical_sha256(
                {
                    "succeeded": self.succeeded,
                    "amalgamated_digest": self.amalgamated.canonical_digest()
                    if self.amalgamated is not None
                    else None,
                    "commutativity_verified": self.commutativity_verified,
                    "universal_property_verified": self.universal_property_verified,
                    "obstruction_digest": self.obstruction.digest if self.obstruction is not None else None,
                    "added_concepts_left": list(self.added_concepts_left),
                    "added_concepts_right": list(self.added_concepts_right),
                    "edited_concepts": list(self.edited_concepts),
                }
            )
            object.__setattr__(self, "digest", computed)

    def mediating_morphism(
        self,
        h_left: SemanticMorphism,
        h_right: SemanticMorphism,
        *,
        left_lexicon: Lexicon,
        right_lexicon: Lexicon,
        name: str = "pushout_mediating_u",
    ) -> SemanticMorphism:
        """Compute the unique mediating morphism u: (L_1 |_|_L_0 L_2) -> Z for a cocone (h_left, h_right).

        Verifies both universal-property triangle identities:
            u o i_left == h_left   and   u o i_right == h_right.
        Raises ValueError if (h_left, h_right) fails cocone compatibility.
        """
        if not self.succeeded or self.amalgamated is None:
            raise ValueError("Cannot construct mediating morphism from an obstructed pushout")
        if self.coprojection_left is None or self.coprojection_right is None:
            raise ValueError("Missing coprojections on pushout result")
        if h_left.target_id != h_right.target_id:
            raise ValueError(
                f"Cocone target mismatch: '{h_left.target_id}' != '{h_right.target_id}'"
            )

        i_left = self.coprojection_left
        i_right = self.coprojection_right
        u_concepts: dict[str, str] = {}

        for cid in sorted(left_lexicon.concepts):
            p_cid = i_left.concept_map.get(cid, cid)
            z_cid = h_left.concept_map.get(cid, cid)
            if p_cid in u_concepts and u_concepts[p_cid] != z_cid:
                raise ValueError(
                    f"Cocone incompatible on left concept '{cid}' -> '{p_cid}': "
                    f"'{u_concepts[p_cid]}' != '{z_cid}'"
                )
            u_concepts[p_cid] = z_cid

        for cid in sorted(right_lexicon.concepts):
            p_cid = i_right.concept_map.get(cid, cid)
            z_cid = h_right.concept_map.get(cid, cid)
            if p_cid in u_concepts and u_concepts[p_cid] != z_cid:
                raise ValueError(
                    f"Cocone incompatible on identified concept '{p_cid}': "
                    f"left maps to '{u_concepts[p_cid]}', right maps to '{z_cid}'"
                )
            u_concepts[p_cid] = z_cid

        u_relations: dict[str, str] = {}
        for rel in left_lexicon.relations:
            p_rel = i_left.relation_map.get(rel.relation, rel.relation)
            z_rel = h_left.relation_map.get(rel.relation, rel.relation)
            if p_rel in u_relations and u_relations[p_rel] != z_rel:
                raise ValueError(f"Cocone incompatible on left relation '{p_rel}'")
            u_relations[p_rel] = z_rel
        for rel in right_lexicon.relations:
            p_rel = i_right.relation_map.get(rel.relation, rel.relation)
            z_rel = h_right.relation_map.get(rel.relation, rel.relation)
            if p_rel in u_relations and u_relations[p_rel] != z_rel:
                raise ValueError(f"Cocone incompatible on relation '{p_rel}'")
            u_relations[p_rel] = z_rel

        u = SemanticMorphism(
            name=name,
            source_id=self.amalgamated.id,
            target_id=h_left.target_id,
            concept_map=u_concepts,
            relation_map=u_relations,
            preserves_rules=h_left.preserves_rules and h_right.preserves_rules,
            metadata={"universal_mediating_for": [h_left.name, h_right.name]},
        )

        # Verify triangle commutativity: u o i_left == h_left and u o i_right == h_right
        comp_left = i_left.compose(u)
        comp_right = i_right.compose(u)
        for cid in left_lexicon.concepts:
            if comp_left.concept_map.get(cid, cid) != h_left.concept_map.get(cid, cid):
                raise ValueError(f"Universal-property left triangle failed on '{cid}'")
        for cid in right_lexicon.concepts:
            if comp_right.concept_map.get(cid, cid) != h_right.concept_map.get(cid, cid):
                raise ValueError(f"Universal-property right triangle failed on '{cid}'")
        return u

    def to_dict(self) -> dict[str, Any]:
        return {
            "succeeded": self.succeeded,
            "amalgamated_id": self.amalgamated.id if self.amalgamated is not None else None,
            "amalgamated_digest": self.amalgamated.canonical_digest()
            if self.amalgamated is not None
            else None,
            "commutativity_verified": self.commutativity_verified,
            "universal_property_verified": self.universal_property_verified,
            "added_concepts_left": list(self.added_concepts_left),
            "added_concepts_right": list(self.added_concepts_right),
            "edited_concepts": list(self.edited_concepts),
            "obstruction": self.obstruction.to_dict() if self.obstruction is not None else None,
            "digest": self.digest,
        }


class _UnionFind:
    """Deterministic disjoint-set structure for quotienting pushout equivalence classes."""

    def __init__(self) -> None:
        self._parent: dict[tuple[str, str], tuple[str, str]] = {}

    def add(self, item: tuple[str, str]) -> None:
        if item not in self._parent:
            self._parent[item] = item

    def find(self, item: tuple[str, str]) -> tuple[str, str]:
        self.add(item)
        root = item
        while self._parent[root] != root:
            root = self._parent[root]
        curr = item
        while self._parent[curr] != root:
            nxt = self._parent[curr]
            self._parent[curr] = root
            curr = nxt
        return root

    def union(self, a: tuple[str, str], b: tuple[str, str]) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if ra < rb:
            self._parent[rb] = ra
        else:
            self._parent[ra] = rb

    def classes(self) -> dict[tuple[str, str], list[tuple[str, str]]]:
        groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for item in sorted(self._parent):
            root = self.find(item)
            groups.setdefault(root, []).append(item)
        return groups


def _merge_concept_three_way(
    target_id: str,
    base_c: Concept | None,
    left_c: Concept | None,
    right_c: Concept | None,
) -> tuple[Concept | None, dict[str, Any] | None]:
    """Three-way field-level semantic merge for a concept equivalence class.

    Returns (merged_concept, conflict_evidence). Exactly one of the two is non-None.
    """
    if left_c is None and right_c is None:
        return (None, {"reason": "empty_equivalence_class"})
    if left_c is not None and right_c is None:
        if base_c is None:
            return (
                Concept(
                    id=target_id,
                    label=left_c.label,
                    definition=left_c.definition,
                    domain=left_c.domain,
                    attributes=dict(left_c.attributes),
                    tags=left_c.tags,
                    provenance=left_c.provenance,
                    uncertainty=left_c.uncertainty,
                ),
                None,
            )
        # Right deleted concept present in base: conflict if left also modified it
        if _concept_semantic_payload(left_c) != _concept_semantic_payload(base_c):
            return (
                None,
                {
                    "concept_id": target_id,
                    "conflict": "delete_vs_modify",
                    "left": left_c.to_dict(),
                    "right": None,
                },
            )
        return (None, {"concept_id": target_id, "conflict": "missing_in_right_span"})

    if right_c is not None and left_c is None:
        if base_c is None:
            return (
                Concept(
                    id=target_id,
                    label=right_c.label,
                    definition=right_c.definition,
                    domain=right_c.domain,
                    attributes=dict(right_c.attributes),
                    tags=right_c.tags,
                    provenance=right_c.provenance,
                    uncertainty=right_c.uncertainty,
                ),
                None,
            )
        if _concept_semantic_payload(right_c) != _concept_semantic_payload(base_c):
            return (
                None,
                {
                    "concept_id": target_id,
                    "conflict": "delete_vs_modify",
                    "left": None,
                    "right": right_c.to_dict(),
                },
            )
        return (None, {"concept_id": target_id, "conflict": "missing_in_left_span"})

    assert left_c is not None and right_c is not None
    conflicts: dict[str, Any] = {}

    def _resolve_scalar(field_name: str, b_val: Any, l_val: Any, r_val: Any, tol: float | None = None) -> Any:
        def _eq(x: Any, y: Any) -> bool:
            if tol is not None and isinstance(x, (int, float)) and isinstance(y, (int, float)):
                return abs(float(x) - float(y)) <= tol
            return bool(x == y)

        if _eq(l_val, r_val):
            return l_val
        if base_c is not None:
            if _eq(l_val, b_val):
                return r_val
            if _eq(r_val, b_val):
                return l_val
        conflicts[field_name] = {"base": b_val, "left": l_val, "right": r_val}
        return l_val

    label = _resolve_scalar("label", base_c.label if base_c else None, left_c.label, right_c.label)
    definition = _resolve_scalar(
        "definition", base_c.definition if base_c else None, left_c.definition, right_c.definition
    )
    domain = _resolve_scalar("domain", base_c.domain if base_c else None, left_c.domain, right_c.domain)
    uncertainty = float(
        _resolve_scalar(
            "uncertainty",
            base_c.uncertainty if base_c else None,
            left_c.uncertainty,
            right_c.uncertainty,
            tol=1e-9,
        )
    )

    # Merge tags symmetrically (additions from either branch commute)
    base_tags = set(base_c.tags) if base_c else set()
    left_tags = set(left_c.tags)
    right_tags = set(right_c.tags)
    if base_c is not None:
        kept_base = base_tags & left_tags & right_tags
        added_left = left_tags - base_tags
        added_right = right_tags - base_tags
        merged_tags = tuple(sorted(kept_base | added_left | added_right))
    else:
        merged_tags = tuple(sorted(left_tags | right_tags))

    # Merge attributes key-by-key
    base_attrs = base_c.attributes if base_c else {}
    all_keys = sorted(set(base_attrs) | set(left_c.attributes) | set(right_c.attributes))
    merged_attrs: dict[str, Any] = {}
    for k in all_keys:
        in_b = k in base_attrs
        in_l = k in left_c.attributes
        in_r = k in right_c.attributes
        b_v = base_attrs.get(k)
        l_v = left_c.attributes.get(k)
        r_v = right_c.attributes.get(k)
        if in_l and in_r:
            if l_v == r_v:
                merged_attrs[k] = l_v
            elif in_b and l_v == b_v:
                merged_attrs[k] = r_v
            elif in_b and r_v == b_v:
                merged_attrs[k] = l_v
            else:
                conflicts[f"attributes.{k}"] = {"base": b_v, "left": l_v, "right": r_v}
        elif in_l and not in_r:
            if not in_b:
                merged_attrs[k] = l_v
            elif l_v != b_v:
                conflicts[f"attributes.{k}"] = {"base": b_v, "left": l_v, "right": "<deleted>"}
        elif in_r and not in_l:
            if not in_b:
                merged_attrs[k] = r_v
            elif r_v != b_v:
                conflicts[f"attributes.{k}"] = {"base": b_v, "left": "<deleted>", "right": r_v}

    if conflicts:
        return (None, {"concept_id": target_id, "field_conflicts": conflicts})

    if left_c.provenance == right_c.provenance:
        prov = left_c.provenance
    elif base_c is not None and left_c.provenance == base_c.provenance:
        prov = right_c.provenance
    elif base_c is not None and right_c.provenance == base_c.provenance:
        prov = left_c.provenance
    else:
        prov = f"pushout({left_c.provenance},{right_c.provenance})"

    return (
        Concept(
            id=target_id,
            label=str(label),
            definition=str(definition),
            domain=str(domain),
            attributes=merged_attrs,
            tags=merged_tags,
            provenance=prov,
            uncertainty=uncertainty,
        ),
        None,
    )


def _concept_semantic_payload(c: Concept) -> dict[str, Any]:
    """Compare semantic content of a concept independent of provenance metadata."""
    return {
        "label": c.label,
        "definition": c.definition,
        "domain": c.domain,
        "attributes": dict(sorted(c.attributes.items())),
        "tags": sorted(c.tags),
        "uncertainty": round(c.uncertainty, 9),
    }


def pushout_edit(
    base: Lexicon,
    left: Lexicon,
    right: Lexicon,
    *,
    left_morphism: SemanticMorphism | None = None,
    right_morphism: SemanticMorphism | None = None,
    amalgamated_id: str | None = None,
    amalgamated_version: str | None = None,
    horn_id: str = "pushout-knowledge-edit",
) -> PushoutResult:
    """Compute the categorical pushout L_1 |_|_L_0 L_2 of two knowledge edits over a shared base L_0.

    Verifies:
    1. Span validity (f: L_0 -> L_1, g: L_0 -> L_2)
    2. Compatibility of concurrent edits on concepts, relations, rules, and contexts
    3. Pushout square commutativity: i_left o f == i_right o g
    4. Universal-property mediating-morphism existence and triangle identities

    On any conflicting concurrent edit, emits a machine-checkable
    ObstructionWitness(ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS).
    """
    f = left_morphism or SemanticMorphism(
        name=f"incl_{base.id}_to_{left.id}",
        source_id=base.id,
        target_id=left.id,
        concept_map={cid: cid for cid in base.concepts},
        relation_map={r.relation: r.relation for r in base.relations},
    )
    g = right_morphism or SemanticMorphism(
        name=f"incl_{base.id}_to_{right.id}",
        source_id=base.id,
        target_id=right.id,
        concept_map={cid: cid for cid in base.concepts},
        relation_map={r.relation: r.relation for r in base.relations},
    )

    if f.source_id != base.id or f.target_id != left.id:
        return PushoutResult(
            succeeded=False,
            amalgamated=None,
            coprojection_left=None,
            coprojection_right=None,
            commutativity_verified=False,
            universal_property_verified=False,
            obstruction=ObstructionWitness(
                horn_id=horn_id,
                kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                summary=f"Left span morphism domain/codomain mismatch: {f.source_id}->{f.target_id}",
                conflicting_patches=(base.id, left.id),
                discrepancy_evidence={"expected": [base.id, left.id], "actual": [f.source_id, f.target_id]},
            ),
        )
    if g.source_id != base.id or g.target_id != right.id:
        return PushoutResult(
            succeeded=False,
            amalgamated=None,
            coprojection_left=None,
            coprojection_right=None,
            commutativity_verified=False,
            universal_property_verified=False,
            obstruction=ObstructionWitness(
                horn_id=horn_id,
                kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                summary=f"Right span morphism domain/codomain mismatch: {g.source_id}->{g.target_id}",
                conflicting_patches=(base.id, right.id),
                discrepancy_evidence={"expected": [base.id, right.id], "actual": [g.source_id, g.target_id]},
            ),
        )

    # 1. Build quotient equivalence classes over L_1 (+) L_2 modulo f(c) ~ g(c)
    uf = _UnionFind()
    for cid in left.concepts:
        uf.add(("L", cid))
    for cid in right.concepts:
        uf.add(("R", cid))

    # Also identify same-named newly added concepts across branches so semantic
    # collisions on new IDs are explicitly detected (or cleanly deduplicated if identical).
    shared_new_ids = (set(left.concepts) & set(right.concepts)) - set(f.concept_map.values()) - set(g.concept_map.values())
    for cid in sorted(shared_new_ids):
        uf.union(("L", cid), ("R", cid))

    base_to_class_anchor: dict[str, tuple[str, str]] = {}
    for cid in sorted(base.concepts):
        l_id = f.concept_map.get(cid, cid)
        r_id = g.concept_map.get(cid, cid)
        if l_id not in left.concepts or r_id not in right.concepts:
            return PushoutResult(
                succeeded=False,
                amalgamated=None,
                coprojection_left=None,
                coprojection_right=None,
                commutativity_verified=False,
                universal_property_verified=False,
                obstruction=ObstructionWitness(
                    horn_id=horn_id,
                    kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                    summary=f"Span broken: base concept '{cid}' missing from branch image",
                    conflicting_patches=(left.id, right.id),
                    overlap_keys=(cid,),
                    discrepancy_evidence={
                        "base_concept": cid,
                        "in_left": l_id in left.concepts,
                        "in_right": r_id in right.concepts,
                    },
                ),
            )
        uf.union(("L", l_id), ("R", r_id))
        base_to_class_anchor[cid] = ("L", l_id)

    # Group base concepts by their quotient class root
    root_to_base_ids: dict[tuple[str, str], list[str]] = {}
    for cid, anchor in base_to_class_anchor.items():
        root_to_base_ids.setdefault(uf.find(anchor), []).append(cid)

    classes = uf.classes()
    left_cmap: dict[str, str] = {}
    right_cmap: dict[str, str] = {}
    merged_concepts: dict[str, Concept] = {}
    added_left: list[str] = []
    added_right: list[str] = []
    edited_concepts: list[str] = []
    conflict_list: list[dict[str, Any]] = []

    for root in sorted(classes):
        members = classes[root]
        l_ids = sorted(cid for side, cid in members if side == "L")
        r_ids = sorted(cid for side, cid in members if side == "R")
        b_ids = sorted(root_to_base_ids.get(root, ()))

        # Choose deterministic canonical representative ID in the pushout
        if len(b_ids) == 1:
            rep_id = b_ids[0]
        elif l_ids and r_ids and l_ids[0] == r_ids[0]:
            rep_id = l_ids[0]
        elif b_ids:
            rep_id = b_ids[0]
        elif l_ids:
            rep_id = l_ids[0]
        else:
            rep_id = r_ids[0]

        for lid in l_ids:
            left_cmap[lid] = rep_id
        for rid in r_ids:
            right_cmap[rid] = rep_id

        # Check internal consistency if multiple distinct concepts collapsed into one class
        base_c: Concept | None = base.concepts[b_ids[0]] if b_ids else None
        if len(b_ids) > 1:
            first_b = _concept_semantic_payload(base.concepts[b_ids[0]])
            for other_bid in b_ids[1:]:
                if _concept_semantic_payload(base.concepts[other_bid]) != first_b:
                    conflict_list.append(
                        {"concept_id": rep_id, "conflict": "incompatible_identified_base_concepts", "ids": b_ids}
                    )
                    continue

        left_c: Concept | None = left.concepts[l_ids[0]] if l_ids else None
        for other_lid in l_ids[1:]:
            assert left_c is not None
            if _concept_semantic_payload(left.concepts[other_lid]) != _concept_semantic_payload(left_c):
                conflict_list.append(
                    {"concept_id": rep_id, "conflict": "incompatible_left_quotient", "ids": l_ids}
                )

        right_c: Concept | None = right.concepts[r_ids[0]] if r_ids else None
        for other_rid in r_ids[1:]:
            assert right_c is not None
            if _concept_semantic_payload(right.concepts[other_rid]) != _concept_semantic_payload(right_c):
                conflict_list.append(
                    {"concept_id": rep_id, "conflict": "incompatible_right_quotient", "ids": r_ids}
                )

        merged_c, c_err = _merge_concept_three_way(rep_id, base_c, left_c, right_c)
        if c_err is not None or merged_c is None:
            conflict_list.append(c_err or {"concept_id": rep_id, "conflict": "unknown"})
            continue

        merged_concepts[rep_id] = merged_c
        if base_c is None:
            if left_c is not None and right_c is None:
                added_left.append(rep_id)
            elif right_c is not None and left_c is None:
                added_right.append(rep_id)
            else:
                added_left.append(rep_id)
                added_right.append(rep_id)
        else:
            if _concept_semantic_payload(merged_c) != _concept_semantic_payload(base_c):
                edited_concepts.append(rep_id)

    if conflict_list:
        overlap_keys = tuple(sorted({str(c.get("concept_id", "")) for c in conflict_list if c.get("concept_id")}))
        return PushoutResult(
            succeeded=False,
            amalgamated=None,
            coprojection_left=None,
            coprojection_right=None,
            commutativity_verified=False,
            universal_property_verified=False,
            obstruction=ObstructionWitness(
                horn_id=horn_id,
                kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                summary=f"Pushout obstructed: {len(conflict_list)} conflicting concept edit(s)",
                conflicting_patches=(left.id, right.id),
                overlap_keys=overlap_keys,
                discrepancy_evidence={"concept_conflicts": conflict_list},
            ),
        )

    # 2. Merge SemanticRelations (mapped into pushout concept IDs)
    def _map_rel(rel: SemanticRelation, cmap: Mapping[str, str]) -> SemanticRelation:
        return SemanticRelation(
            source=cmap.get(rel.source, rel.source),
            relation=rel.relation,
            target=cmap.get(rel.target, rel.target),
            weight=rel.weight,
            context=rel.context,
            higher_order_ref=rel.higher_order_ref,
        )

    base_to_pushout_cmap = {
        cid: left_cmap.get(f.concept_map.get(cid, cid), cid) for cid in base.concepts
    }
    base_rels = {r.key(): r for r in (_map_rel(r, base_to_pushout_cmap) for r in base.relations)}
    left_rels = {r.key(): r for r in (_map_rel(r, left_cmap) for r in left.relations)}
    right_rels = {r.key(): r for r in (_map_rel(r, right_cmap) for r in right.relations)}

    all_rel_keys = sorted(set(base_rels) | set(left_rels) | set(right_rels))
    merged_rels: list[SemanticRelation] = []
    rel_conflicts: list[dict[str, Any]] = []

    for rk in all_rel_keys:
        br = base_rels.get(rk)
        lr = left_rels.get(rk)
        rr = right_rels.get(rk)
        if lr is not None and rr is not None:
            same_w = abs(lr.weight - rr.weight) <= 1e-9
            same_ho = lr.higher_order_ref == rr.higher_order_ref
            if same_w and same_ho:
                merged_rels.append(lr)
            elif br is not None and abs(lr.weight - br.weight) <= 1e-9 and lr.higher_order_ref == br.higher_order_ref:
                merged_rels.append(rr)
            elif br is not None and abs(rr.weight - br.weight) <= 1e-9 and rr.higher_order_ref == br.higher_order_ref:
                merged_rels.append(lr)
            else:
                rel_conflicts.append(
                    {
                        "relation_key": list(rk),
                        "base": br.to_dict() if br else None,
                        "left": lr.to_dict(),
                        "right": rr.to_dict(),
                    }
                )
        elif lr is not None and rr is None:
            if br is None:
                merged_rels.append(lr)
            elif abs(lr.weight - br.weight) > 1e-9 or lr.higher_order_ref != br.higher_order_ref:
                rel_conflicts.append(
                    {"relation_key": list(rk), "conflict": "delete_vs_modify", "left": lr.to_dict(), "right": None}
                )
            # Else right deleted an untouched base relation -> omit cleanly
        elif rr is not None and lr is None:
            if br is None:
                merged_rels.append(rr)
            elif abs(rr.weight - br.weight) > 1e-9 or rr.higher_order_ref != br.higher_order_ref:
                rel_conflicts.append(
                    {"relation_key": list(rk), "conflict": "delete_vs_modify", "left": None, "right": rr.to_dict()}
                )

    if rel_conflicts:
        return PushoutResult(
            succeeded=False,
            amalgamated=None,
            coprojection_left=None,
            coprojection_right=None,
            commutativity_verified=False,
            universal_property_verified=False,
            obstruction=ObstructionWitness(
                horn_id=horn_id,
                kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                summary=f"Pushout obstructed: {len(rel_conflicts)} conflicting relation edit(s)",
                conflicting_patches=(left.id, right.id),
                overlap_keys=tuple(sorted(f"{c['relation_key'][0]}->{c['relation_key'][2]}" for c in rel_conflicts)),
                discrepancy_evidence={"relation_conflicts": rel_conflicts},
            ),
        )

    # 3. Merge CompositionalRules by rule name
    def _map_rule(rule: CompositionalRule, cmap: Mapping[str, str]) -> CompositionalRule:
        return CompositionalRule(
            name=rule.name,
            inputs=tuple(cmap.get(i, i) for i in rule.inputs),
            output=cmap.get(rule.output, rule.output),
            operator=rule.operator,
            preserves_invariants=rule.preserves_invariants,
            description=rule.description,
        )

    base_rules = {r.name: _map_rule(r, base_to_pushout_cmap) for r in base.rules}
    left_rules = {r.name: _map_rule(r, left_cmap) for r in left.rules}
    right_rules = {r.name: _map_rule(r, right_cmap) for r in right.rules}

    merged_rules: list[CompositionalRule] = []
    rule_conflicts: list[dict[str, Any]] = []
    for rname in sorted(set(base_rules) | set(left_rules) | set(right_rules)):
        br_rule = base_rules.get(rname)
        lr_rule = left_rules.get(rname)
        rr_rule = right_rules.get(rname)
        if lr_rule is not None and rr_rule is not None:
            if lr_rule.to_dict() == rr_rule.to_dict():
                merged_rules.append(lr_rule)
            elif br_rule is not None and lr_rule.to_dict() == br_rule.to_dict():
                merged_rules.append(rr_rule)
            elif br_rule is not None and rr_rule.to_dict() == br_rule.to_dict():
                merged_rules.append(lr_rule)
            else:
                rule_conflicts.append(
                    {"rule": rname, "left": lr_rule.to_dict(), "right": rr_rule.to_dict()}
                )
        elif lr_rule is not None:
            if br_rule is None:
                merged_rules.append(lr_rule)
            elif lr_rule.to_dict() != br_rule.to_dict():
                rule_conflicts.append({"rule": rname, "conflict": "delete_vs_modify"})
        elif rr_rule is not None:
            if br_rule is None:
                merged_rules.append(rr_rule)
            elif rr_rule.to_dict() != br_rule.to_dict():
                rule_conflicts.append({"rule": rname, "conflict": "delete_vs_modify"})

    if rule_conflicts:
        return PushoutResult(
            succeeded=False,
            amalgamated=None,
            coprojection_left=None,
            coprojection_right=None,
            commutativity_verified=False,
            universal_property_verified=False,
            obstruction=ObstructionWitness(
                horn_id=horn_id,
                kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                summary=f"Pushout obstructed: {len(rule_conflicts)} conflicting rule edit(s)",
                conflicting_patches=(left.id, right.id),
                overlap_keys=tuple(sorted(str(c["rule"]) for c in rule_conflicts)),
                discrepancy_evidence={"rule_conflicts": rule_conflicts},
            ),
        )

    # 4. Merge Contexts
    merged_contexts: dict[str, dict[str, str]] = {}
    ctx_conflicts: list[dict[str, Any]] = []
    for ctx_name in sorted(set(base.contexts) | set(left.contexts) | set(right.contexts)):
        b_ctx = base.contexts.get(ctx_name, {})
        l_ctx = left.contexts.get(ctx_name, {})
        r_ctx = right.contexts.get(ctx_name, {})
        out_ctx: dict[str, str] = {}
        for ck in sorted(set(b_ctx) | set(l_ctx) | set(r_ctx)):
            bv, lv, rv = b_ctx.get(ck), l_ctx.get(ck), r_ctx.get(ck)
            if lv is not None and rv is not None:
                if lv == rv:
                    out_ctx[ck] = lv
                elif bv is not None and lv == bv:
                    out_ctx[ck] = rv
                elif bv is not None and rv == bv:
                    out_ctx[ck] = lv
                else:
                    ctx_conflicts.append({"context": ctx_name, "key": ck, "left": lv, "right": rv})
            elif lv is not None and bv is None:
                out_ctx[ck] = lv
            elif rv is not None and bv is None:
                out_ctx[ck] = rv
            elif lv is not None and bv is not None and lv != bv:
                ctx_conflicts.append({"context": ctx_name, "key": ck, "left": lv, "right": None})
            elif rv is not None and bv is not None and rv != bv:
                ctx_conflicts.append({"context": ctx_name, "key": ck, "left": None, "right": rv})
        if out_ctx:
            merged_contexts[ctx_name] = out_ctx

    if ctx_conflicts:
        return PushoutResult(
            succeeded=False,
            amalgamated=None,
            coprojection_left=None,
            coprojection_right=None,
            commutativity_verified=False,
            universal_property_verified=False,
            obstruction=ObstructionWitness(
                horn_id=horn_id,
                kind=ObstructionKind.INCOMPATIBLE_SEMANTIC_CONSTRAINTS,
                summary=f"Pushout obstructed: {len(ctx_conflicts)} conflicting context edit(s)",
                conflicting_patches=(left.id, right.id),
                overlap_keys=tuple(sorted(f"{c['context']}.{c['key']}" for c in ctx_conflicts)),
                discrepancy_evidence={"context_conflicts": ctx_conflicts},
            ),
        )

    # 5. Construct amalgamated lexicon and coprojections i_left, i_right
    out_id = amalgamated_id or f"pushout({left.id},{right.id})"
    out_ver = amalgamated_version or base.version
    amalgamated = Lexicon(
        id=out_id,
        version=out_ver,
        concepts=merged_concepts,
        relations=tuple(sorted(merged_rels, key=lambda r: r.key())),
        rules=tuple(sorted(merged_rules, key=lambda r: r.signature())),
        contexts=merged_contexts,
        provenance=f"pushout({left.id},{right.id}|base={base.id})",
    )

    i_left = SemanticMorphism(
        name=f"coproj_left_{left.id}_to_{out_id}",
        source_id=left.id,
        target_id=out_id,
        concept_map=dict(sorted(left_cmap.items())),
        relation_map={r.relation: r.relation for r in left.relations},
        preserves_rules=True,
        metadata={"role": "pushout_coprojection_left"},
    )
    i_right = SemanticMorphism(
        name=f"coproj_right_{right.id}_to_{out_id}",
        source_id=right.id,
        target_id=out_id,
        concept_map=dict(sorted(right_cmap.items())),
        relation_map={r.relation: r.relation for r in right.relations},
        preserves_rules=True,
        metadata={"role": "pushout_coprojection_right"},
    )

    # 6. Verify pushout square commutativity: i_left o f == i_right o g
    left_path = f.compose(i_left)
    right_path = g.compose(i_right)
    commutes = all(
        left_path.concept_map.get(cid, cid) == right_path.concept_map.get(cid, cid)
        for cid in base.concepts
    )

    result = PushoutResult(
        succeeded=True,
        amalgamated=amalgamated,
        coprojection_left=i_left,
        coprojection_right=i_right,
        commutativity_verified=commutes,
        universal_property_verified=False,
        obstruction=None,
        added_concepts_left=tuple(sorted(added_left)),
        added_concepts_right=tuple(sorted(added_right)),
        edited_concepts=tuple(sorted(edited_concepts)),
    )

    # Verify universal property on the canonical self-cocone (i_left, i_right) -> u = id_P
    u_self = result.mediating_morphism(
        i_left,
        i_right,
        left_lexicon=left,
        right_lexicon=right,
        name="verify_universal_self_identity",
    )
    up_ok = commutes and all(
        u_self.concept_map.get(cid, cid) == cid for cid in amalgamated.concepts
    )

    return PushoutResult(
        succeeded=True,
        amalgamated=amalgamated,
        coprojection_left=i_left,
        coprojection_right=i_right,
        commutativity_verified=commutes,
        universal_property_verified=up_ok,
        obstruction=None,
        added_concepts_left=tuple(sorted(added_left)),
        added_concepts_right=tuple(sorted(added_right)),
        edited_concepts=tuple(sorted(edited_concepts)),
    )


# ---------------------------------------------------------------------------
# 2. Exact F_2 Simplicial Homology (Betti Numbers) & Open 2-Horn Discovery
# ---------------------------------------------------------------------------


def _gf2_rank(columns: Sequence[int]) -> int:
    """Exact rank over F_2 via bitmask Gaussian elimination (zero floating-point error)."""
    basis: dict[int, int] = {}
    for col in columns:
        x = col
        while x:
            pivot = x.bit_length() - 1
            if pivot in basis:
                x ^= basis[pivot]
            else:
                basis[pivot] = x
                break
    return len(basis)


@dataclass(frozen=True)
class BettiNumbers:
    """Exact F_2 simplicial homology invariants (beta_0, beta_1) of a Lexicon 2-skeleton."""

    lexicon_id: str
    vertices: int
    edges: int
    triangles: int
    rank_d1: int
    rank_d2: int
    beta_0: int
    beta_1: int
    euler_characteristic_2skel: int
    chain_complex_valid: bool
    connected_components: tuple[tuple[str, ...], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "lexicon_id": self.lexicon_id,
            "vertices": self.vertices,
            "edges": self.edges,
            "triangles": self.triangles,
            "rank_d1": self.rank_d1,
            "rank_d2": self.rank_d2,
            "beta_0": self.beta_0,
            "beta_1": self.beta_1,
            "euler_characteristic_2skel": self.euler_characteristic_2skel,
            "chain_complex_valid": self.chain_complex_valid,
            "connected_components": [list(comp) for comp in self.connected_components],
        }


def compute_betti_numbers(lexicon: Lexicon) -> BettiNumbers:
    """Compute exact beta_0 and beta_1 over F_2 via simplicial boundary matrices d_1, d_2.

    Builds the 2-skeleton of the clique (flag) complex of the lexicon's concept-relation
    graph:
      - C_0: concepts (0-simplices)
      - C_1: undirected simple edges {u, v} from relations (1-simplices)
      - C_2: filled triangles {u, v, w} where all 3 edges lie in C_1 (2-simplices)
    Computes exact F_2 ranks of d_1: C_1 -> C_0 and d_2: C_2 -> C_1, verifies the chain
    complex identity d_1 o d_2 == 0 (mod 2), and returns:
      beta_0 = |C_0| - rank(d_1)
      beta_1 = (|C_1| - rank(d_1)) - rank(d_2)
    """
    verts = sorted(lexicon.concepts.keys())
    v_idx = {v: i for i, v in enumerate(verts)}
    n_v = len(verts)

    edge_set: set[tuple[int, int]] = set()
    adj: dict[int, set[int]] = {i: set() for i in range(n_v)}
    for rel in lexicon.relations:
        if rel.source in v_idx and rel.target in v_idx and rel.source != rel.target:
            u, v = v_idx[rel.source], v_idx[rel.target]
            edge = (u, v) if u < v else (v, u)
            edge_set.add(edge)
            adj[u].add(v)
            adj[v].add(u)

    edges = sorted(edge_set)
    e_idx = {e: i for i, e in enumerate(edges)}
    n_e = len(edges)

    # Boundary matrix d_1: C_1 -> C_0 over F_2 (each column has bits u and v set)
    d1_cols = [(1 << u) | (1 << v) for u, v in edges]

    # 2-simplices (triangles {u, v, w} with u < v < w)
    triangles: list[tuple[int, int, int]] = []
    for u, v in edges:
        common = adj[u] & adj[v]
        for w in sorted(common):
            if w > v:
                triangles.append((u, v, w))
    n_f = len(triangles)

    # Boundary matrix d_2: C_2 -> C_1 over F_2
    d2_cols: list[int] = []
    for u, v, w in triangles:
        e_uv = e_idx[(u, v)]
        e_uw = e_idx[(u, w)]
        e_vw = e_idx[(v, w)]
        d2_cols.append((1 << e_uv) | (1 << e_uw) | (1 << e_vw))

    # Verify chain complex condition d_1 o d_2 == 0 (mod 2)
    chain_valid = True
    for col in d2_cols:
        prod = 0
        tmp = col
        while tmp:
            lsb = tmp & -tmp
            edge_pos = lsb.bit_length() - 1
            prod ^= d1_cols[edge_pos]
            tmp ^= lsb
        if prod != 0:
            chain_valid = False
            break

    rank_d1 = _gf2_rank(d1_cols)
    rank_d2 = _gf2_rank(d2_cols)
    beta_0 = n_v - rank_d1
    beta_1 = (n_e - rank_d1) - rank_d2

    # Deterministic connected-component partition for diagnostics
    visited: set[int] = set()
    components: list[tuple[str, ...]] = []
    for i in range(n_v):
        if i in visited:
            continue
        stack = [i]
        comp: list[int] = []
        while stack:
            curr = stack.pop()
            if curr in visited:
                continue
            visited.add(curr)
            comp.append(curr)
            for nb in sorted(adj[curr], reverse=True):
                if nb not in visited:
                    stack.append(nb)
        components.append(tuple(sorted(verts[idx] for idx in comp)))
    components.sort()

    return BettiNumbers(
        lexicon_id=lexicon.id,
        vertices=n_v,
        edges=n_e,
        triangles=n_f,
        rank_d1=rank_d1,
        rank_d2=rank_d2,
        beta_0=beta_0,
        beta_1=beta_1,
        euler_characteristic_2skel=n_v - n_e + n_f,
        chain_complex_valid=chain_valid,
        connected_components=tuple(components),
    )


@dataclass(frozen=True)
class OpenHornHypothesis:
    """An unfilled inner 2-horn Lambda_1^2 (A -> B -> C missing direct A -> C)."""

    horn_id: str
    source: str
    middle: str
    target: str
    left_relation: str
    right_relation: str
    proposed_relation: str
    proposed_weight: float
    score: float
    context: str
    crosses_domains: bool
    rule_supported: bool

    def to_relation(self) -> SemanticRelation:
        """Materialize this open-horn filler as a direct SemanticRelation A -> C."""
        return SemanticRelation(
            source=self.source,
            relation=self.proposed_relation,
            target=self.target,
            weight=self.proposed_weight,
            context=self.context,
            higher_order_ref=f"filled_horn:{self.horn_id}",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "horn_id": self.horn_id,
            "source": self.source,
            "middle": self.middle,
            "target": self.target,
            "left_relation": self.left_relation,
            "right_relation": self.right_relation,
            "proposed_relation": self.proposed_relation,
            "proposed_weight": round(self.proposed_weight, 6),
            "score": round(self.score, 6),
            "context": self.context,
            "crosses_domains": self.crosses_domains,
            "rule_supported": self.rule_supported,
        }


def discover_open_horns(lexicon: Lexicon) -> tuple[OpenHornHypothesis, ...]:
    """Extract all unfilled inner 2-horns Lambda_1^2 (A -> B -> C missing A -> C) ranked by score."""
    valid_ids = set(lexicon.concepts.keys())
    direct_pairs: set[tuple[str, str]] = set()
    outgoing: dict[str, list[SemanticRelation]] = {}
    degree: dict[str, int] = {cid: 0 for cid in valid_ids}

    for rel in sorted(lexicon.relations, key=lambda r: r.key()):
        if rel.source in valid_ids and rel.target in valid_ids and rel.source != rel.target:
            direct_pairs.add((rel.source, rel.target))
            outgoing.setdefault(rel.source, []).append(rel)
            degree[rel.source] = degree.get(rel.source, 0) + 1
            degree[rel.target] = degree.get(rel.target, 0) + 1

    rule_triples: set[tuple[str, str]] = set()
    for rule in lexicon.rules:
        for inp in rule.inputs:
            rule_triples.add((inp, rule.output))

    max_deg = max(degree.values(), default=1) or 1
    seen_keys: set[tuple[str, str, str, str, str]] = set()
    hypotheses: list[OpenHornHypothesis] = []

    for src in sorted(outgoing):
        for r1 in outgoing[src]:
            mid = r1.target
            for r2 in outgoing.get(mid, ()):
                dst = r2.target
                if dst == src or dst == mid:
                    continue
                if (src, dst) in direct_pairs:
                    continue
                dedup_key = (src, mid, dst, r1.relation, r2.relation)
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                w_prod = max(0.0, min(1.0, r1.weight * r2.weight))
                c_src = lexicon.concepts[src]
                c_dst = lexicon.concepts[dst]
                crosses_domains = c_src.domain != c_dst.domain
                rule_supported = (src, dst) in rule_triples or (mid, dst) in rule_triples
                hub_centrality = (degree.get(src, 0) + degree.get(mid, 0) + degree.get(dst, 0)) / (3.0 * max_deg)

                score = (
                    0.50 * w_prod
                    + 0.20 * hub_centrality
                    + (0.15 if rule_supported else 0.0)
                    + (0.15 if crosses_domains else 0.05)
                )
                ctx = r1.context if r1.context == r2.context else f"{r1.context}+{r2.context}"
                hypotheses.append(
                    OpenHornHypothesis(
                        horn_id=f"horn2:{src}->{mid}->{dst}",
                        source=src,
                        middle=mid,
                        target=dst,
                        left_relation=r1.relation,
                        right_relation=r2.relation,
                        proposed_relation=f"{r1.relation}_o_{r2.relation}",
                        proposed_weight=round(w_prod, 6),
                        score=round(min(1.0, score), 6),
                        context=ctx,
                        crosses_domains=crosses_domains,
                        rule_supported=rule_supported,
                    )
                )

    hypotheses.sort(
        key=lambda h: (-h.score, h.source, h.middle, h.target, h.left_relation, h.right_relation)
    )
    return tuple(hypotheses)


# ---------------------------------------------------------------------------
# 3. Campaigns 05 & 06: Hopf/Mobius Twisted-Cocycle & Witt Null-Cone Diagnostics
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TwistedCocycleDiagnostic:
    """Campaign 05 diagnostic: Z_2-twisted Mobius / Hopf bundle topological obstruction."""

    campaign: str
    local_sections_exist: bool
    global_section_exists: bool
    mobius_holonomy: int
    mobius_valid_global_assignments: int
    trivial_bundle_valid_assignments: int
    hopf_chern_winding_number: int
    obstruction: ObstructionWitness
    verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "campaign": self.campaign,
            "local_sections_exist": self.local_sections_exist,
            "global_section_exists": self.global_section_exists,
            "mobius_holonomy": self.mobius_holonomy,
            "mobius_valid_global_assignments": self.mobius_valid_global_assignments,
            "trivial_bundle_valid_assignments": self.trivial_bundle_valid_assignments,
            "hopf_chern_winding_number": self.hopf_chern_winding_number,
            "obstruction": self.obstruction.to_dict(),
            "verified": self.verified,
        }


def verify_twisted_cocycle_obstruction(
    horn_id: str = "campaign05-hopf-mobius-twisted-cocycle",
) -> TwistedCocycleDiagnostic:
    """Verify Campaign 05 Hopf/Mobius twisted-cocycle obstruction.

    Constructs the two-hemisphere cover {U_+, U_-} with overlap {east, west}:
    - On each contractible hemisphere U_+ and U_-, non-vanishing local sections exist.
    - Under the Z_2 transition cocycle g_{+-}(east) = +1, g_{+-}(west) = -1
      (holonomy w_1 = -1), exhaustive enumeration over all (s_+, s_-) in {+1, -1}^2
      proves ZERO untwisted global non-vanishing sections satisfy s_+ = g_{+-}(p) * s_-.
    - Contrasts with the trivial untwisted bundle (g_{+-} = +1 everywhere, 2 global sections)
      and verifies the complex Hopf U(1) transition g_{+-}(theta) = exp(i*theta) on S^1
      has first Chern winding number c_1 = +1 != 0.
    Emits ObstructionWitness(ObstructionKind.TOPOLOGICAL_OBSTRUCTION).
    """
    # Local non-vanishing sections on U_+ and U_-
    local_plus = {"north": 1, "east": 1, "west": 1}
    local_minus = {"south": 1, "east": 1, "west": 1}
    local_sections_exist = all(v != 0 for v in local_plus.values()) and all(v != 0 for v in local_minus.values())

    # Mobius Z_2 transition cocycle g_{+-}: U_+ cap U_- -> {+1, -1}
    g_twisted = {"east": 1, "west": -1}
    g_trivial = {"east": 1, "west": 1}

    mobius_holonomy = g_twisted["east"] * g_twisted["west"]

    # Exhaustive check over all constant non-vanishing hemisphere sections (s_+, s_-) in {+1, -1}^2
    twisted_solutions = [
        (s_p, s_m)
        for s_p in (1, -1)
        for s_m in (1, -1)
        if all(s_p == g_twisted[pt] * s_m for pt in ("east", "west"))
    ]
    trivial_solutions = [
        (s_p, s_m)
        for s_p in (1, -1)
        for s_m in (1, -1)
        if all(s_p == g_trivial[pt] * s_m for pt in ("east", "west"))
    ]

    # Hopf fibration S^1 -> S^3 -> S^2 equatorial U(1) transition g_{+-}(theta) = e^{i*theta}
    # Compute discrete winding number c_1 = (1 / 2*pi) * sum arg(g(theta_{k+1}) / g(theta_k))
    n_samples = 64
    total_phase = 0.0
    for k in range(n_samples):
        theta0 = 2.0 * math.pi * k / n_samples
        theta1 = 2.0 * math.pi * (k + 1) / n_samples
        z0 = complex(math.cos(theta0), math.sin(theta0))
        z1 = complex(math.cos(theta1), math.sin(theta1))
        ratio = z1 * z0.conjugate()
        total_phase += math.atan2(ratio.imag, ratio.real)
    hopf_winding = round(total_phase / (2.0 * math.pi))

    global_exists = len(twisted_solutions) > 0
    obstruction = ObstructionWitness(
        horn_id=horn_id,
        kind=ObstructionKind.TOPOLOGICAL_OBSTRUCTION,
        summary=(
            "Local non-vanishing sections exist on U_+ and U_-, but Z_2 transition cocycle "
            "(holonomy w_1=-1) and Hopf U(1) transition (c_1=+1) obstruct any global section"
        ),
        conflicting_patches=("U_plus", "U_minus"),
        overlap_keys=("east", "west"),
        discrepancy_evidence={
            "g_twisted": g_twisted,
            "mobius_holonomy": mobius_holonomy,
            "twisted_global_solutions": len(twisted_solutions),
            "trivial_global_solutions": len(trivial_solutions),
            "hopf_chern_winding_number": hopf_winding,
        },
        machine_checkable=True,
    )

    verified = (
        local_sections_exist
        and not global_exists
        and mobius_holonomy == -1
        and len(twisted_solutions) == 0
        and len(trivial_solutions) == 2
        and hopf_winding == 1
        and obstruction.kind == ObstructionKind.TOPOLOGICAL_OBSTRUCTION
    )

    return TwistedCocycleDiagnostic(
        campaign="campaign-05-hopf-obstructions",
        local_sections_exist=local_sections_exist,
        global_section_exists=global_exists,
        mobius_holonomy=mobius_holonomy,
        mobius_valid_global_assignments=len(twisted_solutions),
        trivial_bundle_valid_assignments=len(trivial_solutions),
        hopf_chern_winding_number=hopf_winding,
        obstruction=obstruction,
        verified=verified,
    )


@dataclass(frozen=True)
class WittNullConeDiagnostic:
    """Campaign 06 diagnostic: Cl(4,1) split-signature Witt decomposition & null-cone identities."""

    campaign: str
    algebra: str
    signature: tuple[int, int]
    witt_index: int
    e0_sq_norm: float
    e_inf_sq_norm: float
    e0_dot_e_inf: float
    hyperbolic_bivector_sq_error: float
    idempotent_zero_divisor_error: float
    anisotropic_orthogonality_error: float
    max_null_cone_point_error: float
    probe_points_tested: int
    all_verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "campaign": self.campaign,
            "algebra": self.algebra,
            "signature": list(self.signature),
            "witt_index": self.witt_index,
            "e0_sq_norm": round(self.e0_sq_norm, 12),
            "e_inf_sq_norm": round(self.e_inf_sq_norm, 12),
            "e0_dot_e_inf": round(self.e0_dot_e_inf, 12),
            "hyperbolic_bivector_sq_error": round(self.hyperbolic_bivector_sq_error, 12),
            "idempotent_zero_divisor_error": round(self.idempotent_zero_divisor_error, 12),
            "anisotropic_orthogonality_error": round(self.anisotropic_orthogonality_error, 12),
            "max_null_cone_point_error": round(self.max_null_cone_point_error, 12),
            "probe_points_tested": self.probe_points_tested,
            "all_verified": self.all_verified,
        }


def verify_witt_null_cone(tol: float = 1e-12) -> WittNullConeDiagnostic:
    """Verify Campaign 06 split-signature Witt isotropic structure in Cl(4,1).

    Checks:
      1. e_0^2 = 0 and e_inf^2 = 0 (isotropic null basis of hyperbolic plane H)
      2. e_0 . e_inf = -1 (hyperbolic pairing)
      3. Minkowski bivector E = e_inf ^ e_0 satisfies E^2 = +1
      4. Split-signature Witt idempotents P_+ = 0.5*(1+E), P_- = 0.5*(1-E) satisfy
         P_+^2 = P_+, P_-^2 = P_-, P_+ + P_- = 1, P_+ * P_- = P_- * P_+ = 0
      5. Euclidean anisotropic subspace R^{3,0} = span{e1, e2, e3} is orthogonal to H
      6. Embedded Euclidean points P(x) lie strictly on the null cone P(x)^2 = 0 with P(x) . e_inf = -1.
    """
    e0 = CgaMultivector.e0()
    e_inf = CgaMultivector.e_inf()
    one = CgaMultivector.scalar(1.0)

    e0_sq_norm = (e0 * e0).euclidean_norm()
    e_inf_sq_norm = (e_inf * e_inf).euclidean_norm()
    e0_dot_e_inf = (e0 | e_inf).scalar_part()

    # Hyperbolic Minkowski plane bivector E = e_inf ^ e_0 with E^2 = +1
    hyp_biv = e_inf ^ e0
    hyp_sq_err = ((hyp_biv * hyp_biv) - one).euclidean_norm()

    # Witt idempotent zero-divisor projectors
    p_plus = (one + hyp_biv).scale(0.5)
    p_minus = (one - hyp_biv).scale(0.5)
    idem_err = max(
        ((p_plus * p_plus) - p_plus).euclidean_norm(),
        ((p_minus * p_minus) - p_minus).euclidean_norm(),
        ((p_plus + p_minus) - one).euclidean_norm(),
        (p_plus * p_minus).euclidean_norm(),
        (p_minus * p_plus).euclidean_norm(),
    )

    # Anisotropic Euclidean subspace orthogonality to hyperbolic plane H
    aniso_err = 0.0
    for ei in (CgaMultivector.e1(), CgaMultivector.e2(), CgaMultivector.e3()):
        aniso_err = max(
            aniso_err,
            abs((ei | e0).scalar_part()),
            abs((ei | e_inf).scalar_part()),
            ((ei * ei) - one).euclidean_norm(),
        )

    # Null-cone embedding verification across deterministic probe points
    probes: tuple[tuple[float, float, float], ...] = (
        (0.0, 0.0, 0.0),
        (1.0, -2.0, 3.0),
        (-0.5, 0.75, -1.25),
        (4.0, 0.0, -3.0),
        (0.125, 0.25, 0.5),
    )
    max_pt_err = 0.0
    for pt in probes:
        p = CgaMultivector.embed_point(pt)
        max_pt_err = max(
            max_pt_err,
            (p * p).euclidean_norm(),
            abs((p | e_inf).scalar_part() + 1.0),
        )

    all_ok = (
        e0_sq_norm <= tol
        and e_inf_sq_norm <= tol
        and abs(e0_dot_e_inf + 1.0) <= tol
        and hyp_sq_err <= tol
        and idem_err <= tol
        and aniso_err <= tol
        and max_pt_err <= tol
    )

    return WittNullConeDiagnostic(
        campaign="campaign-06-witt-structures",
        algebra="Cl(4,1)",
        signature=(4, 1),
        witt_index=1,
        e0_sq_norm=e0_sq_norm,
        e_inf_sq_norm=e_inf_sq_norm,
        e0_dot_e_inf=e0_dot_e_inf,
        hyperbolic_bivector_sq_error=hyp_sq_err,
        idempotent_zero_divisor_error=idem_err,
        anisotropic_orthogonality_error=aniso_err,
        max_null_cone_point_error=max_pt_err,
        probe_points_tested=len(probes),
        all_verified=all_ok,
    )
