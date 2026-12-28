"""Typed dataclasses for atomic generation leases & Release Audit Matrix on ``/v1/zoo/*``."""

from __future__ import annotations

from typing import Any, Dict, Tuple, Literal, Mapping, Optional, TypedDict
from dataclasses import field, dataclass

from hanzoai.wire import flag, rows, text, number, strings

#: Canonical Server-Sent Events emitted on ``GET /v1/zoo/stream``.
ZOO_STREAM_EVENTS: Tuple[str, ...] = (
    "snapshot",
    "generation_updated",
    "status_update",
    "lease_claimed",
    "lease_renewed",
    "lease_released",
    "audit_updated",
    "audit_confirmed",
    "agent_heartbeat",
    "agent_deleted",
    "publication_changed",
    "revision_saved",
    "update_posted",
    "model_updated",
    "gate_updated",
)


def _dict(v: Any) -> Dict[str, Any]:
    return dict(v) if isinstance(v, Mapping) else {}


def _opt_float(body: Any, key: str) -> Optional[float]:
    v = body.get(key) if isinstance(body, Mapping) else None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ── Atomic Generation Leases ─────────────────────────────────────────────────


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
class GenerationLease:
    family: str = ""
    species: str = ""
    generation: str = ""
    track: str = ""
    mode: str = ""
    active: bool = False
    holder: str = ""
    work: str = ""
    node: str = ""
    job_id: str = ""
    fencing_token: int = 0
    claimed_at: str = ""
    renewed_at: str = ""
    expires_at: str = ""
    ttl_seconds: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "GenerationLease":
        b = _dict(body)
        return cls(
            family=text(b, "family"),
            species=text(b, "species"),
            generation=text(b, "generation"),
            track=text(b, "track"),
            mode=text(b, "mode"),
            active=flag(b, "active"),
            holder=text(b, "holder"),
            work=text(b, "work"),
            node=text(b, "node"),
            job_id=text(b, "job_id"),
            fencing_token=number(b, "fencing_token"),
            claimed_at=text(b, "claimed_at"),
            renewed_at=text(b, "renewed_at"),
            expires_at=text(b, "expires_at"),
            ttl_seconds=number(b, "ttl_seconds"),
            raw=b,
        )


@dataclass(frozen=True)
class LeaseOut:
    visibility: str = ""
    lease: GenerationLease = field(default_factory=GenerationLease)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "LeaseOut":
        b = _dict(body)
        return cls(
            visibility=text(b, "visibility"),
            lease=GenerationLease.read(b.get("lease")),
            raw=b,
        )


# ── Release Audit Matrix & Confirmation Sign-Off ─────────────────────────────


@dataclass(frozen=True)
class AuditCheck:
    status: str = "pending"
    score: Optional[float] = None
    summary: str = ""
    receipt_url: str = ""
    measured_sha256: str = ""

    @classmethod
    def read(cls, body: Any) -> "AuditCheck":
        b = _dict(body)
        return cls(
            status=text(b, "status") or "pending",
            score=_opt_float(b, "score"),
            summary=text(b, "summary"),
            receipt_url=text(b, "receipt_url"),
            measured_sha256=text(b, "measured_sha256"),
        )


@dataclass(frozen=True)
class WeightAuditChecks:
    identity: AuditCheck = field(default_factory=AuditCheck)
    propaganda: AuditCheck = field(default_factory=AuditCheck)
    privacy: AuditCheck = field(default_factory=AuditCheck)
    safety: AuditCheck = field(default_factory=AuditCheck)
    benchmarks: AuditCheck = field(default_factory=AuditCheck)
    performance: AuditCheck = field(default_factory=AuditCheck)
    checksum_provenance: AuditCheck = field(default_factory=AuditCheck)

    @classmethod
    def read(cls, body: Any) -> "WeightAuditChecks":
        b = _dict(body)
        return cls(
            identity=AuditCheck.read(b.get("identity")),
            propaganda=AuditCheck.read(b.get("propaganda")),
            privacy=AuditCheck.read(b.get("privacy")),
            safety=AuditCheck.read(b.get("safety")),
            benchmarks=AuditCheck.read(b.get("benchmarks")),
            performance=AuditCheck.read(b.get("performance")),
            checksum_provenance=AuditCheck.read(b.get("checksum_provenance")),
        )


