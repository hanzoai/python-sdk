# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Portable Encrypted Learning Checkpoints (`.hmempkg`).

Format (`HMEMPKG2`):
  - 8-byte magic: `b"HMEMPKG2"`
  - 4-byte unsigned big-endian header length
  - Canonical UTF-8 JSON header (authenticated as AAD)
  - Authenticated ciphertext:
      * Preferred: AES-256-GCM AEAD (via `cryptography`) with HKDF-SHA256 subkeys
      * Fallback:  HKDF-SHA256 + SHA-256 CTR + HMAC-SHA256 (Encrypt-then-MAC, pure stdlib)
  - Content-addressed SHA-256 manifest covering every memory, skill, and version record.
"""

from __future__ import annotations

import os
import hmac
import json
import base64
import struct
import hashlib
import secrets
import tempfile
from typing import Any, Final
from pathlib import Path
from dataclasses import dataclass

from .store import HMEMStore
from .types import (
    ActorKind,
    MemoryEntry,
    SkillRecord,
    TenantContext,
    VersionSnapshot,
    sha256_hex,
    utc_now_iso,
    canonical_json,
)
from .errors import (
    CheckpointError,
    CheckpointKeyError,
    CheckpointTamperError,
    CheckpointTenantError,
)

MAGIC: Final[bytes] = b"HMEMPKG2"
FORMAT_VERSION: Final[str] = "2.0"
CIPHER_AES_GCM: Final[str] = "AES-256-GCM"
CIPHER_STDLIB_ETM: Final[str] = "HKDF-CTR-HMAC-SHA256"
DEFAULT_KDF_ITERATIONS: Final[int] = 200_000

_AESGCM: Any
_CryptoInvalidTag: type[BaseException]
HAS_CRYPTOGRAPHY: bool

try:
    from cryptography.exceptions import InvalidTag as _ImportedInvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _ImportedAESGCM

    _AESGCM = _ImportedAESGCM
    _CryptoInvalidTag = _ImportedInvalidTag
    HAS_CRYPTOGRAPHY = True
except ImportError:  # pragma: no cover - optional dependency fallback
    _AESGCM = None
    _CryptoInvalidTag = Exception
    HAS_CRYPTOGRAPHY = False


def _hkdf_sha256(ikm: bytes, *, salt: bytes, info: bytes, length: int = 32) -> bytes:
    """RFC 5869 HKDF-SHA256 using stdlib hmac/hashlib."""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm = bytearray()
    t = b""
    counter = 1
    while len(okm) < length:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        okm.extend(t)
        counter += 1
    return bytes(okm[:length])


def _derive_keys(
    passphrase: str | bytes,
    *,
    salt: bytes,
    iterations: int,
) -> tuple[bytes, bytes, bytes]:
    """Derive domain-separated (aead_key, mac_key, commit_key) via PBKDF2 + HKDF-SHA256."""
    secret = passphrase.encode("utf-8") if isinstance(passphrase, str) else passphrase
    if not secret:
        raise CheckpointKeyError("Passphrase/key must be non-empty.")
    master = hashlib.pbkdf2_hmac("sha256", secret, salt, iterations, dklen=32)
    aead_key = _hkdf_sha256(master, salt=salt, info=b"hmempkg-v2-aead", length=32)
    mac_key = _hkdf_sha256(master, salt=salt, info=b"hmempkg-v2-mac", length=32)
    commit_key = _hkdf_sha256(master, salt=salt, info=b"hmempkg-v2-commit", length=32)
    return aead_key, mac_key, commit_key


def _key_commitment(commit_key: bytes, salt: bytes) -> bytes:
    return hmac.new(commit_key, b"hmempkg-v2-key-commit:" + salt, hashlib.sha256).digest()


def _ctr_keystream_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Pure-stdlib SHA-256-HMAC counter-mode stream cipher (paired with Encrypt-then-MAC)."""
    out = bytearray(len(data))
    block_idx = 0
    pos = 0
    while pos < len(data):
        counter_block = nonce + struct.pack(">Q", block_idx)
        keystream = hmac.new(key, counter_block, hashlib.sha256).digest()
        chunk = data[pos : pos + len(keystream)]
        for i, byte in enumerate(chunk):
            out[pos + i] = byte ^ keystream[i]
        pos += len(chunk)
        block_idx += 1
    return bytes(out)


