"""Semantic Universe (L) for the Zen 8 / Satori Collective Recursive Intelligence program.

Models evolving lexicons as objects in a category L of concepts, typed semantic
relations, compositional rules, and context-dependent interpretations, with
explicit semantic morphisms and quantitative equivalence checking.
"""

from __future__ import annotations

import json
import hashlib
from enum import Enum
from typing import Any, Sequence
from dataclasses import field, dataclass


class EquivalenceKind(str, Enum):
    """Explicit equivalence relation `~=` required by Spec Section 4."""

    SYNTACTIC_EQUALITY = "syntactic_equality"
    STRUCTURAL_EQUIVALENCE = "structural_equivalence"
    OBSERVATIONAL_EQUIVALENCE = "observational_equivalence"
    PROPERTY_PRESERVATION = "property_preservation"


@dataclass(frozen=True)
class Concept:
    """A semantic concept with definition, attributes, domain, and provenance."""

    id: str
    label: str
    definition: str
    domain: str = "general"
    attributes: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    provenance: str = "canonical"
    uncertainty: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "definition": self.definition,
            "domain": self.domain,
            "attributes": dict(sorted(self.attributes.items())),
            "tags": list(self.tags),
            "provenance": self.provenance,
            "uncertainty": self.uncertainty,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Concept:
        return cls(
            id=str(data["id"]),
            label=str(data["label"]),
            definition=str(data["definition"]),
            domain=str(data.get("domain", "general")),
            attributes=dict(data.get("attributes", {})),
            tags=tuple(str(t) for t in data.get("tags", ())),
            provenance=str(data.get("provenance", "canonical")),
            uncertainty=float(data.get("uncertainty", 0.0)),
        )


@dataclass(frozen=True)
class SemanticRelation:
    """A typed directed relation (optionally higher-order) between concepts."""

    source: str
    relation: str
    target: str
    weight: float = 1.0
    context: str = "default"
    higher_order_ref: str | None = None

    def key(self) -> tuple[str, str, str, str]:
        return (self.source, self.relation, self.target, self.context)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "relation": self.relation,
            "target": self.target,
            "weight": self.weight,
            "context": self.context,
            "higher_order_ref": self.higher_order_ref,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SemanticRelation:
        return cls(
            source=str(data["source"]),
            relation=str(data["relation"]),
            target=str(data["target"]),
            weight=float(data.get("weight", 1.0)),
            context=str(data.get("context", "default")),
            higher_order_ref=data.get("higher_order_ref"),
        )


@dataclass(frozen=True)
class CompositionalRule:
    """An explicit compositional / operational rule over concepts in L."""

    name: str
    inputs: tuple[str, ...]
    output: str
    operator: str
    preserves_invariants: tuple[str, ...] = ()
    description: str = ""

    def signature(self) -> tuple[str, tuple[str, ...], str, str]:
        return (self.name, self.inputs, self.output, self.operator)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "inputs": list(self.inputs),
            "output": self.output,
            "operator": self.operator,
            "preserves_invariants": list(self.preserves_invariants),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CompositionalRule:
        return cls(
            name=str(data["name"]),
            inputs=tuple(str(i) for i in data.get("inputs", ())),
            output=str(data["output"]),
            operator=str(data["operator"]),
            preserves_invariants=tuple(str(p) for p in data.get("preserves_invariants", ())),
            description=str(data.get("description", "")),
        )


