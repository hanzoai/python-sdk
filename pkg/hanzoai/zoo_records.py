"""Typed Hanzo Zoo records. Gate definitions and certification come from Cloud."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Literal, Optional, TypedDict, NotRequired
from dataclasses import dataclass

from pydantic import Field, BaseModel, ConfigDict, TypeAdapter

if TYPE_CHECKING:
    from hanzoai.stream import SSEEvent


#: Known family keys. Use ``families()`` for the current visible catalog.
SPECIES: tuple[str, ...] = (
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


@dataclass(frozen=True)
class ZooStreamEvent:
    """One parsed Server-Sent Events frame from ``GET /v1/zoo/stream``."""

    event: str = "message"
    data: Any = None
    raw_data: str = ""
    id: Optional[str] = None
    retry: Optional[int] = None

    @classmethod
    def from_sse(cls, ev: SSEEvent) -> "ZooStreamEvent":
        parsed: Any = None
        if ev.data:
            try:
                parsed = json.loads(ev.data)
            except ValueError:
                parsed = ev.data
        return cls(event=ev.event, data=parsed, raw_data=ev.data, id=ev.id, retry=ev.retry)


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class ZooGateSpec(_Record):
    version: str
    receipt_key: str
    required: bool
    id: str
    name: str
    description: str


class ZooGateResult(_Record):
    gate: str
    name: str
    description: str | None = None
    status: str
    verified: bool
    run_id: str | None = None
    binding_sha256: str | None = None
    report_sha256: str | None = None
    provenance_sha256: str | None = None
    score: float | None = None
    receipt_ref: str | None = None
    detail: str | None = None
    updated_at: str | None = None


class ZooModelFormat(_Record):
    format: str
    label: str
    role: str
    required_for_cert: bool
    hf_repo: str | None = None
    checkpoint_sha256: str | None = None
    artifact_revision: str | None = None
    config_sha256: str | None = None
    tokenizer_sha256: str | None = None
    runtime_sha256: str | None = None
    parent_checkpoint_sha256: str | None = None
    gate_version: str | None = None
    gate_binary: str | None = None
    hardware_class: str | None = None
    gates_passed: int
    gates_total: int
    certified: bool
    gates: tuple[ZooGateResult, ...] | None
    updated_at: str | None = None


class ZooGatesSummary(_Record):
    subject_digest: str | None = None
    publication_allowed: bool = Field(strict=True)
    master_passed: int
    master_total: int
    quant_passed: int
    quant_total: int
    formats_certified: int
    formats_total: int
    paired_certified: bool = Field(strict=True)


class ZooModelProvenance(_Record):
    foundation: str | None = None
    license: str | None = None
    hf_repos: tuple[str, ...] | None = None
    gate_policy: str
    hardware_class: str | None = None
    shared_weights: bool | None = None
    shared_base_slug: str | None = None


class ZooGenerationSummary(_Record):
    id: str
    name: str
    kind: str
    generation: int | None = None
    visibility: str
    status: str
    availability: str
    description: str | None = None
    models_total: int
    models_certified: int
    formats_total: int
    formats_passed: int
    gates_passed: int
    gates_total: int
    open_blockers: int
    blockers: tuple[str, ...] | None = None
    eta: str | None = None


class ZooGenerationsOut(_Record):
    visibility: str
    core: tuple[ZooGenerationSummary, ...] | None
    specialists: tuple[ZooGenerationSummary, ...] | None
    total: int


class ZooKPIs(_Record):
    core_models_total: int
    core_generations: int
    dual_format_certified: int
    specialist_models_total: int
    specialist_families: int
    global_species_total: int
    open_blockers: int
    active_jobs: int
    observed_science_models: int
    recent_updates_count: int


class ZooGPUSummary(_Record):
    status: str
    active_jobs: int
    queued_jobs: int
    hardware_classes: tuple[str, ...] | None


class ZooUpdateEntry(_Record):
    id: str
    family: str | None = None
    model_slug: str | None = None
    kind: str
    title: str
    message: str
    actor: str
    receipt_ref: str | None = None
    visibility: str
    created_at: str


class ZooRealtimeSubjects(_Record):
    public: str
    private: str


class ZooRealtime(_Record):
    """Native ZAP metadata. Use stream() for application events."""

    protocol: str
    endpoint: str
    ws_endpoint: str
    subjects: ZooRealtimeSubjects


class ZooHomeOut(_Record):
    realtime: ZooRealtime | None = None
    visibility: str
    generated_at: str
    dashboard_url: str
    stream_url: str
    gate_policy: str
    gate_specs: tuple[ZooGateSpec, ...] | None
    kpis: ZooKPIs
    generations: tuple[ZooGenerationSummary, ...] | None
    specialists: tuple[ZooGenerationSummary, ...] | None
    recent_updates: tuple[ZooUpdateEntry, ...] | None
    gpu: ZooGPUSummary


ZooWorkflowStatus = Literal[
    "draft",
    "design",
    "planning",
    "training",
    "evaluating",
    "evaluation",
    "qualifying",
    "blocked",
    "failed",
    "held",
    "hold",
    "private",
    "private_research",
    "withdrawn",
    "superseded",
    "archived",
]


class UpdateGenerationBody(TypedDict, total=False):
    org: str
    stage: ZooWorkflowStatus | Literal["research", "qat", "gating", "staged"]
    visibility: Literal["private"]
    owner: str
    workstream: str
    summary: str
    docs_markdown: str
    next_milestone: str
    blockers: list[str]
    fencing_token: int
    holder: str
    track: str


class PostUpdateFields(TypedDict, total=False):
    org: str
    kind: str
    title: str
    metrics: dict[str, Any]
    commit_sha: str
    receipt_url: str
    visibility: Literal["private"]


class PostUpdateBody(PostUpdateFields, total=False):
    body: str


class ZooUpdatePostIn(TypedDict):
    action: NotRequired[Literal["approve", "revoke", "export", "withdraw"]]
    subject_id: NotRequired[str]
    subject_digest: NotRequired[str]
    family: NotRequired[str]
    model_slug: NotRequired[str]
    kind: NotRequired[str]
    title: NotRequired[str]
    message: NotRequired[str]
    receipt_ref: NotRequired[str]
    visibility: NotRequired[Literal["private"]]


class JobLink(TypedDict):
    """An exact reference to one attempt in the managed queue."""

    namespace: str
    run_id: str
    attempt: int


job_link = TypeAdapter(JobLink)


class ZooPublishClaimIn(TypedDict):
    id: NotRequired[str]
    label: str
    value: str
    track: str
    methodology: str
    receipt_ref: str


class ZooPublishUpdateIn(TypedDict):
    """Omit fields to leave them unchanged. [] clears claims and False hides receipts."""

    subject_digest: str
    published_summary: NotRequired[str]
    published_claims: NotRequired[list[ZooPublishClaimIn]]
    publish_gate_receipts: NotRequired[bool]


class PublishedClaim(_Record):
    id: str
    label: str
    value: str
    track: str
    methodology: str
    receipt_ref: str
    published_at: str
    published_by: str | None = None


class PublicationState(_Record):
    subject_digest: str | None = None
    published_summary: str | None = None
    published_claims: tuple[PublishedClaim, ...] = ()
    publish_gate_receipts: bool = Field(strict=True)
    updated_at: str | None = None


class ZooStatusUpdateIn(TypedDict):
    job_link: NotRequired[JobLink]
    status: NotRequired[ZooWorkflowStatus]
    owner: NotRequired[str]
    eta: NotRequired[str]
    blockers: NotRequired[list[str]]
    active_job_id: NotRequired[str]
    hardware_class: NotRequired[str]
    notes: NotRequired[str]
    summary: NotRequired[str]


class ZooGatePatch(TypedDict):
    gate: str
    status: Literal["pass", "reported", "fail", "running", "blocked", "pending"]
    score: NotRequired[float]
    receipt_ref: NotRequired[str]
    detail: NotRequired[str]


class ZooGateUpdateIn(TypedDict):
    format: str
    label: NotRequired[str]
    role: NotRequired[Literal["master", "quantized", "specialist"]]
    gate_binary: NotRequired[str]
    checkpoint_sha256: NotRequired[str]
    artifact_revision: NotRequired[str]
    config_sha256: NotRequired[str]
    tokenizer_sha256: NotRequired[str]
    runtime_sha256: NotRequired[str]
    parent_checkpoint_sha256: NotRequired[str]
    gate_version: NotRequired[str]
    hardware_class: NotRequired[str]
    hf_repo: NotRequired[str]
    gates: list[ZooGatePatch]
    note: NotRequired[str]


class ZooGovernanceContract(_Record):
    chain_id: int
    dao_safe: str | None = None
    network_params: str | None = None
    vote_url: str
    proposals_url: str | None = None


class ZooVoteURLs(_Record):
    zoo: str
    hanzo: str
    lux: str


class ZooBaseModelRef(_Record):
    id: str
    name: str
    architecture: str | None = None
    status: str
    license: str | None = None
    parameter_count: int | None
    active_parameter_count: int | None
    parameter_label: str | None = None
    specimen_endpoint: str


class ZooFamilyGovernance(_Record):
    dao_safe: str | None = None
    network_params: str | None = None
    vote_url: str
    chain_id: int
    proposals_endpoint: str
    specs: tuple[str, ...] | None
    zoo_dao: ZooGovernanceContract | None = None
    hanzo_governor: ZooGovernanceContract | None = None


class ZooEvolutionSummary(_Record):
    finetune: int
    adapter: int
    merge: int
    quantized: int
    verified_runs: int


class ZooSpecimenWeights(_Record):
    artifact_sha256: str | None = None
    content_sha256: str | None = None
    format: str | None = None
    precision: str | None = None
    size_bytes: int | None = None
    uri: str | None = None


class ZooSpecimenParent(_Record):
    parent_id: str
    kind: str
    relation: str


class ZooLineagePolicy(_Record):
    license_compatible: bool
    decontamination_status: str
    derivation_allowed: bool


class ZooSpecimenGovernance(_Record):
    dao_safe: str | None = None
    network_params: str | None = None
    vote_url: str
    chain_id: int
    proposals_endpoint: str
    poai_anchor: str | None = None
    zoo_dao: ZooGovernanceContract | None = None
    hanzo_governor: ZooGovernanceContract | None = None


class ModelTelemetry(TypedDict, total=False):
    run_id: str
    measured_at: str
    track: str
    tok_per_sec: float | None
    ttft_ms: float | None
    rss_gb: float | None
    kv_cache_gb: float | None


model_telemetry = TypeAdapter(ModelTelemetry)


class BenchmarkScore(_Record):
    track: str | None = None
    cohort: str | None = None
    checkpoint_sha256: str | None = None
    receipt_sha256: str | None = None
    baseline_run: str | None = None
    score: float
    unit: str
    metric: str
    delta_pp: float | None
    run_id: str
    completion: str
    verified: bool
    measured_at: str | None = None


class RunRef(_Record):
    evidence: str
    ended: str | None = None
    id: str
    benchmark: str
    study: str | None = None
    domain: str
    outcome: str
    completion: str
    when: str | None = None


class MemoryBankRef(_Record):
    id: str
    name: str
    kind: str
    scope: str
    schema_version: str
    verified: bool
    endpoint: str


class ZooSpecimenOut(_Record):
    id: str
    name: str
    family: str
    family_id: str
    architecture: str | None = None
    status: str
    license: str | None = None
    parameter_count: int | None
    active_parameter_count: int | None
    parameter_label: str | None = None
    weights: ZooSpecimenWeights
    dataset_tags: tuple[str, ...] | None
    parents: tuple[ZooSpecimenParent, ...] | None
    derivation_relation: str
    lineage_policy: ZooLineagePolicy
    governance: ZooSpecimenGovernance
    benchmarks: dict[str, BenchmarkScore] | None
    recent_runs: tuple[RunRef, ...] | None
    shared_memory_banks: tuple[MemoryBankRef, ...] | None = None
    visibility: str


class ZooLineageEdge(_Record):
    from_: str = Field(alias="from")
    to: str
    relation: str
    kind: str


class ZooAncestorNode(_Record):
    id: str
    name: str
    kind: str
    relation: str
    depth: int
    direct_parent_of: tuple[str, ...] | None
    license: str | None = None
    parameter_count: int | None
    dataset_tags: tuple[str, ...] | None
    artifact_sha256: str | None = None


class ZooLineageSummary(_Record):
    transitive_licenses: tuple[str, ...] | None
    license_compatible: bool
    decontamination_status: str
    cycle_detected: bool
    total_ancestors: int


class ZooAncestorsOut(_Record):
    specimen_id: str
    visibility: str
    ancestors: tuple[ZooAncestorNode, ...] | None
    edges: tuple[ZooLineageEdge, ...] | None
    root_base_models: tuple[str, ...] | None
    pretraining_corpora: tuple[str, ...] | None
    merged_parents: tuple[str, ...] | None
    max_depth: int
    lineage_summary: ZooLineageSummary


class ZooDescendantNode(_Record):
    id: str
    name: str
    family: str
    relation: str
    depth: int
    parent_id: str
    license: str | None = None
    parameter_count: int | None
    weights: ZooSpecimenWeights
    dataset_tags: tuple[str, ...] | None


class ZooRelationCounts(_Record):
    finetune: int
    adapter: int
    merge: int
    quantized: int


class ZooDescendantsOut(_Record):
    specimen_id: str
    relation_filter: str | None = None
    visibility: str
    descendants: tuple[ZooDescendantNode, ...] | None
    edges: tuple[ZooLineageEdge, ...] | None
    counts_by_relation: ZooRelationCounts
    total: int


class Activity(_Record):
    running: int
    queued: int
    stalled: int
    unknown: int
    unassigned: int | None = None


class EvidenceCounts(_Record):
    runs: int
    complete: int
    incomplete: int
    provenance: int
    qualified: int


class SourceReport(_Record):
    claims: str | None = None
    scope: str | None = None
    fleet: str | None = None
    network: str | None = None
    references: str | None = None
    registry: str | None = None
    project: str | None = None
    queue: str | None = None
    catalog: str | None = None
    research: str
    releases: str | None = None
    release_check: str | None = None


class DashboardFamily(_Record):
    activity: Activity | None = None
    family: str
    focus: str
    documentation: str | None = None
    models: int
    repositories: int
    listed: int
    with_weights: int
    with_runs: int
    evidence: EvidenceCounts
    last_updated: str | None = None


class ProjectModel(_Record):
    model: str
    family: str
    phase: str
    digest: str
    recorded: str
    revisions: int


class Recount(_Record):
    model: str
    evaluated_at: str
    panel_sha256: str
    protocol_sha256: str
    artifact_sha256: str
    items: int
    families: int
    passes: int
    invalid: int
    timeouts: int
    abstentions: int
    points: float


class Review(_Record):
    repository: str
    revision: str
    manifest_files: int
    indexed_shards: int
    weight_bytes: int
    layers: int
    configured_context: int
    bits: int | None = None
    group_size: int | None = None
    missing_card_links: tuple[str, ...] | None
    receipt: str
    receipt_file_sha256: str
    evaluated_repository: str
    sei: Recount | None = None


class Release(_Record):
    review: Review | None = None
    repository: str
    revision: str
    updated: str
    task: str | None = None
    license: str | None = None
    formats: tuple[str, ...] | None
    weight_files: int
    adapter_files: int
    checksum_manifest: bool
    evaluation_files: int


class RevisionIn(TypedDict):
    job_link: NotRequired[JobLink]
    org: NotRequired[str]
    model: str
    family: str
    phase: Literal["design", "training", "evaluation", "review", "archived"]
    summary: str
    parent: NotRequired[str]
    base_repository: NotRequired[str]
    base_revision: NotRequired[str]
    checkpoint_sha256: NotRequired[str]
    format: NotRequired[str]
    run_id: NotRequired[str]
    job_id: NotRequired[str]
    visibility: NotRequired[Literal["private"]]


class Revision(_Record):
    digest: str
    card: RevisionIn
    recorded: str


class RevisionsOut(_Record):
    data: tuple[Revision, ...] | None
    total: int
    page: int
    pages: int


class GovernanceLinks(_Record):
    zips_url: str
    network_url: str
    key_zips: tuple[str, ...] | None
    vote_urls: ZooVoteURLs | None = None
    zoo_dao: ZooGovernanceContract | None = None
    hanzo_governor: ZooGovernanceContract | None = None
    lux_dao: ZooGovernanceContract | None = None
    families_endpoint: str | None = None
    specimens_endpoint: str | None = None