def _encrypt_payload(
    *,
    cipher: str,
    aead_key: bytes,
    mac_key: bytes,
    nonce: bytes,
    aad: bytes,
    plaintext: bytes,
) -> bytes:
    if cipher == CIPHER_AES_GCM:
        if _AESGCM is None:
            raise CheckpointError(
                "AES-256-GCM requested but `cryptography` package is not installed."
            )
        return bytes(_AESGCM(aead_key).encrypt(nonce, plaintext, aad))
    if cipher == CIPHER_STDLIB_ETM:
        ciphertext = _ctr_keystream_xor(aead_key, nonce, plaintext)
        tag = hmac.new(
            mac_key,
            aad + nonce + struct.pack(">Q", len(ciphertext)) + ciphertext,
            hashlib.sha256,
        ).digest()
        return ciphertext + tag
    raise CheckpointError(f"Unsupported checkpoint cipher suite: {cipher!r}")


def _decrypt_payload(
    *,
    cipher: str,
    aead_key: bytes,
    mac_key: bytes,
    nonce: bytes,
    aad: bytes,
    ciphertext_with_tag: bytes,
) -> bytes:
    if cipher == CIPHER_AES_GCM:
        if _AESGCM is None:
            raise CheckpointError(
                "Cannot decrypt AES-256-GCM `.hmempkg`: `cryptography` is not installed."
            )
        try:
            return bytes(_AESGCM(aead_key).decrypt(nonce, ciphertext_with_tag, aad))
        except _CryptoInvalidTag as exc:
            raise CheckpointTamperError(
                "AES-256-GCM authentication tag verification failed (tampered payload or header)."
            ) from exc

    if cipher == CIPHER_STDLIB_ETM:
        if len(ciphertext_with_tag) < 32:
            raise CheckpointTamperError("Truncated `.hmempkg` ciphertext.")
        ciphertext = ciphertext_with_tag[:-32]
        tag = ciphertext_with_tag[-32:]
        expected_tag = hmac.new(
            mac_key,
            aad + nonce + struct.pack(">Q", len(ciphertext)) + ciphertext,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise CheckpointTamperError(
                "HMAC-SHA256 authentication tag verification failed (tampered payload or header)."
            )
        return _ctr_keystream_xor(aead_key, nonce, ciphertext)

    raise CheckpointError(f"Unsupported checkpoint cipher suite: {cipher!r}")


@dataclass(frozen=True, slots=True)
class CheckpointInspection:
    """Result of inspecting a `.hmempkg` checkpoint package."""

    path: str
    format_version: str
    cipher: str
    tenant_digest: str
    manifest_sha256: str
    payload_sha256: str
    safety_policy_digest: str
    version_id: str | None
    entry_count: int
    skill_count: int
    version_count: int
    created_at: str
    verified_decrypt: bool
    manifest: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "format_version": self.format_version,
            "cipher": self.cipher,
            "tenant_digest": self.tenant_digest,
            "manifest_sha256": self.manifest_sha256,
            "payload_sha256": self.payload_sha256,
            "safety_policy_digest": self.safety_policy_digest,
            "version_id": self.version_id,
            "entry_count": self.entry_count,
            "skill_count": self.skill_count,
            "version_count": self.version_count,
            "created_at": self.created_at,
            "verified_decrypt": self.verified_decrypt,
            "manifest": self.manifest,
        }