@dataclass(frozen=True)
class Lexicon:
    """An object in the Semantic Universe category L."""

    id: str
    version: str
    concepts: dict[str, Concept]
    relations: tuple[SemanticRelation, ...] = ()
    rules: tuple[CompositionalRule, ...] = ()
    contexts: dict[str, dict[str, str]] = field(default_factory=dict)
    provenance: str = "satori-canonical"

    def concept_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.concepts.keys()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "concepts": {cid: self.concepts[cid].to_dict() for cid in sorted(self.concepts)},
            "relations": [r.to_dict() for r in sorted(self.relations, key=lambda r: r.key())],
            "rules": [r.to_dict() for r in sorted(self.rules, key=lambda r: r.signature())],
            "contexts": {k: dict(sorted(v.items())) for k, v in sorted(self.contexts.items())},
            "provenance": self.provenance,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Lexicon:
        concepts_raw = data.get("concepts", {})
        concepts = {cid: Concept.from_dict(c) for cid, c in concepts_raw.items()}
        relations = tuple(SemanticRelation.from_dict(r) for r in data.get("relations", ()))
        rules = tuple(CompositionalRule.from_dict(r) for r in data.get("rules", ()))
        contexts = {str(k): {str(ck): str(cv) for ck, cv in v.items()} for k, v in data.get("contexts", {}).items()}
        return cls(
            id=str(data["id"]),
            version=str(data.get("version", "1.0.0")),
            concepts=concepts,
            relations=relations,
            rules=rules,
            contexts=contexts,
            provenance=str(data.get("provenance", "satori-canonical")),
        )

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    def canonical_digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    @classmethod
    def canonical_research_lexicon(cls) -> Lexicon:
        """Return the canonical finite semantic ground-truth lexicon for Milestone 1."""
        concepts = {
            "cga_point": Concept(
                id="cga_point",
                label="Conformal Point",
                definition="Null vector P(x) = x + 0.5*||x||^2*e_inf + e_0 in Cl(4,1)",
                domain="geometry",
                attributes={"grade": 1, "null": True, "algebra": "Cl(4,1)", "dimension": 32},
                tags=("cga", "null-cone", "conformal"),
                provenance="spec-section-3",
                uncertainty=0.0,
            ),
            "residual_witness": Concept(
                id="residual_witness",
                label="Off-Shell Residual Witness",
                definition="Dependent witness W(x) capturing off-shell geometry and kernel fibers",
                domain="witnesses",
                attributes={"scalarized": False, "preserves_kernel": True, "reversible": True},
                tags=("witness", "residual", "reconstruction"),
                provenance="spec-section-5",
                uncertainty=0.0,
            ),
            "horn_filler": Concept(
                id="horn_filler",
                label="Constructive Horn Filler",
                definition="Extension h_bar: Delta^n -> X agreeing with h: Lambda_k^n -> X on boundary",
                domain="homotopy",
                attributes={"constructive": True, "prover": "cubical-agda", "relative_lifting": True},
                tags=("horn", "simplicial", "cubical"),
                provenance="spec-section-6",
                uncertainty=0.05,
            ),
            "sedenion_obstruction": Concept(
                id="sedenion_obstruction",
                label="Sedenion Zero-Divisor Obstruction",
                definition="Nonzero elements a, b in S (dim 16) with a*b = 0 breaking division invertibility",
                domain="algebra",
                attributes={"dimension": 16, "zero_divisor": True, "alternative": False},
                tags=("cayley-dickson", "obstruction", "degeneracy"),
                provenance="spec-section-3-8",
                uncertainty=0.0,
            ),
            "joyal_species": Concept(
                id="joyal_species",
                label="Enriched Joyal Species",
                definition="Functor F: FinBij -> EnrichedSpace carrying witness spaces and symmetry",
                domain="combinatorics",
                attributes={"equivariant": True, "supports_substitution": True, "automorphisms": True},
                tags=("species", "composition", "symmetry"),
                provenance="spec-section-7",
                uncertainty=0.1,
            ),
            "witnessed_hmem": Concept(
                id="witnessed_hmem",
                label="Witnessed HMEM Entry",
                definition="Reversible semantic memory entry pairing geometric state with coherence witnesses",
                domain="memory",
                attributes={"reversible": True, "proof_carrying": True, "experimental": True},
                tags=("hmem", "memory", "provenance"),
                provenance="spec-section-24",
                uncertainty=0.02,
            ),
            "kai_boundary": Concept(
                id="kai_boundary",
                label="Kai Acceptance Boundary",
                definition="Independent policy gate over formally verified and empirically supported evidence",
                domain="safety",
                attributes={"replaces_prover": False, "immutable_trust_root": True, "classes": 6},
                tags=("kai", "safety", "governance"),
                provenance="spec-section-31",
                uncertainty=0.0,
            ),
            "invariant_transition": Concept(
                id="invariant_transition",
                label="Invariant-Preserving Transition",
                definition="Evolution step S_t -> S_{t+1} preserving formally specified invariants I(S)",
                domain="safety",
                attributes={"conditional_safety": True, "verifier_locked": True, "rollback_ready": True},
                tags=("transition", "invariants", "evolution"),
                provenance="spec-section-28",
                uncertainty=0.0,
            ),
        }

        relations = (
            SemanticRelation(
                source="cga_point",
                relation="augmented_by",
                target="residual_witness",
                weight=1.0,
                context="encoding",
            ),
            SemanticRelation(
                source="residual_witness",
                relation="enables",
                target="witnessed_hmem",
                weight=1.0,
                context="memory",
            ),
            SemanticRelation(
                source="residual_witness",
                relation="induces_lifting_problem",
                target="horn_filler",
                weight=0.95,
                context="homotopy",
            ),
            SemanticRelation(
                source="sedenion_obstruction",
                relation="obstructs",
                target="horn_filler",
                weight=1.0,
                context="algebra",
                higher_order_ref="spec-section-8",
            ),
            SemanticRelation(
                source="joyal_species",
                relation="enriches",
                target="residual_witness",
                weight=0.9,
                context="composition",
            ),
            SemanticRelation(
                source="horn_filler",
                relation="checked_before",
                target="kai_boundary",
                weight=1.0,
                context="governance",
            ),
            SemanticRelation(
                source="kai_boundary",
                relation="gates",
                target="invariant_transition",
                weight=1.0,
                context="safety",
            ),
            SemanticRelation(
                source="witnessed_hmem",
                relation="persists_state_for",
                target="invariant_transition",
                weight=0.98,
                context="evolution",
            ),
        )

        rules = (
            CompositionalRule(
                name="witnessed_encode_decode",
                inputs=("cga_point", "residual_witness"),
                output="witnessed_hmem",
                operator="pair_and_reconstruct",
                preserves_invariants=("semantic_fidelity", "kernel_accountability"),
                description="D(E_tilde(x)) ~= x whenever residual witness captures off-shell kernel.",
            ),
            CompositionalRule(
                name="enriched_species_transport",
                inputs=("joyal_species", "residual_witness"),
                output="horn_filler",
                operator="functorial_transport",
                preserves_invariants=("label_equivariance", "coherence"),
                description="Relabeling bijections transport witnesses equivariantly along horn faces.",
            ),
            CompositionalRule(
                name="gated_evolution_step",
                inputs=("horn_filler", "kai_boundary", "witnessed_hmem"),
                output="invariant_transition",
                operator="verified_transition",
                preserves_invariants=("conditional_invariant_preservation", "immutable_verifier_boundary"),
                description="Only independently checked evidence advances S_t -> S_{t+1}.",
            ),
        )

        contexts = {
            "encoding": {"metric": "Cl(4,1)", "null_normalization": "e0_dot_einf=-1"},
            "safety": {"trust_root": "independent-proof-kernel", "policy": "kai-v1"},
        }

        return cls(
            id="satori-canonical-lexicon-v1",
            version="1.0.0",
            concepts=concepts,
            relations=relations,
            rules=rules,
            contexts=contexts,
            provenance="zen8-satori-milestone1",
        )


