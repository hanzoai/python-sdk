# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Tests for HMEM 2.0 store: 4 strict scopes, fail-closed tenant isolation, and versioned rollback."""

from __future__ import annotations

import pytest
from hanzo_learn import (
    HMEMStore,
    MemoryEntry,
    MemoryScope,
    SkillRecord,
    RollbackError,
    TenantContext,
    ExecutionProof,
    TenantIsolationError,
)


def _make_memory(
    tenant: TenantContext,
    *,
    entry_id: str,
    scope: MemoryScope,
    key: str = "k1",
    content: str = "verified fact",
    confidence: float = 0.9,
) -> MemoryEntry:
    return MemoryEntry(
        entry_id=entry_id,
        scope=scope,
        org_id=tenant.org_id,
        user_id=tenant.user_id,
        project_id=tenant.project_id,
        key=key,
        content=content,
        confidence=confidence,
    )


def _make_skill(
    tenant: TenantContext,
    *,
    skill_id: str,
    scope: MemoryScope = MemoryScope.PROJECT,
    key: str = "build-fix",
) -> SkillRecord:
    proof = ExecutionProof.create(
        command="pytest -q",
        artifact_content="run pytest -q",
        exit_code=0,
        output="12 passed",
        verifier_id="ci-runner",
    )
    return SkillRecord(
        skill_id=skill_id,
        name="Build Fix",
        key=key,
        scope=scope,
        org_id=tenant.org_id,
        user_id=tenant.user_id,
        project_id=tenant.project_id,
        instructions="run pytest -q",
        confidence=0.92,
        proof=proof,
    )


def test_tenant_context_fail_closed_validation() -> None:
    for bad in ("", "   ", "bad\x00id", " bad", "bad\n"):
        with pytest.raises(TenantIsolationError):
            TenantContext(org_id=bad, user_id="u1", project_id="p1")
        with pytest.raises(TenantIsolationError):
            TenantContext(org_id="o1", user_id=bad, project_id="p1")
        with pytest.raises(TenantIsolationError):
            TenantContext(org_id="o1", user_id="u1", project_id=bad)


def test_four_strict_scopes_and_cross_tenant_rejection() -> None:
    alice_p1 = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    alice_p2 = TenantContext(org_id="acme", user_id="alice", project_id="proj-2")
    bob_p1 = TenantContext(org_id="acme", user_id="bob", project_id="proj-1")
    evil_org = TenantContext(org_id="evil", user_id="alice", project_id="proj-1")

    with HMEMStore(":memory:") as store:
        m_proj = _make_memory(alice_p1, entry_id="m-proj", scope=MemoryScope.PROJECT)
        m_user = _make_memory(alice_p1, entry_id="m-user", scope=MemoryScope.USER)
        m_org = _make_memory(alice_p1, entry_id="m-org", scope=MemoryScope.ORGANIZATION)
        m_sem = _make_memory(alice_p1, entry_id="m-sem", scope=MemoryScope.SEMANTIC)

        for entry in (m_proj, m_user, m_org, m_sem):
            store.put_memory(alice_p1, entry)

        # Owner sees all 4 scopes
        assert {m.entry_id for m in store.list_memories(alice_p1)} == {
            "m-proj",
            "m-user",
            "m-org",
            "m-sem",
        }

        # Same user, different project: sees user/org/semantic, NOT project-1
        assert {m.entry_id for m in store.list_memories(alice_p2)} == {
            "m-user",
            "m-org",
            "m-sem",
        }
        with pytest.raises(TenantIsolationError):
            store.get_memory(alice_p2, "m-proj")

        # Same org, different user: sees org/semantic, NOT alice's user or project memory
        assert {m.entry_id for m in store.list_memories(bob_p1)} == {"m-org", "m-sem"}
        with pytest.raises(TenantIsolationError):
            store.get_memory(bob_p1, "m-proj")
        with pytest.raises(TenantIsolationError):
            store.get_memory(bob_p1, "m-user")

        # Different org: ZERO visibility across ALL 4 scopes (fail-closed!)
        assert store.list_memories(evil_org) == []
        for entry_id in ("m-proj", "m-user", "m-org", "m-sem"):
            with pytest.raises(TenantIsolationError):
                store.get_memory(evil_org, entry_id)


