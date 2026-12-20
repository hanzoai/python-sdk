# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Tests for Kai Governance Engine: verified skill acquisition, expiration/invalidation,
conflict resolution with quarantine, and ΔSuccess / ΔCompute selective retrieval.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hanzo_learn import (
    HMEMStore,
    MemoryScope,
    MemoryStatus,
    TenantContext,
    ExecutionProof,
    TaskDifficulty,
    RetrievalRequest,
    KaiGovernanceEngine,
)


def _proof(label: str) -> ExecutionProof:
    return ExecutionProof.create(
        command=f"pytest -k {label}",
        artifact_content=f"artifact:{label}",
        exit_code=0,
        output=f"passed:{label}",
        verifier_id="kai-ci",
    )


def test_conflict_resolution_higher_confidence_and_newer_provenance_quarantine() -> None:
    tenant = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    t1 = t0 + timedelta(minutes=5)
    t2 = t0 + timedelta(minutes=10)
    t3 = t0 + timedelta(minutes=15)

    with HMEMStore(":memory:") as store:
        kai = KaiGovernanceEngine(store)

        # Initial verified skill at confidence 0.80
        r1 = kai.acquire_skill(
            tenant,
            name="Retry Handler v1",
            key="http-retry",
            scope=MemoryScope.PROJECT,
            instructions="retry 2 times with linear backoff",
            confidence=0.80,
            proof=_proof("v1"),
            now=t0,
        )
        assert r1.promoted is True
        assert r1.record.status is MemoryStatus.ACTIVE

        # Higher confidence (0.94) supersedes v1 -> v1 is QUARANTINED
        r2 = kai.acquire_skill(
            tenant,
            name="Retry Handler v2",
            key="http-retry",
            scope=MemoryScope.PROJECT,
            instructions="retry 3 times with jittered exponential backoff",
            confidence=0.94,
            proof=_proof("v2"),
            now=t1,
        )
        assert r2.promoted is True
        assert r1.record.skill_id in r2.quarantined_ids
        old = store.get_skill(tenant, r1.record.skill_id)
        assert old is not None
        assert old.status is MemoryStatus.QUARANTINED
        assert old.superseded_by == r2.record.skill_id

        # Lower confidence (0.78) candidate MUST NOT displace active 0.94 -> candidate QUARANTINED
        r3 = kai.acquire_skill(
            tenant,
            name="Retry Handler weak",
            key="http-retry",
            scope=MemoryScope.PROJECT,
            instructions="never retry",
            confidence=0.78,
            proof=_proof("weak"),
            now=t2,
        )
        assert r3.promoted is False
        assert r3.record.status is MemoryStatus.QUARANTINED
        assert r3.record.superseded_by == r2.record.skill_id
        still_active = store.get_skill(tenant, r2.record.skill_id)
        assert still_active is not None and still_active.status is MemoryStatus.ACTIVE

        # Equal confidence (0.94) with newer non-conflicting provenance wins -> v2 quarantined
        r4 = kai.acquire_skill(
            tenant,
            name="Retry Handler v3",
            key="http-retry",
            scope=MemoryScope.PROJECT,
            instructions="retry 3 times with jittered exponential backoff + Retry-After header",
            confidence=0.94,
            proof=_proof("v3"),
            now=t3,
        )
        assert r4.promoted is True
        assert r2.record.skill_id in r4.quarantined_ids
        active_skills = store.list_skills(tenant, status=MemoryStatus.ACTIVE)
        assert [s.skill_id for s in active_skills] == [r4.record.skill_id]


