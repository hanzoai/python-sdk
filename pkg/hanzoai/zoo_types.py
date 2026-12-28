"""Typed responses for the Hanzo Zoo API."""

from __future__ import annotations

from typing import Any, Dict, Tuple, Mapping, Optional
from dataclasses import field, dataclass

from hanzoai import zoo_records as records
from hanzoai.wire import flag, rows, text, number, strings
from hanzoai.zoo_index import ScientificAttribution
from hanzoai.zoo_records import SPECIES as SPECIES, ZooStreamEvent as ZooStreamEvent
from hanzoai.zoo_release_types import (
    ZOO_STREAM_EVENTS,
    LeaseOut,
    AuditCheck,
    GateStatus as GateStatus,
    WeightAudit,
    WeightAuditOut,
    GenerationLease,
    ReleaseIndexOut,
    ReleaseIndexEntry,
    ReleaseIndexGroup,
    WeightAuditChecks,
    ReleaseIndexSummary,
    _opt_float,
)


def _dict(v: Any) -> Dict[str, Any]:
    return dict(v) if isinstance(v, Mapping) else {}


def _int_map(v: Any) -> Dict[str, int]:
    if not isinstance(v, Mapping):
        return {}
    return {str(k): int(val) for k, val in v.items() if isinstance(val, (int, float)) and not isinstance(val, bool)}


def _opt_str(body: Any, key: str) -> Optional[str]:
    v = body.get(key) if isinstance(body, Mapping) else None
    return v if isinstance(v, str) else None


def _opt_int(body: Any, key: str) -> Optional[int]:
    v = body.get(key) if isinstance(body, Mapping) else None
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


@dataclass(frozen=True)
class UpstreamStatus:
    status: str = ""
    detail: str = ""
    latency_ms: int = 0

    @classmethod
    def read(cls, body: Any) -> "UpstreamStatus":
        return cls(status=text(body, "status"), detail=text(body, "detail"), latency_ms=number(body, "latency_ms"))


@dataclass(frozen=True)
class HealthUpstreams:
    research: UpstreamStatus = field(default_factory=UpstreamStatus)
    models: UpstreamStatus = field(default_factory=UpstreamStatus)
    chain: UpstreamStatus = field(default_factory=UpstreamStatus)

    @classmethod
    def read(cls, body: Any) -> "HealthUpstreams":
        b = _dict(body)
        return cls(
            research=UpstreamStatus.read(b.get("research")),
            models=UpstreamStatus.read(b.get("models")),
            chain=UpstreamStatus.read(b.get("chain")),
        )


@dataclass(frozen=True)
class HealthOut:
    ok: bool = False
    subsystem: str = ""
    upstreams: HealthUpstreams = field(default_factory=HealthUpstreams)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "HealthOut":
        b = _dict(body)
        return cls(
            ok=flag(b, "ok"),
            subsystem=text(b, "subsystem"),
            upstreams=HealthUpstreams.read(b.get("upstreams")),
            raw=b,
        )


@dataclass(frozen=True)
class OverviewOut:
    visibility: str = ""
    models: Dict[str, Any] = field(default_factory=dict)
    studies_total: int = 0
    runs_total: int = 0
    datasets_total: int = 0
    confirmed_improvements: int = 0
    falsifications: int = 0
    scientific_credit: int = 0
    satori_milestones: Tuple[Dict[str, Any], ...] = ()
    federated: Dict[str, Any] = field(default_factory=dict)
    memory_banks: Dict[str, Any] = field(default_factory=dict)
    chain: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)
    realtime: records.ZooRealtime | None = field(default=None, kw_only=True)
    families_endpoint: str | None = field(default=None, kw_only=True)
    specimens_endpoint: str | None = field(default=None, kw_only=True)
    governance: records.GovernanceLinks | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "OverviewOut":
        b = _dict(body)
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            realtime=records.ZooRealtime.model_validate(b["realtime"]) if b.get("realtime") is not None else None,
            families_endpoint=_opt_str(b, "families_endpoint"),
            specimens_endpoint=_opt_str(b, "specimens_endpoint"),
            governance=records.GovernanceLinks.model_validate(b["governance"])
            if b.get("governance") is not None
            else None,
            visibility=text(b, "visibility"),
            models=_dict(b.get("models")),
            studies_total=number(b, "studies_total"),
            runs_total=number(b, "runs_total"),
            datasets_total=number(b, "datasets_total"),
            confirmed_improvements=number(b, "confirmed_improvements"),
            falsifications=number(b, "falsifications"),
            scientific_credit=number(b, "scientific_credit"),
            satori_milestones=tuple(_dict(m) for m in rows(b, "satori_milestones")),
            federated=_dict(b.get("federated")),
            memory_banks=_dict(b.get("memory_banks")),
            chain=_dict(b.get("chain")),
            raw=b,
        )


