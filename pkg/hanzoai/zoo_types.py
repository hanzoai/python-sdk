"""Typed response dataclasses for the ``/v1/zoo/*`` Global AI Zoo API."""

from __future__ import annotations

import json
from typing import Any, Dict, Tuple, Mapping, Optional
from dataclasses import field, dataclass

from hanzoai.wire import flag, rows, text, number, strings
from hanzoai.zoo_zap import ZapEventPush
from hanzoai.zoo_release_types import (
    ZOO_STREAM_EVENTS,
    AuditCheck,
    GenerationLease,
    LeaseOut,
    ReleaseIndexEntry,
    ReleaseIndexGroup,
    ReleaseIndexOut,
    ReleaseIndexSummary,
    WeightAudit,
    WeightAuditChecks,
    WeightAuditOut,
)

#: Canonical top-level AI species identifiers on ``/v1/zoo/families``.
SPECIES: Tuple[str, ...] = (
    "zen",
    "kai",
    "enso",
    "sekai",
    "jin",
    "satori",
    "zoo",
    "search",
    "guard",
    "agents",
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


def _opt_float(body: Any, key: str) -> Optional[float]:
    v = body.get(key) if isinstance(body, Mapping) else None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ── Typed response models ────────────────────────────────────────────────────


@dataclass(frozen=True)
class ZooRealtimeSubjects:
    """Canonical ZAP pub/sub subjects for public and private Zoo events."""

    public: str = ""
    private: str = ""

    @classmethod
    def read(cls, body: Any) -> "ZooRealtimeSubjects":
        b = _dict(body)
        return cls(public=text(b, "public"), private=text(b, "private"))


@dataclass(frozen=True)
class ZooRealtime:
    """Wire realtime discovery metadata advertised on ``/v1/zoo/overview``."""

    protocol: str = "zap"
    endpoint: str = "/v1/zap"
    ws_endpoint: str = "/v1/ws"
    subjects: ZooRealtimeSubjects = field(default_factory=ZooRealtimeSubjects)

    @classmethod
    def read(cls, body: Any) -> "ZooRealtime":
        b = _dict(body)
        return cls(
            protocol=text(b, "protocol") or "zap",
            endpoint=text(b, "endpoint") or "/v1/zap",
            ws_endpoint=text(b, "ws_endpoint") or "/v1/ws",
            subjects=ZooRealtimeSubjects.read(b.get("subjects")),
        )


@dataclass(frozen=True)
class ZooRealtimeConfig:
    """Resolved client ZAP v2 endpoints and subjects returned by ``realtime_config()``."""

    protocol: str = "zap"
    endpoint: str = ""
    ws_endpoint: str = ""
    subjects: ZooRealtimeSubjects = field(default_factory=ZooRealtimeSubjects)


@dataclass(frozen=True)
class ZooStreamEvent:
    """One decoded ZAP v2 ``0x0013`` EventPush frame from ``/v1/zap`` or ``/v1/ws``."""

    seq: int = 0
    topic: str = ""
    event: str = "message"
    org: str = ""
    family: str = ""
    species: str = ""
    generation: str = ""
    visibility: str = ""
    timestamp: str = ""
    data: Any = None
    raw_data: str = ""

    @classmethod
    def from_zap_push(cls, push: ZapEventPush) -> "ZooStreamEvent":
        raw_data = push.payload.decode("utf-8", "replace")
        parsed: Any = None
        if raw_data:
            try:
                parsed = json.loads(raw_data)
            except ValueError:
                parsed = raw_data
        if isinstance(parsed, Mapping):
            return cls(
                seq=push.seq,
                topic=push.topic,
                event=text(parsed, "event") or "message",
                org=text(parsed, "org"),
                family=text(parsed, "family"),
                species=text(parsed, "species"),
                generation=text(parsed, "generation"),
                visibility=text(parsed, "visibility"),
                timestamp=text(parsed, "timestamp"),
                data=parsed.get("data") if "data" in parsed else dict(parsed),
                raw_data=raw_data,
            )
        return cls(seq=push.seq, topic=push.topic, event="message", data=parsed, raw_data=raw_data)


@dataclass(frozen=True)
class ZooReplayOut:
    """Response from ``subscribe_replay()`` over binary ``POST /v1/zap``."""

    sub_id: int = 0
    latest_seq: int = 0
    topic: str = ""
    events: Tuple[ZooStreamEvent, ...] = ()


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
    realtime: Optional[ZooRealtime] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "OverviewOut":
        b = _dict(body)
        raw_rt = b.get("realtime")
        return cls(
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
            realtime=ZooRealtime.read(raw_rt) if isinstance(raw_rt, Mapping) else None,
            raw=b,
        )


@dataclass(frozen=True)
class FormatVariant:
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
class GateStatus:
    program: str = ""
    gate_total: int = 0
    bf16_gates_passed: int = 0
    quant_gates_passed: int = 0
    certified: bool = False
    receipt_refs: Tuple[str, ...] = ()

    @classmethod
    def read(cls, body: Any) -> "GateStatus":
        b = _dict(body)
        return cls(
            program=text(b, "program"),
            gate_total=number(b, "gate_total"),
            bf16_gates_passed=number(b, "bf16_gates_passed"),
            quant_gates_passed=number(b, "quant_gates_passed"),
            certified=flag(b, "certified"),
            receipt_refs=strings(b, "receipt_refs"),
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
    generations_total: int = 0
    public_generations: int = 0
    certified_generations: int = 0
    active_runs: int = 0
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
            active_runs=number(b, "active_runs"),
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

    @classmethod
    def read(cls, body: Any) -> "FamilySummary":
        b = _dict(body)
        return cls(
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
    active_runs: int = 0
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
            active_runs=number(b, "active_runs"),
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

    @classmethod
    def read(cls, body: Any) -> "StatusUpdate":
        b = _dict(body)
        return cls(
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

    @classmethod
    def read(cls, body: Any) -> "ZooRun":
        b = _dict(body)
        return cls(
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
    telemetry: Optional[Dict[str, Any]] = None
    recent_runs: Tuple[Dict[str, Any], ...] = ()
    shared_memory_banks: Tuple[Dict[str, Any], ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "ZooModel":
        b = _dict(body)
        raw_radar = _dict(b.get("radar"))
        radar = {k: _opt_float(raw_radar, k) for k in raw_radar}
        pricing = _dict(b.get("pricing")) if isinstance(b.get("pricing"), Mapping) else None
        telemetry = _dict(b.get("telemetry")) if isinstance(b.get("telemetry"), Mapping) else None
        return cls(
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

    @classmethod
    def read(cls, body: Any) -> "ModelsOut":
        b = _dict(body)
        items = tuple(ZooModel.read(m) for m in rows(b, "data"))
        return cls(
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

    @classmethod
    def read(cls, body: Any) -> "ModelDetailOut":
        b = _dict(body)
        return cls(visibility=text(b, "visibility"), model=ZooModel.read(b.get("model")), raw=b)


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

    @classmethod
    def read(cls, body: Any) -> "DatasetsOut":
        b = _dict(body)
        items = tuple(ZooDataset.read(d) for d in rows(b, "data"))
        return cls(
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

    @classmethod
    def read(cls, body: Any) -> "RunsOut":
        b = _dict(body)
        items = tuple(ZooRun.read(r) for r in rows(b, "data"))
        return cls(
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

    @classmethod
    def read(cls, body: Any) -> "FederatedOut":
        b = _dict(body)
        return cls(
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

    @classmethod
    def read(cls, body: Any) -> "MemoryBanksOut":
        b = _dict(body)
        items = tuple(MemoryBank.read(m) for m in rows(b, "data"))
        return cls(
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

    @classmethod
    def read(cls, body: Any) -> "CommonsOut":
        b = _dict(body)
        items = tuple(CommonsArtifact.read(a) for a in rows(b, "data"))
        return cls(
            visibility=text(b, "visibility"),
            data=items,
            total=number(b, "total") if "total" in b else len(items),
            by_kind=_int_map(b.get("by_kind")),
            raw=b,
        )


