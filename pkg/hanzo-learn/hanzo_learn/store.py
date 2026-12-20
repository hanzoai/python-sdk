# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Native HMEM 2.0 Production Store — SQLite ACID storage with strict tenant isolation & versioned rollback."""

from __future__ import annotations

import hmac
import json
import uuid
import sqlite3
from typing import Any
from pathlib import Path

from .types import (
    ActorKind,
    MemoryEntry,
    MemoryScope,
    SkillRecord,
    MemoryStatus,
    TenantContext,
    VersionSnapshot,
    IdleComputePolicy,
    sha256_hex,
    utc_now_iso,
    canonical_json,
)
from .errors import RollbackError, TenantIsolationError
from .safety import DEFAULT_SAFETY_BOUNDARY, SafetyBoundaryGuard

_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS memories (
    entry_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    org_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    key TEXT NOT NULL,
    content TEXT NOT NULL,
    confidence REAL NOT NULL,
    status TEXT NOT NULL,
    provenance TEXT NOT NULL,
    api_version TEXT NOT NULL,
    dependencies_json TEXT NOT NULL,
    token_cost INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT,
    superseded_by TEXT,
    quarantine_reason TEXT,
    metadata_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_tenant_scope
    ON memories (org_id, user_id, project_id, scope, status);
CREATE INDEX IF NOT EXISTS idx_memories_org_scope_key
    ON memories (org_id, scope, key, status);

CREATE TABLE IF NOT EXISTS skills (
    skill_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key TEXT NOT NULL,
    scope TEXT NOT NULL,
    org_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    instructions TEXT NOT NULL,
    confidence REAL NOT NULL,
    proof_json TEXT NOT NULL,
    status TEXT NOT NULL,
    api_version TEXT NOT NULL,
    dependencies_json TEXT NOT NULL,
    token_cost INTEGER NOT NULL,
    success_delta REAL NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT,
    superseded_by TEXT,
    quarantine_reason TEXT,
    metadata_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_skills_tenant_scope
    ON skills (org_id, user_id, project_id, scope, status);
CREATE INDEX IF NOT EXISTS idx_skills_org_scope_key
    ON skills (org_id, scope, key, status);

CREATE TABLE IF NOT EXISTS versions (
    version_id TEXT PRIMARY KEY,
    version_number INTEGER NOT NULL,
    org_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    tenant_digest TEXT NOT NULL,
    parent_version_id TEXT,
    content_sha256 TEXT NOT NULL,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    entry_count INTEGER NOT NULL,
    skill_count INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_versions_tenant
    ON versions (org_id, user_id, project_id, version_number);

CREATE TABLE IF NOT EXISTS budget_policies (
    tenant_digest TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    policy_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _memory_from_row(row: sqlite3.Row) -> MemoryEntry:
    return MemoryEntry(
        entry_id=str(row["entry_id"]),
        scope=MemoryScope(row["scope"]),
        org_id=str(row["org_id"]),
        user_id=str(row["user_id"]),
        project_id=str(row["project_id"]),
        key=str(row["key"]),
        content=str(row["content"]),
        confidence=float(row["confidence"]),
        status=MemoryStatus(row["status"]),
        provenance=str(row["provenance"]),
        api_version=str(row["api_version"]),
        dependencies=json.loads(row["dependencies_json"]),
        token_cost=int(row["token_cost"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        expires_at=row["expires_at"],
        superseded_by=row["superseded_by"],
        quarantine_reason=row["quarantine_reason"],
        metadata=json.loads(row["metadata_json"]),
    )


def _skill_from_row(row: sqlite3.Row) -> SkillRecord:
    return SkillRecord.from_dict(
        {
            "skill_id": row["skill_id"],
            "name": row["name"],
            "key": row["key"],
            "scope": row["scope"],
            "org_id": row["org_id"],
            "user_id": row["user_id"],
            "project_id": row["project_id"],
            "instructions": row["instructions"],
            "confidence": row["confidence"],
            "proof": json.loads(row["proof_json"]),
            "status": row["status"],
            "api_version": row["api_version"],
            "dependencies": json.loads(row["dependencies_json"]),
            "token_cost": row["token_cost"],
            "success_delta": row["success_delta"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "expires_at": row["expires_at"],
            "superseded_by": row["superseded_by"],
            "quarantine_reason": row["quarantine_reason"],
            "metadata": json.loads(row["metadata_json"]),
        }
    )


class HMEMStore:
    """Production HMEM 2.0 Store with 4 scopes, strict tenant isolation, and atomic versioned rollback."""

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        *,
        safety_guard: SafetyBoundaryGuard = DEFAULT_SAFETY_BOUNDARY,
    ) -> None:
        self._guard = safety_guard
        self._guard.verify_integrity()
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path)
        self._conn.row_factory = sqlite3.Row
        if self._db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL;")
        self._conn.executescript(_SCHEMA_SQL)
        self._conn.commit()

    @property
    def db_path(self) -> str:
        return self._db_path

    @property
    def safety_guard(self) -> SafetyBoundaryGuard:
        self._guard.verify_integrity()
        return self._guard

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> HMEMStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Internal write helpers (caller holds transaction)
    # ------------------------------------------------------------------
    def _insert_memory_row(self, entry: MemoryEntry) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO memories (
                entry_id, scope, org_id, user_id, project_id, key, content,
                confidence, status, provenance, api_version, dependencies_json,
                token_cost, created_at, updated_at, expires_at, superseded_by,
                quarantine_reason, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry.entry_id,
                entry.scope.value,
                entry.org_id,
                entry.user_id,
                entry.project_id,
                entry.key,
                entry.content,
                entry.confidence,
                entry.status.value,
                entry.provenance,
                entry.api_version,
                canonical_json(entry.dependencies),
                entry.token_cost,
                entry.created_at,
                entry.updated_at,
                entry.expires_at,
                entry.superseded_by,
                entry.quarantine_reason,
                canonical_json(entry.metadata),
            ),
        )

    def _insert_skill_row(self, skill: SkillRecord) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO skills (
                skill_id, name, key, scope, org_id, user_id, project_id,
                instructions, confidence, proof_json, status, api_version,
                dependencies_json, token_cost, success_delta, created_at,
                updated_at, expires_at, superseded_by, quarantine_reason, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                skill.skill_id,
                skill.name,
                skill.key,
                skill.scope.value,
                skill.org_id,
                skill.user_id,
                skill.project_id,
                skill.instructions,
                skill.confidence,
                canonical_json(skill.proof.to_dict()),
                skill.status.value,
                skill.api_version,
                canonical_json(skill.dependencies),
                skill.token_cost,
                skill.success_delta,
                skill.created_at,
                skill.updated_at,
                skill.expires_at,
                skill.superseded_by,
                skill.quarantine_reason,
                canonical_json(skill.metadata),
            ),
        )

    def _tenant_owned_state(
        self, tenant: TenantContext
    ) -> tuple[list[MemoryEntry], list[SkillRecord]]:
        """Return exact records owned by `(org_id, user_id, project_id)` in deterministic order."""
        mem_rows = self._conn.execute(
            """
            SELECT * FROM memories
            WHERE org_id = ? AND user_id = ? AND project_id = ?
            ORDER BY entry_id ASC
            """,
            (tenant.org_id, tenant.user_id, tenant.project_id),
        ).fetchall()
        skill_rows = self._conn.execute(
            """
            SELECT * FROM skills
            WHERE org_id = ? AND user_id = ? AND project_id = ?
            ORDER BY skill_id ASC
            """,
            (tenant.org_id, tenant.user_id, tenant.project_id),
        ).fetchall()
        return [_memory_from_row(r) for r in mem_rows], [_skill_from_row(r) for r in skill_rows]

    def _record_version_snapshot(
        self,
        tenant: TenantContext,
        *,
        reason: str,
        actor: str,
    ) -> VersionSnapshot:
        memories, skills = self._tenant_owned_state(tenant)
        payload = {
            "tenant": tenant.to_dict(),
            "memories": [m.to_dict() for m in memories],
            "skills": [s.to_dict() for s in skills],
        }
        snapshot_json = canonical_json(payload)
        content_sha256 = sha256_hex(snapshot_json)

        prev = self._conn.execute(
            """
            SELECT version_id, version_number FROM versions
            WHERE org_id = ? AND user_id = ? AND project_id = ?
            ORDER BY version_number DESC LIMIT 1
            """,
            (tenant.org_id, tenant.user_id, tenant.project_id),
        ).fetchone()
        parent_version_id = str(prev["version_id"]) if prev is not None else None
        version_number = int(prev["version_number"]) + 1 if prev is not None else 1
        version_id = f"v{version_number}-{content_sha256[:12]}-{uuid.uuid4().hex[:6]}"
        created_at = utc_now_iso()

        self._conn.execute(
            """
            INSERT INTO versions (
                version_id, version_number, org_id, user_id, project_id,
                tenant_digest, parent_version_id, content_sha256, reason,
                actor, created_at, entry_count, skill_count, snapshot_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                version_number,
                tenant.org_id,
                tenant.user_id,
                tenant.project_id,
                tenant.digest(),
                parent_version_id,
                content_sha256,
                reason,
                actor,
                created_at,
                len(memories),
                len(skills),
                snapshot_json,
            ),
        )
        return VersionSnapshot(
            version_id=version_id,
            version_number=version_number,
            tenant_digest=tenant.digest(),
            parent_version_id=parent_version_id,
            content_sha256=content_sha256,
            reason=reason,
            actor=actor,
            created_at=created_at,
            entry_count=len(memories),
            skill_count=len(skills),
        )

    # ------------------------------------------------------------------
    # Memory operations
    # ------------------------------------------------------------------
    def put_memory(
        self,
        tenant: TenantContext,
        entry: MemoryEntry,
        *,
        reason: str = "put_memory",
        actor: str = ActorKind.SYSTEM.value,
        snapshot: bool = True,
    ) -> tuple[MemoryEntry, VersionSnapshot | None]:
        """Write a memory entry enforcing strict tenant ownership."""
        self._guard.assert_tenant_write(tenant, entry.tenant, entry.scope)
        with self._conn:
            existing = self._conn.execute(
                "SELECT org_id, user_id, project_id FROM memories WHERE entry_id = ?",
                (entry.entry_id,),
            ).fetchone()
            if existing is not None:
                existing_tenant = TenantContext(
                    org_id=str(existing["org_id"]),
                    user_id=str(existing["user_id"]),
                    project_id=str(existing["project_id"]),
                )
                self._guard.assert_tenant_write(tenant, existing_tenant, entry.scope)
            self._insert_memory_row(entry)
            ver = (
                self._record_version_snapshot(tenant, reason=reason, actor=actor)
                if snapshot
                else None
            )
        return entry, ver

    def get_memory(self, tenant: TenantContext, entry_id: str) -> MemoryEntry | None:
        """Fetch a memory by ID, raising TenantIsolationError on cross-tenant access."""
        self._guard.verify_integrity()
        row = self._conn.execute(
            "SELECT * FROM memories WHERE entry_id = ?", (entry_id,)
        ).fetchone()
        if row is None:
            return None
        entry = _memory_from_row(row)
        self._guard.assert_tenant_access(tenant, entry.tenant, entry.scope)
        return entry

    def list_memories(
        self,
        tenant: TenantContext,
        *,
        scope: MemoryScope | None = None,
        status: MemoryStatus | None = None,
        key: str | None = None,
        owned_only: bool = False,
    ) -> list[MemoryEntry]:
        """List memories strictly visible to `tenant` across requested scope(s)."""
        self._guard.verify_integrity()
        clauses = ["org_id = ?"]
        params: list[Any] = [tenant.org_id]

        if owned_only:
            clauses.append("user_id = ? AND project_id = ?")
            params.extend([tenant.user_id, tenant.project_id])
        else:
            clauses.append(
                """(
                    (scope = 'project' AND user_id = ? AND project_id = ?)
                    OR (scope = 'user' AND user_id = ?)
                    OR (scope IN ('organization', 'semantic'))
                )"""
            )
            params.extend([tenant.user_id, tenant.project_id, tenant.user_id])

        if scope is not None:
            self._guard.assert_scope_valid(scope)
            clauses.append("scope = ?")
            params.append(scope.value)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if key is not None:
            clauses.append("key = ?")
            params.append(key)

        query = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, entry_id ASC"
        rows = self._conn.execute(query, params).fetchall()
        results: list[MemoryEntry] = []
        for row in rows:
            entry = _memory_from_row(row)
            self._guard.assert_tenant_access(
                tenant, entry.tenant, entry.scope, require_exact_triple=owned_only
            )
            results.append(entry)
        return results

    # ------------------------------------------------------------------
    # Skill operations
    # ------------------------------------------------------------------
    def put_skill(
        self,
        tenant: TenantContext,
        skill: SkillRecord,
        *,
        reason: str = "put_skill",
        actor: str = ActorKind.SYSTEM.value,
        snapshot: bool = True,
        verify_promotion_gate: bool = True,
    ) -> tuple[SkillRecord, VersionSnapshot | None]:
        """Store a skill record; active skills MUST pass the independent promotion gate."""
        self._guard.assert_tenant_write(tenant, skill.tenant, skill.scope)
        if verify_promotion_gate and skill.status is MemoryStatus.ACTIVE:
            self._guard.evaluate_promotion_gate(
                actor_tenant=tenant,
                record_tenant=skill.tenant,
                scope=skill.scope,
                proof=skill.proof,
                confidence=skill.confidence,
            )
        with self._conn:
            existing = self._conn.execute(
                "SELECT org_id, user_id, project_id FROM skills WHERE skill_id = ?",
                (skill.skill_id,),
            ).fetchone()
            if existing is not None:
                existing_tenant = TenantContext(
                    org_id=str(existing["org_id"]),
                    user_id=str(existing["user_id"]),
                    project_id=str(existing["project_id"]),
                )
                self._guard.assert_tenant_write(tenant, existing_tenant, skill.scope)
            self._insert_skill_row(skill)
            ver = (
                self._record_version_snapshot(tenant, reason=reason, actor=actor)
                if snapshot
                else None
            )
        return skill, ver

    def get_skill(self, tenant: TenantContext, skill_id: str) -> SkillRecord | None:
        """Fetch a skill by ID, raising TenantIsolationError on cross-tenant access."""
        self._guard.verify_integrity()
        row = self._conn.execute(
            "SELECT * FROM skills WHERE skill_id = ?", (skill_id,)
        ).fetchone()
        if row is None:
            return None
        skill = _skill_from_row(row)
        self._guard.assert_tenant_access(tenant, skill.tenant, skill.scope)
        return skill

    def list_skills(
        self,
        tenant: TenantContext,
        *,
        scope: MemoryScope | None = None,
        status: MemoryStatus | None = None,
        key: str | None = None,
        owned_only: bool = False,
    ) -> list[SkillRecord]:
        """List skills strictly visible to `tenant`."""
        self._guard.verify_integrity()
        clauses = ["org_id = ?"]
        params: list[Any] = [tenant.org_id]

        if owned_only:
            clauses.append("user_id = ? AND project_id = ?")
            params.extend([tenant.user_id, tenant.project_id])
        else:
            clauses.append(
                """(
                    (scope = 'project' AND user_id = ? AND project_id = ?)
                    OR (scope = 'user' AND user_id = ?)
                    OR (scope IN ('organization', 'semantic'))
                )"""
            )
            params.extend([tenant.user_id, tenant.project_id, tenant.user_id])

        if scope is not None:
            self._guard.assert_scope_valid(scope)
            clauses.append("scope = ?")
            params.append(scope.value)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if key is not None:
            clauses.append("key = ?")
            params.append(key)

        query = f"SELECT * FROM skills WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, skill_id ASC"
        rows = self._conn.execute(query, params).fetchall()
        results: list[SkillRecord] = []
        for row in rows:
            skill = _skill_from_row(row)
            self._guard.assert_tenant_access(
                tenant, skill.tenant, skill.scope, require_exact_triple=owned_only
            )
            results.append(skill)
        return results

    def commit_batch(
        self,
        tenant: TenantContext,
        *,
        memories: list[MemoryEntry] | None = None,
        skills: list[SkillRecord] | None = None,
        reason: str = "batch_update",
        actor: str = ActorKind.SYSTEM.value,
        verify_promotion_gate: bool = True,
    ) -> VersionSnapshot:
        """Atomically persist multiple memories/skills under one version snapshot."""
        self._guard.verify_integrity()
        memories = memories or []
        skills = skills or []
        for entry in memories:
            self._guard.assert_tenant_write(tenant, entry.tenant, entry.scope)
        for skill in skills:
            self._guard.assert_tenant_write(tenant, skill.tenant, skill.scope)
            if verify_promotion_gate and skill.status is MemoryStatus.ACTIVE:
                self._guard.evaluate_promotion_gate(
                    actor_tenant=tenant,
                    record_tenant=skill.tenant,
                    scope=skill.scope,
                    proof=skill.proof,
                    confidence=skill.confidence,
                )
        with self._conn:
            for entry in memories:
                self._insert_memory_row(entry)
            for skill in skills:
                self._insert_skill_row(skill)
            return self._record_version_snapshot(tenant, reason=reason, actor=actor)

    # ------------------------------------------------------------------
    # Versioning, Rollback, Reset, and Replace
    # ------------------------------------------------------------------
    def list_versions(self, tenant: TenantContext) -> list[VersionSnapshot]:
        """List immutable version history owned by `tenant` (newest first)."""
        self._guard.verify_integrity()
        rows = self._conn.execute(
            """
            SELECT * FROM versions
            WHERE org_id = ? AND user_id = ? AND project_id = ?
            ORDER BY version_number DESC
            """,
            (tenant.org_id, tenant.user_id, tenant.project_id),
        ).fetchall()
        return [
            VersionSnapshot(
                version_id=str(r["version_id"]),
                version_number=int(r["version_number"]),
                tenant_digest=str(r["tenant_digest"]),
                parent_version_id=r["parent_version_id"],
                content_sha256=str(r["content_sha256"]),
                reason=str(r["reason"]),
                actor=str(r["actor"]),
                created_at=str(r["created_at"]),
                entry_count=int(r["entry_count"]),
                skill_count=int(r["skill_count"]),
            )
            for r in rows
        ]

    def rollback(
        self,
        tenant: TenantContext,
        *,
        version_id: str | None = None,
        steps: int | None = None,
        actor: str = ActorKind.USER.value,
    ) -> VersionSnapshot:
        """One-click rollback to any prior version owned by `tenant`.

        Enforces fail-closed tenant ownership and SHA-256 snapshot integrity before
        restoring state, then records an auditable rollback version.
        """
        self._guard.verify_integrity()
        if version_id is None and steps is None:
            steps = 1
        if version_id is not None and steps is not None:
            raise RollbackError("Specify either version_id or steps, not both.")

        if version_id is not None:
            row = self._conn.execute(
                "SELECT * FROM versions WHERE version_id = ?", (version_id,)
            ).fetchone()
            if row is None:
                raise RollbackError(f"Version '{version_id}' not found.")
            row_tenant = TenantContext(
                org_id=str(row["org_id"]),
                user_id=str(row["user_id"]),
                project_id=str(row["project_id"]),
            )
            self._guard.assert_tenant_access(
                tenant, row_tenant, MemoryScope.PROJECT, require_exact_triple=True
            )
        else:
            assert steps is not None
            if steps < 1:
                raise RollbackError("Rollback steps must be >= 1.")
            rows = self._conn.execute(
                """
                SELECT * FROM versions
                WHERE org_id = ? AND user_id = ? AND project_id = ?
                ORDER BY version_number DESC
                LIMIT ?
                """,
                (tenant.org_id, tenant.user_id, tenant.project_id, steps + 1),
            ).fetchall()
            if len(rows) <= steps:
                raise RollbackError(
                    f"Cannot roll back {steps} step(s): only {len(rows)} version(s) available."
                )
            row = rows[steps]

        snapshot_json = str(row["snapshot_json"])
        expected_sha = str(row["content_sha256"])
        actual_sha = sha256_hex(snapshot_json)
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise RollbackError(
                f"Snapshot integrity failure for version '{row['version_id']}': SHA-256 mismatch."
            )

        payload = json.loads(snapshot_json)
        snapshot_tenant = TenantContext.from_dict(payload["tenant"])
        self._guard.assert_tenant_access(
            tenant, snapshot_tenant, MemoryScope.PROJECT, require_exact_triple=True
        )
        memories = [MemoryEntry.from_dict(m) for m in payload["memories"]]
        skills = [SkillRecord.from_dict(s) for s in payload["skills"]]

        for m in memories:
            self._guard.assert_tenant_write(tenant, m.tenant, m.scope)
        for s in skills:
            self._guard.assert_tenant_write(tenant, s.tenant, s.scope)

        with self._conn:
            self._conn.execute(
                "DELETE FROM memories WHERE org_id = ? AND user_id = ? AND project_id = ?",
                (tenant.org_id, tenant.user_id, tenant.project_id),
            )
            self._conn.execute(
                "DELETE FROM skills WHERE org_id = ? AND user_id = ? AND project_id = ?",
                (tenant.org_id, tenant.user_id, tenant.project_id),
            )
            for m in memories:
                self._insert_memory_row(m)
            for s in skills:
                self._insert_skill_row(s)
            return self._record_version_snapshot(
                tenant,
                reason=f"rollback_to:{row['version_id']}",
                actor=actor,
            )

    def reset(
        self,
        tenant: TenantContext,
        *,
        scope: MemoryScope | None = None,
        actor: str = ActorKind.USER.value,
    ) -> VersionSnapshot:
        """Reset tenant-owned memories/skills (all or single scope), recording an auditable snapshot."""
        self._guard.verify_integrity()
        if scope is not None:
            self._guard.assert_scope_valid(scope)
        with self._conn:
            # Ensure pre-reset state exists in version history if there was data without a version.
            versions = self.list_versions(tenant)
            mems, skls = self._tenant_owned_state(tenant)
            if not versions and (mems or skls):
                self._record_version_snapshot(tenant, reason="pre_reset_backup", actor=actor)

            if scope is None:
                self._conn.execute(
                    "DELETE FROM memories WHERE org_id = ? AND user_id = ? AND project_id = ?",
                    (tenant.org_id, tenant.user_id, tenant.project_id),
                )
                self._conn.execute(
                    "DELETE FROM skills WHERE org_id = ? AND user_id = ? AND project_id = ?",
                    (tenant.org_id, tenant.user_id, tenant.project_id),
                )
                reason = "reset:all"
            else:
                self._conn.execute(
                    "DELETE FROM memories WHERE org_id = ? AND user_id = ? AND project_id = ? AND scope = ?",
                    (tenant.org_id, tenant.user_id, tenant.project_id, scope.value),
                )
                self._conn.execute(
                    "DELETE FROM skills WHERE org_id = ? AND user_id = ? AND project_id = ? AND scope = ?",
                    (tenant.org_id, tenant.user_id, tenant.project_id, scope.value),
                )
                reason = f"reset:{scope.value}"
            return self._record_version_snapshot(tenant, reason=reason, actor=actor)

    def replace_tenant_state(
        self,
        tenant: TenantContext,
        *,
        memories: list[MemoryEntry],
        skills: list[SkillRecord],
        reason: str = "checkpoint_import",
        actor: str = ActorKind.USER.value,
        replace: bool = True,
    ) -> VersionSnapshot:
        """Atomically import validated records for `tenant` (used by `.hmempkg` checkpoint import)."""
        self._guard.verify_integrity()
        for m in memories:
            self._guard.assert_tenant_write(tenant, m.tenant, m.scope)
        for s in skills:
            self._guard.assert_tenant_write(tenant, s.tenant, s.scope)
            if s.status is MemoryStatus.ACTIVE:
                self._guard.evaluate_promotion_gate(
                    actor_tenant=tenant,
                    record_tenant=s.tenant,
                    scope=s.scope,
                    proof=s.proof,
                    confidence=s.confidence,
                )
        with self._conn:
            if replace:
                self._conn.execute(
                    "DELETE FROM memories WHERE org_id = ? AND user_id = ? AND project_id = ?",
                    (tenant.org_id, tenant.user_id, tenant.project_id),
                )
                self._conn.execute(
                    "DELETE FROM skills WHERE org_id = ? AND user_id = ? AND project_id = ?",
                    (tenant.org_id, tenant.user_id, tenant.project_id),
                )
            for m in memories:
                self._insert_memory_row(m)
            for s in skills:
                self._insert_skill_row(s)
            return self._record_version_snapshot(tenant, reason=reason, actor=actor)

    def export_tenant_bundle(self, tenant: TenantContext) -> dict[str, Any]:
        """Return canonical tenant-owned memories, skills, and version history for `.hmempkg`."""
        self._guard.verify_integrity()
        memories, skills = self._tenant_owned_state(tenant)
        versions = self.list_versions(tenant)
        return {
            "tenant": tenant.to_dict(),
            "memories": [m.to_dict() for m in memories],
            "skills": [s.to_dict() for s in skills],
            "versions": [v.to_dict() for v in versions],
        }

    # ------------------------------------------------------------------
    # Idle-Compute Budget Policy persistence
    # ------------------------------------------------------------------
    def get_budget_policy(self, tenant: TenantContext) -> IdleComputePolicy:
        self._guard.verify_integrity()
        row = self._conn.execute(
            "SELECT org_id, user_id, project_id, policy_json FROM budget_policies WHERE tenant_digest = ?",
            (tenant.digest(),),
        ).fetchone()
        if row is None:
            return IdleComputePolicy()
        row_tenant = TenantContext(
            org_id=str(row["org_id"]),
            user_id=str(row["user_id"]),
            project_id=str(row["project_id"]),
        )
        self._guard.assert_tenant_access(
            tenant, row_tenant, MemoryScope.PROJECT, require_exact_triple=True
        )
        return IdleComputePolicy.from_dict(json.loads(row["policy_json"]))

    def save_budget_policy(
        self,
        tenant: TenantContext,
        policy: IdleComputePolicy,
        *,
        actor: ActorKind,
    ) -> IdleComputePolicy:
        self._guard.validate_idle_policy(policy, actor=actor)
        with self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO budget_policies (
                    tenant_digest, org_id, user_id, project_id, policy_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant.digest(),
                    tenant.org_id,
                    tenant.user_id,
                    tenant.project_id,
                    canonical_json(policy.to_dict()),
                    utc_now_iso(),
                ),
            )
        return policy

    # ------------------------------------------------------------------
    # Status / diagnostics
    # ------------------------------------------------------------------
    def status(self, tenant: TenantContext) -> dict[str, Any]:
        """Return structured status report for `tenant`."""
        self._guard.verify_integrity()
        memories = self.list_memories(tenant)
        skills = self.list_skills(tenant)
        versions = self.list_versions(tenant)

        scope_counts = {s.value: 0 for s in MemoryScope}
        status_counts = {st.value: 0 for st in MemoryStatus}
        for m in memories:
            scope_counts[m.scope.value] += 1
            status_counts[m.status.value] += 1

        skill_status_counts = {st.value: 0 for st in MemoryStatus}
        for sk in skills:
            skill_status_counts[sk.status.value] += 1

        return {
            "db_path": self._db_path,
            "tenant": tenant.to_dict(),
            "tenant_digest": tenant.digest(),
            "memory_total": len(memories),
            "memory_by_scope": scope_counts,
            "memory_by_status": status_counts,
            "skill_total": len(skills),
            "skill_by_status": skill_status_counts,
            "version_count": len(versions),
            "latest_version": versions[0].to_dict() if versions else None,
            "safety_policy_digest": self._guard.policy_digest,
            "idle_budget": self.get_budget_policy(tenant).to_dict(),
        }