@dataclass(frozen=True)
class FormatVariant:
    model_id: str | None = field(default=None, kw_only=True)
    revision: str | None = field(default=None, kw_only=True)
    name: str = ""
    format: str = ""
    precision: str = ""
    size: str = ""
    hf_repo: str = ""
    hf_url: str = ""
    sha256_ready: bool = False
    status: str = ""
    notes: str = ""

    @classmethod
    def read(cls, body: Any) -> "FormatVariant":
        b = _dict(body)
        return cls(
            model_id=_opt_str(b, "model_id"),
            revision=_opt_str(b, "revision"),
            name=text(b, "name"),
            format=text(b, "format"),
            precision=text(b, "precision"),
            size=text(b, "size"),
            hf_repo=text(b, "hf_repo"),
            hf_url=text(b, "hf_url"),
            sha256_ready=flag(b, "sha256_ready"),
            status=text(b, "status"),
            notes=text(b, "notes"),
        )


@dataclass(frozen=True)
class GenerationRecord:
    id: str = ""
    family: str = ""
    species: str = ""
    model_family_name: str = ""
    name: str = ""
    title: str = ""
    order: int = 0
    stage: str = ""
    visibility: str = ""
    architecture: str = ""
    params_summary: str = ""
    context_length: int = 0
    license: str = ""
    owner: str = ""
    workstream: str = ""
    summary: str = ""
    docs_markdown: str = ""
    hf_org: str = ""
    hf_url: str = ""
    sha256_verified: bool = False
    formats: Tuple[FormatVariant, ...] = ()
    model_ids: Tuple[str, ...] = ()
    gate: GateStatus = field(default_factory=GateStatus)
    blockers: Tuple[str, ...] = ()
    next_milestone: str = ""
    lease: Optional[GenerationLease] = None
    leases: Tuple[GenerationLease, ...] = ()
    updated_at: str = ""
    updated_by: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "GenerationRecord":
        b = _dict(body)
        raw_lease = b.get("lease")
        return cls(
            id=text(b, "id"),
            family=text(b, "family"),
            species=text(b, "species"),
            model_family_name=text(b, "model_family_name"),
            name=text(b, "name"),
            title=text(b, "title"),
            order=number(b, "order"),
            stage=text(b, "stage"),
            visibility=text(b, "visibility"),
            architecture=text(b, "architecture"),
            params_summary=text(b, "params_summary"),
            context_length=number(b, "context_length"),
            license=text(b, "license"),
            owner=text(b, "owner"),
            workstream=text(b, "workstream"),
            summary=text(b, "summary"),
            docs_markdown=text(b, "docs_markdown"),
            hf_org=text(b, "hf_org"),
            hf_url=text(b, "hf_url"),
            sha256_verified=flag(b, "sha256_verified"),
            formats=tuple(FormatVariant.read(f) for f in rows(b, "formats")),
            model_ids=strings(b, "model_ids"),
            gate=GateStatus.read(b.get("gate")),
            blockers=strings(b, "blockers"),
            next_milestone=text(b, "next_milestone"),
            lease=GenerationLease.read(raw_lease) if isinstance(raw_lease, Mapping) else None,
            leases=tuple(GenerationLease.read(item) for item in rows(b, "leases")),
            updated_at=text(b, "updated_at"),
            updated_by=text(b, "updated_by"),
            raw=b,
        )


