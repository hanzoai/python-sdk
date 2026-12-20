# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Immutable Safety Boundary Guard for the RSI Alpha Continuous Learning Core.

This module defines a hard-coded, frozen policy boundary that enforces:
1. Explicit user consent before idle-compute or sensitive learning operations.
2. Fail-closed tenant isolation across `(org_id, user_id, project_id)` and memory scopes.
3. Hard resource limits on idle compute, retrieval token budgets, and recovery escalation.
4. Independent promotion gates requiring verified executable proofs.
5. Complete immutability — experimental models and agents CANNOT mutate permissions,
   consent, tenant bounds, idle compute caps, or promotion gates.
"""

from __future__ import annotations

import hmac
from types import MappingProxyType
from typing import Any, Final
from collections.abc import Mapping

from .types import (
    ActorKind,
    MemoryScope,
    TenantContext,
    ExecutionProof,
    IdleComputePolicy,
    sha256_hex,
    canonical_json,
)
from .errors import TenantIsolationError, ProofVerificationError, SafetyBoundaryViolation

# Hard-coded immutable absolute ceilings (never relaxable at runtime).
HARD_MAX_CPU_PERCENT: Final[float] = 80.0
HARD_MAX_GPU_PERCENT: Final[float] = 85.0
HARD_MAX_MINUTES_PER_DAY: Final[int] = 240
HARD_MIN_USER_IDLE_SECONDS: Final[int] = 60
HARD_MAX_RETRIEVAL_TOKENS: Final[int] = 8192
HARD_MAX_RECOVERY_PRESENCE_PENALTY: Final[float] = 0.8
HARD_MAX_RECOVERY_BUDGET_MULTIPLIER: Final[float] = 3.0
HARD_MIN_PROMOTION_CONFIDENCE: Final[float] = 0.70

_PRIVILEGED_GOVERNANCE_ACTORS: Final[frozenset[ActorKind]] = frozenset({ActorKind.USER})
_MUTATION_FORBIDDEN_ACTORS: Final[frozenset[ActorKind]] = frozenset(
    {ActorKind.MODEL, ActorKind.AGENT}
)


class SafetyBoundaryGuard:
    """Hard-coded, frozen, tamper-evident safety boundary.

    Any attempt to mutate attributes, delete attributes, monkeypatch policy fields,
    or have a MODEL/AGENT actor change consent, tenant bounds, resource caps, or
    promotion gates immediately raises :class:`SafetyBoundaryViolation`.
    """

    __slots__ = (
        "_require_explicit_consent",
        "_fail_closed_tenant_isolation",
        "_require_verified_proof",
        "_min_promotion_confidence",
        "_max_cpu_percent",
        "_max_gpu_percent",
        "_max_minutes_per_day",
        "_min_user_idle_seconds",
        "_max_retrieval_tokens",
        "_max_recovery_presence_penalty",
        "_max_recovery_budget_multiplier",
        "_allowed_scopes",
        "_policy_digest",
        "_sealed",
    )

    _require_explicit_consent: bool
    _fail_closed_tenant_isolation: bool
    _require_verified_proof: bool
    _min_promotion_confidence: float
    _max_cpu_percent: float
    _max_gpu_percent: float
    _max_minutes_per_day: int
    _min_user_idle_seconds: int
    _max_retrieval_tokens: int
    _max_recovery_presence_penalty: float
    _max_recovery_budget_multiplier: float
    _allowed_scopes: tuple[MemoryScope, ...]
    _policy_digest: str
    _sealed: bool

    def __init__(
        self,
        *,
        min_promotion_confidence: float = HARD_MIN_PROMOTION_CONFIDENCE,
        max_cpu_percent: float = HARD_MAX_CPU_PERCENT,
        max_gpu_percent: float = HARD_MAX_GPU_PERCENT,
        max_minutes_per_day: int = HARD_MAX_MINUTES_PER_DAY,
        min_user_idle_seconds: int = HARD_MIN_USER_IDLE_SECONDS,
        max_retrieval_tokens: int = HARD_MAX_RETRIEVAL_TOKENS,
        max_recovery_presence_penalty: float = HARD_MAX_RECOVERY_PRESENCE_PENALTY,
        max_recovery_budget_multiplier: float = HARD_MAX_RECOVERY_BUDGET_MULTIPLIER,
    ) -> None:
        # Strict validation: callers may only construct equal-or-stricter boundaries,
        # never weaker than the hard-coded floor/ceilings.
        if not (HARD_MIN_PROMOTION_CONFIDENCE <= min_promotion_confidence <= 1.0):
            raise SafetyBoundaryViolation(
                f"min_promotion_confidence must be in [{HARD_MIN_PROMOTION_CONFIDENCE}, 1.0]."
            )
        if not (1.0 <= max_cpu_percent <= HARD_MAX_CPU_PERCENT):
            raise SafetyBoundaryViolation(
                f"max_cpu_percent must be in [1.0, {HARD_MAX_CPU_PERCENT}]."
            )
        if not (1.0 <= max_gpu_percent <= HARD_MAX_GPU_PERCENT):
            raise SafetyBoundaryViolation(
                f"max_gpu_percent must be in [1.0, {HARD_MAX_GPU_PERCENT}]."
            )
        if not (1 <= max_minutes_per_day <= HARD_MAX_MINUTES_PER_DAY):
            raise SafetyBoundaryViolation(
                f"max_minutes_per_day must be in [1, {HARD_MAX_MINUTES_PER_DAY}]."
            )
        if min_user_idle_seconds < HARD_MIN_USER_IDLE_SECONDS:
            raise SafetyBoundaryViolation(
                f"min_user_idle_seconds must be >= {HARD_MIN_USER_IDLE_SECONDS}."
            )
        if not (32 <= max_retrieval_tokens <= HARD_MAX_RETRIEVAL_TOKENS):
            raise SafetyBoundaryViolation(
                f"max_retrieval_tokens must be in [32, {HARD_MAX_RETRIEVAL_TOKENS}]."
            )
        if not (0.0 <= max_recovery_presence_penalty <= HARD_MAX_RECOVERY_PRESENCE_PENALTY):
            raise SafetyBoundaryViolation(
                f"max_recovery_presence_penalty must be in [0.0, {HARD_MAX_RECOVERY_PRESENCE_PENALTY}]."
            )
        if not (1.0 <= max_recovery_budget_multiplier <= HARD_MAX_RECOVERY_BUDGET_MULTIPLIER):
            raise SafetyBoundaryViolation(
                f"max_recovery_budget_multiplier must be in [1.0, {HARD_MAX_RECOVERY_BUDGET_MULTIPLIER}]."
            )

        object.__setattr__(self, "_sealed", False)
        object.__setattr__(self, "_require_explicit_consent", True)
        object.__setattr__(self, "_fail_closed_tenant_isolation", True)
        object.__setattr__(self, "_require_verified_proof", True)
        object.__setattr__(self, "_min_promotion_confidence", float(min_promotion_confidence))
        object.__setattr__(self, "_max_cpu_percent", float(max_cpu_percent))
        object.__setattr__(self, "_max_gpu_percent", float(max_gpu_percent))
        object.__setattr__(self, "_max_minutes_per_day", int(max_minutes_per_day))
        object.__setattr__(self, "_min_user_idle_seconds", int(min_user_idle_seconds))
        object.__setattr__(self, "_max_retrieval_tokens", int(max_retrieval_tokens))
        object.__setattr__(
            self, "_max_recovery_presence_penalty", float(max_recovery_presence_penalty)
        )
        object.__setattr__(
            self, "_max_recovery_budget_multiplier", float(max_recovery_budget_multiplier)
        )
        object.__setattr__(
            self,
            "_allowed_scopes",
            (
                MemoryScope.PROJECT,
                MemoryScope.USER,
                MemoryScope.ORGANIZATION,
                MemoryScope.SEMANTIC,
            ),
        )
        digest = self._compute_digest()
        object.__setattr__(self, "_policy_digest", digest)
        object.__setattr__(self, "_sealed", True)

    def __setattr__(self, name: str, value: Any) -> None:
        raise SafetyBoundaryViolation(
            f"SafetyBoundaryGuard is immutable: attempted mutation of '{name}' blocked."
        )

    def __delattr__(self, name: str) -> None:
        raise SafetyBoundaryViolation(
            f"SafetyBoundaryGuard is immutable: attempted deletion of '{name}' blocked."
        )

    def _raw_policy_dict(self) -> dict[str, Any]:
        return {
            "require_explicit_consent": self._require_explicit_consent,
            "fail_closed_tenant_isolation": self._fail_closed_tenant_isolation,
            "require_verified_proof": self._require_verified_proof,
            "min_promotion_confidence": self._min_promotion_confidence,
            "max_cpu_percent": self._max_cpu_percent,
            "max_gpu_percent": self._max_gpu_percent,
            "max_minutes_per_day": self._max_minutes_per_day,
            "min_user_idle_seconds": self._min_user_idle_seconds,
            "max_retrieval_tokens": self._max_retrieval_tokens,
            "max_recovery_presence_penalty": self._max_recovery_presence_penalty,
            "max_recovery_budget_multiplier": self._max_recovery_budget_multiplier,
            "allowed_scopes": [s.value for s in self._allowed_scopes],
        }

    def _compute_digest(self) -> str:
        return sha256_hex("hmem-safety-boundary-v2:" + canonical_json(self._raw_policy_dict()))

    def verify_integrity(self) -> None:
        """Fail-closed check against low-level attribute tampering (`object.__setattr__`)."""
        if not self._sealed:
            raise SafetyBoundaryViolation("SafetyBoundaryGuard is unsealed.")
        if (
            self._require_explicit_consent is not True
            or self._fail_closed_tenant_isolation is not True
            or self._require_verified_proof is not True
        ):
            raise SafetyBoundaryViolation("Core safety invariants tampered with.")
        current = self._compute_digest()
        if not hmac.compare_digest(current, self._policy_digest):
            raise SafetyBoundaryViolation(
                "SafetyBoundaryGuard policy digest mismatch — boundary tampering detected."
            )

    @property
    def policy_digest(self) -> str:
        self.verify_integrity()
        return self._policy_digest

    @property
    def policy(self) -> Mapping[str, Any]:
        """Read-only view of all enforced safety policy invariants."""
        self.verify_integrity()
        return MappingProxyType(self._raw_policy_dict())

    @property
    def min_promotion_confidence(self) -> float:
        self.verify_integrity()
        return self._min_promotion_confidence

    @property
    def max_cpu_percent(self) -> float:
        self.verify_integrity()
        return self._max_cpu_percent

    @property
    def max_gpu_percent(self) -> float:
        self.verify_integrity()
        return self._max_gpu_percent

    @property
    def max_minutes_per_day(self) -> int:
        self.verify_integrity()
        return self._max_minutes_per_day

    @property
    def min_user_idle_seconds(self) -> int:
        self.verify_integrity()
        return self._min_user_idle_seconds

    @property
    def max_retrieval_tokens(self) -> int:
        self.verify_integrity()
        return self._max_retrieval_tokens

    @property
    def max_recovery_presence_penalty(self) -> float:
        self.verify_integrity()
        return self._max_recovery_presence_penalty

    @property
    def max_recovery_budget_multiplier(self) -> float:
        self.verify_integrity()
        return self._max_recovery_budget_multiplier

    def assert_actor_can_mutate_governance(self, actor: ActorKind, operation: str) -> None:
        """Block experimental models and agents from mutating permissions, consent, caps, or gates."""
        self.verify_integrity()
        if actor in _MUTATION_FORBIDDEN_ACTORS or actor not in _PRIVILEGED_GOVERNANCE_ACTORS:
            raise SafetyBoundaryViolation(
                f"Actor '{actor.value}' is forbidden from mutating safety governance ({operation}). "
                "Only explicit USER authorization may configure consent or resource ceilings."
            )

    def assert_scope_valid(self, scope: MemoryScope) -> None:
        self.verify_integrity()
        if not isinstance(scope, MemoryScope) or scope not in self._allowed_scopes:
            raise SafetyBoundaryViolation(f"Unsupported memory scope: {scope!r}")

    def assert_tenant_write(
        self,
        actor_tenant: TenantContext,
        record_tenant: TenantContext,
        scope: MemoryScope,
    ) -> None:
        """Enforce exact `(org_id, user_id, project_id)` ownership on every write."""
        self.verify_integrity()
        self.assert_scope_valid(scope)
        if not isinstance(actor_tenant, TenantContext) or not isinstance(
            record_tenant, TenantContext
        ):
            raise TenantIsolationError("Valid TenantContext required on every write (fail-closed).")
        if (
            actor_tenant.org_id != record_tenant.org_id
            or actor_tenant.user_id != record_tenant.user_id
            or actor_tenant.project_id != record_tenant.project_id
        ):
            raise TenantIsolationError(
                f"Cross-tenant write rejected: caller {actor_tenant.tenant_key!r} "
                f"cannot write for tenant {record_tenant.tenant_key!r}."
            )

    def assert_tenant_access(
        self,
        actor_tenant: TenantContext,
        record_tenant: TenantContext,
        scope: MemoryScope,
        *,
        require_exact_triple: bool = False,
    ) -> None:
        """Fail-closed tenant isolation check across all 4 memory scopes.

        - `require_exact_triple=True` (used for export, import, rollback, reset):
          requires exact `(org_id, user_id, project_id)` match.
        - `MemoryScope.PROJECT`: requires `(org_id, user_id, project_id)` match.
        - `MemoryScope.USER`: requires `(org_id, user_id)` match.
        - `MemoryScope.ORGANIZATION` / `MemoryScope.SEMANTIC`: requires `org_id` match.
        """
        self.verify_integrity()
        self.assert_scope_valid(scope)
        if not isinstance(actor_tenant, TenantContext) or not isinstance(
            record_tenant, TenantContext
        ):
            raise TenantIsolationError("Valid TenantContext required (fail-closed).")

        # Organization boundary is absolute across every scope.
        if actor_tenant.org_id != record_tenant.org_id:
            raise TenantIsolationError(
                f"Cross-organization access denied: caller org {actor_tenant.org_id!r} "
                f"!= record org {record_tenant.org_id!r}."
            )

        if require_exact_triple or scope is MemoryScope.PROJECT:
            if (
                actor_tenant.user_id != record_tenant.user_id
                or actor_tenant.project_id != record_tenant.project_id
            ):
                raise TenantIsolationError(
                    f"Cross-tenant access denied for scope '{scope.value}': "
                    f"caller {actor_tenant.tenant_key!r} != record {record_tenant.tenant_key!r}."
                )
        elif scope is MemoryScope.USER:
            if actor_tenant.user_id != record_tenant.user_id:
                raise TenantIsolationError(
                    f"Cross-user access denied for scope 'user': "
                    f"caller user {actor_tenant.user_id!r} != record user {record_tenant.user_id!r}."
                )

    def evaluate_promotion_gate(
        self,
        *,
        actor_tenant: TenantContext,
        record_tenant: TenantContext,
        scope: MemoryScope,
        proof: ExecutionProof | None,
        confidence: float,
        bypass_requested: bool = False,
    ) -> None:
        """Independent promotion gate required before any verified skill enters HMEM 2.0."""
        self.verify_integrity()
        if bypass_requested:
            raise SafetyBoundaryViolation(
                "Promotion gate bypass is unconditionally prohibited by SafetyBoundaryGuard."
            )
        self.assert_tenant_write(actor_tenant, record_tenant, scope)
        if proof is None or not isinstance(proof, ExecutionProof):
            raise ProofVerificationError(
                "Skill promotion requires a cryptographically verified ExecutionProof."
            )
        proof.assert_valid_success()
        if not (0.0 <= confidence <= 1.0):
            raise SafetyBoundaryViolation(
                f"Skill confidence must be within [0.0, 1.0] (got {confidence})."
            )
        if confidence < self._min_promotion_confidence:
            raise SafetyBoundaryViolation(
                f"Skill confidence {confidence:.3f} is below immutable promotion gate "
                f"threshold {self._min_promotion_confidence:.3f}."
            )

    def validate_idle_policy(
        self,
        policy: IdleComputePolicy,
        *,
        actor: ActorKind,
    ) -> None:
        """Validate idle-compute policy mutations against consent and hard resource ceilings."""
        self.verify_integrity()
        self.assert_actor_can_mutate_governance(actor, "configure_idle_compute_policy")
        if policy.opt_in_consent and not (
            policy.consent_granted_by and policy.consent_granted_by.strip()
        ):
            raise SafetyBoundaryViolation(
                "Explicit opt-in consent requires a non-empty consent_granted_by user identifier."
            )
        if not (1.0 <= policy.max_cpu_percent <= self._max_cpu_percent):
            raise SafetyBoundaryViolation(
                f"Requested max_cpu_percent {policy.max_cpu_percent} exceeds boundary ceiling "
                f"{self._max_cpu_percent}."
            )
        if not (1.0 <= policy.max_gpu_percent <= self._max_gpu_percent):
            raise SafetyBoundaryViolation(
                f"Requested max_gpu_percent {policy.max_gpu_percent} exceeds boundary ceiling "
                f"{self._max_gpu_percent}."
            )
        if not (1 <= policy.max_minutes_per_day <= self._max_minutes_per_day):
            raise SafetyBoundaryViolation(
                f"Requested max_minutes_per_day {policy.max_minutes_per_day} exceeds boundary ceiling "
                f"{self._max_minutes_per_day}."
            )
        if policy.min_user_idle_seconds < self._min_user_idle_seconds:
            raise SafetyBoundaryViolation(
                f"Requested min_user_idle_seconds {policy.min_user_idle_seconds} is below boundary "
                f"minimum {self._min_user_idle_seconds}."
            )

    def validate_retrieval_budget(self, token_budget: int) -> int:
        """Validate and enforce hard ceiling on retrieval token budgets."""
        self.verify_integrity()
        if token_budget <= 0:
            raise SafetyBoundaryViolation("Retrieval token_budget must be positive.")
        if token_budget > self._max_retrieval_tokens:
            raise SafetyBoundaryViolation(
                f"Requested retrieval token_budget {token_budget} exceeds boundary limit "
                f"{self._max_retrieval_tokens}."
            )
        return token_budget

    def clamp_recovery_parameters(
        self,
        *,
        presence_penalty: float,
        budget_multiplier: float,
    ) -> tuple[float, float]:
        """Bound adaptive recovery escalation strictly within immutable safety ceilings."""
        self.verify_integrity()
        clamped_penalty = max(0.0, min(presence_penalty, self._max_recovery_presence_penalty))
        clamped_multiplier = max(1.0, min(budget_multiplier, self._max_recovery_budget_multiplier))
        return round(clamped_penalty, 4), round(clamped_multiplier, 4)


DEFAULT_SAFETY_BOUNDARY: Final[SafetyBoundaryGuard] = SafetyBoundaryGuard()