def test_cross_tenant_write_and_overwrite_rejected() -> None:
    alice = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    bob = TenantContext(org_id="acme", user_id="bob", project_id="proj-1")

    with HMEMStore(":memory:") as store:
        # Forged record belonging to alice written under bob's context
        forged = _make_memory(alice, entry_id="m-1", scope=MemoryScope.PROJECT)
        with pytest.raises(TenantIsolationError):
            store.put_memory(bob, forged)

        # Alice writes legitimately, then bob attempts to overwrite same entry_id
        store.put_memory(alice, forged)
        bob_overwrite = _make_memory(bob, entry_id="m-1", scope=MemoryScope.PROJECT, content="pwned")
        with pytest.raises(TenantIsolationError):
            store.put_memory(bob, bob_overwrite)

        # Same for skills
        skill = _make_skill(alice, skill_id="s-1")
        store.put_skill(alice, skill)
        bob_skill = _make_skill(bob, skill_id="s-1")
        with pytest.raises(TenantIsolationError):
            store.put_skill(bob, bob_skill)


def test_versioned_rollback_integrity_and_cross_tenant_rollback_rejection() -> None:
    alice = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    bob = TenantContext(org_id="acme", user_id="bob", project_id="proj-1")

    with HMEMStore(":memory:") as store:
        _, v1 = store.put_memory(
            alice, _make_memory(alice, entry_id="m-1", scope=MemoryScope.PROJECT, content="state-1")
        )
        assert v1 is not None
        _, v2 = store.put_memory(
            alice, _make_memory(alice, entry_id="m-2", scope=MemoryScope.USER, content="state-2")
        )
        assert v2 is not None
        _, v3 = store.put_skill(alice, _make_skill(alice, skill_id="s-1"))
        assert v3 is not None

        # Cross-tenant rollback to alice's version_id MUST fail closed
        with pytest.raises(TenantIsolationError):
            store.rollback(bob, version_id=v1.version_id)

        # Roll back 2 steps -> should restore exact state of v1 (only m-1, no m-2, no s-1)
        rb_ver = store.rollback(alice, steps=2)
        assert rb_ver.reason == f"rollback_to:{v1.version_id}"
        assert [m.entry_id for m in store.list_memories(alice, owned_only=True)] == ["m-1"]
        assert store.list_skills(alice, owned_only=True) == []

        # One-click rollback forward/to explicit version_id v3 restores all items
        rb_v3 = store.rollback(alice, version_id=v3.version_id)
        assert rb_v3.entry_count == 2
        assert rb_v3.skill_count == 1
        assert {m.entry_id for m in store.list_memories(alice, owned_only=True)} == {"m-1", "m-2"}
        assert [s.skill_id for s in store.list_skills(alice, owned_only=True)] == ["s-1"]

        # Tampering with stored snapshot SHA-256 inside DB triggers RollbackError
        store._conn.execute(
            "UPDATE versions SET snapshot_json = ? WHERE version_id = ?",
            ('{"tampered":true}', v2.version_id),
        )
        store._conn.commit()
        with pytest.raises(RollbackError, match="SHA-256 mismatch"):
            store.rollback(alice, version_id=v2.version_id)


def test_reset_is_tenant_isolated_and_reversible() -> None:
    alice = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    bob = TenantContext(org_id="acme", user_id="bob", project_id="proj-1")

    with HMEMStore(":memory:") as store:
        _, v_alice = store.put_memory(
            alice, _make_memory(alice, entry_id="a-1", scope=MemoryScope.PROJECT)
        )
        store.put_memory(alice, _make_memory(alice, entry_id="a-2", scope=MemoryScope.USER))
        store.put_memory(bob, _make_memory(bob, entry_id="b-1", scope=MemoryScope.PROJECT))
        assert v_alice is not None

        # Scoped reset only wipes alice's project scope
        store.reset(alice, scope=MemoryScope.PROJECT)
        assert [m.entry_id for m in store.list_memories(alice, owned_only=True)] == ["a-2"]
        assert [m.entry_id for m in store.list_memories(bob, owned_only=True)] == ["b-1"]

        # Full reset wipes alice, leaves bob untouched
        store.reset(alice)
        assert store.list_memories(alice, owned_only=True) == []
        assert [m.entry_id for m in store.list_memories(bob, owned_only=True)] == ["b-1"]

        # Alice can roll back right past the reset!
        store.rollback(alice, version_id=v_alice.version_id)
        assert [m.entry_id for m in store.list_memories(alice, owned_only=True)] == ["a-1"]