@dataclass(frozen=True)
class FamilyReadiness:
    public_weights: int = field(default=0, kw_only=True)
    certified_models: int = field(default=0, kw_only=True)
    generations_total: int = 0
    public_generations: int = 0
    certified_generations: int = 0
    active_runs: int | None = None
    formats: Tuple[str, ...] = ()
    stage_counts: Dict[str, int] = field(default_factory=dict)
    bf16_gates_passed: int = 0
    quant_gates_passed: int = 0
    gates_total: int = 0

    @classmethod
    def read(cls, body: Any) -> "FamilyReadiness":
        b = _dict(body)
        return cls(
            generations_total=number(b, "generations_total"),
            public_generations=number(b, "public_generations"),
            certified_generations=number(b, "certified_generations"),
            public_weights=number(b, "public_weights"),
            certified_models=number(b, "certified_models"),
            active_runs=_opt_int(b, "active_runs"),
            formats=strings(b, "formats"),
            stage_counts=_int_map(b.get("stage_counts")),
            bf16_gates_passed=number(b, "bf16_gates_passed"),
            quant_gates_passed=number(b, "quant_gates_passed"),
            gates_total=number(b, "gates_total"),
        )


@dataclass(frozen=True)
class FamilySummary:
    id: str = ""
    species: str = ""
    name: str = ""
    tagline: str = ""
    category: str = ""
    order: int = 0
    visibility: str = ""
    description: str = ""
    organization: str = ""
    homepage_url: str = ""
    readiness: FamilyReadiness = field(default_factory=FamilyReadiness)
    generations: Tuple[GenerationRecord, ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict)
    root_architecture: str | None = field(default=None, kw_only=True)
    base_models: tuple[records.ZooBaseModelRef, ...] = field(default=(), kw_only=True)
    specimen_count: int | None = field(default=None, kw_only=True)
    open_weight: bool | None = field(default=None, kw_only=True)
    default_license: str | None = field(default=None, kw_only=True)
    governance: records.ZooFamilyGovernance | None = field(default=None, kw_only=True)
    evolution_summary: records.ZooEvolutionSummary | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "FamilySummary":
        b = _dict(body)
        return cls(
            root_architecture=_opt_str(b, "root_architecture"),
            base_models=tuple(records.ZooBaseModelRef.model_validate(v) for v in rows(b, "base_models")),
            specimen_count=_opt_int(b, "specimen_count"),
            open_weight=b.get("open_weight") if isinstance(b.get("open_weight"), bool) else None,
            default_license=_opt_str(b, "default_license"),
            governance=records.ZooFamilyGovernance.model_validate(b["governance"])
            if b.get("governance") is not None
            else None,
            evolution_summary=records.ZooEvolutionSummary.model_validate(b["evolution_summary"])
            if b.get("evolution_summary") is not None
            else None,
            id=text(b, "id"),
            species=text(b, "species"),
            name=text(b, "name"),
            tagline=text(b, "tagline"),
            category=text(b, "category"),
            order=number(b, "order"),
            visibility=text(b, "visibility"),
            description=text(b, "description"),
            organization=text(b, "organization"),
            homepage_url=text(b, "homepage_url"),
            readiness=FamilyReadiness.read(b.get("readiness")),
            generations=tuple(GenerationRecord.read(g) for g in rows(b, "generations")),
            raw=b,
        )


@dataclass(frozen=True)
class GlobalSpeciesSummary:
    species_total: int = 0
    generations_total: int = 0
    public_weights: int = 0
    certified_dual_12: int = 0
    active_runs: int | None = None
    zen_generations_total: int = 0
    recent_updates_total: int = 0

    @classmethod
    def read(cls, body: Any) -> "GlobalSpeciesSummary":
        b = _dict(body)
        return cls(
            species_total=number(b, "species_total"),
            generations_total=number(b, "generations_total"),
            public_weights=number(b, "public_weights"),
            certified_dual_12=number(b, "certified_dual_12"),
            active_runs=_opt_int(b, "active_runs"),
            zen_generations_total=number(b, "zen_generations_total"),
            recent_updates_total=number(b, "recent_updates_total"),
        )


