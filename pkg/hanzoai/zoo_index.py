"""Private declarations, managed fleet entries and evidence-backed Zoo indexes."""

from __future__ import annotations

from typing import Literal, TypedDict

from pydantic import Field, model_validator

from hanzoai.zoo_records import SourceReport, _Record


class IndexOpts(TypedDict, total=False):
    """History applies to fleet. A benchmark comparison takes up to 16 comma-separated models."""

    history: bool
    status: str
    since: str
    org: str
    include_private: bool
    model: str
    models: str
    view: Literal["compare", "leaderboard", "pareto"]
    benchmark: str
    domain: str
    track: str
    metric: str
    axis: Literal["latency", "cost", "memory", "energy", "active_parameters"]
    limit: int
    cursor: str


class ScientificAttribution(_Record):
    """Science declarations about authorship. A declared worker carries no scheduler authority."""

    source: str
    provenance: str
    scientist_schema: str | None = Field(default=None, alias="schema")
    project: str | None = None
    system: str | None = None
    subject: str | None = None
    model: str | None = None
    agent_id: str | None = None
    agent_model: str | None = None
    agent_host: str | None = None
    agent_model_revision: str | None = None
    agent_harness: str | None = None
    mcp_client: str | None = None
    worker: str | None = None
    namespace: str | None = None
    workflow_id: str | None = None
    execution_id: str | None = None
    attempt: int | None = None
    recorded_at: str | None = None
    received_at: str | None = None
    seq: int | None = None
    state: str
    historical_import: bool | None = None
    scored: bool | None = None
    autonomous: bool | None = None
    conflict: bool | None = None


class QueueEntry(_Record):
    """Use claimed_worker for the assigned machine. Target is a request and agent fields are declarations."""

    namespace: str
    job_id: str
    run_id: str
    type: str
    state: str
    attempt: int
    started: str | None = None
    closed: str | None = None
    heartbeat: str | None = None
    heartbeat_state: str
    lease_expiry: str | None = None
    claimed_worker: str | None = None
    worker_name: str | None = None
    worker_observed_at: str | None = None
    claim: str | None = None
    target: str | None = None
    model: str | None = None
    agent: str | None = None
    agent_model: str | None = None
    harness: str | None = None
    declared_trigger: str | None = None
    trigger: str | None = None
    schedule_id: str | None = None
    not_before: str | None = None


class ActivityWorker(_Record):
    """Registered capacity. A busy worker alone does not identify the job."""

    id: str
    task_claim_mode: str | None = None
    hostname: str | None = None
    state: str
    heartbeat: str | None = None
    version: str | None = None
    busy: bool
    capabilities: tuple[str, ...] | None
    gpus: tuple[str, ...] | None


class ChainNetworkState(_Record):
    """A consensus network at the time the server observed it."""

    key: str
    brand: str
    network: str
    network_id: int
    chain_id: int
    genesis_hash: str | None = None
    aliases: tuple[str, ...] | None = None
    height: int
    quorum: int
    committee_size: int
    peers_connected: int
    peers_expected: int
    has_quorum: bool


class IndexRecord(_Record):
    """A single observation. Missing numeric values indicate missing evidence."""

    attribution: ScientificAttribution | None = None
    job: QueueEntry | None = None
    worker: ActivityWorker | None = None
    system: str | None = None
    protocol_sha256: str | None = None
    panel_sha256: str | None = None
    release_status: str | None = None
    assessed_at: str | None = None
    id: str
    kind: str
    source: str
    status: str | None = None
    title: str | None = None
    model: str | None = None
    family: str | None = None
    revision: str | None = None
    repository: str | None = None
    license: str | None = None
    format: str | None = None
    checkpoint_sha256: str | None = None
    digest: str | None = None
    parent: str | None = None
    relation: str | None = None
    cites: tuple[str, ...] | None = None
    recorded: str | None = None
    run_id: str | None = None
    receipt_sha256: str | None = None
    benchmark: str | None = None
    split: str | None = None
    domain: str | None = None
    track: str | None = None
    cohort: str | None = None
    metric: str | None = None
    unit: str | None = None
    direction: str | None = None
    value: float | None = None
    lo: float | None = None
    hi: float | None = None
    n: int | None = None
    of: int | None = None
    latency_ms: float | None = None
    cost_usd: float | None = None
    memory_bytes: float | None = None
    active_parameters: float | None = None
    energy_j: float | None = None
    rank: int | None = None
    frontier: bool | None = None
    chain: ChainNetworkState | None = None


class IndexOut(_Record):
    """Check sources and history_truncated before interpreting an empty page."""

    observed_at: str | None = None
    history_truncated: bool | None = None
    visibility: str
    sources: SourceReport
    data: tuple[IndexRecord, ...]
    total: int
    next_cursor: str | None = None

    @model_validator(mode="after")
    def _check_page(self) -> IndexOut:
        if not self.visibility or not self.sources.research or self.total < len(self.data):
            raise ValueError("Incomplete Zoo index")
        for row in self.data:
            if not (row.id and row.kind and row.source):
                raise ValueError("Missing Zoo evidence identity")
            if self.visibility == "public" and (row.attribution or row.job or row.worker):
                raise ValueError("Unexpected private Zoo data")
        return self
