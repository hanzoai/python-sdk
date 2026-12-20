# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Strongly typed domain models for HMEM 2.0, Kai governance, recovery, checkpoints, and hardware."""

from __future__ import annotations

import os
import hmac
import json
import hashlib
from enum import StrEnum
from typing import Any
from datetime import UTC, datetime
from dataclasses import field, dataclass

from .errors import TenantIsolationError, ProofVerificationError


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(UTC).isoformat()


def parse_iso_datetime(value: str) -> datetime:
    """Parse an ISO-8601 timestamp, normalizing naive datetimes to UTC."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def canonical_json(data: Any) -> str:
    """Deterministic UTF-8 canonical JSON serialization for hashing and signing."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    """Return lowercase SHA-256 hex digest."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


class MemoryScope(StrEnum):
    """The 4 strict HMEM 2.0 memory scopes."""

    PROJECT = "project"
    USER = "user"
    ORGANIZATION = "organization"
    SEMANTIC = "semantic"


class MemoryStatus(StrEnum):
    """Lifecycle state of a stored memory or skill."""

    ACTIVE = "active"
    QUARANTINED = "quarantined"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"


class ActorKind(StrEnum):
    """Identity category of the caller interacting with the learning core."""

    USER = "user"
    SYSTEM = "system"
    MODEL = "model"
    AGENT = "agent"


class TaskDifficulty(StrEnum):
    """Difficulty tier for selective retrieval and adaptive recovery."""

    TRIVIAL = "trivial"
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"
    EXPERT = "expert"