@dataclass(frozen=True)
class StatusUpdate:
    id: str = ""
    family: str = ""
    species: str = ""
    generation: str = ""
    kind: str = ""
    title: str = ""
    body: str = ""
    metrics: Dict[str, Any] = field(default_factory=dict)
    commit_sha: str = ""
    receipt_url: str = ""
    visibility: str = ""
    actor: str = ""
    created_at: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)
    digest: str | None = field(default=None, kw_only=True)
    model: str | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "StatusUpdate":
        b = _dict(body)
        return cls(
            digest=_opt_str(b, "digest"),
            model=_opt_str(b, "model"),
            id=text(b, "id"),
            family=text(b, "family"),
            species=text(b, "species"),
            generation=text(b, "generation"),
            kind=text(b, "kind"),
            title=text(b, "title"),
            body=text(b, "body"),
            metrics=_dict(b.get("metrics")),
            commit_sha=text(b, "commit_sha"),
            receipt_url=text(b, "receipt_url"),
            visibility=text(b, "visibility"),
            actor=text(b, "actor"),
            created_at=text(b, "created_at"),
            raw=b,
        )


@dataclass(frozen=True)
class ZooRun:
    id: str = ""
    domain: str = ""
    model: str = ""
    study: str = ""
    benchmark: str = ""
    split: str = ""
    scientist: str = ""
    outcome: str = ""
    completion: str = ""
    visibility: str = ""
    baseline: bool = False
    measures: Tuple[Dict[str, Any], ...] = ()
    dataset_digest: str = ""
    when: str = ""
    ended: str = ""
    notes: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)
    evidence: str | None = field(default=None, kw_only=True)
    attribution: ScientificAttribution | None = field(default=None, kw_only=True)
    track: str | None = field(default=None, kw_only=True)
    receipt_sha256: str | None = field(default=None, kw_only=True)
    checkpoint_sha256: str | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "ZooRun":
        b = _dict(body)
        return cls(
            evidence=_opt_str(b, "evidence"),
            attribution=ScientificAttribution.model_validate(b["attribution"])
            if b.get("attribution") is not None
            else None,
            track=_opt_str(b, "track"),
            receipt_sha256=_opt_str(b, "receipt_sha256"),
            checkpoint_sha256=_opt_str(b, "checkpoint_sha256"),
            id=text(b, "id"),
            domain=text(b, "domain"),
            model=text(b, "model"),
            study=text(b, "study"),
            benchmark=text(b, "benchmark"),
            split=text(b, "split"),
            scientist=text(b, "scientist"),
            outcome=text(b, "outcome"),
            completion=text(b, "completion"),
            visibility=text(b, "visibility"),
            baseline=flag(b, "baseline"),
            measures=tuple(_dict(m) for m in rows(b, "measures")),
            dataset_digest=text(b, "dataset_digest"),
            when=text(b, "when"),
            ended=text(b, "ended"),
            notes=text(b, "notes"),
            raw=b,
        )


@dataclass(frozen=True)
class FamiliesOut:
    visibility: str = ""
    data: Tuple[FamilySummary, ...] = ()
    total: int = 0
    summary: GlobalSpeciesSummary = field(default_factory=GlobalSpeciesSummary)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "FamiliesOut":
        b = _dict(body)
        items = tuple(FamilySummary.read(f) for f in rows(b, "data"))
        return cls(
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            summary=GlobalSpeciesSummary.read(b.get("summary")),
            raw=b,
        )


@dataclass(frozen=True)
class FamilyDetailOut:
    visibility: str = ""
    family: FamilySummary = field(default_factory=FamilySummary)
    recent_runs: Tuple[ZooRun, ...] = ()
    recent_updates: Tuple[StatusUpdate, ...] = ()
    experiments_count: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "FamilyDetailOut":
        b = _dict(body)
        return cls(
            visibility=text(b, "visibility"),
            family=FamilySummary.read(b.get("family")),
            recent_runs=tuple(ZooRun.read(r) for r in rows(b, "recent_runs")),
            recent_updates=tuple(StatusUpdate.read(u) for u in rows(b, "recent_updates")),
            experiments_count=number(b, "experiments_count"),
            raw=b,
        )