class AuditCheckBody(TypedDict, total=False):
    status: Literal["pass", "reported", "pending", "fail", "stale"]
    measured_sha256: str
    receipt_url: str
    summary: str
    score: float


class RecordAuditBody(TypedDict, total=False):
    org: str
    artifact_key: str
    format: str
    hf_repo: str
    hf_revision: str
    weight_sha256: str
    hf_sha256_match: bool
    decode_tok_s: float
    ttft_ms: float
    peak_vram_gib: float
    gate_program: str
    gates_passed: int
    gates_total: int
    track: str
    visibility: Literal["private"]
    checks: Mapping[str, AuditCheckBody]


class ConfirmAuditBody(TypedDict, total=False):
    """Bind confirmation or revocation to the current report's evidence digest."""

    org: str
    artifact_key: str
    weight_sha256: str
    evidence_digest: str
    confirmed: bool
    note: str


@dataclass(frozen=True)
class AuditDeclaration:
    """A reporter's assertions, kept separate from verified Science fields."""

    hf_sha256_match: bool
    gate_program: str
    gates_passed: int
    gates_total: int

    @classmethod
    def read(cls, body: Any) -> Optional["AuditDeclaration"]:
        if not isinstance(body, Mapping):
            return None
        b = _dict(body)
        return cls(
            hf_sha256_match=flag(b, "hf_sha256_match"),
            gate_program=text(b, "gate_program"),
            gates_passed=number(b, "gates_passed"),
            gates_total=number(b, "gates_total"),
        )


@dataclass(frozen=True)
class WeightAudit:
    family: str = ""
    species: str = ""
    generation: str = ""
    artifact_key: str = ""
    format: str = ""
    hf_repo: str = ""
    hf_url: str = ""
    hf_revision: str = ""
    weight_sha256: str = ""
    hf_sha256_match: bool = False
    sha_verified: bool = False
    decode_tok_s: Optional[float] = None
    ttft_ms: Optional[float] = None
    peak_vram_gib: Optional[float] = None
    gate_program: str = ""
    gates_passed: int = 0
    gates_total: int = 0
    track: str = ""
    visibility: str = ""
    checks: WeightAuditChecks = field(default_factory=WeightAuditChecks)
    status: str = ""
    confirmed: bool = False
    confirmed_by: str = ""
    confirmed_at: str = ""
    confirmed_sha256: str = ""
    confirm_note: str = ""
    updated_at: str = ""
    updated_by: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)
    reported: Optional[AuditDeclaration] = None
    evidence_digest: str = ""

    @classmethod
    def read(cls, body: Any) -> "WeightAudit":
        b = _dict(body)
        return cls(
            family=text(b, "family"),
            species=text(b, "species"),
            generation=text(b, "generation"),
            artifact_key=text(b, "artifact_key"),
            reported=AuditDeclaration.read(b.get("reported")),
            evidence_digest=text(b, "evidence_digest"),
            format=text(b, "format"),
            hf_repo=text(b, "hf_repo"),
            hf_url=text(b, "hf_url"),
            hf_revision=text(b, "hf_revision"),
            weight_sha256=text(b, "weight_sha256"),
            hf_sha256_match=flag(b, "hf_sha256_match"),
            sha_verified=flag(b, "sha_verified"),
            decode_tok_s=_opt_float(b, "decode_tok_s"),
            ttft_ms=_opt_float(b, "ttft_ms"),
            peak_vram_gib=_opt_float(b, "peak_vram_gib"),
            gate_program=text(b, "gate_program"),
            gates_passed=number(b, "gates_passed"),
            gates_total=number(b, "gates_total"),
            track=text(b, "track"),
            visibility=text(b, "visibility"),
            checks=WeightAuditChecks.read(b.get("checks")),
            status=text(b, "status"),
            confirmed=flag(b, "confirmed"),
            confirmed_by=text(b, "confirmed_by"),
            confirmed_at=text(b, "confirmed_at"),
            confirmed_sha256=text(b, "confirmed_sha256"),
            confirm_note=text(b, "confirm_note"),
            updated_at=text(b, "updated_at"),
            updated_by=text(b, "updated_by"),
            raw=b,
        )


