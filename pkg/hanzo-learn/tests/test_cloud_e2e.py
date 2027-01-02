# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""End-to-end client-to-server qualification tests against the canonical `/v1/learning` contract."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from hanzo_learn import (
    CheckpointTamperError,
    CloudLearningClient,
    CloudLearningError,
    SafetyBoundaryViolation,
    compute_cloud_package_sha256,
    inspect_cloud_checkpoint_file,
    run_cli,
)


class _CloudLearningState:
    """In-memory server mirroring the Hanzo Cloud learning service (HIP-1476)."""

    def __init__(self) -> None:
        self.reset_all()

    def reset_all(self) -> None:
        self.policy: dict[str, Any] = {
            "org": "org-alpha",
            "consent_enabled": False,
            "feature_flags": {"rsi_alpha": False, "rsi_beta": False, "rsi_1_0": False},
            "active_scopes": [],
            "idle_budget": {
                "max_gpu_percent": 30,
                "max_idle_minutes_per_day": 60,
                "min_idle_seconds": 300,
                "require_ac_power": True,
                "zero_polling_scheduling": True,
            },
            "immutable_safety_boundary": True,
            "qualification_gates_enforced": True,
            "checkpoint_head_version": 0,
            "checkpoint_head_id": "",
            "policy_version": 0,
        }
        self.skills: list[dict[str, Any]] = []
        self.checkpoints: list[dict[str, Any]] = []
        self.snapshots: dict[int, list[dict[str, Any]]] = {}
        self.skill_seq = 0