@dataclass(frozen=True)
class GenerationDetailOut:
    visibility: str = ""
    family: str = ""
    species: str = ""
    generation: GenerationRecord = field(default_factory=GenerationRecord)
    lease: Optional[GenerationLease] = None
    leases: Tuple[GenerationLease, ...] = ()
    audits: Tuple[WeightAudit, ...] = ()
    benchmarks: Dict[str, Any] = field(default_factory=dict)
    recent_runs: Tuple[ZooRun, ...] = ()
    recent_updates: Tuple[StatusUpdate, ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "GenerationDetailOut":
        b = _dict(body)
        raw_lease = b.get("lease")
        return cls(
            visibility=text(b, "visibility"),
            family=text(b, "family"),
            species=text(b, "species"),
            generation=GenerationRecord.read(b.get("generation")),
            lease=GenerationLease.read(raw_lease) if isinstance(raw_lease, Mapping) else None,
            leases=tuple(GenerationLease.read(item) for item in rows(b, "leases")),
            audits=tuple(WeightAudit.read(a) for a in rows(b, "audits")),
            benchmarks=_dict(b.get("benchmarks")),
            recent_runs=tuple(ZooRun.read(r) for r in rows(b, "recent_runs")),
            recent_updates=tuple(StatusUpdate.read(u) for u in rows(b, "recent_updates")),
            raw=b,
        )


@dataclass(frozen=True)
class PostUpdateOut:
    visibility: str = ""
    update: StatusUpdate = field(default_factory=StatusUpdate)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "PostUpdateOut":
        b = _dict(body)
        return cls(visibility=text(b, "visibility"), update=StatusUpdate.read(b.get("update")), raw=b)


@dataclass(frozen=True)
class UpdatesOut:
    visibility: str = ""
    data: Tuple[StatusUpdate, ...] = ()
    total: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "UpdatesOut":
        b = _dict(body)
        items = tuple(StatusUpdate.read(u) for u in rows(b, "data"))
        return cls(
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            raw=b,
        )


@dataclass(frozen=True)
class ZooModel:
    job_link: records.JobLink | None = field(default=None, kw_only=True)
    publication: records.PublicationState | None = field(default=None, kw_only=True)
    published_summary: str | None = field(default=None, kw_only=True)
    published_claims: tuple[records.PublishedClaim, ...] = field(default=(), kw_only=True)
    published_receipts: tuple[str, ...] = field(default=(), kw_only=True)
    publish_gate_receipts: bool = field(default=False, kw_only=True)
    id: str = ""
    name: str = ""
    family: str = ""
    tier: str = ""
    architecture: str = ""
    context_length: int = 0
    status: str = ""
    license: str = ""
    pricing: Optional[Dict[str, Any]] = None
    radar: Dict[str, Optional[float]] = field(default_factory=dict)
    benchmarks: Dict[str, Any] = field(default_factory=dict)
    telemetry: Optional[records.ModelTelemetry] = None
    recent_runs: Tuple[Dict[str, Any], ...] = ()
    shared_memory_banks: Tuple[Dict[str, Any], ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict)
    releases: tuple[records.Release, ...] = field(default=(), kw_only=True)
    variant_runs: tuple[records.RunRef, ...] = field(default=(), kw_only=True)
    activity: records.Activity | None = field(default=None, kw_only=True)
    release: records.Release | None = field(default=None, kw_only=True)
    listed: bool | None = field(default=None, kw_only=True)
    evidence: records.EvidenceCounts | None = field(default=None, kw_only=True)
    last_updated: str | None = field(default=None, kw_only=True)
    family_slug: str | None = field(default=None, kw_only=True)
    generation: int | None = field(default=None, kw_only=True)
    visibility: str | None = field(default=None, kw_only=True)
    availability: str | None = field(default=None, kw_only=True)
    foundation: str | None = field(default=None, kw_only=True)
    thinking_mode: str | None = field(default=None, kw_only=True)
    looping_mode: str | None = field(default=None, kw_only=True)
    capabilities: tuple[str, ...] = field(default=(), kw_only=True)
    hardware_class: str | None = field(default=None, kw_only=True)
    shared_weights: bool | None = field(default=None, kw_only=True)
    shared_weights_base: str | None = field(default=None, kw_only=True)
    paired_required: bool | None = field(default=None, kw_only=True)
    certified: bool | None = field(default=None, kw_only=True)
    gates_summary: records.ZooGatesSummary | None = field(default=None, kw_only=True)
    formats: tuple[records.ZooModelFormat, ...] = field(default=(), kw_only=True)
    hf_repos: tuple[str, ...] = field(default=(), kw_only=True)
    blockers: tuple[str, ...] = field(default=(), kw_only=True)
    owner: str | None = field(default=None, kw_only=True)
    eta: str | None = field(default=None, kw_only=True)
    active_job_id: str | None = field(default=None, kw_only=True)
    notes: str | None = field(default=None, kw_only=True)
    updated_at: str | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "ZooModel":
        b = _dict(body)
        raw_radar = _dict(b.get("radar"))
        radar = {k: _opt_float(raw_radar, k) for k in raw_radar}
        pricing = _dict(b.get("pricing")) if isinstance(b.get("pricing"), Mapping) else None
        telemetry = records.model_telemetry.validate_python(b["telemetry"]) if b.get("telemetry") is not None else None
        return cls(
            job_link=records.job_link.validate_python(b["job_link"]) if b.get("job_link") is not None else None,
            publication=records.PublicationState.model_validate(b["publication"])
            if b.get("publication") is not None
            else None,
            published_summary=_opt_str(b, "published_summary"),
            published_claims=tuple(records.PublishedClaim.model_validate(v) for v in rows(b, "published_claims")),
            published_receipts=strings(b, "published_receipts"),
            publish_gate_receipts=flag(b, "publish_gate_receipts"),
            releases=tuple(records.Release.model_validate(v) for v in rows(b, "releases")),
            variant_runs=tuple(records.RunRef.model_validate(v) for v in rows(b, "variant_runs")),
            activity=records.Activity.model_validate(b["activity"]) if b.get("activity") is not None else None,
            release=records.Release.model_validate(b["release"]) if b.get("release") is not None else None,
            listed=b.get("listed") if isinstance(b.get("listed"), bool) else None,
            evidence=records.EvidenceCounts.model_validate(b["evidence"]) if b.get("evidence") is not None else None,
            last_updated=_opt_str(b, "last_updated"),
            family_slug=_opt_str(b, "family_slug"),
            generation=_opt_int(b, "generation"),
            visibility=_opt_str(b, "visibility"),
            availability=_opt_str(b, "availability"),
            foundation=_opt_str(b, "foundation"),
            thinking_mode=_opt_str(b, "thinking_mode"),
            looping_mode=_opt_str(b, "looping_mode"),
            capabilities=strings(b, "capabilities"),
            hardware_class=_opt_str(b, "hardware_class"),
            shared_weights=b.get("shared_weights") if isinstance(b.get("shared_weights"), bool) else None,
            shared_weights_base=_opt_str(b, "shared_weights_base"),
            paired_required=b.get("paired_required") if isinstance(b.get("paired_required"), bool) else None,
            certified=b.get("certified") if isinstance(b.get("certified"), bool) else None,
            gates_summary=records.ZooGatesSummary.model_validate(b["gates_summary"])
            if b.get("gates_summary") is not None
            else None,
            formats=tuple(records.ZooModelFormat.model_validate(v) for v in rows(b, "formats")),
            hf_repos=strings(b, "hf_repos"),
            blockers=strings(b, "blockers"),
            owner=_opt_str(b, "owner"),
            eta=_opt_str(b, "eta"),
            active_job_id=_opt_str(b, "active_job_id"),
            notes=_opt_str(b, "notes"),
            updated_at=_opt_str(b, "updated_at"),
            id=text(b, "id"),
            name=text(b, "name"),
            family=text(b, "family"),
            tier=text(b, "tier"),
            architecture=text(b, "architecture"),
            context_length=number(b, "context_length"),
            status=text(b, "status"),
            license=text(b, "license"),
            pricing=pricing,
            radar=radar,
            benchmarks=_dict(b.get("benchmarks")),
            telemetry=telemetry,
            recent_runs=tuple(_dict(r) for r in rows(b, "recent_runs")),
            shared_memory_banks=tuple(_dict(m) for m in rows(b, "shared_memory_banks")),
            raw=b,
        )


@dataclass(frozen=True)
class ModelsOut:
    visibility: str = ""
    data: Tuple[ZooModel, ...] = ()
    total: int = 0
    by_family: Dict[str, int] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "ModelsOut":
        b = _dict(body)
        items = tuple(ZooModel.read(m) for m in rows(b, "data"))
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            by_family=_int_map(b.get("by_family")),
            raw=b,
        )


