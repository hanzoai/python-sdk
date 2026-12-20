# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Tests for Authorized Idle-Compute Budget & Hardware Qualification Probe."""

from __future__ import annotations

import pytest
from hanzo_learn import (
    ActorKind,
    HMEMStore,
    HardwareProbe,
    TenantContext,
    HardwareBackend,
    SafetyBoundaryViolation,
    BudgetAuthorizationError,
    IdleComputeBudgetManager,
)


def test_hardware_probe_apple_silicon_metal_mlx() -> None:
    def runner(cmd: list[str]) -> tuple[int, str]:
        if cmd == ["sysctl", "-n", "machdep.cpu.brand_string"]:
            return 0, "Apple M4 Max"
        if cmd == ["sysctl", "-n", "hw.memsize"]:
            return 0, str(64 * 1024**3)
        return 1, ""

    probe = HardwareProbe(
        runner=runner,
        module_check=lambda name: name == "mlx",
        sys_platform="Darwin",
        machine="arm64",
    )
    qual = probe.detect()
    assert qual.backend is HardwareBackend.METAL_MLX
    assert qual.device_name == "Apple M4 Max"
    assert qual.accelerator_available is True
    assert qual.mlx_available is True
    assert qual.unified_memory_gb == 64.0
    assert qual.qualified_for_idle_learning is True


def test_hardware_probe_nvidia_cuda() -> None:
    def runner(cmd: list[str]) -> tuple[int, str]:
        if cmd[0] == "nvidia-smi":
            return 0, "NVIDIA H100 80GB HBM3, 81559"
        return 127, ""

    probe = HardwareProbe(runner=runner, sys_platform="Linux", machine="x86_64")
    qual = probe.detect()
    assert qual.backend is HardwareBackend.CUDA
    assert "H100" in qual.device_name
    assert qual.accelerator_available is True
    assert qual.vram_gb >= 79.0
    assert qual.qualified_for_idle_learning is True


def test_hardware_probe_amd_rocm() -> None:
    def runner(cmd: list[str]) -> tuple[int, str]:
        if cmd[0] == "rocm-smi":
            return (
                0,
                "GPU[0] : Card series: AMD Instinct MI300X\n"
                f"GPU[0] : VRAM Total Memory (B): {192 * 1024**3}\n",
            )
        return 127, ""

    probe = HardwareProbe(runner=runner, sys_platform="Linux", machine="x86_64")
    qual = probe.detect()
    assert qual.backend is HardwareBackend.ROCM
    assert "MI300X" in qual.device_name
    assert qual.accelerator_available is True
    assert qual.vram_gb == 192.0
    assert qual.qualified_for_idle_learning is True


def test_hardware_probe_cpu_fallback() -> None:
    probe = HardwareProbe(
        runner=lambda _: (127, ""),
        sys_platform="Linux",
        machine="x86_64",
    )
    qual = probe.detect()
    assert qual.backend is HardwareBackend.CPU
    assert qual.accelerator_available is False
    assert qual.qualified_for_idle_learning is False


def test_idle_compute_consent_and_ceilings() -> None:
    tenant = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    apple_probe = HardwareProbe(
        runner=lambda cmd: (
            (0, "Apple M3 Max")
            if "brand_string" in cmd
            else (0, str(48 * 1024**3))
        ),
        module_check=lambda name: name == "mlx",
        sys_platform="Darwin",
        machine="arm64",
    )

    with HMEMStore(":memory:") as store:
        mgr = IdleComputeBudgetManager(store, probe=apple_probe)

        # 1. Default policy has opt_in_consent=False -> denied fail-closed
        denied = mgr.authorize_job(
            tenant,
            requested_cpu_percent=20.0,
            requested_gpu_percent=30.0,
            estimated_minutes=15,
            user_idle_seconds=600,
            on_ac_power=True,
        )
        assert denied.authorized is False
        assert "explicit_user_opt_in_consent_required" in denied.reasons

        with pytest.raises(BudgetAuthorizationError):
            mgr.authorize_job(
                tenant,
                requested_cpu_percent=20.0,
                requested_gpu_percent=30.0,
                estimated_minutes=15,
                user_idle_seconds=600,
                on_ac_power=True,
                raise_on_deny=True,
            )

        # 2. Models/agents cannot grant consent
        with pytest.raises(SafetyBoundaryViolation):
            mgr.grant_consent(tenant, granted_by="model", actor=ActorKind.MODEL)

        # 3. User grants explicit opt-in consent with ceilings
        mgr.grant_consent(
            tenant,
            granted_by="alice",
            max_cpu_percent=40.0,
            max_gpu_percent=50.0,
            max_minutes_per_day=60,
            min_user_idle_seconds=300,
            require_ac_power=True,
            actor=ActorKind.USER,
        )

        # Job within ceilings -> authorized
        ok = mgr.authorize_job(
            tenant,
            requested_cpu_percent=30.0,
            requested_gpu_percent=45.0,
            estimated_minutes=20,
            user_idle_seconds=400,
            on_ac_power=True,
            used_minutes_today=10,
        )
        assert ok.authorized is True
        assert ok.reasons == ()

        # Job exceeding GPU ceiling or battery power -> denied
        over_cap = mgr.authorize_job(
            tenant,
            requested_cpu_percent=30.0,
            requested_gpu_percent=70.0,
            estimated_minutes=20,
            user_idle_seconds=120,
            on_ac_power=False,
            used_minutes_today=50,
        )
        assert over_cap.authorized is False
        assert any("gpu_ceiling_exceeded" in r for r in over_cap.reasons)
        assert any("daily_minutes_exceeded" in r for r in over_cap.reasons)
        assert any("user_not_idle" in r for r in over_cap.reasons)
        assert "ac_power_required" in over_cap.reasons

        # 4. Revoking consent blocks immediately
        mgr.revoke_consent(tenant, actor=ActorKind.USER)
        revoked = mgr.authorize_job(
            tenant,
            requested_cpu_percent=10.0,
            requested_gpu_percent=10.0,
            estimated_minutes=5,
            user_idle_seconds=900,
            on_ac_power=True,
        )
        assert revoked.authorized is False
        assert "explicit_user_opt_in_consent_required" in revoked.reasons
