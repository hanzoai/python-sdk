"""Private Zoo session declarations and reviewed publication inputs."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal, TypedDict, NotRequired

from pydantic import ConfigDict, StrictBool, TypeAdapter, ValidationError, model_validator

from hanzoai.zoo_index import IndexOut, IndexOpts
from hanzoai.zoo_records import ZooPublishUpdateIn, _Record
from hanzoai.zoo_release_types import GenerationLease

if TYPE_CHECKING:
    from hanzoai.zoo_types import ModelDetailOut


class FleetOpts(IndexOpts, total=False):
    include_scientists: bool
    target_model: str
    machine_id: str
    phase: str


class AgentReport(TypedDict):
    """A private IAM session declaration. Supply a target model or phase."""

    agent_id: str
    session_name: NotRequired[str]
    agent_harness: NotRequired[str]
    agent_llm: NotRequired[str]
    declared_autonomous: NotRequired[bool]
    machine_id: NotRequired[str]
    hardware_class: NotRequired[str]
    gpu_backend: NotRequired[str]
    target_model: NotRequired[str]
    study_id: NotRequired[str]
    phase: NotRequired[str]
    step_current: NotRequired[int]
    step_total: NotRequired[int]
    last_metric: NotRequired[str]
    job_id: NotRequired[str]
    eta: NotRequired[str]
    ttl_seconds: NotRequired[int]
    status: NotRequired[Literal["active", "completed", "failed"]]


class AgentHeartbeatIn(AgentReport):
    org: NotRequired[str]


class AgentHeartbeat(_Record):
    agent_id: str
    source: Literal["declared"]
    actor: str | None = None
    last_heartbeat_at: str
    updated_at: str
    session_name: str | None = None
    agent_harness: str | None = None
    agent_llm: str | None = None
    declared_autonomous: StrictBool | None = None
    machine_id: str | None = None
    hardware_class: str | None = None
    gpu_backend: str | None = None
    target_model: str | None = None
    study_id: str | None = None
    phase: str | None = None
    step_current: int | None = None
    step_total: int | None = None
    last_metric: str | None = None
    job_id: str | None = None
    eta: str | None = None
    ttl_seconds: int
    status: str

    @model_validator(mode="after")
    def _check_declaration(self) -> AgentHeartbeat:
        if not (self.agent_id and self.last_heartbeat_at and self.updated_at and self.status):
            raise ValueError("Incomplete Zoo session declaration")
        return self


class AgentHeartbeatOut(_Record):
    visibility: Literal["private_included"]
    agent: AgentHeartbeat


class AgentDeleteOut(_Record):
    deleted: Literal[True]
    agent_id: str
    status: Literal["completed"]


class FleetAlert(_Record):
    kind: str
    severity: str
    agent_id: str | None = None
    agent_ids: tuple[str, ...] = ()
    target_model: str | None = None
    machine_id: str | None = None
    message: str


class FleetSummary(_Record):
    active_agents: int
    stale_agents: int
    idle_machines: int
    active_models: int
    alerts_count: int


ScientistScope = Literal["own_reports", "project"]
ScientistSource = Literal["ready", "unavailable", "omitted", "unsupported"]


class ScientistDeclaration(_Record):
    """A reporting agent's own host and model, independent of managed execution."""

    model_config = ConfigDict(extra="forbid")
    source: Literal["declared"]
    agent_id: str
    host: str
    status: str
    last_seen: str
    expires_at: str
    project: str
    harness: str | None = None
    model: str | None = None
    model_revision: str | None = None
    study_id: str | None = None
    autonomous: StrictBool | None = None

    @model_validator(mode="after")
    def _complete(self) -> ScientistDeclaration:
        if not all((self.agent_id, self.host, self.status, self.last_seen, self.expires_at, self.project)):
            raise ValueError("Incomplete Science declaration")
        return self


