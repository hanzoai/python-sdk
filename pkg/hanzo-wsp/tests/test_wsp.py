"""Comprehensive CPU-only unit tests for all 12 WSP primitives, Weight Oracle (17 probes),
inspect_delta_patch, AtomicRollbackStore, MCP schemas, and CLI."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

import pytest
import hanzo_wsp
from hanzo_wsp.cli import main as cli_main
from hanzo_wsp.wsp import (
    OXFORD_STATIC_PROBES,
    AtomicRollbackStore,
    apply_rope,
    mcp_tool_schemas,
    gdn_timescale_tune,
    block_2_4_obs_prune,
    inspect_delta_patch,
    residual_rank1_edit,
    dominant_layer_prefix,
    rope_positional_kernel,
    linearized_swiglu_steer,
    analytical_scale_migrate,
    nullspace_projected_edit,
    contrast_residual_profile,
    dead_neuron_certify_prune,
    weight_oracle_diagnostics,
    moe_expert_attribute_and_shard,
)
from hanzo_wsp._linalg import matmul, matvec, vec_norm, transpose, sub_matrices, frobenius_norm


def _rand_matrix(rows: int, cols: int, seed: int, scale: float = 0.25) -> list[list[float]]:
    rng = random.Random(seed)
    return [[rng.gauss(0.0, scale) for _ in range(cols)] for _ in range(rows)]


def test_1_dominant_layer_prefix():
    scores = [0.05, 0.10, 0.45, 0.30, 0.05, 0.03, 0.02]
    res = dominant_layer_prefix(scores, top_k=2, energy_threshold=0.80)
    assert res.total_layers == 7
    assert res.dominant_layers == [2, 3]
    assert res.recommended_window == (2, 3)
    assert res.prefix_end_layer == 3
    assert math.isclose(res.cumulative_energy[-1], 1.0, rel_tol=1e-9)
    assert 0.0 < res.concentration_hhi <= 1.0

    mapped = dominant_layer_prefix({10: 0.1, 12: 0.8, 14: 0.1}, top_k=1)
    assert mapped.dominant_layers == [12]
    assert mapped.recommended_window == (12, 12)


def test_2_contrast_residual_profile():
    pos = {
        0: [[0.1, 0.0, 0.0, 0.0], [0.15, 0.02, 0.0, 0.0]],
        1: [[3.0, 0.1, 0.0, 0.0], [3.2, -0.1, 0.05, 0.0], [2.9, 0.0, -0.05, 0.0]],
    }
    neg = {
        0: [[0.0, 0.0, 0.0, 0.0], [0.05, -0.02, 0.0, 0.0]],
        1: [[-3.0, 0.0, 0.0, 0.0], [-2.8, 0.05, 0.0, 0.0], [-3.1, -0.05, 0.0, 0.0]],
    }
    prof = contrast_residual_profile(pos, neg, normalize=True, top_k=2)
    assert prof.peak_layer == 1
    assert prof.ranked_layers[0] == 1
    layer1 = next(s for s in prof.layers if s.layer == 1)
    assert math.isclose(vec_norm(layer1.direction), 1.0, rel_tol=1e-9)
    assert layer1.direction[0] > 0.99
    assert layer1.fisher_separability > 100.0
    assert layer1.cosine_consistency > 0.99


def test_3_residual_rank1_edit():
    w = _rand_matrix(6, 8, seed=11)
    u = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    v = [0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    unclipped = residual_rank1_edit(w, u, v, alpha=0.01, max_rel_norm=0.5)
    assert not unclipped.clipped
    assert math.isclose(unclipped.frobenius_delta, 0.01, rel_tol=1e-9)
    assert math.isclose(unclipped.edited_weight[0][1] - w[0][1], 0.01, rel_tol=1e-12)
    assert len(unclipped.patch_sha256) == 64

    clipped = residual_rank1_edit(w, u, v, alpha=100.0, max_rel_norm=0.05)
    assert clipped.clipped
    assert clipped.relative_norm_change <= 0.05 + 1e-12


def test_4_linearized_swiglu_steer():
    wg = _rand_matrix(8, 4, seed=21, scale=0.6)
    wu = _rand_matrix(8, 4, seed=22, scale=0.6)
    wd = _rand_matrix(4, 8, seed=23, scale=0.4)
    x = [0.8, -0.4, 1.1, 0.3]
    target = [0.05, -0.03, 0.04, -0.02]

    res = linearized_swiglu_steer(wg, wu, wd, x, target, step_size=1.0, damping=1e-8, max_rel_norm=0.5)
    assert not res.clipped
    assert res.residual_error < 1e-5
    for a, t in zip(res.achieved_delta, target, strict=True):
        assert math.isclose(a, t, abs_tol=1e-5)
    assert 0.0 <= res.gate_active_fraction <= 1.0


def test_5_nullspace_projected_edit_neural_edit_zero_leak():
    w = _rand_matrix(8, 12, seed=31)
    raw_delta = _rand_matrix(8, 12, seed=32, scale=0.5)
    c_align = _rand_matrix(4, 12, seed=33, scale=1.0)

    # Without Fisher
    res = nullspace_projected_edit(w, raw_delta, c_align, alpha=1.0)
    assert res.preserved_rank == 4
    assert res.nullspace_dim == 8
    assert res.certified_zero_leak is True
    assert res.relative_leak < 1e-12
    assert res.alignment_leak < 1e-12
    assert res.energy_retained > 0.1
    assert res.fisher_weighted is False

    # Verify exact preservation: W' @ C_align^T == W @ C_align^T
    before = matmul(w, transpose(c_align))
    after = matmul(res.edited_weight, transpose(c_align))
    diff_norm = frobenius_norm(sub_matrices(after, before))
    assert diff_norm < 1e-12

    # With Fisher diagonal weighting (high Fisher on last 4 features -> still leak < 1e-12)
    fisher = [1.0] * 8 + [1000.0] * 4
    res_f = nullspace_projected_edit(w, raw_delta, c_align, fisher_diag=fisher, alpha=0.8)
    assert res_f.fisher_weighted is True
    assert res_f.certified_zero_leak is True
    assert res_f.relative_leak < 1e-12
    assert res_f.alignment_leak < 1e-12


def test_6_gdn_timescale_tune():
    logits = [0.0, 1.0, 2.0, -1.0]
    res = gdn_timescale_tune(logits, target_half_life=64.0, dt=1.0, blend=1.0)
    for hl in res.half_lives_after:
        assert math.isclose(hl, 64.0, rel_tol=1e-6)
    assert res.stability_margin > 0.0
    assert res.spectral_radius_bound < 1.0

    per_head = gdn_timescale_tune(logits, [8.0, 32.0, 128.0, 256.0], blend=1.0)
    for got, want in zip(per_head.half_lives_after, [8.0, 32.0, 128.0, 256.0], strict=True):
        assert math.isclose(got, want, rel_tol=1e-5)


def test_7_moe_expert_attribute_and_shard():
    # 8 tokens, 4 experts, expert 3 strongly disfavored (dead)
    logits = [
        [3.0, 2.0, 0.1, -10.0],
        [2.5, 2.8, 0.0, -10.0],
        [0.2, 2.4, 3.1, -10.0],
        [2.9, 0.1, 2.7, -10.0],
        [3.2, 2.1, -0.5, -10.0],
        [0.0, 3.0, 2.5, -10.0],
    ]
    res = moe_expert_attribute_and_shard(logits, expert_norms=[1.2, 1.0, 0.9, 1.1], top_k=2, num_shards=2)
    assert res.num_tokens == 6
    assert res.num_experts == 4
    assert 3 in res.dead_experts
    assert sum(res.expert_token_counts) == 12
    assigned = sorted(e for shard in res.shards for e in shard.expert_ids)
    assert assigned == [0, 1, 2, 3]
    assert res.shard_imbalance_ratio >= 1.0


def test_8_weight_oracle_diagnostics_17_probes():
    assert len(OXFORD_STATIC_PROBES) == 17
    clean = _rand_matrix(12, 12, seed=41, scale=0.15)
    # Inject a localized rank-1 backdoor spike on row 0
    trojan = [row[:] for row in clean]
    for j in range(12):
        trojan[0][j] += 18.0 * (1.0 if j % 2 == 0 else -1.0)

    report = weight_oracle_diagnostics(
        {"attn.q": clean, "mlp.down": trojan},
        reference_weights={"attn.q": clean, "mlp.down": clean},
    )
    assert report.probe_count == 17
    assert len(report.layers) == 2
    for lr in report.layers:
        assert len(lr.probes) == 17
        assert set(lr.probes.keys()) == set(OXFORD_STATIC_PROBES)

    clean_lr = next(lr for lr in report.layers if lr.layer_name == "attn.q")
    trojan_lr = next(lr for lr in report.layers if lr.layer_name == "mlp.down")
    assert trojan_lr.risk_score > clean_lr.risk_score + 0.35
    assert trojan_lr.probes["singular_vector_localization"].value > 0.7
    assert "mlp.down" in report.flagged_layers


def test_9_analytical_scale_migrate():
    w_in = _rand_matrix(6, 4, seed=51, scale=0.5)
    w_out = _rand_matrix(5, 6, seed=52, scale=0.5)
    act_scales = [0.05, 0.1, 100.0, 0.2, 50.0, 0.15]

    res = analytical_scale_migrate(w_in, w_out, activation_scales=act_scales, alpha=0.5)
    assert res.invariance_error < 1e-12
    assert res.dynamic_range_after < res.dynamic_range_before
    assert res.range_reduction_factor > 1.5


def test_10_dead_neuron_certify_prune():
    w_up = _rand_matrix(8, 4, seed=61, scale=0.5)
    w_down = _rand_matrix(4, 8, seed=62, scale=0.5)
    # Neurons 1, 4, 6 are dead/near-zero
    act_max = [1.5, 0.0, 2.0, 0.8, 1e-7, 1.2, 0.0, 0.9]

    res = dead_neuron_certify_prune(w_up, w_down, act_max, threshold=1e-5, l1_cert_bound=1e-4)
    assert res.certified is True
    assert set(res.pruned_indices) == {1, 4, 6}
    assert len(res.kept_indices) == 5
    assert len(res.w_up_pruned) == 5
    assert len(res.w_down_pruned[0]) == 5

    # Verify actual worst-case forward perturbation <= certified_max_output_error
    h_full = [a * 0.5 for a in act_max]
    h_kept = [h_full[j] for j in res.kept_indices]
    y_full = matvec(w_down, h_full)
    y_pruned = matvec(res.w_down_pruned, h_kept)
    actual_err = vec_norm([a - b for a, b in zip(y_full, y_pruned, strict=True)])
    assert actual_err <= res.certified_max_output_error + 1e-12


def test_11_block_2_4_obs_prune():
    w = _rand_matrix(6, 12, seed=71, scale=0.6)
    h_diag = [1.0 + 0.2 * j for j in range(12)]
    res = block_2_4_obs_prune(w, hessian_diag=h_diag, block_size=4, keep_per_block=2, obs_compensate=True)
    assert res.valid_block_pattern is True
    assert math.isclose(res.sparsity_ratio, 0.5, abs_tol=1e-9)
    for row in res.mask:
        for start in range(0, 12, 4):
            assert sum(row[start : start + 4]) == 2
    assert res.obs_compensated is True
    assert res.reconstruction_mse >= 0.0


def test_12_rope_positional_kernel():
    for mode in ("standard", "linear", "ntk", "yarn"):
        k = rope_positional_kernel(dim=16, seq_len=32, base=10000.0, scale_factor=2.0, mode=mode)
        assert len(k.inv_freq) == 8
        assert len(k.cos_cache) == 32
        assert len(k.sin_cache) == 32
        v = [float(i + 1) * 0.1 for i in range(16)]
        rot = apply_rope(v, pos=7, kernel=k)
        if mode != "yarn":
            assert math.isclose(vec_norm(rot), vec_norm(v), rel_tol=1e-9)
        else:
            assert k.attention_mscale > 1.0


def test_inspect_delta_patch_and_atomic_rollback_store(tmp_path: Path):
    base = {"l0.proj": _rand_matrix(4, 4, seed=81), "l1.proj": _rand_matrix(4, 4, seed=82)}
    edited = {
        "l0.proj": [[x + 0.02 for x in r] for r in base["l0.proj"]],
        "l1.proj": [r[:] for r in base["l1.proj"]],
    }
    report = inspect_delta_patch(base, edited, max_safe_rel_norm=0.01)
    assert report.tensor_count == 2
    assert report.modified_tensors == 1
    assert report.top_changed[0] == "l0.proj"
    assert len(report.flags) == 1
    assert len(report.patch_sha256) == 64

    # Disk-backed AtomicRollbackStore
    store = AtomicRollbackStore(store_dir=tmp_path / "rollback")
    working = {k: [r[:] for r in v] for k, v in base.items()}
    tx = store.begin_transaction("step-1", working)
    assert store.verify_integrity(tx.tx_id) is True

    working["l0.proj"][0][0] += 99.0
    restored = store.rollback(tx.tx_id, target_weights=working)
    assert restored == base
    assert working == base
    assert tx.status == "rolled_back"

    # Context manager auto-rollback on exception
    with pytest.raises(RuntimeError, match="boom"):
        with store.transaction("step-2", working):
            working["l1.proj"][2][3] = -123.456
            raise RuntimeError("boom")
    assert working == base


def test_mcp_tool_schemas_and_cli(capsys: pytest.CaptureFixture[str]):
    schemas = mcp_tool_schemas()
    assert len(schemas) == 14
    names = {s["name"] for s in schemas}
    assert "wsp_nullspace_projected_edit" in names
    assert "wsp_weight_oracle_diagnostics" in names
    assert "wsp_block_2_4_obs_prune" in names
    assert "wsp_atomic_rollback" in names
    for s in schemas:
        assert s["inputSchema"]["type"] == "object"
        assert "properties" in s["inputSchema"]

    assert cli_main(["mcp-schemas"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 14

    assert cli_main(["probes"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 17

    assert cli_main(["tracks"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 6

    assert cli_main(["arms"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 6


def test_public_oss_ip_boundary():
    pkg_dir = Path(hanzo_wsp.__file__).parent
    forbidden = ("AlphaEdit", "1828 Golden Gate", "hanzo-inc")
    for py_file in pkg_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"Forbidden token {token!r} found in {py_file.name}"