class HardwareBackend(StrEnum):
    """Supported local acceleration backends for idle-compute learning."""

    METAL_MLX = "metal_mlx"
    CUDA = "cuda"
    ROCM = "rocm"
    CPU = "cpu"


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Strict tenant identity enforced on every read, write, export, import, reset, and rollback."""

    org_id: str
    user_id: str
    project_id: str

    def __post_init__(self) -> None:
        for field_name in ("org_id", "user_id", "project_id"):
            val = getattr(self, field_name)
            if not isinstance(val, str) or not val.strip():
                raise TenantIsolationError(
                    f"TenantContext.{field_name} must be a non-empty string (fail-closed)."
                )
            if val != val.strip() or any(ch in val for ch in ("\x00", "\n", "\r")):
                raise TenantIsolationError(
                    f"TenantContext.{field_name} contains invalid whitespace or control characters."
                )

    @property
    def tenant_key(self) -> str:
        """Canonical composite tenant key."""
        return f"{self.org_id}:{self.user_id}:{self.project_id}"

    def digest(self) -> str:
        """SHA-256 digest of the tenant triple (safe for authenticated headers)."""
        return sha256_hex(
            canonical_json(
                {
                    "org_id": self.org_id,
                    "user_id": self.user_id,
                    "project_id": self.project_id,
                }
            )
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "org_id": self.org_id,
            "user_id": self.user_id,
            "project_id": self.project_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TenantContext:
        return cls(
            org_id=str(data.get("org_id", "")),
            user_id=str(data.get("user_id", "")),
            project_id=str(data.get("project_id", "")),
        )


@dataclass(frozen=True, slots=True)
class ExecutionProof:
    """Cryptographically verifiable proof of a successful execution required for skill promotion."""

    command: str
    artifact_digest: str
    exit_code: int
    output_digest: str
    verifier_id: str
    verified_at: str
    proof_hash: str

    @staticmethod
    def compute_hash(
        *,
        command: str,
        artifact_digest: str,
        exit_code: int,
        output_digest: str,
        verifier_id: str,
        verified_at: str,
    ) -> str:
        payload = {
            "command": command,
            "artifact_digest": artifact_digest,
            "exit_code": exit_code,
            "output_digest": output_digest,
            "verifier_id": verifier_id,
            "verified_at": verified_at,
        }
        return sha256_hex("hmem-proof-v2:" + canonical_json(payload))

    @classmethod
    def create(
        cls,
        *,
        command: str,
        artifact_content: bytes | str,
        exit_code: int,
        output: bytes | str,
        verifier_id: str,
        verified_at: str | None = None,
    ) -> ExecutionProof:
        ts = verified_at or utc_now_iso()
        artifact_digest = sha256_hex(artifact_content)
        output_digest = sha256_hex(output)
        proof_hash = cls.compute_hash(
            command=command,
            artifact_digest=artifact_digest,
            exit_code=exit_code,
            output_digest=output_digest,
            verifier_id=verifier_id,
            verified_at=ts,
        )
        return cls(
            command=command,
            artifact_digest=artifact_digest,
            exit_code=exit_code,
            output_digest=output_digest,
            verifier_id=verifier_id,
            verified_at=ts,
            proof_hash=proof_hash,
        )

    def verify(self) -> bool:
        """Verify structural validity and SHA-256 proof hash integrity."""
        if not self.command.strip() or not self.verifier_id.strip():
            return False
        if not self.artifact_digest or not self.output_digest or not self.proof_hash:
            return False
        expected = self.compute_hash(
            command=self.command,
            artifact_digest=self.artifact_digest,
            exit_code=self.exit_code,
            output_digest=self.output_digest,
            verifier_id=self.verifier_id,
            verified_at=self.verified_at,
        )
        return hmac.compare_digest(expected, self.proof_hash)

    def assert_valid_success(self) -> None:
        """Raise ProofVerificationError unless proof hash is authentic and exit_code == 0."""
        if not self.verify():
            raise ProofVerificationError("ExecutionProof failed cryptographic hash verification.")
        if self.exit_code != 0:
            raise ProofVerificationError(
                f"ExecutionProof exit_code must be 0 for verified skill promotion (got {self.exit_code})."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "artifact_digest": self.artifact_digest,
            "exit_code": self.exit_code,
            "output_digest": self.output_digest,
            "verifier_id": self.verifier_id,
            "verified_at": self.verified_at,
            "proof_hash": self.proof_hash,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExecutionProof:
        return cls(
            command=str(data["command"]),
            artifact_digest=str(data["artifact_digest"]),
            exit_code=int(data["exit_code"]),
            output_digest=str(data["output_digest"]),
            verifier_id=str(data["verifier_id"]),
            verified_at=str(data["verified_at"]),
            proof_hash=str(data["proof_hash"]),
        )


@dataclass(frozen=True, slots=True)
class MemoryEntry:
    """A single tenant-isolated HMEM 2.0 memory record."""

    entry_id: str
    scope: MemoryScope
    org_id: str
    user_id: str
    project_id: str
    key: str
    content: str
    confidence: float
    status: MemoryStatus = MemoryStatus.ACTIVE
    provenance: str = "verified-execution"
    api_version: str = "1.0"
    dependencies: dict[str, str] = field(default_factory=dict)
    token_cost: int = 32
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    expires_at: str | None = None
    superseded_by: str | None = None
    quarantine_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def tenant(self) -> TenantContext:
        return TenantContext(org_id=self.org_id, user_id=self.user_id, project_id=self.project_id)

    def content_sha256(self) -> str:
        return sha256_hex(canonical_json(self.to_dict()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "scope": self.scope.value,
            "org_id": self.org_id,
            "user_id": self.user_id,
            "project_id": self.project_id,
            "key": self.key,
            "content": self.content,
            "confidence": self.confidence,
            "status": self.status.value,
            "provenance": self.provenance,
            "api_version": self.api_version,
            "dependencies": dict(sorted(self.dependencies.items())),
            "token_cost": self.token_cost,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "superseded_by": self.superseded_by,
            "quarantine_reason": self.quarantine_reason,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryEntry:
        return cls(
            entry_id=str(data["entry_id"]),
            scope=MemoryScope(data["scope"]),
            org_id=str(data["org_id"]),
            user_id=str(data["user_id"]),
            project_id=str(data["project_id"]),
            key=str(data["key"]),
            content=str(data["content"]),
            confidence=float(data["confidence"]),
            status=MemoryStatus(data.get("status", MemoryStatus.ACTIVE.value)),
            provenance=str(data.get("provenance", "verified-execution")),
            api_version=str(data.get("api_version", "1.0")),
            dependencies=dict(data.get("dependencies", {})),
            token_cost=int(data.get("token_cost", 32)),
            created_at=str(data["created_at"]),
            updated_at=str(data["updated_at"]),
            expires_at=data.get("expires_at"),
            superseded_by=data.get("superseded_by"),
            quarantine_reason=data.get("quarantine_reason"),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass(frozen=True, slots=True)
class SkillRecord:
    """A proof-verified reusable skill stored in HMEM 2.0 and governed by Kai."""

    skill_id: str
    name: str
    key: str
    scope: MemoryScope
    org_id: str
    user_id: str
    project_id: str
    instructions: str
    confidence: float
    proof: ExecutionProof
    status: MemoryStatus = MemoryStatus.ACTIVE
    api_version: str = "1.0"
    dependencies: dict[str, str] = field(default_factory=dict)
    token_cost: int = 64
    success_delta: float = 0.25
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    expires_at: str | None = None
    superseded_by: str | None = None
    quarantine_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def tenant(self) -> TenantContext:
        return TenantContext(org_id=self.org_id, user_id=self.user_id, project_id=self.project_id)

    def content_sha256(self) -> str:
        return sha256_hex(canonical_json(self.to_dict()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "key": self.key,
            "scope": self.scope.value,
            "org_id": self.org_id,
            "user_id": self.user_id,
            "project_id": self.project_id,
            "instructions": self.instructions,
            "confidence": self.confidence,
            "proof": self.proof.to_dict(),
            "status": self.status.value,
            "api_version": self.api_version,
            "dependencies": dict(sorted(self.dependencies.items())),
            "token_cost": self.token_cost,
            "success_delta": self.success_delta,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "superseded_by": self.superseded_by,
            "quarantine_reason": self.quarantine_reason,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SkillRecord:
        return cls(
            skill_id=str(data["skill_id"]),
            name=str(data["name"]),
            key=str(data["key"]),
            scope=MemoryScope(data["scope"]),
            org_id=str(data["org_id"]),
            user_id=str(data["user_id"]),
            project_id=str(data["project_id"]),
            instructions=str(data["instructions"]),
            confidence=float(data["confidence"]),
            proof=ExecutionProof.from_dict(data["proof"]),
            status=MemoryStatus(data.get("status", MemoryStatus.ACTIVE.value)),
            api_version=str(data.get("api_version", "1.0")),
            dependencies=dict(data.get("dependencies", {})),
            token_cost=int(data.get("token_cost", 64)),
            success_delta=float(data.get("success_delta", 0.25)),
            created_at=str(data["created_at"]),
            updated_at=str(data["updated_at"]),
            expires_at=data.get("expires_at"),
            superseded_by=data.get("superseded_by"),
            quarantine_reason=data.get("quarantine_reason"),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass(frozen=True, slots=True)
class VersionSnapshot:
    """Immutable point-in-time state snapshot for rollback and provenance auditing."""

    version_id: str
    version_number: int
    tenant_digest: str
    parent_version_id: str | None
    content_sha256: str
    reason: str
    actor: str
    created_at: str
    entry_count: int
    skill_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "version_id": self.version_id,
            "version_number": self.version_number,
            "tenant_digest": self.tenant_digest,
            "parent_version_id": self.parent_version_id,
            "content_sha256": self.content_sha256,
            "reason": self.reason,
            "actor": self.actor,
            "created_at": self.created_at,
            "entry_count": self.entry_count,
            "skill_count": self.skill_count,
        }


@dataclass(frozen=True, slots=True)
class FeatureFlags:
    """Feature flags controlling RSI Alpha runtime behaviors."""

    rsi_alpha: bool = False

    @classmethod
    def from_env(cls) -> FeatureFlags:
        raw = os.environ.get("HANZO_RSI_ALPHA", "").strip().lower()
        return cls(rsi_alpha=raw in {"1", "true", "yes", "on"})


@dataclass(frozen=True, slots=True)
class RetrievalRequest:
    """Request for selective Kai retrieval optimizing ΔSuccess / ΔCompute."""

    query: str
    difficulty: TaskDifficulty = TaskDifficulty.MEDIUM
    task_complexity: float = 0.5
    token_budget: int = 512
    scopes: tuple[MemoryScope, ...] = (
        MemoryScope.PROJECT,
        MemoryScope.USER,
        MemoryScope.ORGANIZATION,
        MemoryScope.SEMANTIC,
    )
    api_version: str | None = None
    dependencies: dict[str, str] = field(default_factory=dict)
    min_utility_ratio: float = 0.15


@dataclass(frozen=True, slots=True)
class RetrievalItem:
    """A single ranked retrieval result (memory or verified skill)."""

    kind: str  # "skill" | "memory"
    item_id: str
    key: str
    scope: MemoryScope
    content: str
    token_cost: int
    expected_delta_success: float
    utility_ratio: float  # ΔSuccess / ΔCompute
    confidence: float


@dataclass(frozen=True, slots=True)
class RetrievalDecision:
    """Outcome of selective retrieval, including skip telemetry on trivial tasks."""

    skipped: bool
    skip_reason: str | None
    items: tuple[RetrievalItem, ...]
    tokens_used: int
    token_budget: int
    expected_delta_success: float
    compute_cost_units: float
    efficiency_ratio: float  # aggregate ΔSuccess / ΔCompute


@dataclass(frozen=True, slots=True)
class StepTelemetry:
    """Execution step observation fed into the Adaptive Recovery Controller."""

    step_index: int
    action_signature: str
    output_hash: str
    tokens_used: int = 0
    verification_passed: bool = False
    stopped_early: bool = False
    stop_reason: str | None = None
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryAction:
    """Adaptive recovery directive produced by AdaptiveRecoveryController."""

    triggered: bool
    reason: str | None
    mode: str  # "standard" | "direct"
    presence_penalty: float
    budget_multiplier: float
    token_budget: int
    step_budget: int
    escalation_level: int
    feature_enabled: bool


@dataclass(frozen=True, slots=True)
class HardwareQualification:
    """Result of probing local hardware accelerators for idle-compute qualification."""

    backend: HardwareBackend
    device_name: str
    accelerator_available: bool
    mlx_available: bool
    vram_gb: float
    unified_memory_gb: float
    qualified_for_idle_learning: bool
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend.value,
            "device_name": self.device_name,
            "accelerator_available": self.accelerator_available,
            "mlx_available": self.mlx_available,
            "vram_gb": self.vram_gb,
            "unified_memory_gb": self.unified_memory_gb,
            "qualified_for_idle_learning": self.qualified_for_idle_learning,
            "details": dict(self.details),
        }


@dataclass(frozen=True, slots=True)
class IdleComputePolicy:
    """Tenant-scoped idle-compute authorization and resource ceiling configuration."""

    opt_in_consent: bool = False
    consent_granted_by: str | None = None
    consent_granted_at: str | None = None
    max_cpu_percent: float = 35.0
    max_gpu_percent: float = 50.0
    max_minutes_per_day: int = 60
    min_user_idle_seconds: int = 300
    require_ac_power: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "opt_in_consent": self.opt_in_consent,
            "consent_granted_by": self.consent_granted_by,
            "consent_granted_at": self.consent_granted_at,
            "max_cpu_percent": self.max_cpu_percent,
            "max_gpu_percent": self.max_gpu_percent,
            "max_minutes_per_day": self.max_minutes_per_day,
            "min_user_idle_seconds": self.min_user_idle_seconds,
            "require_ac_power": self.require_ac_power,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IdleComputePolicy:
        return cls(
            opt_in_consent=bool(data.get("opt_in_consent", False)),
            consent_granted_by=data.get("consent_granted_by"),
            consent_granted_at=data.get("consent_granted_at"),
            max_cpu_percent=float(data.get("max_cpu_percent", 35.0)),
            max_gpu_percent=float(data.get("max_gpu_percent", 50.0)),
            max_minutes_per_day=int(data.get("max_minutes_per_day", 60)),
            min_user_idle_seconds=int(data.get("min_user_idle_seconds", 300)),
            require_ac_power=bool(data.get("require_ac_power", True)),
        )