class FleetOut(IndexOut):
    """Summary counts declared reports. Data and total describe managed execution."""

    generated_at: str
    org: str
    project: str | None = None
    scientist_source: ScientistSource | None = None
    scientist_scope: ScientistScope | None = None
    scientists: tuple[ScientistDeclaration, ...] | None = None
    summary: FleetSummary
    agents: tuple[AgentHeartbeat, ...]
    alerts: tuple[FleetAlert, ...]
    leases: tuple[GenerationLease, ...] = ()

    @model_validator(mode="after")
    def _scoped(self) -> FleetOut:
        if (
            self.visibility != "private_included"
            or (self.scientist_source is None) != (self.scientists is None)
            or (self.scientist_source is not None and not self.project)
            or (self.scientist_scope is not None and self.scientist_source != "ready")
            or (self.scientists and self.scientist_source != "ready")
            or any(s.project != self.project for s in self.scientists or ())
        ):
            raise ValueError("Unexpected private Science projection")
        return self

    def check_scientists(self, requested: bool) -> None:
        if self.scientist_source not in (None, "omitted") and requested is not True:
            raise ValueError("Unexpected private Science projection")


def agent_id(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.:_-]{0,127}", value):
        raise ValueError("Invalid Zoo agent identifier")
    return value


def digest(value: str) -> str:
    normalized = value.strip().lower().removeprefix("sha256:")
    if not re.fullmatch("[0-9a-f]{64}", normalized):
        raise ValueError("Expected a SHA-256 digest")
    return normalized


_heartbeat = TypeAdapter(AgentHeartbeatIn)
_publication = TypeAdapter(ZooPublishUpdateIn)


def heartbeat_body(body: AgentHeartbeatIn) -> AgentHeartbeatIn:
    if isinstance(body, dict) and ("autonomous" in body or "verified" in body):
        raise ValueError("Use declared_autonomous for a private session declaration")
    try:
        request = _heartbeat.validate_python(body, strict=True)
    except ValidationError:
        raise ValueError("Invalid Zoo session declaration") from None
    agent_id(request["agent_id"])
    if not (request.get("target_model", "").strip() or request.get("phase", "").strip()):
        raise ValueError("Expected a target model or phase")
    return request


def publication_body(body: ZooPublishUpdateIn) -> ZooPublishUpdateIn:
    try:
        request = _publication.validate_python(body, strict=True)
    except ValidationError:
        raise ValueError("Invalid Zoo publication request") from None
    request["subject_digest"] = digest(request["subject_digest"])
    if len(request) == 1:
        raise ValueError("Expected an explicit publication decision")
    claims = request.get("published_claims", [])
    if len(claims) > 32:
        raise ValueError("Too many claims")
    for claim in claims:
        if not (claim["label"] and claim["value"] and claim["methodology"] and claim["track"]):
            raise ValueError("Incomplete claim evidence")
        claim["receipt_ref"] = digest(claim["receipt_ref"])
        if "id" in claim and digest(claim["id"]) != claim["id"]:
            raise ValueError("Invalid Zoo claim ID")
    return request


def reviewed_subject(detail: ModelDetailOut, id: str) -> str | None:
    model = detail.model
    gates = model.gates_summary
    if (
        detail.visibility == "private_included"
        and model.id == id.lower()
        and model.certified is True
        and gates is not None
        and gates.paired_certified is True
        and gates.publication_allowed is True
        and gates.subject_digest
        and re.fullmatch("[0-9a-f]{64}", gates.subject_digest)
    ):
        return gates.subject_digest
    return None


def publication_matches(detail: ModelDetailOut, id: str, request: ZooPublishUpdateIn) -> bool:
    publication = detail.model.publication
    if reviewed_subject(detail, id) != request["subject_digest"] or not publication:
        return False
    if publication.subject_digest != request["subject_digest"]:
        return False
    if "published_summary" in request and request["published_summary"] != (publication.published_summary or ""):
        return False
    if "publish_gate_receipts" in request and request["publish_gate_receipts"] != publication.publish_gate_receipts:
        return False
    claims = publication.published_claims
    if len({c.id for c in claims}) != len(claims) or any(not re.fullmatch("[0-9a-f]{64}", c.id) for c in claims):
        return False
    requested = request.get("published_claims")
    if requested is None:
        return True
    return len(requested) == len(claims) and all(
        all(getattr(claim, key) == value for key, value in decision.items())
        for decision, claim in zip(requested, claims, strict=True)
    )