def _start_cloud_server() -> tuple[ThreadingHTTPServer, str, _CloudLearningState]:
    state = _CloudLearningState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def _check_safety_boundary(self) -> bool:
            actor_type = (self.headers.get("X-Actor-Type") or "").lower()
            auth = (self.headers.get("Authorization") or "").lower()
            if "experimental" in actor_type or "agent" in actor_type or "exp_" in auth or "member" in auth:
                self._send(
                    403,
                    {
                        "error": "forbidden",
                        "message": "immutable_safety_boundary_violation: caller cannot mutate learning policy or safety boundaries",
                    },
                )
                return False
            return True

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/v1/learning/status":
                active_count = sum(1 for s in state.skills if s["status"] == "active")
                self._send(
                    200,
                    {
                        **state.policy,
                        "active_skills_count": active_count,
                        "checkpoint_head": {
                            "version": state.policy["checkpoint_head_version"],
                            "id": state.policy["checkpoint_head_id"],
                        },
                    },
                )
                return
            if parsed.path == "/v1/learning/skills":
                status_filter = (qs.get("status") or ["active"])[0]
                rows = [
                    s
                    for s in state.skills
                    if status_filter == "all" or s["status"] == status_filter
                ]
                self._send(200, {"data": rows})
                return
            if parsed.path == "/v1/learning/checkpoints":
                self._send(
                    200,
                    {
                        "checkpoint_head": {
                            "version": state.policy["checkpoint_head_version"],
                            "id": state.policy["checkpoint_head_id"],
                        },
                        "data": list(reversed(state.checkpoints)),
                    },
                )
                return
            self._send(404, {"error": "not found"})

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/v1/learning/policy":
                self._send(404, {"error": "not found"})
                return
            if not self._check_safety_boundary():
                return
            body = self._read_json()
            if body.get("immutable_safety_boundary") is False or body.get("qualification_gates_enforced") is False:
                self._send(
                    403,
                    {
                        "error": "forbidden",
                        "message": "immutable_safety_boundary_violation: safety boundaries cannot be disabled",
                    },
                )
                return
            if "consent_enabled" in body:
                state.policy["consent_enabled"] = bool(body["consent_enabled"])
            if "feature_flags" in body:
                state.policy["feature_flags"] = dict(body["feature_flags"])
            if "active_scopes" in body:
                state.policy["active_scopes"] = list(body["active_scopes"])
            if "idle_budget" in body:
                state.policy["idle_budget"] = dict(body["idle_budget"])
            state.policy["policy_version"] += 1
            self._send(200, state.policy)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            body = self._read_json()

            if parsed.path == "/v1/learning/skills":
                if not state.policy["consent_enabled"]:
                    self._send(403, {"message": "learning consent is disabled for this organization"})
                    return
                proof_hash = str(body.get("verification_proof_hash", ""))
                if len(proof_hash) != 64:
                    self._send(400, {"message": "verification_proof_hash must be a 64-character hex SHA-256 digest"})
                    return
                state.skill_seq += 1
                skill = {
                    "id": f"sk_{state.skill_seq}",
                    "org": state.policy["org"],
                    "scope": body["scope"],
                    "project_id": body.get("project_id", ""),
                    "name": body["name"],
                    "summary": body.get("summary", ""),
                    "verification_proof_hash": proof_hash,
                    "verifier_kind": body.get("verifier_kind", "kai_eval"),
                    "status": "active",
                    "created_at": "2026-12-20T06:00:00Z",
                    "updated_at": "2026-12-20T06:00:00Z",
                }
                state.skills.append(skill)
                self._send(201, skill)
                return

            if parsed.path == "/v1/learning/skills/invalidate":
                ids = set(body.get("skill_ids") or [])
                if body.get("skill_id"):
                    ids.add(body["skill_id"])
                reason = body.get("reason", "conflict")
                invalidated: list[dict[str, Any]] = []
                for sk in state.skills:
                    if sk["id"] in ids:
                        sk["status"] = "invalidated"
                        sk["invalidation_reason"] = reason
                        invalidated.append(sk)
                self._send(
                    200,
                    {
                        "invalidated_count": len(invalidated),
                        "reason": reason,
                        "skills": invalidated,
                    },
                )
                return

            if parsed.path == "/v1/learning/checkpoints/export":
                ver = len(state.checkpoints) + 1
                active_skills = [dict(s) for s in state.skills if s["status"] == "active"]
                state.snapshots[ver] = active_skills
                nonce_b64 = base64.b64encode(secrets.token_bytes(12)).decode("ascii")
                ciphertext_b64 = base64.b64encode(
                    json.dumps(active_skills).encode("utf-8")
                ).decode("ascii")
                manifest_sha = hashlib.sha256(
                    f"manifest-{ver}-{len(active_skills)}".encode()
                ).hexdigest()
                pkg_sha = compute_cloud_package_sha256(manifest_sha, nonce_b64, ciphertext_b64)
                bundle = {
                    "id": f"chk_{ver}",
                    "org": state.policy["org"],
                    "version": ver,
                    "parent_version": ver - 1,
                    "scope": body.get("scope", "all"),
                    "format_version": 2,
                    "aead_alg": "AES-256-GCM",
                    "kdf_alg": "HKDF-SHA256",
                    "manifest_sha256": manifest_sha,
                    "package_sha256": pkg_sha,
                    "nonce_b64": nonce_b64,
                    "ciphertext_b64": ciphertext_b64,
                    "aad": f"hmempkg/v2|org-alpha|all||{ver}",
                    "skills_count": len(active_skills),
                    "status": "active",
                    "portable": True,
                    "created_at": "2026-12-20T06:00:00Z",
                }
                state.checkpoints.append(bundle)
                state.policy["checkpoint_head_version"] = ver
                state.policy["checkpoint_head_id"] = bundle["id"]
                self._send(201, bundle)
                return

            if parsed.path == "/v1/learning/checkpoints/rollback":
                if not self._check_safety_boundary():
                    return
                target_ver = body.get("version")
                target_id = body.get("checkpoint_id")
                target = next(
                    (
                        c
                        for c in state.checkpoints
                        if (target_ver is not None and c["version"] == target_ver)
                        or (target_id and c["id"] == target_id)
                    ),
                    None,
                )
                if not target:
                    self._send(404, {"message": "checkpoint not found"})
                    return
                prev_active = sum(1 for s in state.skills if s["status"] == "active")
                restored = [dict(s) for s in state.snapshots[target["version"]]]
                state.skills = restored
                state.policy["checkpoint_head_version"] = target["version"]
                state.policy["checkpoint_head_id"] = target["id"]
                self._send(
                    200,
                    {
                        "rolled_back_to": target,
                        "checkpoint_head": {
                            "version": target["version"],
                            "id": target["id"],
                        },
                        "restored_skills": len(restored),
                        "removed_skills": max(0, prev_active - len(restored)),
                        "policy": state.policy,
                    },
                )
                return

            self._send(404, {"error": "not found"})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/v1/learning/reset":
                self._send(404, {"error": "not found"})
                return
            if not self._check_safety_boundary():
                return
            qs = parse_qs(parsed.query)
            body = self._read_json()
            confirmed = body.get("confirm") is True or (qs.get("confirm") or [""])[0].lower() == "true"
            if not confirmed:
                self._send(400, {"message": "explicit user consent confirm=true is required"})
                return
            deleted_skills = len(state.skills)
            deleted_ckpts = len(state.checkpoints)
            state.reset_all()
            self._send(
                200,
                {
                    "org": "org-alpha",
                    "scope": "all",
                    "skills_deleted": deleted_skills,
                    "checkpoints_deleted": deleted_ckpts,
                    "policy_reset": True,
                },
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", state


def test_cloud_learning_client_e2e_lifecycle_and_safety_boundary(tmp_path: Path) -> None:
    server, base_url, _ = _start_cloud_server()
    try:
        owner = CloudLearningClient(base_url, token="owner-jwt", org_id="org-alpha")
        experimental = CloudLearningClient(
            base_url,
            token="exp_model_token",
            org_id="org-alpha",
            extra_headers={"X-Actor-Type": "experimental-model"},
        )

        # 1. Default status is consent_enabled=False with safety boundaries active
        status0 = owner.get_status()
        assert status0["consent_enabled"] is False
        assert status0["immutable_safety_boundary"] is True
        assert status0["qualification_gates_enforced"] is True

        # 2. Experimental model blocked with 403 -> SafetyBoundaryViolation
        with pytest.raises(SafetyBoundaryViolation):
            experimental.update_policy(consent_enabled=True, active_scopes=["project"])

        # 3. Attempting to disable immutable safety boundary blocked with 403
        with pytest.raises(SafetyBoundaryViolation):
            owner.update_policy(immutable_safety_boundary=False)

        # 4. Owner opts in with explicit scopes
        pol = owner.update_policy(
            consent_enabled=True,
            feature_flags={"rsi_alpha": True, "rsi_beta": True, "rsi_1_0": False},
            active_scopes=["project", "semantic"],
        )
        assert pol["consent_enabled"] is True

        # 5. Register verified skill A + export AES-256-GCM .hmempkg v1
        proof_a = hashlib.sha256(b"proof-a").hexdigest()
        sk_a = owner.register_skill(
            scope="project",
            project_id="proj-1",
            name="skill-a",
            summary="Verified build recipe",
            verification_proof_hash=proof_a,
        )
        assert sk_a["id"] == "sk_1"

        pkg_v1 = tmp_path / "v1.hmempkg"
        cp1 = owner.export_checkpoint_to_file(pkg_v1)
        assert cp1["version"] == 1
        assert cp1["aead_alg"] == "AES-256-GCM"

        inspected = inspect_cloud_checkpoint_file(pkg_v1)
        assert inspected["verified_package_sha256"] is True
        assert inspected["aead_alg"] == "AES-256-GCM"
        assert inspected["skills_count"] == 1

        # Tampering with .hmempkg package_sha256 is detected immediately
        tampered = tmp_path / "tampered.hmempkg"
        raw_obj = json.loads(pkg_v1.read_text(encoding="utf-8"))
        raw_obj["ciphertext_b64"] = base64.b64encode(b"tampered").decode("ascii")
        tampered.write_text(json.dumps(raw_obj), encoding="utf-8")
        with pytest.raises(CheckpointTamperError):
            inspect_cloud_checkpoint_file(tampered)

        # 6. Register skill B, invalidate via conflict, export v2, roll back to v1
        proof_b = hashlib.sha256(b"proof-b").hexdigest()
        sk_b = owner.register_skill(
            scope="semantic",
            name="skill-b",
            verification_proof_hash=proof_b,
        )
        inv = owner.invalidate_skills(skill_id=sk_b["id"], reason="conflict")
        assert inv["invalidated_count"] == 1

        cp2 = owner.export_checkpoint()
        assert cp2["version"] == 2

        with pytest.raises(SafetyBoundaryViolation):
            experimental.rollback_checkpoint(version=1)

        rb = owner.rollback_checkpoint(version=1, reason="restore clean baseline")
        assert rb["checkpoint_head"]["version"] == 1
        assert rb["restored_skills"] == 1

        # 7. Reset requires confirm=True and safety boundary enforcement
        with pytest.raises(SafetyBoundaryViolation):
            experimental.reset(confirm=True)
        with pytest.raises(CloudLearningError) as exc_info:
            owner.reset(confirm=False)
        assert exc_info.value.status_code == 400

        res = owner.reset(confirm=True, reason="e2e cleanup")
        assert res["policy_reset"] is True
        assert owner.get_status()["consent_enabled"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_cli_remote_mode_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    server, base_url, _ = _start_cloud_server()
    try:
        pkg = tmp_path / "cli-remote.hmempkg"

        assert run_cli(["--api-base", base_url, "--token", "owner-jwt", "status", "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["consent_enabled"] is False

        assert (
            run_cli(
                [
                    "--api-base",
                    base_url,
                    "--token",
                    "owner-jwt",
                    "consent",
                    "--opt-in",
                    "--scope",
                    "project",
                    "--scope",
                    "semantic",
                    "--rsi-alpha",
                    "--json",
                ]
            )
            == 0
        )
        out = json.loads(capsys.readouterr().out)
        assert out["consent_enabled"] is True
        assert out["active_scopes"] == ["project", "semantic"]

        assert (
            run_cli(
                [
                    "--api-base",
                    base_url,
                    "--token",
                    "owner-jwt",
                    "skills",
                    "add",
                    "--scope",
                    "project",
                    "--project",
                    "core",
                    "--name",
                    "pytest-recipe",
                    "--instructions",
                    "Run uv pytest",
                    "--json",
                ]
            )
            == 0
        )
        out = json.loads(capsys.readouterr().out)
        assert out["name"] == "pytest-recipe"

        assert (
            run_cli(
                [
                    "--api-base",
                    base_url,
                    "--token",
                    "owner-jwt",
                    "export",
                    "--output",
                    str(pkg),
                    "--json",
                ]
            )
            == 0
        )
        out = json.loads(capsys.readouterr().out)
        assert out["aead_alg"] == "AES-256-GCM"

        assert run_cli(["inspect", "--package", str(pkg), "--json"]) == 0
        inspected = json.loads(capsys.readouterr().out)
        assert inspected["verified_package_sha256"] is True

        assert (
            run_cli(
                [
                    "--api-base",
                    base_url,
                    "--token",
                    "owner-jwt",
                    "rollback",
                    "--version",
                    "1",
                    "--json",
                ]
            )
            == 0
        )
        rb = json.loads(capsys.readouterr().out)
        assert rb["checkpoint_head"]["version"] == 1

        # Remote reset without --confirm must fail closed
        assert run_cli(["--api-base", base_url, "--token", "owner-jwt", "reset", "--json"]) == 1
        _ = capsys.readouterr()

        assert (
            run_cli(
                [
                    "--api-base",
                    base_url,
                    "--token",
                    "owner-jwt",
                    "reset",
                    "--confirm",
                    "--json",
                ]
            )
            == 0
        )
        reset_out = json.loads(capsys.readouterr().out)
        assert reset_out["policy_reset"] is True
    finally:
        server.shutdown()
        server.server_close()
