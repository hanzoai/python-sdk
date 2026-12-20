# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Authorized Idle-Compute Budget Manager & Hardware Qualification Probe.

Detects local acceleration capabilities:
  - Apple Silicon (`Metal` / `MLX`)
  - NVIDIA (`CUDA`)
  - AMD (`ROCm`)
  - CPU fallback

Enforces explicit user opt-in consent and configurable idle-compute ceilings via
the immutable :class:`SafetyBoundaryGuard`. Experimental models and agents are
hard-blocked from enabling consent or raising ceilings.
"""

from __future__ import annotations

import re
import platform
import subprocess
import importlib.util
from typing import Any
from dataclasses import dataclass
from collections.abc import Callable

from .store import HMEMStore
from .types import (
    ActorKind,
    TenantContext,
    HardwareBackend,
    IdleComputePolicy,
    HardwareQualification,
    utc_now_iso,
)
from .errors import BudgetAuthorizationError
from .safety import SafetyBoundaryGuard

CommandRunner = Callable[[list[str]], tuple[int, str]]
ModuleCheck = Callable[[str], bool]


def _default_command_runner(cmd: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip()
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return 127, ""


def _default_module_check(module_name: str) -> bool:
    return importlib.util.find_spec(module_name) is not None


class HardwareProbe:
    """Platform hardware qualification probe for Apple Silicon (Metal/MLX), NVIDIA (CUDA), and AMD (ROCm)."""

    def __init__(
        self,
        *,
        runner: CommandRunner = _default_command_runner,
        module_check: ModuleCheck = _default_module_check,
        sys_platform: str | None = None,
        machine: str | None = None,
    ) -> None:
        self._runner = runner
        self._module_check = module_check
        self._sys_platform = (sys_platform or platform.system()).lower()
        self._machine = (machine or platform.machine()).lower()

    def detect(self) -> HardwareQualification:
        """Probe available accelerators in priority order: Apple Silicon -> CUDA -> ROCm -> CPU."""
        # 1. Apple Silicon (Metal / MLX)
        if self._sys_platform == "darwin" and self._machine in {"arm64", "aarch64"}:
            return self._probe_apple_silicon()

        # 2. NVIDIA CUDA
        cuda = self._probe_nvidia_cuda()
        if cuda is not None:
            return cuda

        # 3. AMD ROCm
        rocm = self._probe_amd_rocm()
        if rocm is not None:
            return rocm

        # 4. CPU fallback
        return HardwareQualification(
            backend=HardwareBackend.CPU,
            device_name=f"{self._sys_platform}/{self._machine} CPU",
            accelerator_available=False,
            mlx_available=False,
            vram_gb=0.0,
            unified_memory_gb=0.0,
            qualified_for_idle_learning=False,
            details={"reason": "no_supported_gpu_accelerator_detected"},
        )

    def _probe_apple_silicon(self) -> HardwareQualification:
        rc_brand, brand = self._runner(["sysctl", "-n", "machdep.cpu.brand_string"])
        device_name = brand if rc_brand == 0 and brand else "Apple Silicon"

        rc_mem, mem_raw = self._runner(["sysctl", "-n", "hw.memsize"])
        unified_gb = 0.0
        if rc_mem == 0 and mem_raw.isdigit():
            unified_gb = round(int(mem_raw) / (1024**3), 2)

        mlx_available = self._module_check("mlx")
        qualified = unified_gb >= 16.0 or unified_gb == 0.0
        return HardwareQualification(
            backend=HardwareBackend.METAL_MLX,
            device_name=device_name,
            accelerator_available=True,
            mlx_available=mlx_available,
            vram_gb=unified_gb,
            unified_memory_gb=unified_gb,
            qualified_for_idle_learning=qualified,
            details={
                "metal": True,
                "mlx": mlx_available,
                "platform": self._sys_platform,
                "arch": self._machine,
            },
        )

    def _probe_nvidia_cuda(self) -> HardwareQualification | None:
        rc, out = self._runner(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ]
        )
        if rc != 0 or not out:
            return None
        first_line = out.splitlines()[0].strip()
        parts = [p.strip() for p in first_line.split(",")]
        device_name = parts[0] if parts else "NVIDIA CUDA GPU"
        vram_gb = 0.0
        if len(parts) >= 2:
            try:
                vram_gb = round(float(parts[1]) / 1024.0, 2)
            except ValueError:
                vram_gb = 0.0
        gpu_count = len([line for line in out.splitlines() if line.strip()])
        return HardwareQualification(
            backend=HardwareBackend.CUDA,
            device_name=device_name,
            accelerator_available=True,
            mlx_available=False,
            vram_gb=vram_gb,
            unified_memory_gb=0.0,
            qualified_for_idle_learning=vram_gb >= 8.0 or vram_gb == 0.0,
            details={
                "cuda": True,
                "gpu_count": gpu_count,
                "raw": first_line,
            },
        )

    def _probe_amd_rocm(self) -> HardwareQualification | None:
        rc, out = self._runner(["rocm-smi", "--showproductname", "--showmeminfo", "vram"])
        if rc != 0 or not out:
            rc_info, out_info = self._runner(["rocminfo"])
            if rc_info != 0 or not out_info:
                return None
            out = out_info

        name_match = re.search(
            r"(?:Card series|Card model|Marketing Name)\s*:\s*(.+)", out, re.IGNORECASE
        )
        device_name = name_match.group(1).strip() if name_match else "AMD ROCm GPU"

        vram_gb = 0.0
        mem_match = re.search(r"VRAM Total Memory \(B\)\s*:\s*(\d+)", out, re.IGNORECASE)
        if mem_match:
            vram_gb = round(int(mem_match.group(1)) / (1024**3), 2)

        return HardwareQualification(
            backend=HardwareBackend.ROCM,
            device_name=device_name,
            accelerator_available=True,
            mlx_available=False,
            vram_gb=vram_gb,
            unified_memory_gb=0.0,
            qualified_for_idle_learning=vram_gb >= 8.0 or vram_gb == 0.0,
            details={"rocm": True},
        )


@dataclass(frozen=True, slots=True)
class BudgetAuthorization:
    """Decision from IdleComputeBudgetManager on whether a background job may run."""

    authorized: bool
    reasons: tuple[str, ...]
    policy: IdleComputePolicy
    hardware: HardwareQualification

    def to_dict(self) -> dict[str, Any]:
        return {
            "authorized": self.authorized,
            "reasons": list(self.reasons),
            "policy": self.policy.to_dict(),
            "hardware": self.hardware.to_dict(),
        }


class IdleComputeBudgetManager:
    """Manages explicit opt-in consent, idle-compute ceilings, and job authorization."""

    def __init__(
        self,
        store: HMEMStore,
        *,
        probe: HardwareProbe | None = None,
    ) -> None:
        self._store = store
        self._guard: SafetyBoundaryGuard = store.safety_guard
        self._probe = probe or HardwareProbe()

    def probe_hardware(self) -> HardwareQualification:
        return self._probe.detect()

    def get_policy(self, tenant: TenantContext) -> IdleComputePolicy:
        return self._store.get_budget_policy(tenant)

    def configure_policy(
        self,
        tenant: TenantContext,
        policy: IdleComputePolicy,
        *,
        actor: ActorKind = ActorKind.USER,
    ) -> IdleComputePolicy:
        """Persist idle-compute policy; MODEL/AGENT actors are hard-blocked by SafetyBoundaryGuard."""
        return self._store.save_budget_policy(tenant, policy, actor=actor)

    def grant_consent(
        self,
        tenant: TenantContext,
        *,
        granted_by: str,
        max_cpu_percent: float = 35.0,
        max_gpu_percent: float = 50.0,
        max_minutes_per_day: int = 60,
        min_user_idle_seconds: int = 300,
        require_ac_power: bool = True,
        actor: ActorKind = ActorKind.USER,
    ) -> IdleComputePolicy:
        """Explicitly opt in to idle-compute continuous learning under bounded ceilings."""
        policy = IdleComputePolicy(
            opt_in_consent=True,
            consent_granted_by=granted_by,
            consent_granted_at=utc_now_iso(),
            max_cpu_percent=max_cpu_percent,
            max_gpu_percent=max_gpu_percent,
            max_minutes_per_day=max_minutes_per_day,
            min_user_idle_seconds=min_user_idle_seconds,
            require_ac_power=require_ac_power,
        )
        return self.configure_policy(tenant, policy, actor=actor)

    def revoke_consent(
        self,
        tenant: TenantContext,
        *,
        actor: ActorKind = ActorKind.USER,
    ) -> IdleComputePolicy:
        """Revoke idle-compute opt-in consent immediately."""
        current = self.get_policy(tenant)
        revoked = IdleComputePolicy(
            opt_in_consent=False,
            consent_granted_by=None,
            consent_granted_at=None,
            max_cpu_percent=current.max_cpu_percent,
            max_gpu_percent=current.max_gpu_percent,
            max_minutes_per_day=current.max_minutes_per_day,
            min_user_idle_seconds=current.min_user_idle_seconds,
            require_ac_power=current.require_ac_power,
        )
        return self.configure_policy(tenant, revoked, actor=actor)

    def authorize_job(
        self,
        tenant: TenantContext,
        *,
        requested_cpu_percent: float,
        requested_gpu_percent: float,
        estimated_minutes: int,
        user_idle_seconds: int,
        on_ac_power: bool,
        used_minutes_today: int = 0,
        require_accelerator: bool = True,
        qualification: HardwareQualification | None = None,
        raise_on_deny: bool = False,
    ) -> BudgetAuthorization:
        """Evaluate whether a background learning job is authorized under consent & ceilings."""
        self._guard.verify_integrity()
        policy = self.get_policy(tenant)
        hw = qualification if qualification is not None else self._probe.detect()
        reasons: list[str] = []

        if not policy.opt_in_consent or not policy.consent_granted_by:
            reasons.append("explicit_user_opt_in_consent_required")
        if requested_cpu_percent > policy.max_cpu_percent:
            reasons.append(
                f"cpu_ceiling_exceeded:{requested_cpu_percent:.1f}>{policy.max_cpu_percent:.1f}"
            )
        if requested_gpu_percent > policy.max_gpu_percent:
            reasons.append(
                f"gpu_ceiling_exceeded:{requested_gpu_percent:.1f}>{policy.max_gpu_percent:.1f}"
            )
        if used_minutes_today + estimated_minutes > policy.max_minutes_per_day:
            reasons.append(
                f"daily_minutes_exceeded:{used_minutes_today + estimated_minutes}>{policy.max_minutes_per_day}"
            )
        if user_idle_seconds < policy.min_user_idle_seconds:
            reasons.append(
                f"user_not_idle:{user_idle_seconds}<{policy.min_user_idle_seconds}"
            )
        if policy.require_ac_power and not on_ac_power:
            reasons.append("ac_power_required")
        if require_accelerator and not hw.qualified_for_idle_learning:
            reasons.append(f"hardware_not_qualified:{hw.backend.value}")

        authorized = len(reasons) == 0
        decision = BudgetAuthorization(
            authorized=authorized,
            reasons=tuple(reasons),
            policy=policy,
            hardware=hw,
        )
        if raise_on_deny and not authorized:
            raise BudgetAuthorizationError(
                f"Idle-compute job denied: {', '.join(reasons)}"
            )
        return decision