@dataclass(frozen=True)
class ModelDetailOut:
    visibility: str = ""
    model: ZooModel = field(default_factory=ZooModel)
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)
    gate_specs: tuple[records.ZooGateSpec, ...] = field(default=(), kw_only=True)
    provenance: records.ZooModelProvenance | None = field(default=None, kw_only=True)
    updates: tuple[records.ZooUpdateEntry, ...] = field(default=(), kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "ModelDetailOut":
        b = _dict(body)
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            gate_specs=tuple(records.ZooGateSpec.model_validate(v) for v in rows(b, "gate_specs")),
            provenance=records.ZooModelProvenance.model_validate(b["provenance"])
            if b.get("provenance") is not None
            else None,
            updates=tuple(records.ZooUpdateEntry.model_validate(v) for v in rows(b, "updates")),
            visibility=text(b, "visibility"),
            model=ZooModel.read(b.get("model")),
            raw=b,
        )


@dataclass(frozen=True)
class ZooDataset:
    id: str = ""
    name: str = ""
    domain: str = ""
    splits: Tuple[Dict[str, Any], ...] = ()
    item_count: int = 0
    decontamination_status: str = ""
    artifact_sha256s: Tuple[str, ...] = ()
    linked_studies: Tuple[str, ...] = ()
    linked_runs: Tuple[str, ...] = ()
    license: str = ""
    origin: str = ""
    tags: Tuple[str, ...] = ()
    visibility: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "ZooDataset":
        b = _dict(body)
        return cls(
            id=text(b, "id"),
            name=text(b, "name"),
            domain=text(b, "domain"),
            splits=tuple(_dict(s) for s in rows(b, "splits")),
            item_count=number(b, "item_count"),
            decontamination_status=text(b, "decontamination_status"),
            artifact_sha256s=strings(b, "artifact_sha256s"),
            linked_studies=strings(b, "linked_studies"),
            linked_runs=strings(b, "linked_runs"),
            license=text(b, "license"),
            origin=text(b, "origin"),
            tags=strings(b, "tags"),
            visibility=text(b, "visibility"),
            raw=b,
        )