@dataclass(frozen=True)
class SemanticMorphism:
    """Explicit morphism f: L_1 -> L_2 in the Semantic Universe category L."""

    name: str
    source_id: str
    target_id: str
    concept_map: dict[str, str]
    relation_map: dict[str, str] = field(default_factory=dict)
    preserves_rules: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def identity(cls, lexicon: Lexicon) -> SemanticMorphism:
        return cls(
            name=f"id_{lexicon.id}",
            source_id=lexicon.id,
            target_id=lexicon.id,
            concept_map={cid: cid for cid in lexicon.concepts},
            relation_map={r.relation: r.relation for r in lexicon.relations},
            preserves_rules=True,
            metadata={"kind": "identity"},
        )

    def apply(self, lexicon: Lexicon) -> Lexicon:
        """Transport a Lexicon along this morphism into the target object."""
        mapped_concepts: dict[str, Concept] = {}
        for old_id, concept in lexicon.concepts.items():
            new_id = self.concept_map.get(old_id, old_id)
            mapped_concepts[new_id] = Concept(
                id=new_id,
                label=concept.label,
                definition=concept.definition,
                domain=concept.domain,
                attributes=dict(concept.attributes),
                tags=concept.tags,
                provenance=f"{concept.provenance}|{self.name}",
                uncertainty=concept.uncertainty,
            )

        mapped_relations: list[SemanticRelation] = []
        for rel in lexicon.relations:
            mapped_relations.append(
                SemanticRelation(
                    source=self.concept_map.get(rel.source, rel.source),
                    relation=self.relation_map.get(rel.relation, rel.relation),
                    target=self.concept_map.get(rel.target, rel.target),
                    weight=rel.weight,
                    context=rel.context,
                    higher_order_ref=rel.higher_order_ref,
                )
            )

        mapped_rules: list[CompositionalRule] = []
        if self.preserves_rules:
            for rule in lexicon.rules:
                mapped_rules.append(
                    CompositionalRule(
                        name=rule.name,
                        inputs=tuple(self.concept_map.get(inp, inp) for inp in rule.inputs),
                        output=self.concept_map.get(rule.output, rule.output),
                        operator=rule.operator,
                        preserves_invariants=rule.preserves_invariants,
                        description=rule.description,
                    )
                )

        return Lexicon(
            id=self.target_id,
            version=lexicon.version,
            concepts=mapped_concepts,
            relations=tuple(mapped_relations),
            rules=tuple(mapped_rules),
            contexts={k: dict(v) for k, v in lexicon.contexts.items()},
            provenance=f"{lexicon.provenance}->{self.name}",
        )

    def compose(self, other: SemanticMorphism) -> SemanticMorphism:
        """Categorical composition (other o self): L_1 -> L_2 -> L_3."""
        if self.target_id != other.source_id:
            raise ValueError(
                f"Cannot compose morphisms: target '{self.target_id}' != source '{other.source_id}'"
            )
        composed_concepts = {
            src: other.concept_map.get(mid, mid) for src, mid in self.concept_map.items()
        }
        for mid, dst in other.concept_map.items():
            if mid not in composed_concepts:
                composed_concepts[mid] = dst

        composed_relations = {
            src: other.relation_map.get(mid, mid) for src, mid in self.relation_map.items()
        }
        for mid, dst in other.relation_map.items():
            if mid not in composed_relations:
                composed_relations[mid] = dst

        return SemanticMorphism(
            name=f"{other.name}_o_{self.name}",
            source_id=self.source_id,
            target_id=other.target_id,
            concept_map=composed_concepts,
            relation_map=composed_relations,
            preserves_rules=self.preserves_rules and other.preserves_rules,
            metadata={"composed": [self.name, other.name]},
        )

    def is_bijective_on(self, source: Lexicon) -> bool:
        """Return True iff concept_map is injective and covers all concepts of source."""
        ids = list(source.concepts.keys())
        mapped = [self.concept_map.get(cid, cid) for cid in ids]
        return len(set(mapped)) == len(ids)


