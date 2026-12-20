# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Kai Governance Engine — proof-verified skill acquisition, expiration/invalidation,
conflict resolution with quarantine, and ΔSuccess / ΔCompute selective retrieval.
"""

from __future__ import annotations

import re
import uuid
from typing import Any
from datetime import UTC, datetime, timedelta
from dataclasses import replace, dataclass

from .store import HMEMStore
from .types import (
    ActorKind,
    MemoryEntry,
    MemoryScope,
    SkillRecord,
    MemoryStatus,
    RetrievalItem,
    TenantContext,
    ExecutionProof,
    TaskDifficulty,
    RetrievalRequest,
    RetrievalDecision,
    utc_now_iso,
    parse_iso_datetime,
)
from .safety import SafetyBoundaryGuard

_TOKEN_RE = re.compile(r"[a-z0-9_]+")

_SCOPE_WEIGHT: dict[MemoryScope, float] = {
    MemoryScope.PROJECT: 1.25,
    MemoryScope.USER: 1.10,
    MemoryScope.ORGANIZATION: 1.00,
    MemoryScope.SEMANTIC: 0.95,
}


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _is_expired(expires_at: str | None, now: datetime) -> bool:
    if not expires_at:
        return False
    return parse_iso_datetime(expires_at) <= now


def _api_incompatible(entry_api: str, current_api: str | None) -> bool:
    if current_api is None:
        return False
    return entry_api.strip() != current_api.strip()


def _deps_incompatible(
    entry_deps: dict[str, str],
    current_deps: dict[str, str] | None,
) -> list[str]:
    if not current_deps or not entry_deps:
        return []
    mismatches: list[str] = []
    for dep, expected_ver in entry_deps.items():
        if dep in current_deps and current_deps[dep] != expected_ver:
            mismatches.append(f"{dep}:{expected_ver}!={current_deps[dep]}")
    return mismatches


@dataclass(frozen=True, slots=True)
class AcquisitionResult:
    """Outcome of acquiring a verified skill or memory through Kai governance."""

    record: SkillRecord | MemoryEntry
    promoted: bool
    quarantined_ids: tuple[str, ...]
    version_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class LifecycleSweepReport:
    """Summary of automatic expiration and API/dependency invalidation."""

    expired_memory_ids: tuple[str, ...]
    expired_skill_ids: tuple[str, ...]
    invalidated_memory_ids: tuple[str, ...]
    invalidated_skill_ids: tuple[str, ...]
    version_id: str | None


class KaiGovernanceEngine:
    """Governed continuous learning engine sitting atop HMEMStore and SafetyBoundaryGuard."""

    def __init__(
        self,
        store: HMEMStore,
        *,
        min_complexity_for_retrieval: float = 0.20,
    ) -> None:
        self._store = store
        self._guard: SafetyBoundaryGuard = store.safety_guard
        self._min_complexity_for_retrieval = float(min_complexity_for_retrieval)

    @property
    def store(self) -> HMEMStore:
        return self._store

    @property
    def safety_guard(self) -> SafetyBoundaryGuard:
        self._guard.verify_integrity()
        return self._guard

    # ------------------------------------------------------------------
    # Verified Skill Acquisition & Conflict Resolution
    # ------------------------------------------------------------------
    def acquire_skill(
        self,
        tenant: TenantContext,
        *,
        name: str,
        key: str,
        scope: MemoryScope,
        instructions: str,
        confidence: float,
        proof: ExecutionProof | None,
        api_version: str = "1.0",
        dependencies: dict[str, str] | None = None,
        token_cost: int = 64,
        success_delta: float = 0.25,
        ttl_seconds: int | None = None,
        now: datetime | None = None,
        metadata: dict[str, Any] | None = None,
        actor: ActorKind = ActorKind.SYSTEM,
        bypass_promotion_gate: bool = False,
    ) -> AcquisitionResult:
        """Promote a verified skill into HMEM 2.0 with independent gate & conflict resolution."""
        # Independent promotion gate: always validates proof hash, exit_code==0,
        # tenant bounds, confidence floor, and blocks bypass requests.
        self._guard.evaluate_promotion_gate(
            actor_tenant=tenant,
            record_tenant=tenant,
            scope=scope,
            proof=proof,
            confidence=confidence,
            bypass_requested=bypass_promotion_gate,
        )
        assert proof is not None

        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        now_iso = current_time.isoformat()
        expires_at = (
            (current_time + timedelta(seconds=ttl_seconds)).isoformat()
            if ttl_seconds is not None
            else None
        )

        candidate_id = f"skill-{uuid.uuid4().hex[:12]}"
        candidate = SkillRecord(
            skill_id=candidate_id,
            name=name,
            key=key,
            scope=scope,
            org_id=tenant.org_id,
            user_id=tenant.user_id,
            project_id=tenant.project_id,
            instructions=instructions,
            confidence=float(confidence),
            proof=proof,
            status=MemoryStatus.ACTIVE,
            api_version=api_version,
            dependencies=dict(dependencies or {}),
            token_cost=max(1, int(token_cost)),
            success_delta=max(0.01, min(1.0, float(success_delta))),
            created_at=now_iso,
            updated_at=now_iso,
            expires_at=expires_at,
            metadata=dict(metadata or {}),
        )

        # Conflict resolution against owned active skills with matching (scope, key).
        incumbents = self._store.list_skills(
            tenant,
            scope=scope,
            status=MemoryStatus.ACTIVE,
            key=key,
            owned_only=True,
        )

        updates: list[SkillRecord] = []
        quarantined_ids: list[str] = []
        promoted = True
        outcome_reason = "promoted_verified_skill"

        for inc in incumbents:
            # Automatically retire already-expired incumbents.
            if _is_expired(inc.expires_at, current_time):
                updates.append(
                    replace(
                        inc,
                        status=MemoryStatus.EXPIRED,
                        superseded_by=candidate_id,
                        quarantine_reason="expired_during_conflict_resolution",
                        updated_at=now_iso,
                    )
                )
                continue

            inc_time = parse_iso_datetime(inc.updated_at)
            # Higher verified confidence wins; on tie, newer non-conflicting provenance wins.
            candidate_wins = (candidate.confidence > inc.confidence) or (
                candidate.confidence == inc.confidence and current_time >= inc_time
            )
            if candidate_wins:
                q_reason = (
                    "superseded_by_higher_confidence"
                    if candidate.confidence > inc.confidence
                    else "superseded_by_newer_provenance"
                )
                updates.append(
                    replace(
                        inc,
                        status=MemoryStatus.QUARANTINED,
                        superseded_by=candidate_id,
                        quarantine_reason=q_reason,
                        updated_at=now_iso,
                    )
                )
                quarantined_ids.append(inc.skill_id)
            else:
                # Incumbent has strictly higher verified confidence: quarantine candidate.
                promoted = False
                outcome_reason = "quarantined_lower_confidence_than_active"
                candidate = replace(
                    candidate,
                    status=MemoryStatus.QUARANTINED,
                    superseded_by=inc.skill_id,
                    quarantine_reason=outcome_reason,
                )
                quarantined_ids.append(candidate.skill_id)
                break

        updates.append(candidate)
        version = self._store.commit_batch(
            tenant,
            skills=updates,
            reason=f"kai_acquire_skill:{key}",
            actor=actor.value,
            verify_promotion_gate=True,
        )
        return AcquisitionResult(
            record=candidate,
            promoted=promoted,
            quarantined_ids=tuple(quarantined_ids),
            version_id=version.version_id,
            reason=outcome_reason,
        )

    # ------------------------------------------------------------------
    # Governed Memory Upsert & Conflict Resolution
    # ------------------------------------------------------------------
    def upsert_memory(
        self,
        tenant: TenantContext,
        *,
        key: str,
        scope: MemoryScope,
        content: str,
        confidence: float,
        provenance: str = "verified-execution",
        api_version: str = "1.0",
        dependencies: dict[str, str] | None = None,
        token_cost: int = 32,
        ttl_seconds: int | None = None,
        now: datetime | None = None,
        metadata: dict[str, Any] | None = None,
        actor: ActorKind = ActorKind.SYSTEM,
    ) -> AcquisitionResult:
        """Store a memory entry with provenance/confidence conflict resolution and quarantine."""
        self._guard.assert_tenant_write(tenant, tenant, scope)
        if not (0.0 <= confidence <= 1.0):
            raise ValueError(f"confidence must be within [0.0, 1.0], got {confidence}")

        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        now_iso = current_time.isoformat()
        expires_at = (
            (current_time + timedelta(seconds=ttl_seconds)).isoformat()
            if ttl_seconds is not None
            else None
        )

        entry_id = f"mem-{uuid.uuid4().hex[:12]}"
        candidate = MemoryEntry(
            entry_id=entry_id,
            scope=scope,
            org_id=tenant.org_id,
            user_id=tenant.user_id,
            project_id=tenant.project_id,
            key=key,
            content=content,
            confidence=float(confidence),
            status=MemoryStatus.ACTIVE,
            provenance=provenance,
            api_version=api_version,
            dependencies=dict(dependencies or {}),
            token_cost=max(1, int(token_cost)),
            created_at=now_iso,
            updated_at=now_iso,
            expires_at=expires_at,
            metadata=dict(metadata or {}),
        )

        incumbents = self._store.list_memories(
            tenant,
            scope=scope,
            status=MemoryStatus.ACTIVE,
            key=key,
            owned_only=True,
        )

        updates: list[MemoryEntry] = []
        quarantined_ids: list[str] = []
        promoted = True
        outcome_reason = "stored_active_memory"

        for inc in incumbents:
            if _is_expired(inc.expires_at, current_time):
                updates.append(
                    replace(
                        inc,
                        status=MemoryStatus.EXPIRED,
                        superseded_by=entry_id,
                        quarantine_reason="expired_during_conflict_resolution",
                        updated_at=now_iso,
                    )
                )
                continue

            inc_time = parse_iso_datetime(inc.updated_at)
            candidate_wins = (candidate.confidence > inc.confidence) or (
                candidate.confidence == inc.confidence and current_time >= inc_time
            )
            if candidate_wins:
                q_reason = (
                    "superseded_by_higher_confidence"
                    if candidate.confidence > inc.confidence
                    else "superseded_by_newer_provenance"
                )
                updates.append(
                    replace(
                        inc,
                        status=MemoryStatus.QUARANTINED,
                        superseded_by=entry_id,
                        quarantine_reason=q_reason,
                        updated_at=now_iso,
                    )
                )
                quarantined_ids.append(inc.entry_id)
            else:
                promoted = False
                outcome_reason = "quarantined_lower_confidence_than_active"
                candidate = replace(
                    candidate,
                    status=MemoryStatus.QUARANTINED,
                    superseded_by=inc.entry_id,
                    quarantine_reason=outcome_reason,
                )
                quarantined_ids.append(candidate.entry_id)
                break

        updates.append(candidate)
        version = self._store.commit_batch(
            tenant,
            memories=updates,
            reason=f"kai_upsert_memory:{key}",
            actor=actor.value,
        )
        return AcquisitionResult(
            record=candidate,
            promoted=promoted,
            quarantined_ids=tuple(quarantined_ids),
            version_id=version.version_id,
            reason=outcome_reason,
        )

    # ------------------------------------------------------------------
    # Expiration & API/Dependency Invalidation
    # ------------------------------------------------------------------
    def sweep_lifecycle(
        self,
        tenant: TenantContext,
        *,
        now: datetime | None = None,
        current_api_version: str | None = None,
        current_dependencies: dict[str, str] | None = None,
        actor: ActorKind = ActorKind.SYSTEM,
    ) -> LifecycleSweepReport:
        """Automatically expire TTL-elapsed records and invalidate API/dependency drift."""
        self._guard.verify_integrity()
        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        now_iso = current_time.isoformat()

        expired_mems: list[str] = []
        invalidated_mems: list[str] = []
        mem_updates: list[MemoryEntry] = []

        for mem in self._store.list_memories(
            tenant, status=MemoryStatus.ACTIVE, owned_only=True
        ):
            if _is_expired(mem.expires_at, current_time):
                expired_mems.append(mem.entry_id)
                mem_updates.append(
                    replace(
                        mem,
                        status=MemoryStatus.EXPIRED,
                        quarantine_reason="ttl_expired",
                        updated_at=now_iso,
                    )
                )
                continue
            dep_mismatches = _deps_incompatible(mem.dependencies, current_dependencies)
            if _api_incompatible(mem.api_version, current_api_version) or dep_mismatches:
                invalidated_mems.append(mem.entry_id)
                reasons: list[str] = []
                if _api_incompatible(mem.api_version, current_api_version):
                    reasons.append(f"api_version:{mem.api_version}!={current_api_version}")
                reasons.extend(dep_mismatches)
                mem_updates.append(
                    replace(
                        mem,
                        status=MemoryStatus.INVALIDATED,
                        quarantine_reason="dependency_invalidation:" + ",".join(reasons),
                        updated_at=now_iso,
                    )
                )

        expired_skills: list[str] = []
        invalidated_skills: list[str] = []
        skill_updates: list[SkillRecord] = []

        for skill in self._store.list_skills(
            tenant, status=MemoryStatus.ACTIVE, owned_only=True
        ):
            if _is_expired(skill.expires_at, current_time):
                expired_skills.append(skill.skill_id)
                skill_updates.append(
                    replace(
                        skill,
                        status=MemoryStatus.EXPIRED,
                        quarantine_reason="ttl_expired",
                        updated_at=now_iso,
                    )
                )
                continue
            dep_mismatches = _deps_incompatible(skill.dependencies, current_dependencies)
            if _api_incompatible(skill.api_version, current_api_version) or dep_mismatches:
                invalidated_skills.append(skill.skill_id)
                reasons = []
                if _api_incompatible(skill.api_version, current_api_version):
                    reasons.append(f"api_version:{skill.api_version}!={current_api_version}")
                reasons.extend(dep_mismatches)
                skill_updates.append(
                    replace(
                        skill,
                        status=MemoryStatus.INVALIDATED,
                        quarantine_reason="dependency_invalidation:" + ",".join(reasons),
                        updated_at=now_iso,
                    )
                )

        version_id: str | None = None
        if mem_updates or skill_updates:
            ver = self._store.commit_batch(
                tenant,
                memories=mem_updates,
                skills=skill_updates,
                reason="kai_lifecycle_sweep",
                actor=actor.value,
                verify_promotion_gate=False,
            )
            version_id = ver.version_id

        return LifecycleSweepReport(
            expired_memory_ids=tuple(expired_mems),
            expired_skill_ids=tuple(expired_skills),
            invalidated_memory_ids=tuple(invalidated_mems),
            invalidated_skill_ids=tuple(invalidated_skills),
            version_id=version_id,
        )

    # ------------------------------------------------------------------
    # Selective Retrieval Optimizing ΔSuccess / ΔCompute
    # ------------------------------------------------------------------
    def retrieve(
        self,
        tenant: TenantContext,
        request: RetrievalRequest,
        *,
        now: datetime | None = None,
    ) -> RetrievalDecision:
        """Selectively retrieve active memories/skills maximizing ΔSuccess / ΔCompute.

        - Immediately skips trivial tasks to avoid negative ROI compute overhead.
        - Excludes expired, invalidated, quarantined, and dependency-drifted items.
        - Enforces hard token budgets via SafetyBoundaryGuard.
        """
        budget = self._guard.validate_retrieval_budget(request.token_budget)

        # Skip trivial tasks (ΔSuccess ≈ 0 → ΔSuccess / ΔCompute not justified).
        if (
            request.difficulty is TaskDifficulty.TRIVIAL
            or request.task_complexity < self._min_complexity_for_retrieval
        ):
            return RetrievalDecision(
                skipped=True,
                skip_reason="trivial_task_skipped",
                items=(),
                tokens_used=0,
                token_budget=budget,
                expected_delta_success=0.0,
                compute_cost_units=0.0,
                efficiency_ratio=0.0,
            )

        query_tokens = _tokenize(request.query)
        if not query_tokens:
            return RetrievalDecision(
                skipped=True,
                skip_reason="empty_query_skipped",
                items=(),
                tokens_used=0,
                token_budget=budget,
                expected_delta_success=0.0,
                compute_cost_units=0.0,
                efficiency_ratio=0.0,
            )

        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        allowed_scopes = set(request.scopes)
        candidates: list[RetrievalItem] = []

        # Score verified active skills
        for skill in self._store.list_skills(tenant, status=MemoryStatus.ACTIVE):
            if skill.scope not in allowed_scopes:
                continue
            if _is_expired(skill.expires_at, current_time):
                continue
            if _api_incompatible(skill.api_version, request.api_version):
                continue
            if _deps_incompatible(skill.dependencies, request.dependencies):
                continue
            if not skill.proof.verify() or skill.proof.exit_code != 0:
                continue

            doc_tokens = _tokenize(f"{skill.name} {skill.key} {skill.instructions}")
            overlap = len(query_tokens & doc_tokens)
            if overlap == 0:
                continue
            relevance = overlap / len(query_tokens)
            expected_delta = (
                relevance
                * skill.success_delta
                * skill.confidence
                * _SCOPE_WEIGHT[skill.scope]
            )
            compute_units = max(1, skill.token_cost) / 100.0
            utility_ratio = expected_delta / compute_units
            if utility_ratio >= request.min_utility_ratio:
                candidates.append(
                    RetrievalItem(
                        kind="skill",
                        item_id=skill.skill_id,
                        key=skill.key,
                        scope=skill.scope,
                        content=skill.instructions,
                        token_cost=skill.token_cost,
                        expected_delta_success=round(expected_delta, 4),
                        utility_ratio=round(utility_ratio, 4),
                        confidence=skill.confidence,
                    )
                )

        # Score active memories
        for mem in self._store.list_memories(tenant, status=MemoryStatus.ACTIVE):
            if mem.scope not in allowed_scopes:
                continue
            if _is_expired(mem.expires_at, current_time):
                continue
            if _api_incompatible(mem.api_version, request.api_version):
                continue
            if _deps_incompatible(mem.dependencies, request.dependencies):
                continue

            doc_tokens = _tokenize(f"{mem.key} {mem.content}")
            overlap = len(query_tokens & doc_tokens)
            if overlap == 0:
                continue
            relevance = overlap / len(query_tokens)
            expected_delta = relevance * 0.20 * mem.confidence * _SCOPE_WEIGHT[mem.scope]
            compute_units = max(1, mem.token_cost) / 100.0
            utility_ratio = expected_delta / compute_units
            if utility_ratio >= request.min_utility_ratio:
                candidates.append(
                    RetrievalItem(
                        kind="memory",
                        item_id=mem.entry_id,
                        key=mem.key,
                        scope=mem.scope,
                        content=mem.content,
                        token_cost=mem.token_cost,
                        expected_delta_success=round(expected_delta, 4),
                        utility_ratio=round(utility_ratio, 4),
                        confidence=mem.confidence,
                    )
                )

        # Rank strictly by ΔSuccess / ΔCompute descending, tie-breaking by confidence & id.
        candidates.sort(key=lambda item: (-item.utility_ratio, -item.confidence, item.item_id))

        selected: list[RetrievalItem] = []
        tokens_used = 0
        total_delta = 0.0
        for item in candidates:
            if tokens_used + item.token_cost <= budget:
                selected.append(item)
                tokens_used += item.token_cost
                total_delta += item.expected_delta_success

        compute_units_total = tokens_used / 100.0 if tokens_used > 0 else 0.0
        efficiency = (total_delta / compute_units_total) if compute_units_total > 0 else 0.0

        return RetrievalDecision(
            skipped=False,
            skip_reason=None,
            items=tuple(selected),
            tokens_used=tokens_used,
            token_budget=budget,
            expected_delta_success=round(total_delta, 4),
            compute_cost_units=round(compute_units_total, 4),
            efficiency_ratio=round(efficiency, 4),
        )
