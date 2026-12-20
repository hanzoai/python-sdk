# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Tests for portable encrypted `.hmempkg` checkpoints (AES-256-GCM & stdlib EtM fallback)."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from hanzo_learn import (
    MAGIC,
    CIPHER_AES_GCM,
    HAS_CRYPTOGRAPHY,
    CIPHER_STDLIB_ETM,
    HMEMStore,
    MemoryScope,
    TenantContext,
    ExecutionProof,
    CheckpointKeyError,
    KaiGovernanceEngine,
    TenantIsolationError,
    CheckpointTamperError,
    CheckpointTenantError,
    export_checkpoint,
    import_checkpoint,
    inspect_checkpoint,
)


def _populate_store(store: HMEMStore, tenant: TenantContext) -> None:
    kai = KaiGovernanceEngine(store)
    kai.upsert_memory(
        tenant,
        key="repo-convention",
        scope=MemoryScope.PROJECT,
        content="Use ruff and mypy strict across all packages",
        confidence=0.95,
    )
    proof = ExecutionProof.create(
        command="pytest -q",
        artifact_content="verify build",
        exit_code=0,
        output="all green",
        verifier_id="ci-bot",
    )
    kai.acquire_skill(
        tenant,
        name="Strict Typecheck",
        key="strict-mypy",
        scope=MemoryScope.PROJECT,
        instructions="Run mypy --strict before commit",
        confidence=0.93,
        proof=proof,
    )


@pytest.mark.parametrize(
    "cipher",
    [CIPHER_AES_GCM, CIPHER_STDLIB_ETM],
)
def test_checkpoint_export_inspect_import_roundtrip(tmp_path: Path, cipher: str) -> None:
    if cipher == CIPHER_AES_GCM:
        assert HAS_CRYPTOGRAPHY is True

    tenant = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    pkg_path = tmp_path / f"checkpoint-{cipher.lower()}.hmempkg"

    with HMEMStore(":memory:") as src:
        _populate_store(src, tenant)
        exported = export_checkpoint(
            src,
            tenant,
            pkg_path,
            "correct-horse-battery-staple",
            cipher_backend=cipher,
            kdf_iterations=10_000,
        )
        assert exported.cipher == cipher
        assert exported.entry_count == 1
        assert exported.skill_count == 1
        assert exported.verified_decrypt is True

    # Inspect without passphrase reads authenticated header metadata
    meta = inspect_checkpoint(pkg_path, tenant=tenant)
    assert meta.verified_decrypt is False
    assert meta.cipher == cipher
    assert meta.manifest_sha256 == exported.manifest_sha256

    # Inspect with passphrase verifies full decrypt and content manifest
    verified = inspect_checkpoint(
        pkg_path, passphrase="correct-horse-battery-staple", tenant=tenant
    )
    assert verified.verified_decrypt is True
    assert verified.manifest is not None
    assert len(verified.manifest["memory_hashes"]) == 1
    assert len(verified.manifest["skill_hashes"]) == 1

    # Import into fresh store
    with HMEMStore(":memory:") as dst:
        ver = import_checkpoint(dst, tenant, pkg_path, "correct-horse-battery-staple")
        assert ver.entry_count == 1
        assert ver.skill_count == 1
        assert dst.list_memories(tenant)[0].key == "repo-convention"
        assert dst.list_skills(tenant)[0].key == "strict-mypy"


@pytest.mark.parametrize("cipher", [CIPHER_AES_GCM, CIPHER_STDLIB_ETM])
def test_checkpoint_rejects_tamper_wrong_key_and_cross_tenant(
    tmp_path: Path, cipher: str
) -> None:
    alice = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    bob = TenantContext(org_id="acme", user_id="bob", project_id="proj-1")
    evil = TenantContext(org_id="evil", user_id="alice", project_id="proj-1")
    pkg_path = tmp_path / f"secure-{cipher.lower()}.hmempkg"

    with HMEMStore(":memory:") as src:
        _populate_store(src, alice)
        export_checkpoint(
            src,
            alice,
            pkg_path,
            "top-secret-key",
            cipher_backend=cipher,
            kdf_iterations=10_000,
        )

    with HMEMStore(":memory:") as dst:
        # 1. Wrong passphrase rejected
        with pytest.raises(CheckpointKeyError):
            import_checkpoint(dst, alice, pkg_path, "wrong-key")

        # 2. Cross-tenant import rejected (both sibling user & foreign org)
        with pytest.raises(CheckpointTenantError):
            import_checkpoint(dst, bob, pkg_path, "top-secret-key")
        with pytest.raises(TenantIsolationError):
            import_checkpoint(dst, evil, pkg_path, "top-secret-key")

        # 3. Single-bit ciphertext tamper rejected
        raw = bytearray(pkg_path.read_bytes())
        raw[-1] ^= 0x01
        tampered_ct = tmp_path / "tampered-ct.hmempkg"
        tampered_ct.write_bytes(bytes(raw))
        with pytest.raises(CheckpointTamperError):
            import_checkpoint(dst, alice, tampered_ct, "top-secret-key")

        # 4. Authenticated header (AAD) tamper rejected
        orig = pkg_path.read_bytes()
        header_len = struct.unpack(">I", orig[len(MAGIC) : len(MAGIC) + 4])[0]
        header = json.loads(orig[len(MAGIC) + 4 : len(MAGIC) + 4 + header_len].decode("utf-8"))
        header["entry_count"] = 999
        new_header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
        tampered_aad = tmp_path / "tampered-aad.hmempkg"
        tampered_aad.write_bytes(
            MAGIC
            + struct.pack(">I", len(new_header_bytes))
            + new_header_bytes
            + orig[len(MAGIC) + 4 + header_len :]
        )
        with pytest.raises(CheckpointTamperError):
            import_checkpoint(dst, alice, tampered_aad, "top-secret-key")
