# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Canonical HTTP client for Hanzo Cloud `/v1/learning` (HIP-1476).

Implements all 9 routes served by the Hanzo Cloud learning service:
  - GET    /v1/learning/status
  - PUT    /v1/learning/policy                 (Immutable Safety Boundary)
  - GET    /v1/learning/skills
  - POST   /v1/learning/skills
  - POST   /v1/learning/skills/invalidate
  - GET    /v1/learning/checkpoints
  - POST   /v1/learning/checkpoints/export
  - POST   /v1/learning/checkpoints/rollback   (Immutable Safety Boundary)
  - DELETE /v1/learning/reset?confirm=true     (Immutable Safety Boundary)

Uses only the Python standard library so `hanzo-learn` retains zero required
runtime dependencies.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .errors import CheckpointTamperError, CloudLearningError, SafetyBoundaryViolation

CLOUD_CHECKPOINT_MAGIC = "HMEMPKG2"


def compute_cloud_package_sha256(
    manifest_sha256: str,
    nonce_b64: str,
    ciphertext_b64: str,
) -> str:
    """Recompute Cloud `ComputePackageSHA256` (`HMEMPKG2|manifest|nonce|ciphertext`)."""
    raw = f"{CLOUD_CHECKPOINT_MAGIC}|{manifest_sha256}|{nonce_b64}|{ciphertext_b64}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def inspect_cloud_checkpoint_file(path: str | Path) -> dict[str, Any]:
    """Inspect and integrity-verify a Cloud-exported `.hmempkg` JSON envelope."""
    pkg_path = Path(path)
    data = json.loads(pkg_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CheckpointTamperError("Invalid Cloud .hmempkg file: expected JSON object.")

    manifest_sha = str(data.get("manifest_sha256", "")).strip()
    package_sha = str(data.get("package_sha256", "")).strip()
    nonce_b64 = str(data.get("nonce_b64", "")).strip()
    ciphertext_b64 = str(data.get("ciphertext_b64", "")).strip()
    aead_alg = str(data.get("aead_alg", "")).strip()
    kdf_alg = str(data.get("kdf_alg", "")).strip()

    if not manifest_sha or not package_sha or not nonce_b64 or not ciphertext_b64:
        raise CheckpointTamperError(
            "Invalid Cloud .hmempkg file: missing required AEAD/manifest fields."
        )

    recomputed = compute_cloud_package_sha256(manifest_sha, nonce_b64, ciphertext_b64)
    if recomputed != package_sha:
        raise CheckpointTamperError(
            f"Cloud .hmempkg package_sha256 mismatch: expected {package_sha}, got {recomputed}."
        )

    return {
        "path": str(pkg_path),
        "format": CLOUD_CHECKPOINT_MAGIC,
        "id": data.get("id"),
        "org": data.get("org"),
        "version": data.get("version"),
        "parent_version": data.get("parent_version"),
        "scope": data.get("scope"),
        "aead_alg": aead_alg,
        "kdf_alg": kdf_alg,
        "manifest_sha256": manifest_sha,
        "package_sha256": package_sha,
        "skills_count": data.get("skills_count", 0),
        "portable": bool(data.get("portable", False)),
        "verified_package_sha256": True,
        "created_at": data.get("created_at"),
    }


class CloudLearningClient:
    """Synchronous HTTP client for the Hanzo Cloud `/v1/learning` control plane."""

    def __init__(
        self,
        api_base: str,
        *,
        token: str | None = None,
        org_id: str | None = None,
        timeout: float = 30.0,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        base = api_base.strip().rstrip("/")
        if not base:
            raise CloudLearningError("api_base must be a non-empty URL.")
        self.api_base = base
        self.token = (
            token
            if token is not None
            else (os.environ.get("HANZO_API_TOKEN") or os.environ.get("HANZO_TOKEN"))
        )
        self.org_id = org_id or os.environ.get("HANZO_ORG_ID")
        self.timeout = timeout
        self.extra_headers = dict(extra_headers or {})

    def _headers(self, *, has_body: bool) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if has_body:
            headers["Content-Type"] = "application/json"
        if self.token and self.token.strip():
            headers["Authorization"] = f"Bearer {self.token.strip()}"
        if self.org_id and self.org_id.strip():
            headers["X-Org-Id"] = self.org_id.strip()
        headers.update(self.extra_headers)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        safety_guarded: bool = False,
    ) -> dict[str, Any]:
        url = f"{self.api_base}{path}"
        if params:
            filtered = {k: str(v) for k, v in params.items() if v is not None and str(v) != ""}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        payload = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=payload,
            headers=self._headers(has_body=payload is not None),
            method=method,
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                if not raw.strip():
                    return {}
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else {"data": parsed}
        except urllib.error.HTTPError as exc:
            err_raw = exc.read().decode("utf-8", errors="replace")
            err_body: Any = err_raw
            err_msg = f"HTTP {exc.code} {method} {path}: {err_raw}"
            try:
                parsed_err = json.loads(err_raw) if err_raw.strip() else {}
                err_body = parsed_err
                if isinstance(parsed_err, dict):
                    detail = (
                        parsed_err.get("message")
                        or parsed_err.get("error")
                        or parsed_err.get("detail")
                    )
                    if isinstance(detail, str) and detail.strip():
                        err_msg = detail.strip()
            except json.JSONDecodeError:
                pass

            if exc.code == 403 and (
                safety_guarded or "immutable_safety_boundary" in err_msg.lower()
            ):
                raise SafetyBoundaryViolation(err_msg) from exc
            raise CloudLearningError(err_msg, status_code=exc.code, body=err_body) from exc
        except urllib.error.URLError as exc:
            raise CloudLearningError(f"Network error calling {method} {url}: {exc.reason}") from exc

    def get_status(self) -> dict[str, Any]:
        """GET /v1/learning/status."""
        return self._request("GET", "/v1/learning/status")

    def update_policy(
        self,
        *,
        consent_enabled: bool | None = None,
        feature_flags: dict[str, bool] | None = None,
        active_scopes: list[str] | None = None,
        idle_budget: dict[str, Any] | None = None,
        immutable_safety_boundary: bool | None = None,
        qualification_gates_enforced: bool | None = None,
    ) -> dict[str, Any]:
        """PUT /v1/learning/policy (guarded by Immutable Safety Boundary)."""
        body: dict[str, Any] = {}
        if consent_enabled is not None:
            body["consent_enabled"] = consent_enabled
        if feature_flags is not None:
            body["feature_flags"] = feature_flags
        if active_scopes is not None:
            body["active_scopes"] = active_scopes
        if idle_budget is not None:
            body["idle_budget"] = idle_budget
        if immutable_safety_boundary is not None:
            body["immutable_safety_boundary"] = immutable_safety_boundary
        if qualification_gates_enforced is not None:
            body["qualification_gates_enforced"] = qualification_gates_enforced
        return self._request("PUT", "/v1/learning/policy", body=body, safety_guarded=True)

    def list_skills(
        self,
        *,
        scope: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """GET /v1/learning/skills."""
        return self._request(
            "GET",
            "/v1/learning/skills",
            params={
                "scope": scope,
                "project_id": project_id,
                "status": status,
                "limit": limit,
            },
        )

    def register_skill(
        self,
        *,
        scope: str,
        name: str,
        verification_proof_hash: str,
        project_id: str | None = None,
        summary: str | None = None,
        content: dict[str, Any] | None = None,
        verifier_kind: str = "kai_eval",
    ) -> dict[str, Any]:
        """POST /v1/learning/skills."""
        body: dict[str, Any] = {
            "scope": scope,
            "name": name,
            "verification_proof_hash": verification_proof_hash,
            "verifier_kind": verifier_kind,
        }
        if project_id:
            body["project_id"] = project_id
        if summary:
            body["summary"] = summary
        if content is not None:
            body["content"] = content
        return self._request("POST", "/v1/learning/skills", body=body)

    def invalidate_skills(
        self,
        *,
        skill_id: str | None = None,
        skill_ids: list[str] | None = None,
        reason: str = "conflict",
        conflicting_evidence_hash: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/learning/skills/invalidate."""
        body: dict[str, Any] = {"reason": reason}
        if skill_id:
            body["skill_id"] = skill_id
        if skill_ids:
            body["skill_ids"] = skill_ids
        if conflicting_evidence_hash:
            body["conflicting_evidence_hash"] = conflicting_evidence_hash
        return self._request("POST", "/v1/learning/skills/invalidate", body=body)

    def list_checkpoints(
        self,
        *,
        scope: str | None = None,
        project_id: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """GET /v1/learning/checkpoints."""
        return self._request(
            "GET",
            "/v1/learning/checkpoints",
            params={"scope": scope, "project_id": project_id, "limit": limit},
        )

    def export_checkpoint(
        self,
        *,
        scope: str = "all",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/learning/checkpoints/export."""
        body: dict[str, Any] = {"scope": scope}
        if project_id:
            body["project_id"] = project_id
        return self._request("POST", "/v1/learning/checkpoints/export", body=body)

    def export_checkpoint_to_file(
        self,
        output_path: str | Path,
        *,
        scope: str = "all",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Export an AEAD-encrypted `.hmempkg` checkpoint from Cloud and save it to disk."""
        bundle = self.export_checkpoint(scope=scope, project_id=project_id)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(bundle, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return bundle

    def rollback_checkpoint(
        self,
        *,
        version: int | None = None,
        checkpoint_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/learning/checkpoints/rollback (guarded by Immutable Safety Boundary)."""
        body: dict[str, Any] = {}
        if version is not None:
            body["version"] = version
        if checkpoint_id:
            body["checkpoint_id"] = checkpoint_id
        if reason:
            body["reason"] = reason
        return self._request(
            "POST",
            "/v1/learning/checkpoints/rollback",
            body=body,
            safety_guarded=True,
        )

    def reset(
        self,
        *,
        confirm: bool = True,
        scope: str | None = None,
        project_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """DELETE /v1/learning/reset (guarded by Immutable Safety Boundary)."""
        body: dict[str, Any] = {"confirm": confirm}
        if scope:
            body["scope"] = scope
        if project_id:
            body["project_id"] = project_id
        if reason:
            body["reason"] = reason
        params: dict[str, Any] = {"confirm": "true" if confirm else "false"}
        if scope:
            params["scope"] = scope
        if project_id:
            params["project_id"] = project_id
        if reason:
            params["reason"] = reason
        return self._request(
            "DELETE",
            "/v1/learning/reset",
            params=params,
            body=body,
            safety_guarded=True,
        )