@dataclass(frozen=True)
class DatasetsOut:
    visibility: str = ""
    data: Tuple[ZooDataset, ...] = ()
    total: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "DatasetsOut":
        b = _dict(body)
        items = tuple(ZooDataset.read(d) for d in rows(b, "data"))
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            raw=b,
        )


@dataclass(frozen=True)
class RunsOut:
    visibility: str = ""
    data: Tuple[ZooRun, ...] = ()
    total: int = 0
    next_cursor: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "RunsOut":
        b = _dict(body)
        data, total = b.get("data"), b.get("total")
        if not isinstance(data, list) or type(total) is not int or total < len(data):
            raise ValueError("Incomplete Zoo run page")
        items = tuple(ZooRun.read(r) for r in data)
        if any(not r.id or (b.get("visibility") == "public" and r.attribution is not None) for r in items):
            raise ValueError("Invalid Zoo run record")
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            next_cursor=text(b, "next_cursor"),
            raw=b,
        )


@dataclass(frozen=True)
class FederatedOut:
    visibility: str = ""
    mode: str = ""
    specifications: Tuple[Dict[str, Any], ...] = ()
    rounds: Tuple[Dict[str, Any], ...] = ()
    total_rounds: int = 0
    aggregation: Dict[str, Any] = field(default_factory=dict)
    governance_url: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "FederatedOut":
        b = _dict(body)
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            visibility=text(b, "visibility"),
            mode=text(b, "mode"),
            specifications=tuple(_dict(s) for s in rows(b, "specifications")),
            rounds=tuple(_dict(r) for r in rows(b, "rounds")),
            total_rounds=number(b, "total_rounds"),
            aggregation=_dict(b.get("aggregation")),
            governance_url=text(b, "governance_url"),
            raw=b,
        )