def _build_content_manifest(
    *,
    tenant: TenantContext,
    memories: list[MemoryEntry],
    skills: list[SkillRecord],
    versions: list[VersionSnapshot],
    safety_policy_digest: str,
) -> dict[str, Any]:
    return {
        "format_version": FORMAT_VERSION,
        "tenant_digest": tenant.digest(),
        "safety_policy_digest": safety_policy_digest,
        "memory_hashes": {m.entry_id: m.content_sha256() for m in memories},
        "skill_hashes": {s.skill_id: s.content_sha256() for s in skills},
        "version_hashes": {v.version_id: v.content_sha256 for v in versions},
    }


def _parse_package_container(raw: bytes) -> tuple[dict[str, Any], bytes, bytes]:
    """Parse binary `.hmempkg` framing into `(header_dict, aad_bytes, ciphertext_with_tag)`."""
    if len(raw) < len(MAGIC) + 4 or raw[: len(MAGIC)] != MAGIC:
        raise CheckpointTamperError("Invalid `.hmempkg` magic header.")
    header_len = struct.unpack(">I", raw[len(MAGIC) : len(MAGIC) + 4])[0]
    header_end = len(MAGIC) + 4 + header_len
    if header_len == 0 or header_end > len(raw):
        raise CheckpointTamperError("Corrupted `.hmempkg` header length.")
    header_bytes = raw[len(MAGIC) + 4 : header_end]
    aad = raw[:header_end]
    ciphertext = raw[header_end:]
    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckpointTamperError("Corrupted `.hmempkg` header JSON.") from exc
    if not isinstance(header, dict):
        raise CheckpointTamperError("Invalid `.hmempkg` header object.")
    return header, aad, ciphertext


def export_checkpoint(
    store: HMEMStore,
    tenant: TenantContext,
    output_path: str | Path,
    passphrase: str | bytes,
    *,
    cipher_backend: str = "auto",
    kdf_iterations: int = DEFAULT_KDF_ITERATIONS,
) -> CheckpointInspection:
    """Export tenant state to an authenticated, encrypted `.hmempkg` file."""
    store.safety_guard.verify_integrity()
    if cipher_backend == "auto":
        cipher = CIPHER_AES_GCM if HAS_CRYPTOGRAPHY else CIPHER_STDLIB_ETM
    elif cipher_backend in {CIPHER_AES_GCM, CIPHER_STDLIB_ETM}:
        cipher = cipher_backend
    else:
        raise CheckpointError(f"Unknown cipher_backend: {cipher_backend!r}")

    bundle = store.export_tenant_bundle(tenant)
    memories = [MemoryEntry.from_dict(m) for m in bundle["memories"]]
    skills = [SkillRecord.from_dict(s) for s in bundle["skills"]]
    versions = store.list_versions(tenant)

    safety_digest = store.safety_guard.policy_digest
    manifest = _build_content_manifest(
        tenant=tenant,
        memories=memories,
        skills=skills,
        versions=versions,
        safety_policy_digest=safety_digest,
    )
    manifest_sha256 = sha256_hex(canonical_json(manifest))

    payload = {
        "format_version": FORMAT_VERSION,
        "tenant": tenant.to_dict(),
        "manifest": manifest,
        "memories": bundle["memories"],
        "skills": bundle["skills"],
        "versions": bundle["versions"],
    }
    plaintext = canonical_json(payload).encode("utf-8")
    payload_sha256 = sha256_hex(plaintext)

    salt = secrets.token_bytes(32)
    nonce_len = 12 if cipher == CIPHER_AES_GCM else 16
    nonce = secrets.token_bytes(nonce_len)
    aead_key, mac_key, commit_key = _derive_keys(
        passphrase, salt=salt, iterations=kdf_iterations
    )
    commitment = _key_commitment(commit_key, salt)
    created_at = utc_now_iso()
    latest_version_id = versions[0].version_id if versions else None

    header = {
        "format_version": FORMAT_VERSION,
        "cipher": cipher,
        "kdf": "PBKDF2-HMAC-SHA256+HKDF-SHA256",
        "kdf_iterations": kdf_iterations,
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
        "key_commitment_b64": base64.b64encode(commitment).decode("ascii"),
        "tenant_digest": tenant.digest(),
        "manifest_sha256": manifest_sha256,
        "payload_sha256": payload_sha256,
        "safety_policy_digest": safety_digest,
        "version_id": latest_version_id,
        "entry_count": len(memories),
        "skill_count": len(skills),
        "version_count": len(versions),
        "created_at": created_at,
    }
    header_bytes = canonical_json(header).encode("utf-8")
    aad = MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes
    ciphertext = _encrypt_payload(
        cipher=cipher,
        aead_key=aead_key,
        mac_key=mac_key,
        nonce=nonce,
        aad=aad,
        plaintext=plaintext,
    )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".hmempkg-", suffix=".tmp", dir=str(out.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(aad)
            handle.write(ciphertext)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, out)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    return CheckpointInspection(
        path=str(out),
        format_version=FORMAT_VERSION,
        cipher=cipher,
        tenant_digest=tenant.digest(),
        manifest_sha256=manifest_sha256,
        payload_sha256=payload_sha256,
        safety_policy_digest=safety_digest,
        version_id=latest_version_id,
        entry_count=len(memories),
        skill_count=len(skills),
        version_count=len(versions),
        created_at=created_at,
        verified_decrypt=True,
        manifest=manifest,
    )