@dataclass(frozen=True)
class EquivalenceReport:
    """Quantitative semantic equivalence evaluation between two Lexicon objects."""

    kind: EquivalenceKind
    equivalent: bool
    fidelity_score: float
    concept_recall: float
    relation_recall: float
    rule_recall: float
    attribute_fidelity: float
    missing_concepts: tuple[str, ...] = ()
    extra_concepts: tuple[str, ...] = ()
    missing_relations: tuple[str, ...] = ()
    missing_rules: tuple[str, ...] = ()
    details: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "equivalent": self.equivalent,
            "fidelity_score": round(self.fidelity_score, 8),
            "concept_recall": round(self.concept_recall, 8),
            "relation_recall": round(self.relation_recall, 8),
            "rule_recall": round(self.rule_recall, 8),
            "attribute_fidelity": round(self.attribute_fidelity, 8),
            "missing_concepts": list(self.missing_concepts),
            "extra_concepts": list(self.extra_concepts),
            "missing_relations": list(self.missing_relations),
            "missing_rules": list(self.missing_rules),
            "details": self.details,
        }


def _concept_attribute_similarity(a: Concept, b: Concept) -> float:
    """Measure field-level fidelity between two concepts with the same identifier."""
    checks = 0
    matched = 0

    for fa, fb in (
        (a.label, b.label),
        (a.definition, b.definition),
        (a.domain, b.domain),
        (tuple(sorted(a.tags)), tuple(sorted(b.tags))),
    ):
        checks += 1
        if fa == fb:
            matched += 1

    all_attr_keys = set(a.attributes.keys()) | set(b.attributes.keys())
    for key in all_attr_keys:
        checks += 1
        if key in a.attributes and key in b.attributes and a.attributes[key] == b.attributes[key]:
            matched += 1

    checks += 1
    if abs(a.uncertainty - b.uncertainty) <= 1e-6:
        matched += 1

    return matched / checks if checks else 1.0