@dataclass(frozen=True)
class ChainOut:
    status: str = ""
    cached: bool = False
    fetched_at: str = ""
    detail: str = ""
    zoo_mainnet: Optional[Dict[str, Any]] = None
    hanzo_mainnet: Optional[Dict[str, Any]] = None
    qchain: Optional[Dict[str, Any]] = None
    quasar: Optional[Dict[str, Any]] = None
    poai_anchors: Tuple[Dict[str, Any], ...] = ()
    governance: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "ChainOut":
        b = _dict(body)
        return cls(
            status=text(b, "status"),
            cached=flag(b, "cached"),
            fetched_at=text(b, "fetched_at"),
            detail=text(b, "detail"),
            zoo_mainnet=_dict(b.get("zoo_mainnet")) if isinstance(b.get("zoo_mainnet"), Mapping) else None,
            hanzo_mainnet=_dict(b.get("hanzo_mainnet")) if isinstance(b.get("hanzo_mainnet"), Mapping) else None,
            qchain=_dict(b.get("qchain")) if isinstance(b.get("qchain"), Mapping) else None,
            quasar=_dict(b.get("quasar")) if isinstance(b.get("quasar"), Mapping) else None,
            poai_anchors=tuple(_dict(a) for a in rows(b, "poai_anchors")),
            governance=_dict(b.get("governance")),
            raw=b,
        )


@dataclass(frozen=True)
class MemoryBank:
    id: str = ""
    name: str = ""
    description: str = ""
    scope: str = ""
    kind: str = ""
    compatible_models: Tuple[str, ...] = ()
    schema_version: str = ""
    entry_count: int = 0
    artifact_sha256: str = ""
    linked_studies: Tuple[str, ...] = ()
    verified: bool = False
    monetization: Dict[str, Any] = field(default_factory=dict)
    privacy_guarantee: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "MemoryBank":
        b = _dict(body)
        return cls(
            id=text(b, "id"),
            name=text(b, "name"),
            description=text(b, "description"),
            scope=text(b, "scope"),
            kind=text(b, "kind"),
            compatible_models=strings(b, "compatible_models"),
            schema_version=text(b, "schema_version"),
            entry_count=number(b, "entry_count"),
            artifact_sha256=text(b, "artifact_sha256"),
            linked_studies=strings(b, "linked_studies"),
            verified=flag(b, "verified"),
            monetization=_dict(b.get("monetization")),
            privacy_guarantee=text(b, "privacy_guarantee"),
            raw=b,
        )


@dataclass(frozen=True)
class MemoryBanksOut:
    visibility: str = ""
    data: Tuple[MemoryBank, ...] = ()
    total: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "MemoryBanksOut":
        b = _dict(body)
        items = tuple(MemoryBank.read(m) for m in rows(b, "data"))
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            raw=b,
        )


@dataclass(frozen=True)
class CommonsArtifact:
    id: str = ""
    kind: str = ""
    sub_kind: str = ""
    name: str = ""
    description: str = ""
    creator: str = ""
    scope: str = ""
    compatible_models: Tuple[str, ...] = ()
    parent_sha256: str = ""
    artifact_sha256: str = ""
    verification_status: str = ""
    schema_version: str = ""
    entry_count: int = 0
    linked_studies: Tuple[str, ...] = ()
    tags: Tuple[str, ...] = ()
    monetization: Dict[str, Any] = field(default_factory=dict)
    privacy_guarantee: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "CommonsArtifact":
        b = _dict(body)
        return cls(
            id=text(b, "id"),
            kind=text(b, "kind"),
            sub_kind=text(b, "sub_kind"),
            name=text(b, "name"),
            description=text(b, "description"),
            creator=text(b, "creator"),
            scope=text(b, "scope"),
            compatible_models=strings(b, "compatible_models"),
            parent_sha256=text(b, "parent_sha256"),
            artifact_sha256=text(b, "artifact_sha256"),
            verification_status=text(b, "verification_status"),
            schema_version=text(b, "schema_version"),
            entry_count=number(b, "entry_count"),
            linked_studies=strings(b, "linked_studies"),
            tags=strings(b, "tags"),
            monetization=_dict(b.get("monetization")),
            privacy_guarantee=text(b, "privacy_guarantee"),
            raw=b,
        )


@dataclass(frozen=True)
class CommonsOut:
    visibility: str = ""
    data: Tuple[CommonsArtifact, ...] = ()
    total: int = 0
    by_kind: Dict[str, int] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)
    sources: records.SourceReport | None = field(default=None, kw_only=True)

    @classmethod
    def read(cls, body: Any) -> "CommonsOut":
        b = _dict(body)
        items = tuple(CommonsArtifact.read(a) for a in rows(b, "data"))
        return cls(
            sources=records.SourceReport.model_validate(b["sources"]) if b.get("sources") is not None else None,
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            by_kind=_int_map(b.get("by_kind")),
            raw=b,
        )