@dataclass(frozen=True)
class WeightAuditOut:
    visibility: str = ""
    audit: WeightAudit = field(default_factory=WeightAudit)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "WeightAuditOut":
        b = _dict(body)
        return cls(
            visibility=text(b, "visibility"),
            audit=WeightAudit.read(b.get("audit")),
            raw=b,
        )


@dataclass(frozen=True)
class ReleaseIndexSummary:
    total_artifacts: int = 0
    confirmed_artifacts: int = 0
    audited_artifacts: int = 0
    ready_artifacts: int = 0
    stale_artifacts: int = 0
    failing_artifacts: int = 0
    pending_artifacts: int = 0
    active_leases: int = 0
    branch_tracks: int = 0

    @classmethod
    def read(cls, body: Any) -> "ReleaseIndexSummary":
        b = _dict(body)
        return cls(
            total_artifacts=number(b, "total_artifacts"),
            confirmed_artifacts=number(b, "confirmed_artifacts"),
            audited_artifacts=number(b, "audited_artifacts"),
            ready_artifacts=number(b, "ready_artifacts"),
            stale_artifacts=number(b, "stale_artifacts"),
            failing_artifacts=number(b, "failing_artifacts"),
            pending_artifacts=number(b, "pending_artifacts"),
            active_leases=number(b, "active_leases"),
            branch_tracks=number(b, "branch_tracks"),
        )


@dataclass(frozen=True)
class ReleaseIndexEntry:
    family: str = ""
    family_name: str = ""
    species: str = ""
    generation: str = ""
    generation_name: str = ""
    stage: str = ""
    visibility: str = ""
    audit: WeightAudit = field(default_factory=WeightAudit)
    lease: Optional[GenerationLease] = None
    leases: Tuple[GenerationLease, ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "ReleaseIndexEntry":
        b = _dict(body)
        raw_lease = b.get("lease")
        return cls(
            family=text(b, "family"),
            family_name=text(b, "family_name"),
            species=text(b, "species"),
            generation=text(b, "generation"),
            generation_name=text(b, "generation_name"),
            stage=text(b, "stage"),
            visibility=text(b, "visibility"),
            audit=WeightAudit.read(b.get("audit")),
            lease=GenerationLease.read(raw_lease) if isinstance(raw_lease, Mapping) else None,
            leases=tuple(GenerationLease.read(item) for item in rows(b, "leases")),
            raw=b,
        )


@dataclass(frozen=True)
class ReleaseIndexGroup:
    family: str = ""
    family_name: str = ""
    species: str = ""
    entries: Tuple[ReleaseIndexEntry, ...] = ()

    @classmethod
    def read(cls, body: Any) -> "ReleaseIndexGroup":
        b = _dict(body)
        return cls(
            family=text(b, "family"),
            family_name=text(b, "family_name"),
            species=text(b, "species"),
            entries=tuple(ReleaseIndexEntry.read(e) for e in rows(b, "entries")),
        )


@dataclass(frozen=True)
class ReleaseIndexOut:
    visibility: str = ""
    summary: ReleaseIndexSummary = field(default_factory=ReleaseIndexSummary)
    data: Tuple[ReleaseIndexEntry, ...] = ()
    by_lineage: Tuple[ReleaseIndexGroup, ...] = ()
    total: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, body: Any) -> "ReleaseIndexOut":
        b = _dict(body)
        items = tuple(ReleaseIndexEntry.read(e) for e in rows(b, "data"))
        return cls(
            visibility=text(b, "visibility"),
            summary=ReleaseIndexSummary.read(b.get("summary")),
            data=items,
            by_lineage=tuple(ReleaseIndexGroup.read(g) for g in rows(b, "by_lineage")),
            total=number(b, "total") if "total" in b else len(items),
            raw=b,
        )
