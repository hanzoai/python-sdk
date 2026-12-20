# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""CLI interface for RSI Alpha Continuous Learning (`hanzo-learn` / `hanzo learn`).

Subcommands:
  status   Show store health, scope counts, latest version, safety digest, and RSI Alpha flag
  skills   List, add (proof-verified), or lifecycle-sweep skills
  inspect  Inspect live store version history or a `.hmempkg` checkpoint package
  export   Export tenant learning state to an authenticated encrypted `.hmempkg`
  import   Verify and import a `.hmempkg` archive into the matching tenant
  rollback One-click rollback to any prior version ID or `--steps N`
  reset    Reset tenant learning state (all or single scope) with pre-reset snapshot safety
  budget   Inspect/configure idle-compute opt-in consent, ceilings, and hardware probe
"""

from __future__ import annotations

import os
import sys
import json
import argparse
from typing import Any
from pathlib import Path
from collections.abc import Sequence

from .kai import KaiGovernanceEngine
from .store import HMEMStore
from .types import (
    ActorKind,
    MemoryScope,
    FeatureFlags,
    MemoryStatus,
    TenantContext,
    ExecutionProof,
    IdleComputePolicy,
    utc_now_iso,
)
from .errors import LearningError
from .hardware import HardwareProbe, IdleComputeBudgetManager
from .checkpoint import export_checkpoint, import_checkpoint, inspect_checkpoint


def _default_db_path() -> str:
    env_db = os.environ.get("HANZO_LEARN_DB")
    if env_db:
        return env_db
    return str(Path.home() / ".hanzo" / "learn" / "hmem2.sqlite3")


def _resolve_tenant(args: argparse.Namespace) -> TenantContext:
    org_id = args.org or os.environ.get("HANZO_ORG_ID") or "default-org"
    user_id = args.user or os.environ.get("HANZO_USER_ID") or os.environ.get("USER") or "default-user"
    project_id = args.project or os.environ.get("HANZO_PROJECT_ID") or Path.cwd().name or "default-project"
    return TenantContext(org_id=org_id, user_id=user_id, project_id=project_id)


def _resolve_passphrase(args: argparse.Namespace, *, required: bool) -> str | None:
    if getattr(args, "passphrase", None):
        return str(args.passphrase)
    key_env = getattr(args, "key_env", None) or "HANZO_LEARN_KEY"
    env_val = os.environ.get(key_env)
    if env_val:
        return env_val
    if required:
        raise LearningError(
            f"Checkpoint passphrase required: pass --passphrase or set {key_env}."
        )
    return None


def _parse_kv_pairs(pairs: Sequence[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in pairs or ():
        if "=" not in raw:
            raise LearningError(f"Expected KEY=VALUE format, got: {raw!r}")
        k, v = raw.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _add_common_flags(parser: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    default = argparse.SUPPRESS if suppress_defaults else None
    parser.add_argument("--db", default=default, help="Path to HMEM 2.0 SQLite database")
    parser.add_argument("--org", default=default, help="Tenant org_id")
    parser.add_argument("--user", default=default, help="Tenant user_id")
    parser.add_argument("--project", default=default, help="Tenant project_id")
    if suppress_defaults:
        parser.add_argument(
            "--json",
            dest="json_output",
            action="store_true",
            default=argparse.SUPPRESS,
            help="Emit machine-readable JSON",
        )
    else:
        parser.add_argument(
            "--json",
            dest="json_output",
            action="store_true",
            default=False,
            help="Emit machine-readable JSON",
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hanzo learn",
        description="RSI Alpha Continuous Learning Core (HMEM 2.0, Kai Governance, .hmempkg)",
    )
    _add_common_flags(parser, suppress_defaults=False)

    sub = parser.add_subparsers(dest="command", required=True)

    # status
    p_status = sub.add_parser("status", help="Show HMEM 2.0 store health & governance status")
    _add_common_flags(p_status, suppress_defaults=True)

    # skills
    p_skills = sub.add_parser("skills", help="List, add (proof-verified), or sweep skills")
    _add_common_flags(p_skills, suppress_defaults=True)
    p_skills.add_argument(
        "action",
        nargs="?",
        default="list",
        choices=("list", "add", "sweep"),
        help="Skill action (default: list)",
    )
    p_skills.add_argument("--scope", choices=[s.value for s in MemoryScope], default=None)
    p_skills.add_argument("--status", choices=[s.value for s in MemoryStatus], default=None)
    p_skills.add_argument("--name", default=None, help="Skill name (for `skills add`)")
    p_skills.add_argument("--key", default=None, help="Semantic skill key (for `skills add`)")
    p_skills.add_argument("--instructions", default=None, help="Skill instructions (for `skills add`)")
    p_skills.add_argument("--confidence", type=float, default=0.90, help="Verified confidence [0.7, 1.0]")
    p_skills.add_argument("--proof-command", default="pytest", help="Verified command for ExecutionProof")
    p_skills.add_argument("--proof-output", default="passed", help="Verified output text for ExecutionProof")
    p_skills.add_argument("--proof-exit-code", type=int, default=0, help="Exit code (must be 0)")
    p_skills.add_argument("--verifier-id", default="cli-verifier", help="Verifier identifier")
    p_skills.add_argument("--api-version", default="1.0", help="API version compatibility tag")
    p_skills.add_argument("--dep", action="append", default=[], help="Dependency pin KEY=VERSION (repeatable)")
    p_skills.add_argument("--ttl-seconds", type=int, default=None, help="Optional TTL expiration in seconds")

    # inspect
    p_inspect = sub.add_parser("inspect", help="Inspect live store versions or a .hmempkg archive")
    _add_common_flags(p_inspect, suppress_defaults=True)
    p_inspect.add_argument("--package", "-p", default=None, help="Path to .hmempkg file to inspect")
    p_inspect.add_argument("--passphrase", default=None, help="Passphrase to verify & decrypt archive")
    p_inspect.add_argument("--key-env", default="HANZO_LEARN_KEY", help="Env var holding passphrase")
    p_inspect.add_argument("--versions", action="store_true", help="Include full version history")

    # export
    p_export = sub.add_parser("export", help="Export tenant state to an encrypted .hmempkg archive")
    _add_common_flags(p_export, suppress_defaults=True)
    p_export.add_argument("--output", "-o", required=True, help="Output .hmempkg path")
    p_export.add_argument("--passphrase", default=None, help="Encryption passphrase")
    p_export.add_argument("--key-env", default="HANZO_LEARN_KEY", help="Env var holding passphrase")
    p_export.add_argument(
        "--cipher",
        default="auto",
        choices=("auto", "AES-256-GCM", "HKDF-CTR-HMAC-SHA256"),
        help="Authenticated cipher suite",
    )

    # import
    p_import = sub.add_parser("import", help="Verify and import an encrypted .hmempkg archive")
    _add_common_flags(p_import, suppress_defaults=True)
    p_import.add_argument("--package", "-p", required=True, help="Input .hmempkg path")
    p_import.add_argument("--passphrase", default=None, help="Decryption passphrase")
    p_import.add_argument("--key-env", default="HANZO_LEARN_KEY", help="Env var holding passphrase")
    p_import.add_argument(
        "--merge",
        action="store_true",
        help="Merge imported records into current tenant state instead of replacing",
    )

    # rollback
    p_rollback = sub.add_parser("rollback", help="One-click rollback to a prior version")
    _add_common_flags(p_rollback, suppress_defaults=True)
    p_rollback.add_argument("--version", dest="version_id", default=None, help="Target version ID")
    p_rollback.add_argument("--steps", type=int, default=None, help="Number of versions to roll back")

    # reset
    p_reset = sub.add_parser("reset", help="Reset tenant memories/skills (records audit snapshot)")
    _add_common_flags(p_reset, suppress_defaults=True)
    p_reset.add_argument("--scope", choices=[s.value for s in MemoryScope], default=None)

    # budget
    p_budget = sub.add_parser(
        "budget",
        help="Inspect/configure authorized idle-compute budget & run hardware qualification probe",
    )
    _add_common_flags(p_budget, suppress_defaults=True)
    p_budget.add_argument("--probe", action="store_true", help="Run hardware qualification probe")
    p_budget.add_argument("--opt-in", action="store_true", help="Grant explicit user opt-in consent")
    p_budget.add_argument("--opt-out", action="store_true", help="Revoke idle-compute consent")
    p_budget.add_argument("--max-cpu", type=float, default=None, help="Idle CPU ceiling (%%)")
    p_budget.add_argument("--max-gpu", type=float, default=None, help="Idle GPU ceiling (%%)")
    p_budget.add_argument("--max-minutes", type=int, default=None, help="Daily idle minutes cap")
    p_budget.add_argument("--min-idle-seconds", type=int, default=None, help="Min idle threshold (s)")
    p_budget.add_argument("--allow-battery", action="store_true", help="Allow running on battery power")

    return parser


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    for key, value in payload.items():
        if isinstance(value, (dict, list)):
            print(f"{key}: {json.dumps(value, sort_keys=True)}")
        else:
            print(f"{key}: {value}")


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    probe: HardwareProbe | None = None,
) -> int:
    """Execute the `hanzo learn` CLI and return a POSIX exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    db_path = args.db or _default_db_path()
    as_json = bool(getattr(args, "json_output", False))

    try:
        tenant = _resolve_tenant(args)
        with HMEMStore(db_path) as store:
            kai = KaiGovernanceEngine(store)

            if args.command == "status":
                report = store.status(tenant)
                report["feature_flags"] = {"rsi_alpha": FeatureFlags.from_env().rsi_alpha}
                _emit(report, as_json=as_json)
                return 0

            if args.command == "skills":
                if args.action == "list":
                    scope = MemoryScope(args.scope) if args.scope else None
                    status = MemoryStatus(args.status) if args.status else None
                    skills = store.list_skills(tenant, scope=scope, status=status)
                    _emit(
                        {
                            "tenant": tenant.to_dict(),
                            "count": len(skills),
                            "skills": [s.to_dict() for s in skills],
                        },
                        as_json=as_json,
                    )
                    return 0

                if args.action == "add":
                    if not args.name or not args.key or not args.instructions:
                        raise LearningError(
                            "`skills add` requires --name, --key, and --instructions."
                        )
                    scope = MemoryScope(args.scope or MemoryScope.PROJECT.value)
                    proof = ExecutionProof.create(
                        command=args.proof_command,
                        artifact_content=args.instructions,
                        exit_code=args.proof_exit_code,
                        output=args.proof_output,
                        verifier_id=args.verifier_id,
                    )
                    result = kai.acquire_skill(
                        tenant,
                        name=args.name,
                        key=args.key,
                        scope=scope,
                        instructions=args.instructions,
                        confidence=args.confidence,
                        proof=proof,
                        api_version=args.api_version,
                        dependencies=_parse_kv_pairs(args.dep),
                        ttl_seconds=args.ttl_seconds,
                        actor=ActorKind.USER,
                    )
                    _emit(
                        {
                            "promoted": result.promoted,
                            "reason": result.reason,
                            "version_id": result.version_id,
                            "quarantined_ids": list(result.quarantined_ids),
                            "skill": result.record.to_dict(),
                        },
                        as_json=as_json,
                    )
                    return 0

                if args.action == "sweep":
                    deps = _parse_kv_pairs(args.dep)
                    sweep = kai.sweep_lifecycle(
                        tenant,
                        current_api_version=args.api_version,
                        current_dependencies=deps or None,
                        actor=ActorKind.USER,
                    )
                    _emit(
                        {
                            "expired_memory_ids": list(sweep.expired_memory_ids),
                            "expired_skill_ids": list(sweep.expired_skill_ids),
                            "invalidated_memory_ids": list(sweep.invalidated_memory_ids),
                            "invalidated_skill_ids": list(sweep.invalidated_skill_ids),
                            "version_id": sweep.version_id,
                        },
                        as_json=as_json,
                    )
                    return 0

            if args.command == "inspect":
                if args.package:
                    passphrase = _resolve_passphrase(args, required=False)
                    inspection = inspect_checkpoint(
                        args.package, passphrase=passphrase, tenant=tenant
                    )
                    _emit(inspection.to_dict(), as_json=as_json)
                    return 0
                status_payload = store.status(tenant)
                status_payload["versions"] = [v.to_dict() for v in store.list_versions(tenant)]
                _emit(status_payload, as_json=as_json)
                return 0

            if args.command == "export":
                passphrase = _resolve_passphrase(args, required=True)
                assert passphrase is not None
                exported = export_checkpoint(
                    store,
                    tenant,
                    args.output,
                    passphrase,
                    cipher_backend=args.cipher,
                )
                _emit(exported.to_dict(), as_json=as_json)
                return 0

            if args.command == "import":
                passphrase = _resolve_passphrase(args, required=True)
                assert passphrase is not None
                ver = import_checkpoint(
                    store,
                    tenant,
                    args.package,
                    passphrase,
                    replace=not args.merge,
                    actor=ActorKind.USER,
                )
                _emit({"imported": True, "version": ver.to_dict()}, as_json=as_json)
                return 0

            if args.command == "rollback":
                ver = store.rollback(
                    tenant,
                    version_id=args.version_id,
                    steps=args.steps,
                    actor=ActorKind.USER.value,
                )
                _emit({"rolled_back": True, "version": ver.to_dict()}, as_json=as_json)
                return 0

            if args.command == "reset":
                scope = MemoryScope(args.scope) if args.scope else None
                ver = store.reset(tenant, scope=scope, actor=ActorKind.USER.value)
                _emit(
                    {
                        "reset": True,
                        "scope": scope.value if scope else "all",
                        "version": ver.to_dict(),
                    },
                    as_json=as_json,
                )
                return 0

            if args.command == "budget":
                if args.opt_in and args.opt_out:
                    raise LearningError("Cannot pass both --opt-in and --opt-out.")
                mgr = IdleComputeBudgetManager(store, probe=probe)
                current = mgr.get_policy(tenant)
                mutating = any(
                    [
                        args.opt_in,
                        args.opt_out,
                        args.max_cpu is not None,
                        args.max_gpu is not None,
                        args.max_minutes is not None,
                        args.min_idle_seconds is not None,
                        args.allow_battery,
                    ]
                )
                if mutating:
                    opt_in = (
                        True
                        if args.opt_in
                        else (False if args.opt_out else current.opt_in_consent)
                    )
                    updated = IdleComputePolicy(
                        opt_in_consent=opt_in,
                        consent_granted_by=(
                            tenant.user_id if opt_in else None
                        ),
                        consent_granted_at=(
                            utc_now_iso() if opt_in else None
                        ),
                        max_cpu_percent=(
                            args.max_cpu
                            if args.max_cpu is not None
                            else current.max_cpu_percent
                        ),
                        max_gpu_percent=(
                            args.max_gpu
                            if args.max_gpu is not None
                            else current.max_gpu_percent
                        ),
                        max_minutes_per_day=(
                            args.max_minutes
                            if args.max_minutes is not None
                            else current.max_minutes_per_day
                        ),
                        min_user_idle_seconds=(
                            args.min_idle_seconds
                            if args.min_idle_seconds is not None
                            else current.min_user_idle_seconds
                        ),
                        require_ac_power=(
                            False if args.allow_battery else current.require_ac_power
                        ),
                    )
                    current = mgr.configure_policy(tenant, updated, actor=ActorKind.USER)

                payload: dict[str, Any] = {
                    "tenant": tenant.to_dict(),
                    "policy": current.to_dict(),
                    "safety_limits": dict(store.safety_guard.policy),
                }
                if args.probe or not mutating:
                    payload["hardware"] = mgr.probe_hardware().to_dict()
                _emit(payload, as_json=as_json)
                return 0

    except LearningError as exc:
        err_payload = {"error": type(exc).__name__, "message": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2), file=sys.stderr)
        else:
            print(f"error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1

    return 0


def main() -> None:
    raise SystemExit(run_cli())


if __name__ == "__main__":
    main()