def check_equivalence(
    a: Lexicon,
    b: Lexicon,
    kind: EquivalenceKind = EquivalenceKind.STRUCTURAL_EQUIVALENCE,
    required_properties: Sequence[str] | None = None,
) -> EquivalenceReport:
    """Check whether two lexicons satisfy equivalence `a ~= b` with quantitative fidelity."""
    a_ids = set(a.concepts.keys())
    b_ids = set(b.concepts.keys())
    shared_ids = a_ids & b_ids
    missing_concepts = tuple(sorted(a_ids - b_ids))
    extra_concepts = tuple(sorted(b_ids - a_ids))

    concept_recall = len(shared_ids) / len(a_ids) if a_ids else 1.0
    concept_precision = len(shared_ids) / len(b_ids) if b_ids else (1.0 if not a_ids else 0.0)
    concept_f1 = (
        2.0 * concept_recall * concept_precision / (concept_recall + concept_precision)
        if (concept_recall + concept_precision) > 0
        else 0.0
    )

    if shared_ids:
        attr_scores = [_concept_attribute_similarity(a.concepts[cid], b.concepts[cid]) for cid in shared_ids]
        attribute_fidelity = (sum(attr_scores) / len(a_ids)) if a_ids else 1.0
    else:
        attribute_fidelity = 1.0 if not a_ids else 0.0

    a_rels = {r.key(): r for r in a.relations}
    b_rels = {r.key(): r for r in b.relations}
    matched_rels = 0
    missing_rels: list[str] = []
    for key, rel in a_rels.items():
        other_rel = b_rels.get(key)
        if other_rel is not None and abs(rel.weight - other_rel.weight) <= 1e-6:
            matched_rels += 1
        else:
            missing_rels.append(f"{rel.source}--{rel.relation}-->{rel.target}[{rel.context}]")
    relation_recall = matched_rels / len(a_rels) if a_rels else 1.0
    extra_rels = len(set(b_rels.keys()) - set(a_rels.keys()))

    a_rules = {r.signature(): r for r in a.rules}
    b_rules = {r.signature(): r for r in b.rules}
    matched_rules = 0
    missing_rules: list[str] = []
    for sig, rule in a_rules.items():
        other_rule = b_rules.get(sig)
        if other_rule is not None and rule.preserves_invariants == other_rule.preserves_invariants:
            matched_rules += 1
        else:
            missing_rules.append(rule.name)
    rule_recall = matched_rules / len(a_rules) if a_rules else 1.0
    extra_rules = len(set(b_rules.keys()) - set(a_rules.keys()))

    # Weighted quantitative semantic fidelity score in [0, 1]
    fidelity_score = (
        0.30 * concept_f1
        + 0.25 * attribute_fidelity
        + 0.25 * relation_recall
        + 0.20 * rule_recall
    )
    if extra_rels > 0 or extra_rules > 0:
        penalty = min(0.15, 0.02 * (extra_rels + extra_rules))
        fidelity_score = max(0.0, fidelity_score - penalty)

    if kind == EquivalenceKind.SYNTACTIC_EQUALITY:
        equivalent = a.canonical_json() == b.canonical_json()
        details = "Exact canonical JSON identity" if equivalent else "Canonical serialization differs"
    elif kind == EquivalenceKind.STRUCTURAL_EQUIVALENCE:
        equivalent = (
            not missing_concepts
            and not extra_concepts
            and not missing_rels
            and extra_rels == 0
            and not missing_rules
            and extra_rules == 0
            and attribute_fidelity >= 1.0 - 1e-9
        )
        details = (
            "All concepts, attributes, relations, and compositional rules preserved"
            if equivalent
            else f"Structural deltas: {len(missing_concepts)} missing concepts, "
            f"{len(missing_rels)} missing relations, {len(missing_rules)} missing rules"
        )
    elif kind == EquivalenceKind.OBSERVATIONAL_EQUIVALENCE:
        # Matches observable relation graph + compositional input/output behavior
        equivalent = relation_recall >= 1.0 - 1e-9 and rule_recall >= 1.0 - 1e-9 and concept_recall >= 1.0 - 1e-9
        details = (
            "Observable concept/relation/rule graph matches"
            if equivalent
            else "Observable semantic graph diverges"
        )
    else:  # PROPERTY_PRESERVATION
        props = tuple(required_properties or ("concepts", "relations", "rules"))
        checks_ok = True
        failed: list[str] = []
        for prop in props:
            if prop == "concepts" and concept_recall < 1.0 - 1e-9:
                checks_ok = False
                failed.append("concepts")
            elif prop == "relations" and relation_recall < 1.0 - 1e-9:
                checks_ok = False
                failed.append("relations")
            elif prop == "rules" and rule_recall < 1.0 - 1e-9:
                checks_ok = False
                failed.append("rules")
            elif prop == "attributes" and attribute_fidelity < 1.0 - 1e-9:
                checks_ok = False
                failed.append("attributes")
            elif prop.startswith("concept:"):
                cid = prop.split(":", 1)[1]
                if cid not in b.concepts:
                    checks_ok = False
                    failed.append(prop)
        equivalent = checks_ok
        details = (
            f"Preserved required properties: {', '.join(props)}"
            if equivalent
            else f"Failed required properties: {', '.join(failed)}"
        )

    return EquivalenceReport(
        kind=kind,
        equivalent=equivalent,
        fidelity_score=fidelity_score,
        concept_recall=concept_recall,
        relation_recall=relation_recall,
        rule_recall=rule_recall,
        attribute_fidelity=attribute_fidelity,
        missing_concepts=missing_concepts,
        extra_concepts=extra_concepts,
        missing_relations=tuple(sorted(missing_rels)),
        missing_rules=tuple(sorted(missing_rules)),
        details=details,
    )