def _decrypt_and_verify_package(
    package_path: str | Path,
    *,
    passphrase: str | bytes,
    expected_tenant: TenantContext | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    raw = Path(package_path).read_bytes()
    header, aad, ciphertext = _parse_package_container(raw)

    if expected_tenant is not None:
        header_tenant_digest = str(header.get("tenant_digest", ""))
        if not hmac.compare_digest(header_tenant_digest, expected_tenant.digest()):
            raise CheckpointTenantError(
                "Cross-tenant checkpoint rejected: package tenant_digest does not match caller tenant."
            )

    try:
        salt = base64.b64decode(header["salt_b64"])
        nonce = base64.b64decode(header["nonce_b64"])
        expected_commit = base64.b64decode(header["key_commitment_b64"])
        iterations = int(header["kdf_iterations"])
        cipher = str(header["cipher"])
    except (KeyError, ValueError, TypeError) as exc:
        raise CheckpointTamperError("Malformed cryptographic metadata in `.hmempkg` header.") from exc

    aead_key, mac_key, commit_key = _derive_keys(
        passphrase, salt=salt, iterations=iterations
    )
    actual_commit = _key_commitment(commit_key, salt)
    if not hmac.compare_digest(actual_commit, expected_commit):
        raise CheckpointKeyError("Invalid passphrase/key for `.hmempkg` checkpoint.")

    plaintext = _decrypt_payload(
        cipher=cipher,
        aead_key=aead_key,
        mac_key=mac_key,
        nonce=nonce,
        aad=aad,
        ciphertext_with_tag=ciphertext,
    )

    if not hmac.compare_digest(sha256_hex(plaintext), str(header.get("payload_sha256", ""))):
        raise CheckpointTamperError("Decrypted payload SHA-256 mismatch.")

    try:
        payload = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckpointTamperError("Decrypted `.hmempkg` payload is invalid JSON.") from exc

    manifest = payload.get("manifest")
    if not isinstance(manifest, dict):
        raise CheckpointTamperError("Missing content-addressed manifest inside `.hmempkg`.")
    if not hmac.compare_digest(
        sha256_hex(canonical_json(manifest)), str(header.get("manifest_sha256", ""))
    ):
        raise CheckpointTamperError("Content-addressed manifest SHA-256 mismatch.")

    payload_tenant = TenantContext.from_dict(payload["tenant"])
    if not hmac.compare_digest(payload_tenant.digest(), str(header["tenant_digest"])):
        raise CheckpointTamperError("Payload tenant disagrees with authenticated header digest.")
    if expected_tenant is not None and payload_tenant != expected_tenant:
        raise CheckpointTenantError(
            f"Cross-tenant checkpoint rejected: package tenant {payload_tenant.tenant_key!r} "
            f"!= target tenant {expected_tenant.tenant_key!r}."
        )

    # Verify per-item content-addressed SHA-256 hashes
    mem_hashes: dict[str, str] = manifest.get("memory_hashes", {})
    skill_hashes: dict[str, str] = manifest.get("skill_hashes", {})
    memories = [MemoryEntry.from_dict(m) for m in payload.get("memories", [])]
    skills = [SkillRecord.from_dict(s) for s in payload.get("skills", [])]

    if len(memories) != len(mem_hashes) or len(skills) != len(skill_hashes):
        raise CheckpointTamperError("Record count disagrees with content-addressed manifest.")
    for mem in memories:
        if not hmac.compare_digest(mem.content_sha256(), str(mem_hashes.get(mem.entry_id, ""))):
            raise CheckpointTamperError(f"Memory entry '{mem.entry_id}' failed SHA-256 check.")
    for skill in skills:
        if not hmac.compare_digest(skill.content_sha256(), str(skill_hashes.get(skill.skill_id, ""))):
            raise CheckpointTamperError(f"Skill record '{skill.skill_id}' failed SHA-256 check.")

    return header, payload


def inspect_checkpoint(
    package_path: str | Path,
    *,
    passphrase: str | bytes | None = None,
    tenant: TenantContext | None = None,
) -> CheckpointInspection:
    """Inspect a `.hmempkg` header, or fully decrypt & verify when `passphrase` is provided."""
    raw = Path(package_path).read_bytes()
    header, _, _ = _parse_package_container(raw)
    manifest: dict[str, Any] | None = None
    verified_decrypt = False

    if passphrase is not None:
        header, payload = _decrypt_and_verify_package(
            package_path, passphrase=passphrase, expected_tenant=tenant
        )
        manifest = payload["manifest"]
        verified_decrypt = True
    elif tenant is not None:
        if not hmac.compare_digest(str(header.get("tenant_digest", "")), tenant.digest()):
            raise CheckpointTenantError(
                "Cross-tenant inspect rejected: package tenant_digest does not match caller tenant."
            )

    return CheckpointInspection(
        path=str(package_path),
        format_version=str(header["format_version"]),
        cipher=str(header["cipher"]),
        tenant_digest=str(header["tenant_digest"]),
        manifest_sha256=str(header["manifest_sha256"]),
        payload_sha256=str(header["payload_sha256"]),
        safety_policy_digest=str(header["safety_policy_digest"]),
        version_id=header.get("version_id"),
        entry_count=int(header["entry_count"]),
        skill_count=int(header["skill_count"]),
        version_count=int(header["version_count"]),
        created_at=str(header["created_at"]),
        verified_decrypt=verified_decrypt,
        manifest=manifest,
    )


def import_checkpoint(
    store: HMEMStore,
    tenant: TenantContext,
    package_path: str | Path,
    passphrase: str | bytes,
    *,
    replace: bool = True,
    actor: ActorKind = ActorKind.USER,
) -> VersionSnapshot:
    """Verify and import an encrypted `.hmempkg` into `store` for the matching tenant."""
    store.safety_guard.verify_integrity()
    header, payload = _decrypt_and_verify_package(
        package_path, passphrase=passphrase, expected_tenant=tenant
    )
    memories = [MemoryEntry.from_dict(m) for m in payload["memories"]]
    skills = [SkillRecord.from_dict(s) for s in payload["skills"]]
    return store.replace_tenant_state(
        tenant,
        memories=memories,
        skills=skills,
        reason=f"checkpoint_import:{str(header['manifest_sha256'])[:12]}",
        actor=actor.value,
        replace=replace,
    )