def test_expiration_and_api_dependency_invalidation() -> None:
    tenant = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)

    with HMEMStore(":memory:") as store:
        kai = KaiGovernanceEngine(store)

        # Expiring memory (TTL = 60s)
        exp_mem = kai.upsert_memory(
            tenant,
            key="temp-cache",
            scope=MemoryScope.PROJECT,
            content="temporary redis port 6379",
            confidence=0.9,
            ttl_seconds=60,
            now=t0,
        )
        # Dependency-pinned skill (pydantic 2.10, api_version 1.0)
        dep_skill = kai.acquire_skill(
            tenant,
            name="Pydantic Validator",
            key="pydantic-val",
            scope=MemoryScope.PROJECT,
            instructions="use model_validator mode=after",
            confidence=0.92,
            proof=_proof("pyd"),
            api_version="1.0",
            dependencies={"pydantic": "2.10"},
            now=t0,
        )
        # Compatible skill that should remain ACTIVE
        good_skill = kai.acquire_skill(
            tenant,
            name="SQLite WAL",
            key="sqlite-wal",
            scope=MemoryScope.PROJECT,
            instructions="enable PRAGMA journal_mode=WAL",
            confidence=0.95,
            proof=_proof("wal"),
            api_version="2.0",
            dependencies={"pydantic": "3.0"},
            now=t0,
        )

        # Sweep at t0 + 120s with api_version=2.0 and pydantic=3.0
        report = kai.sweep_lifecycle(
            tenant,
            now=t0 + timedelta(seconds=120),
            current_api_version="2.0",
            current_dependencies={"pydantic": "3.0"},
        )
        assert exp_mem.record.entry_id in report.expired_memory_ids
        assert dep_skill.record.skill_id in report.invalidated_skill_ids
        assert good_skill.record.skill_id not in report.invalidated_skill_ids

        m = store.get_memory(tenant, exp_mem.record.entry_id)
        s_bad = store.get_skill(tenant, dep_skill.record.skill_id)
        s_good = store.get_skill(tenant, good_skill.record.skill_id)
        assert m is not None and m.status is MemoryStatus.EXPIRED
        assert s_bad is not None and s_bad.status is MemoryStatus.INVALIDATED
        assert s_good is not None and s_good.status is MemoryStatus.ACTIVE


def test_selective_retrieval_skips_trivial_and_optimizes_delta_success_per_compute() -> None:
    tenant = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")

    with HMEMStore(":memory:") as store:
        kai = KaiGovernanceEngine(store)

        # High utility skill: high success_delta (0.60), tiny token cost (40 tokens)
        high_roi = kai.acquire_skill(
            tenant,
            name="Fast SQLite WAL Fix",
            key="sqlite-lock",
            scope=MemoryScope.PROJECT,
            instructions="Enable SQLite WAL mode and busy_timeout to eliminate database locked errors",
            confidence=0.96,
            proof=_proof("wal-fast"),
            token_cost=40,
            success_delta=0.60,
        )
        # Bloated lower-utility skill: huge token cost (300 tokens), lower delta (0.15)
        low_roi = kai.acquire_skill(
            tenant,
            name="Verbose SQLite Essay",
            key="sqlite-essay",
            scope=MemoryScope.SEMANTIC,
            instructions="SQLite database locked errors long historical discussion and background notes",
            confidence=0.80,
            proof=_proof("wal-slow"),
            token_cost=300,
            success_delta=0.15,
        )

        # 1. Trivial task MUST be skipped with 0 token spend
        trivial = kai.retrieve(
            tenant,
            RetrievalRequest(
                query="fix sqlite database locked errors",
                difficulty=TaskDifficulty.TRIVIAL,
                task_complexity=0.1,
                token_budget=512,
            ),
        )
        assert trivial.skipped is True
        assert trivial.skip_reason == "trivial_task_skipped"
        assert trivial.tokens_used == 0
        assert trivial.items == ()

        # 2. Non-trivial task with tight 100-token budget selects high-ROI skill only
        decision = kai.retrieve(
            tenant,
            RetrievalRequest(
                query="sqlite database locked errors",
                difficulty=TaskDifficulty.HARD,
                task_complexity=0.85,
                token_budget=100,
                min_utility_ratio=0.10,
            ),
        )
        assert decision.skipped is False
        assert decision.tokens_used <= 100
        assert len(decision.items) == 1
        assert decision.items[0].item_id == high_roi.record.skill_id
        assert decision.efficiency_ratio > 0.5
        assert low_roi.record.skill_id not in {i.item_id for i in decision.items}
