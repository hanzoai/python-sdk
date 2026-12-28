"""Private declarations, managed fleet entries and evidence-backed Zoo indexes."""

from __future__ import annotations

import re
from typing import Any, Literal, Mapping, TypedDict

from pydantic import Field, StrictBool, model_validator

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

    # Evaluated target of a private run only. This conveys no ancestry or approval.
    candidate_id: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$", strict=True)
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
    attempt: int | None = Field(default=None, strict=True)
    recorded_at: str | None = None
    received_at: str | None = None
    seq: int | None = None
    state: str
    historical_import: bool | None = None
    scored: bool | None = None
    autonomous: bool | None = None
    conflict: bool | None = None

    @model_validator(mode="after")
    def _check_candidate(self) -> ScientificAttribution:
        if "candidate_id" in self.model_fields_set and (
            not self.candidate_id
            or self.source != "run"
            or not self.state
            or self.state == "retracted"
            or self.historical_import
            or self.conflict
            or not self.project
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,127}", self.project)
            or ".." in self.project
        ):
            raise ValueError("Invalid private Science candidate binding")
        return self


def run_page(page: dict[str, Any]) -> dict[str, Any]:
    if "candidate_id" in page or "attribution" in page:
        raise ValueError("Unexpected page-level Zoo attribution")
    return page


def run_attribution(row: Mapping[str, Any], scope: str) -> ScientificAttribution | None:
    if "candidate_id" in row or not row.get("id"):
        raise ValueError("Invalid Zoo run record")
    if row.get("attribution") is None:
        return None
    if scope != "private_included":
        raise ValueError("Unexpected private Zoo attribution")
    return ScientificAttribution.model_validate(row["attribution"])


class QueueEntry(_Record):
    """Use claimed_worker for the assigned machine. Target is a request and agent fields are declarations."""

    namespace: str
    job_id: str
    run_id: str
    type: str
    state: str
    attempt: int = Field(strict=True)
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
    busy: StrictBool
    busy_known: StrictBool | None = None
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

    def check_candidate(self, path: str) -> None:
        a, j = self.attribution, self.job
        if not a or not a.candidate_id:
            return
        if not self.run_id or self.worker:
            raise ValueError("Missing Science run binding")
        if path in {"evaluations", "receipts", "optimizations", "benchmarks"}:
            if self.source != "science" or j:
                raise ValueError("Unexpected Science evidence source")
            return
        # Ledger run and managed execution IDs have distinct namespaces.
        if (
            path != "fleet"
            or self.source != "compute"
            or self.kind != "job"
            or not j
            or self.cites != (self.run_id,)
            or not a.namespace
            or a.namespace != j.namespace
            or not a.workflow_id
            or a.workflow_id != j.job_id
            or not a.execution_id
            or a.execution_id != j.run_id
            or not a.attempt
            or a.attempt <= 0
            or a.attempt != j.attempt
            or (a.worker and j.claimed_worker and a.worker != j.claimed_worker)
        ):
            raise ValueError("Invalid Science execution link")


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
            if self.visibility != "private_included" and (row.attribution or row.job or row.worker):
                raise ValueError("Unexpected private Zoo data")
        return self
