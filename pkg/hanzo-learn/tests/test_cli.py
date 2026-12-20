# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""End-to-end CLI tests for `hanzo learn status|skills|inspect|export|import|rollback|reset|budget`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hanzo_learn import HardwareProbe, run_cli


def _run_json(
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    *,
    probe: HardwareProbe | None = None,
) -> tuple[int, dict[str, object]]:
    code = run_cli(args + ["--json"], probe=probe)
    captured = capsys.readouterr()
    stream = captured.out if code == 0 else captured.err
    return code, json.loads(stream)


def test_cli_full_lifecycle(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = str(tmp_path / "hmem2.sqlite3")
    pkg = str(tmp_path / "alice.hmempkg")
    base = ["--db", db, "--org", "acme", "--user", "alice", "--project", "core"]

    # 1. status on fresh DB
    code, status = _run_json(capsys, base + ["status"])
    assert code == 0
    assert status["memory_total"] == 0
    assert status["skill_total"] == 0

    # 2. skills add (proof-verified)
    code, added = _run_json(
        capsys,
        base
        + [
            "skills",
            "add",
            "--name",
            "Ruff Lint",
            "--key",
            "lint-fix",
            "--scope",
            "project",
            "--instructions",
            "Run ruff check --fix before pytest",
            "--confidence",
            "0.93",
            "--api-version",
            "1.0",
            "--dep",
            "ruff=0.9",
        ],
    )
    assert code == 0
    assert added["promoted"] is True
    v1_id = str(added["version_id"])

    # 3. skills list
    code, listed = _run_json(capsys, base + ["skills", "list"])
    assert code == 0
    assert listed["count"] == 1

    # 4. export encrypted .hmempkg
    code, exported = _run_json(
        capsys,
        base + ["export", "--output", pkg, "--passphrase", "cli-secret-key"],
    )
    assert code == 0
    assert exported["skill_count"] == 1
    assert Path(pkg).is_file()

    # 5. inspect .hmempkg (verified decrypt)
    code, inspected = _run_json(
        capsys,
        base + ["inspect", "--package", pkg, "--passphrase", "cli-secret-key"],
    )
    assert code == 0
    assert inspected["verified_decrypt"] is True

    # 6. cross-tenant inspect fails closed
    bob_base = ["--db", db, "--org", "acme", "--user", "bob", "--project", "core"]
    code, err = _run_json(
        capsys,
        bob_base + ["inspect", "--package", pkg, "--passphrase", "cli-secret-key"],
    )
    assert code == 1
    assert err["error"] == "CheckpointTenantError"

    # 7. reset wipes alice's store
    code, reset_out = _run_json(capsys, base + ["reset"])
    assert code == 0
    assert reset_out["reset"] is True

    code, after_reset = _run_json(capsys, base + ["skills", "list"])
    assert code == 0
    assert after_reset["count"] == 0

    # 8. one-click rollback restores v1
    code, rb_out = _run_json(capsys, base + ["rollback", "--version", v1_id])
    assert code == 0
    assert rb_out["rolled_back"] is True

    code, after_rb = _run_json(capsys, base + ["skills", "list"])
    assert code == 0
    assert after_rb["count"] == 1

    # 9. reset again and restore via import
    code, _ = _run_json(capsys, base + ["reset"])
    assert code == 0
    code, imp_out = _run_json(
        capsys,
        base + ["import", "--package", pkg, "--passphrase", "cli-secret-key"],
    )
    assert code == 0
    assert imp_out["imported"] is True

    code, after_imp = _run_json(capsys, base + ["skills", "list"])
    assert code == 0
    assert after_imp["count"] == 1

    # 10. skills sweep invalidates on dependency bump
    code, sweep_out = _run_json(
        capsys,
        base + ["skills", "sweep", "--api-version", "1.0", "--dep", "ruff=1.0"],
    )
    assert code == 0
    assert len(sweep_out["invalidated_skill_ids"]) == 1  # type: ignore[arg-type]

    # 11. budget configure + hardware probe
    mock_probe = HardwareProbe(
        runner=lambda cmd: (
            (0, "Apple M4 Pro") if "brand_string" in cmd else (0, str(48 * 1024**3))
        ),
        module_check=lambda name: name == "mlx",
        sys_platform="Darwin",
        machine="arm64",
    )
    code, budget_out = _run_json(
        capsys,
        base
        + [
            "budget",
            "--opt-in",
            "--max-cpu",
            "40",
            "--max-gpu",
            "55",
            "--max-minutes",
            "90",
            "--probe",
        ],
        probe=mock_probe,
    )
    assert code == 0
    assert budget_out["policy"]["opt_in_consent"] is True  # type: ignore[index]
    assert budget_out["hardware"]["backend"] == "metal_mlx"  # type: ignore[index]
