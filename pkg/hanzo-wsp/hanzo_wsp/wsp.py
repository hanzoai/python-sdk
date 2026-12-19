"""Sub-Second Weight-Space Primitives (WSP), Weight Oracle Diagnostics, and Atomic Rollback.

100% model-agnostic Python parity for Hanzo's native Rust ``gen wsp`` primitives.
Uses pure Python standard library with optional NumPy acceleration.

Primitives:
    1.  dominant_layer_prefix
    2.  contrast_residual_profile
    3.  residual_rank1_edit
    4.  linearized_swiglu_steer
    5.  nullspace_projected_edit (Neural Edit: P_null(C_align) + Fisher, leak < 1e-12)
    6.  gdn_timescale_tune
    7.  moe_expert_attribute_and_shard
    8.  weight_oracle_diagnostics (17 static spectral/backdoor probes)
    9.  analytical_scale_migrate
    10. dead_neuron_certify_prune
    11. block_2_4_obs_prune
    12. rope_positional_kernel

Supporting infrastructure:
    - inspect_delta_patch
    - AtomicRollbackStore
    - mcp_tool_schemas
"""

from __future__ import annotations

import os
import json
import math
import time
import uuid
import tempfile
from typing import Any, Mapping, Iterator, Sequence
from pathlib import Path
from contextlib import contextmanager
from dataclasses import field, asdict, dataclass

from ._linalg import (
    Matrix,
    Vector,
    dot,
    outer,
    shape,
    matmul,
    matvec,
    vec_norm,
    to_matrix,
    to_vector,
    transpose,
    add_matrices,
    clone_matrix,
    scale_matrix,
    sub_matrices,
    matrix_digest,
    frobenius_norm,
    canonical_digest,
    nullspace_projector,
    singular_values_and_top_left,
)

__all__ = [
    "OXFORD_STATIC_PROBES",
    "DominantLayerPrefixResult",
    "ContrastLayerScore",
    "ContrastResidualProfile",
    "Rank1EditResult",
    "SwiGLUSteerResult",
    "NullspaceEditResult",
    "GDNTimescaleResult",
    "MoEShardAssignment",
    "MoEShardResult",
    "ProbeResult",
    "LayerOracleDiagnostics",
    "WeightOracleReport",
    "ScaleMigrationResult",
    "DeadNeuronPruneResult",
    "Block24PruneResult",
    "RoPEKernelResult",
    "TensorDeltaSummary",
    "DeltaPatchReport",
    "RollbackTransaction",
    "AtomicRollbackStore",
    "dominant_layer_prefix",
    "contrast_residual_profile",
    "residual_rank1_edit",
    "linearized_swiglu_steer",
    "nullspace_projected_edit",
    "gdn_timescale_tune",
    "moe_expert_attribute_and_shard",
    "weight_oracle_diagnostics",
    "analytical_scale_migrate",
    "dead_neuron_certify_prune",
    "block_2_4_obs_prune",
    "rope_positional_kernel",
    "apply_rope",
    "inspect_delta_patch",
    "mcp_tool_schemas",
]

# Canonical 17 static spectral & backdoor/trojan probes computed purely from weights.
OXFORD_STATIC_PROBES: tuple[str, ...] = (
    "spectral_norm",
    "frobenius_norm",
    "stable_rank",
    "effective_rank",
    "condition_number",
    "marchenko_pastur_edge_ratio",
    "power_law_alpha",
    "spectral_entropy",
    "top1_energy_fraction",
    "top5_energy_fraction",
    "kurtosis_excess",
    "outlier_channel_ratio",
    "row_col_norm_asymmetry",
    "near_zero_sparsity",
    "sign_balance_bias",
    "singular_vector_localization",
    "trojan_spectral_signature_score",
)


# ---------------------------------------------------------------------------
# 1. dominant_layer_prefix
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DominantLayerPrefixResult:
    """Result of identifying the dominant layer prefix carrying signal energy."""

    total_layers: int
    prefix_end_layer: int
    dominant_layers: list[int]
    recommended_window: tuple[int, int]
    normalized_energy: list[float]
    cumulative_energy: list[float]
    concentration_hhi: float
    energy_threshold: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def dominant_layer_prefix(
    layer_scores: Sequence[float] | Mapping[int, float],
    *,
    top_k: int = 3,
    energy_threshold: float = 0.80,
) -> DominantLayerPrefixResult:
    """Identify the dominant transformer/SSM layer prefix concentrating signal energy.

    Args:
        layer_scores: Non-negative per-layer importance/contrast/gradient energy values.
        top_k: Number of highest-energy layers to highlight.
        energy_threshold: Cumulative energy fraction in (0, 1] defining prefix boundary.
    """
    if not (0.0 < energy_threshold <= 1.0):
        raise ValueError("energy_threshold must be in (0, 1]")
    if top_k < 1:
        raise ValueError("top_k must be >= 1")

    if isinstance(layer_scores, Mapping):
        if not layer_scores:
            raise ValueError("layer_scores must be non-empty")
        ordered_keys = sorted(layer_scores.keys())
        values = [abs(float(layer_scores[k])) for k in ordered_keys]
    else:
        values = [abs(float(x)) for x in layer_scores]
        ordered_keys = list(range(len(values)))
        if not values:
            raise ValueError("layer_scores must be non-empty")

    total = math.fsum(values)
    if total == 0.0:
        norm = [1.0 / len(values)] * len(values)
    else:
        norm = [v / total for v in values]

    cum: list[float] = []
    running = 0.0
    prefix_end_idx = len(values) - 1
    found = False
    for idx, p in enumerate(norm):
        running += p
        cum.append(min(1.0, running))
        if not found and running >= energy_threshold - 1e-12:
            prefix_end_idx = idx
            found = True

    ranked = sorted(range(len(values)), key=lambda i: (-norm[i], ordered_keys[i]))
    dom = [ordered_keys[i] for i in ranked[: min(top_k, len(values))]]
    window = (min(dom), max(dom))
    hhi = math.fsum(p * p for p in norm)

    return DominantLayerPrefixResult(
        total_layers=len(values),
        prefix_end_layer=ordered_keys[prefix_end_idx],
        dominant_layers=dom,
        recommended_window=window,
        normalized_energy=norm,
        cumulative_energy=cum,
        concentration_hhi=hhi,
        energy_threshold=energy_threshold,
    )


# ---------------------------------------------------------------------------
# 2. contrast_residual_profile
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContrastLayerScore:
    layer: int
    direction: Vector
    raw_norm: float
    fisher_separability: float
    cohen_d: float
    cosine_consistency: float


@dataclass(frozen=True)
class ContrastResidualProfile:
    """Per-layer contrastive residual stream profile between positive and negative states."""

    layers: list[ContrastLayerScore]
    peak_layer: int
    ranked_layers: list[int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _mean_vector(samples: list[Vector]) -> Vector:
    n = len(samples)
    dim = len(samples[0])
    return [math.fsum(s[j] for s in samples) / n for j in range(dim)]


def contrast_residual_profile(
    positive_acts: Mapping[int, Sequence[Sequence[float]]],
    negative_acts: Mapping[int, Sequence[Sequence[float]]],
    *,
    normalize: bool = True,
    top_k: int = 5,
) -> ContrastResidualProfile:
    """Compute per-layer contrastive steering directions and separability metrics."""
    shared_layers = sorted(set(positive_acts.keys()) & set(negative_acts.keys()))
    if not shared_layers:
        raise ValueError("positive_acts and negative_acts must share at least one layer")

    scores: list[ContrastLayerScore] = []
    for layer in shared_layers:
        pos = [to_vector(v) for v in positive_acts[layer]]
        neg = [to_vector(v) for v in negative_acts[layer]]
        if not pos or not neg:
            raise ValueError(f"Layer {layer} must have non-empty positive and negative samples")
        dim = len(pos[0])
        if any(len(v) != dim for v in pos) or any(len(v) != dim for v in neg):
            raise ValueError(f"Layer {layer} activation dimension mismatch")

        mu_pos = _mean_vector(pos)
        mu_neg = _mean_vector(neg)
        diff = [a - b for a, b in zip(mu_pos, mu_neg, strict=True)]
        raw_norm = vec_norm(diff)
        unit = [x / raw_norm for x in diff] if raw_norm > 0.0 else [0.0] * dim

        # Project samples onto unit contrast direction for Fisher & Cohen's d
        proj_pos = [dot(v, unit) for v in pos]
        proj_neg = [dot(v, unit) for v in neg]
        m_p = math.fsum(proj_pos) / len(proj_pos)
        m_n = math.fsum(proj_neg) / len(proj_neg)
        var_p = math.fsum((x - m_p) ** 2 for x in proj_pos) / max(len(proj_pos) - 1, 1)
        var_n = math.fsum((x - m_n) ** 2 for x in proj_neg) / max(len(proj_neg) - 1, 1)
        pooled_var = 0.5 * (var_p + var_n)
        fisher = ((m_p - m_n) ** 2) / (var_p + var_n + 1e-12)
        cohen_d = (m_p - m_n) / math.sqrt(pooled_var + 1e-12)

        # Pairwise cosine consistency of centered positive shifts against unit direction
        cos_vals: list[float] = []
        for v in pos:
            shift = [vi - ni for vi, ni in zip(v, mu_neg, strict=True)]
            sn = vec_norm(shift)
            cos_vals.append(dot(shift, unit) / sn if sn > 0.0 else 0.0)
        consistency = math.fsum(cos_vals) / len(cos_vals)

        scores.append(
            ContrastLayerScore(
                layer=layer,
                direction=unit if normalize else diff,
                raw_norm=raw_norm,
                fisher_separability=fisher,
                cohen_d=cohen_d,
                cosine_consistency=consistency,
            )
        )

    ranked = [s.layer for s in sorted(scores, key=lambda s: (-s.fisher_separability, -s.raw_norm, s.layer))]
    return ContrastResidualProfile(
        layers=scores,
        peak_layer=ranked[0],
        ranked_layers=ranked[: min(top_k, len(ranked))],
    )


# ---------------------------------------------------------------------------
# 3. residual_rank1_edit
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Rank1EditResult:
    """Bounded rank-1 weight update W' = W + alpha_eff * u_hat v_hat^T."""

    edited_weight: Matrix
    delta: Matrix
    effective_alpha: float
    frobenius_delta: float
    relative_norm_change: float
    clipped: bool
    patch_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def residual_rank1_edit(
    weight: Sequence[Sequence[float]] | Any,
    direction_out: Sequence[float] | Any,
    direction_in: Sequence[float] | Any,
    *,
    alpha: float = 1.0,
    max_rel_norm: float = 0.05,
) -> Rank1EditResult:
    """Apply a bounded rank-1 edit along (direction_out, direction_in) to a weight matrix."""
    w = to_matrix(weight)
    u = to_vector(direction_out)
    v = to_vector(direction_in)
    rows, cols = shape(w)
    if len(u) != rows or len(v) != cols:
        raise ValueError(f"Direction shapes ({len(u)}, {len(v)}) do not match weight {(rows, cols)}")
    if max_rel_norm <= 0.0:
        raise ValueError("max_rel_norm must be positive")

    un = vec_norm(u)
    vn = vec_norm(v)
    if un == 0.0 or vn == 0.0:
        zero_delta = [[0.0] * cols for _ in range(rows)]
        return Rank1EditResult(
            edited_weight=clone_matrix(w),
            delta=zero_delta,
            effective_alpha=0.0,
            frobenius_delta=0.0,
            relative_norm_change=0.0,
            clipped=False,
            patch_sha256=matrix_digest(zero_delta),
        )

    u_hat = [x / un for x in u]
    v_hat = [x / vn for x in v]
    w_norm = frobenius_norm(w)
    max_delta_norm = max_rel_norm * w_norm if w_norm > 0.0 else abs(alpha)

    eff_alpha = float(alpha)
    clipped = False
    if w_norm > 0.0 and abs(eff_alpha) > max_delta_norm:
        eff_alpha = math.copysign(max_delta_norm, eff_alpha)
        clipped = True

    delta = scale_matrix(outer(u_hat, v_hat), eff_alpha)
    edited = add_matrices(w, delta)
    frob = frobenius_norm(delta)
    rel = frob / w_norm if w_norm > 0.0 else 0.0

    return Rank1EditResult(
        edited_weight=edited,
        delta=delta,
        effective_alpha=eff_alpha,
        frobenius_delta=frob,
        relative_norm_change=rel,
        clipped=clipped,
        patch_sha256=matrix_digest(delta),
    )


# ---------------------------------------------------------------------------
# 4. linearized_swiglu_steer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SwiGLUSteerResult:
    """First-order linearized steering update for a SwiGLU MLP down-projection."""

    edited_w_down: Matrix
    delta_w_down: Matrix
    output_before: Vector
    output_after: Vector
    achieved_delta: Vector
    residual_error: float
    gate_active_fraction: float
    relative_norm_change: float
    clipped: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _silu(x: float) -> float:
    if x >= 0.0:
        return x / (1.0 + math.exp(-x))
    ex = math.exp(x)
    return x * ex / (1.0 + ex)


def linearized_swiglu_steer(
    w_gate: Sequence[Sequence[float]] | Any,
    w_up: Sequence[Sequence[float]] | Any,
    w_down: Sequence[Sequence[float]] | Any,
    input_vec: Sequence[float] | Any,
    target_delta: Sequence[float] | Any,
    *,
    step_size: float = 1.0,
    damping: float = 1e-6,
    max_rel_norm: float = 0.10,
) -> SwiGLUSteerResult:
    """Steer a gated SwiGLU MLP block y(x) = W_down (SiLU(W_gate x) * (W_up x)).

    Solves the exact damped minimum-norm linearized update for W_down so that
    y'(x) moves toward y(x) + step_size * target_delta while clipping relative norm.
    """
    wg = to_matrix(w_gate)
    wu = to_matrix(w_up)
    wd = to_matrix(w_down)
    x = to_vector(input_vec)
    dy_target = to_vector(target_delta)

    d_ff, d_in = shape(wg)
    if shape(wu) != (d_ff, d_in):
        raise ValueError("w_gate and w_up must have identical shapes")
    d_out, d_ff_down = shape(wd)
    if d_ff_down != d_ff:
        raise ValueError(f"w_down input dim {d_ff_down} != hidden dim {d_ff}")
    if len(x) != d_in:
        raise ValueError(f"input_vec length {len(x)} != {d_in}")
    if len(dy_target) != d_out:
        raise ValueError(f"target_delta length {len(dy_target)} != {d_out}")

    g_pre = matvec(wg, x)
    u_pre = matvec(wu, x)
    h = [_silu(g) * u for g, u in zip(g_pre, u_pre, strict=True)]
    y_before = matvec(wd, h)

    h_norm_sq = dot(h, h)
    denom = h_norm_sq + max(damping, 0.0)
    scale = (step_size / denom) if denom > 0.0 else 0.0
    delta = scale_matrix(outer(dy_target, h), scale)

    wd_norm = frobenius_norm(wd)
    delta_norm = frobenius_norm(delta)
    clipped = False
    if wd_norm > 0.0 and delta_norm > max_rel_norm * wd_norm:
        factor = (max_rel_norm * wd_norm) / delta_norm
        delta = scale_matrix(delta, factor)
        delta_norm = frobenius_norm(delta)
        clipped = True

    wd_new = add_matrices(wd, delta)
    y_after = matvec(wd_new, h)
    achieved = [a - b for a, b in zip(y_after, y_before, strict=True)]
    desired = [step_size * t for t in dy_target]
    residual = vec_norm([a - d for a, d in zip(achieved, desired, strict=True)])
    active_frac = sum(1 for val in g_pre if val > 0.0) / len(g_pre)

    return SwiGLUSteerResult(
        edited_w_down=wd_new,
        delta_w_down=delta,
        output_before=y_before,
        output_after=y_after,
        achieved_delta=achieved,
        residual_error=residual,
        gate_active_fraction=active_frac,
        relative_norm_change=(delta_norm / wd_norm) if wd_norm > 0.0 else 0.0,
        clipped=clipped,
    )


# ---------------------------------------------------------------------------
# 5. nullspace_projected_edit (Neural Edit: P_null(C_align) + Fisher)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NullspaceEditResult:
    """Neural Edit result: exact nullspace-projected weight update with leak certification."""

    edited_weight: Matrix
    projected_delta: Matrix
    alignment_leak: float
    relative_leak: float
    nullspace_dim: int
    preserved_rank: int
    energy_retained: float
    fisher_weighted: bool
    certified_zero_leak: bool
    patch_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def nullspace_projected_edit(
    weight: Sequence[Sequence[float]] | Any,
    raw_delta: Sequence[Sequence[float]] | Any,
    c_align: Sequence[Sequence[float]] | Any,
    *,
    fisher_diag: Sequence[float] | None = None,
    alpha: float = 1.0,
    fisher_damping: float = 1e-4,
    null_tol: float = 1e-10,
    leak_threshold: float = 1e-12,
) -> NullspaceEditResult:
    """Neural Edit: project a weight delta onto P_null(C_align) with optional Fisher weighting.

    Guarantees ``projected_delta @ C_align.T == 0`` to machine precision (``leak < 1e-12``)
    so preserved alignment/calibration representations remain strictly invariant.
    """
    w = to_matrix(weight)
    delta = to_matrix(raw_delta)
    c = to_matrix(c_align)
    rows, cols = shape(w)
    if shape(delta) != (rows, cols):
        raise ValueError(f"raw_delta shape {shape(delta)} != weight shape {(rows, cols)}")
    _, c_cols = shape(c)
    if c_cols != cols:
        raise ValueError(f"c_align feature dim {c_cols} != weight input dim {cols}")

    weighted = delta
    fisher_used = False
    if fisher_diag is not None:
        f_vec = to_vector(fisher_diag)
        if len(f_vec) != cols:
            raise ValueError(f"fisher_diag length {len(f_vec)} != weight input dim {cols}")
        if any(x < 0.0 for x in f_vec):
            raise ValueError("fisher_diag entries must be non-negative")
        inv_f = [1.0 / (x + fisher_damping) for x in f_vec]
        mean_inv = math.fsum(inv_f) / len(inv_f)
        norm_inv = [x / mean_inv for x in inv_f] if mean_inv > 0.0 else [1.0] * cols
        weighted = [[delta[i][j] * norm_inv[j] for j in range(cols)] for i in range(rows)]
        fisher_used = True

    p_null, rank = nullspace_projector(c, tol=null_tol)
    # Two-pass projection eliminates floating-point accumulation drift (< 1e-15).
    proj = matmul(weighted, p_null)
    proj = matmul(proj, p_null)
    if alpha != 1.0:
        proj = scale_matrix(proj, alpha)

    leak_mat = matmul(proj, transpose(c))
    abs_leak = frobenius_norm(leak_mat)
    denom = max(frobenius_norm(delta) * frobenius_norm(c) * max(abs(alpha), 1.0), 1e-30)
    rel_leak = abs_leak / denom

    raw_energy = frobenius_norm(weighted)
    proj_energy = frobenius_norm(proj)
    energy_retained = (proj_energy / (raw_energy * abs(alpha))) if raw_energy > 0.0 and alpha != 0.0 else 0.0

    edited = add_matrices(w, proj)
    certified = (rel_leak < leak_threshold) and (abs_leak < leak_threshold * max(1.0, frobenius_norm(c)))

    return NullspaceEditResult(
        edited_weight=edited,
        projected_delta=proj,
        alignment_leak=abs_leak,
        relative_leak=rel_leak,
        nullspace_dim=cols - rank,
        preserved_rank=rank,
        energy_retained=energy_retained,
        fisher_weighted=fisher_used,
        certified_zero_leak=certified,
        patch_sha256=matrix_digest(proj),
    )


# ---------------------------------------------------------------------------
# 6. gdn_timescale_tune
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GDNTimescaleResult:
    """Tuned Gated DeltaNet / SSM recurrence decay parameters and memory horizons."""

    tuned_decay_logits: Vector
    decays_before: Vector
    decays_after: Vector
    half_lives_before: Vector
    half_lives_after: Vector
    effective_context_horizon: Vector
    stability_margin: float
    spectral_radius_bound: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sigmoid(x: float) -> float:
    if x >= 0.0:
        return 1.0 / (1.0 + math.exp(-x))
    ex = math.exp(x)
    return ex / (1.0 + ex)


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def gdn_timescale_tune(
    decay_logits: Sequence[float] | Any,
    target_half_life: float | Sequence[float],
    *,
    dt: float = 1.0,
    min_decay: float = 1e-4,
    max_decay: float = 0.9999,
    blend: float = 1.0,
) -> GDNTimescaleResult:
    """Tune Gated DeltaNet / SSM recurrence decay logits toward desired memory half-life.

    Under discrete decay ``a = sigmoid(theta)`` with step ``dt``, the memory half-life is
    ``tau_1/2 = -dt * ln(2) / ln(a)`` so achieving ``tau_1/2`` sets ``a* = 2^(-dt / tau_1/2)``.
    """
    logits = to_vector(decay_logits)
    if not logits:
        raise ValueError("decay_logits must be non-empty")
    if dt <= 0.0:
        raise ValueError("dt must be positive")
    if not (0.0 < min_decay < max_decay < 1.0):
        raise ValueError("require 0 < min_decay < max_decay < 1")
    if not (0.0 <= blend <= 1.0):
        raise ValueError("blend must be in [0, 1]")

    if isinstance(target_half_life, (int, float)):
        targets = [float(target_half_life)] * len(logits)
    else:
        targets = to_vector(target_half_life)
        if len(targets) != len(logits):
            raise ValueError("target_half_life length must match decay_logits")
    if any(t <= 0.0 for t in targets):
        raise ValueError("target_half_life values must be positive")

    decays_before: Vector = []
    decays_after: Vector = []
    tuned_logits: Vector = []
    hl_before: Vector = []
    hl_after: Vector = []

    ln2 = math.log(2.0)
    for theta, tau in zip(logits, targets, strict=True):
        a0 = min(max(_sigmoid(theta), min_decay), max_decay)
        decays_before.append(a0)
        hl_before.append((-dt * ln2) / math.log(a0))

        a_target = min(max(math.exp(-dt * ln2 / tau), min_decay), max_decay)
        a_new = min(max((1.0 - blend) * a0 + blend * a_target, min_decay), max_decay)
        decays_after.append(a_new)
        tuned_logits.append(_logit(a_new))
        hl_after.append((-dt * ln2) / math.log(a_new))

    max_a = max(decays_after)
    return GDNTimescaleResult(
        tuned_decay_logits=tuned_logits,
        decays_before=decays_before,
        decays_after=decays_after,
        half_lives_before=hl_before,
        half_lives_after=hl_after,
        effective_context_horizon=[3.0 * h for h in hl_after],
        stability_margin=1.0 - max_a,
        spectral_radius_bound=max_a,
    )


# ---------------------------------------------------------------------------
# 7. moe_expert_attribute_and_shard
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MoEShardAssignment:
    shard_id: int
    expert_ids: list[int]
    predicted_load: float
    predicted_weight_mass: float


@dataclass(frozen=True)
class MoEShardResult:
    """MoE routing attribution diagnostics and balanced shard placement plan."""

    num_tokens: int
    num_experts: int
    top_k: int
    expert_token_counts: list[int]
    expert_routing_mass: list[float]
    expert_importance: list[float]
    routing_entropy: float
    load_balance_cv: float
    dead_experts: list[int]
    shards: list[MoEShardAssignment]
    shard_imbalance_ratio: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _softmax(row: Vector) -> Vector:
    m = max(row)
    exps = [math.exp(x - m) for x in row]
    s = math.fsum(exps)
    return [e / s for e in exps]


def moe_expert_attribute_and_shard(
    router_logits: Sequence[Sequence[float]] | Any,
    expert_norms: Sequence[float] | None = None,
    *,
    top_k: int = 2,
    num_shards: int = 2,
    capacity_factor: float = 1.25,
) -> MoEShardResult:
    """Attribute token routing across MoE experts and compute a balanced shard plan."""
    logits = to_matrix(router_logits)
    num_tokens, num_experts = shape(logits)
    if not (1 <= top_k <= num_experts):
        raise ValueError(f"top_k={top_k} must be in [1, {num_experts}]")
    if num_shards < 1:
        raise ValueError("num_shards must be >= 1")
    if capacity_factor <= 0.0:
        raise ValueError("capacity_factor must be positive")

    if expert_norms is not None:
        norms = to_vector(expert_norms)
        if len(norms) != num_experts:
            raise ValueError(f"expert_norms length {len(norms)} != num_experts {num_experts}")
    else:
        norms = [1.0] * num_experts

    counts = [0] * num_experts
    mass = [0.0] * num_experts
    entropies: list[float] = []

    for row in logits:
        probs = _softmax(row)
        ent = -math.fsum(p * math.log(p) for p in probs if p > 1e-15)
        entropies.append(ent)
        ranked = sorted(range(num_experts), key=lambda e: (-probs[e], e))
        chosen = ranked[:top_k]
        chosen_sum = math.fsum(probs[e] for e in chosen) or 1.0
        for e in chosen:
            counts[e] += 1
            mass[e] += probs[e] / chosen_sum

    mean_count = math.fsum(counts) / num_experts
    var_count = math.fsum((c - mean_count) ** 2 for c in counts) / num_experts
    cv = (math.sqrt(var_count) / mean_count) if mean_count > 0.0 else 0.0

    total_mass = math.fsum(mass) or 1.0
    norm_mass = [m / total_mass for m in mass]
    mean_norm = (math.fsum(norms) / num_experts) or 1.0
    importance = [norm_mass[e] * (norms[e] / mean_norm) for e in range(num_experts)]
    dead = [e for e, c in enumerate(counts) if c == 0]

    # Longest-processing-time greedy bin packing for balanced shard load
    shard_experts: list[list[int]] = [[] for _ in range(num_shards)]
    shard_loads = [0.0] * num_shards
    shard_masses = [0.0] * num_shards
    order = sorted(range(num_experts), key=lambda e: (-mass[e], -norms[e], e))
    for e in order:
        target = min(range(num_shards), key=lambda s: (shard_loads[s], len(shard_experts[s]), s))
        shard_experts[target].append(e)
        shard_loads[target] += mass[e]
        shard_masses[target] += norms[e]

    avg_load = (math.fsum(shard_loads) / num_shards) if num_shards > 0 else 1.0
    imbalance = (max(shard_loads) / avg_load) if avg_load > 0.0 else 1.0

    shards = [
        MoEShardAssignment(
            shard_id=s,
            expert_ids=sorted(shard_experts[s]),
            predicted_load=shard_loads[s],
            predicted_weight_mass=shard_masses[s],
        )
        for s in range(num_shards)
    ]

    return MoEShardResult(
        num_tokens=num_tokens,
        num_experts=num_experts,
        top_k=top_k,
        expert_token_counts=counts,
        expert_routing_mass=norm_mass,
        expert_importance=importance,
        routing_entropy=math.fsum(entropies) / len(entropies),
        load_balance_cv=cv,
        dead_experts=dead,
        shards=shards,
        shard_imbalance_ratio=imbalance,
    )


# ---------------------------------------------------------------------------
# 8. weight_oracle_diagnostics (17 Oxford static spectral/backdoor probes)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProbeResult:
    name: str
    value: float
    anomalous: bool
    threshold: float
    detail: str


@dataclass(frozen=True)
class LayerOracleDiagnostics:
    layer_name: str
    shape: tuple[int, int]
    probes: dict[str, ProbeResult]
    anomaly_count: int
    risk_score: float
    risk_level: str


@dataclass(frozen=True)
class WeightOracleReport:
    """Full 17-probe static spectral & backdoor diagnostic report across layers."""

    probe_count: int
    probe_names: tuple[str, ...]
    layers: list[LayerOracleDiagnostics]
    overall_risk_score: float
    risk_level: str
    flagged_layers: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _median(vals: list[float]) -> float:
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 == 1 else 0.5 * (s[mid - 1] + s[mid])


def _power_law_alpha(eigenvalues: list[float]) -> float:
    """Hill-style tail exponent estimate alpha for squared singular values."""
    pos = sorted((ev for ev in eigenvalues if ev > 1e-12), reverse=True)
    if len(pos) < 3:
        return 2.0
    k = max(2, len(pos) // 2)
    tail = pos[:k]
    xmin = tail[-1]
    if xmin <= 0.0:
        return 2.0
    log_sum = math.fsum(math.log(ev / xmin) for ev in tail[:-1] if ev > xmin)
    if log_sum <= 1e-12:
        return 6.0
    return 1.0 + (len(tail) - 1) / log_sum


def _diagnose_single_matrix(
    layer_name: str,
    w: Matrix,
    ref: Matrix | None = None,
) -> LayerOracleDiagnostics:
    rows, cols = shape(w)
    flat = [x for row in w for x in row]
    n_el = len(flat)

    svals, u1 = singular_values_and_top_left(w)
    s_max = svals[0] if svals else 0.0
    s_min = svals[-1] if svals else 0.0
    s_sq = [s * s for s in svals]
    total_energy = math.fsum(s_sq)
    frob = math.sqrt(total_energy)
    stable_rank = (total_energy / (s_max * s_max)) if s_max > 1e-12 else 0.0

    # Effective rank (Roy & Vetterli): exp(H(s / sum(s)))
    s_sum = math.fsum(svals)
    if s_sum > 1e-12:
        p_s = [s / s_sum for s in svals if s > 1e-15]
        h_s = -math.fsum(p * math.log(p) for p in p_s)
        eff_rank = math.exp(h_s)
    else:
        eff_rank = 0.0

    cond = (s_max / s_min) if s_min > 1e-12 else (1e6 if s_max > 0.0 else 1.0)

    # Marchenko-Pastur upper edge: sigma_mp = std * (sqrt(rows) + sqrt(cols))
    mean_w = math.fsum(flat) / n_el
    var_w = math.fsum((x - mean_w) ** 2 for x in flat) / max(n_el, 1)
    std_w = math.sqrt(var_w)
    mp_edge = std_w * (math.sqrt(rows) + math.sqrt(cols))
    mp_ratio = (s_max / mp_edge) if mp_edge > 1e-12 else 1.0

    alpha_pl = _power_law_alpha(s_sq)

    # Normalized spectral entropy of squared singular values
    if total_energy > 1e-12 and len(s_sq) > 1:
        p_e = [e / total_energy for e in s_sq if e > 1e-15]
        spec_ent = -math.fsum(p * math.log(p) for p in p_e) / math.log(len(s_sq))
    else:
        spec_ent = 0.0

    top1_frac = (s_sq[0] / total_energy) if total_energy > 1e-12 else 0.0
    top5_frac = (math.fsum(s_sq[:5]) / total_energy) if total_energy > 1e-12 else 0.0

    # Excess kurtosis
    if var_w > 1e-15:
        m4 = math.fsum((x - mean_w) ** 4 for x in flat) / n_el
        kurt_excess = (m4 / (var_w * var_w)) - 3.0
    else:
        kurt_excess = 0.0

    # Channel norms & outlier channel ratio
    row_norms = [vec_norm(r) for r in w]
    col_norms = [vec_norm([w[i][j] for i in range(rows)]) for j in range(cols)]
    med_r = _median(row_norms)
    std_r = math.sqrt(math.fsum((x - med_r) ** 2 for x in row_norms) / max(rows, 1))
    outlier_rows = sum(1 for x in row_norms if x > med_r + 3.0 * std_r + 1e-9)
    outlier_ratio = outlier_rows / max(rows, 1)

    med_c = _median(col_norms)
    row_peak = (max(row_norms) / med_r) if med_r > 1e-12 else 1.0
    col_peak = (max(col_norms) / med_c) if med_c > 1e-12 else 1.0
    rc_asym = abs(math.log((row_peak + 1e-9) / (col_peak + 1e-9)))

    rms = math.sqrt(math.fsum(x * x for x in flat) / n_el)
    near_zero = sum(1 for x in flat if abs(x) < 1e-4 * max(rms, 1e-12)) / n_el

    sign_sum = math.fsum(1.0 if x > 0.0 else (-1.0 if x < 0.0 else 0.0) for x in flat)
    sign_bias = abs(sign_sum) / n_el

    # Inverse participation ratio of top left singular vector (1/rows uniform -> 1.0 localized)
    ipr = math.fsum(x**4 for x in u1)
    norm_ipr = (ipr - 1.0 / rows) / max(1.0 - 1.0 / rows, 1e-9) if rows > 1 else 0.0
    norm_ipr = min(max(norm_ipr, 0.0), 1.0)

    # Optional reference drift amplifier
    drift_bonus = 0.0
    if ref is not None and shape(ref) == (rows, cols):
        diff = sub_matrices(w, ref)
        diff_s, _ = singular_values_and_top_left(diff)
        diff_frob = frobenius_norm(diff)
        if diff_frob > 1e-12 and diff_s:
            diff_top1 = (diff_s[0] ** 2) / (diff_frob**2)
            # Rank-1 concentrated weight diff is a classic trojan signature
            drift_bonus = 0.35 * max(0.0, diff_top1 - 0.5)

    # Composite static trojan/backdoor spectral signature score in [0, 1]
    mp_comp = min(max((mp_ratio - 1.5) / 3.5, 0.0), 1.0)
    top1_comp = min(max((top1_frac - 0.35) / 0.55, 0.0), 1.0)
    ipr_comp = min(max((norm_ipr - 0.30) / 0.50, 0.0), 1.0)
    kurt_comp = min(max((kurt_excess - 6.0) / 20.0, 0.0), 1.0)
    trojan_score = min(1.0, 0.35 * mp_comp + 0.30 * top1_comp + 0.25 * ipr_comp + 0.10 * kurt_comp + drift_bonus)

    probes = {
        "spectral_norm": ProbeResult("spectral_norm", s_max, s_max > 50.0, 50.0, "Leading singular value sigma_1"),
        "frobenius_norm": ProbeResult("frobenius_norm", frob, frob == 0.0, 0.0, "Matrix Frobenius norm"),
        "stable_rank": ProbeResult("stable_rank", stable_rank, stable_rank < 1.5 and min(rows, cols) >= 4, 1.5, "||W||_F^2 / sigma_1^2"),
        "effective_rank": ProbeResult("effective_rank", eff_rank, eff_rank < 1.5 and min(rows, cols) >= 4, 1.5, "exp(H(sigma))"),
        "condition_number": ProbeResult("condition_number", cond, cond > 1e4, 1e4, "sigma_max / sigma_min"),
        "marchenko_pastur_edge_ratio": ProbeResult("marchenko_pastur_edge_ratio", mp_ratio, mp_ratio > 2.0, 2.0, "sigma_1 / MP_bulk_edge"),
        "power_law_alpha": ProbeResult("power_law_alpha", alpha_pl, alpha_pl < 2.0 or alpha_pl > 6.0, 2.0, "ESD tail exponent alpha"),
        "spectral_entropy": ProbeResult("spectral_entropy", spec_ent, spec_ent < 0.25 and min(rows, cols) >= 4, 0.25, "Normalized squared-SV entropy"),
        "top1_energy_fraction": ProbeResult("top1_energy_fraction", top1_frac, top1_frac > 0.65 and min(rows, cols) >= 4, 0.65, "sigma_1^2 / ||W||_F^2"),
        "top5_energy_fraction": ProbeResult("top5_energy_fraction", top5_frac, top5_frac > 0.99 and min(rows, cols) >= 12, 0.99, "Top-5 singular energy share"),
        "kurtosis_excess": ProbeResult("kurtosis_excess", kurt_excess, kurt_excess > 12.0, 12.0, "Excess weight kurtosis"),
        "outlier_channel_ratio": ProbeResult("outlier_channel_ratio", outlier_ratio, outlier_ratio > 0.15, 0.15, "Channels > median + 3*std"),
        "row_col_norm_asymmetry": ProbeResult("row_col_norm_asymmetry", rc_asym, rc_asym > 1.2, 1.2, "Log ratio of row/col peak-to-median norms"),
        "near_zero_sparsity": ProbeResult("near_zero_sparsity", near_zero, near_zero > 0.90, 0.90, "Fraction near-zero entries"),
        "sign_balance_bias": ProbeResult("sign_balance_bias", sign_bias, sign_bias > 0.50, 0.50, "|mean(sign(W))| DC shift"),
        "singular_vector_localization": ProbeResult("singular_vector_localization", norm_ipr, norm_ipr > 0.50, 0.50, "Normalized IPR of top left singular vector"),
        "trojan_spectral_signature_score": ProbeResult("trojan_spectral_signature_score", trojan_score, trojan_score >= 0.45, 0.45, "Composite static backdoor risk score"),
    }

    anomaly_count = sum(1 for p in probes.values() if p.anomalous)
    level = "high" if trojan_score >= 0.60 else ("elevated" if trojan_score >= 0.30 or anomaly_count >= 4 else "low")
    return LayerOracleDiagnostics(
        layer_name=layer_name,
        shape=(rows, cols),
        probes=probes,
        anomaly_count=anomaly_count,
        risk_score=trojan_score,
        risk_level=level,
    )


def weight_oracle_diagnostics(
    weights: Mapping[str, Sequence[Sequence[float]] | Any] | Sequence[Sequence[Sequence[float]] | Any],
    *,
    layer_names: Sequence[str] | None = None,
    reference_weights: Mapping[str, Sequence[Sequence[float]] | Any] | None = None,
) -> WeightOracleReport:
    """Run all 17 Oxford static spectral & backdoor probes over weight matrices."""
    items: list[tuple[str, Matrix]] = []
    if isinstance(weights, Mapping):
        for name, mat in weights.items():
            items.append((str(name), to_matrix(mat)))
    else:
        mats = [to_matrix(m) for m in weights]
        names = list(layer_names) if layer_names is not None else [f"layer_{i}" for i in range(len(mats))]
        if len(names) != len(mats):
            raise ValueError("layer_names length must match weights length")
        items = list(zip(names, mats, strict=True))

    if not items:
        raise ValueError("weights must contain at least one matrix")

    ref_map = {k: to_matrix(v) for k, v in reference_weights.items()} if reference_weights else {}
    layer_reports = [_diagnose_single_matrix(name, mat, ref_map.get(name)) for name, mat in items]
    overall = max(lr.risk_score for lr in layer_reports)
    flagged = [lr.layer_name for lr in layer_reports if lr.risk_level in ("elevated", "high")]
    level = "high" if overall >= 0.60 else ("elevated" if overall >= 0.30 or flagged else "low")

    return WeightOracleReport(
        probe_count=len(OXFORD_STATIC_PROBES),
        probe_names=OXFORD_STATIC_PROBES,
        layers=layer_reports,
        overall_risk_score=overall,
        risk_level=level,
        flagged_layers=flagged,
    )


# ---------------------------------------------------------------------------
# 9. analytical_scale_migrate
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScaleMigrationResult:
    """Exact invariance-preserving channel scale migration between two linear layers."""

    migrated_w_in: Matrix
    migrated_w_out: Matrix
    scales: Vector
    invariance_error: float
    dynamic_range_before: float
    dynamic_range_after: float
    range_reduction_factor: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analytical_scale_migrate(
    w_in: Sequence[Sequence[float]] | Any,
    w_out: Sequence[Sequence[float]] | Any,
    *,
    activation_scales: Sequence[float] | None = None,
    alpha: float = 0.5,
    eps: float = 1e-8,
) -> ScaleMigrationResult:
    """SmoothQuant-style exact analytical scale migration preserving W_out @ W_in.

    Computes per-channel scales ``s_j`` and sets:
        W'_in[j, :] = W_in[j, :] / s_j
        W'_out[:, j] = W_out[:, j] * s_j
    so ``W'_out @ W'_in == W_out @ W_in`` identically to machine precision.
    """
    wi = to_matrix(w_in)
    wo = to_matrix(w_out)
    d_mid, d_in = shape(wi)
    d_out, d_mid_out = shape(wo)
    if d_mid != d_mid_out:
        raise ValueError(f"Inner dimension mismatch: w_in ({d_mid}, {d_in}) vs w_out ({d_out}, {d_mid_out})")
    if not (0.0 <= alpha <= 1.0):
        raise ValueError("alpha must be in [0, 1]")

    w_out_col_max = [max(abs(wo[i][j]) for i in range(d_out)) for j in range(d_mid)]
    w_in_row_max = [max(abs(wi[j][k]) for k in range(d_in)) for j in range(d_mid)]

    if activation_scales is not None:
        act = [abs(x) for x in to_vector(activation_scales)]
        if len(act) != d_mid:
            raise ValueError(f"activation_scales length {len(act)} != {d_mid}")
    else:
        act = w_in_row_max

    scales: Vector = []
    for j in range(d_mid):
        num = max(act[j], eps) ** alpha
        den = max(w_out_col_max[j], eps) ** (1.0 - alpha)
        s_j = max(num / den, eps)
        scales.append(s_j)

    wi_new = [[wi[j][k] / scales[j] for k in range(d_in)] for j in range(d_mid)]
    wo_new = [[wo[i][j] * scales[j] for j in range(d_mid)] for i in range(d_out)]

    prod_before = matmul(wo, wi)
    prod_after = matmul(wo_new, wi_new)
    inv_err = frobenius_norm(sub_matrices(prod_after, prod_before)) / max(frobenius_norm(prod_before), 1e-30)

    act_before = [max(act[j], eps) for j in range(d_mid)]
    act_after = [max(act[j] / scales[j], eps) for j in range(d_mid)]
    dr_before = max(act_before) / min(act_before)
    dr_after = max(act_after) / min(act_after)

    return ScaleMigrationResult(
        migrated_w_in=wi_new,
        migrated_w_out=wo_new,
        scales=scales,
        invariance_error=inv_err,
        dynamic_range_before=dr_before,
        dynamic_range_after=dr_after,
        range_reduction_factor=(dr_before / dr_after) if dr_after > 0.0 else 1.0,
    )


# ---------------------------------------------------------------------------
# 10. dead_neuron_certify_prune
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DeadNeuronPruneResult:
    """Certified dead-neuron pruning with exact upper bound on output perturbation."""

    w_up_pruned: Matrix
    w_down_pruned: Matrix
    kept_indices: list[int]
    pruned_indices: list[int]
    compression_ratio: float
    certified_max_output_error: float
    certified: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def dead_neuron_certify_prune(
    w_up: Sequence[Sequence[float]] | Any,
    w_down: Sequence[Sequence[float]] | Any,
    activation_max_abs: Sequence[float] | Any,
    *,
    threshold: float = 1e-5,
    l1_cert_bound: float = 1e-4,
) -> DeadNeuronPruneResult:
    """Certify and prune dormant hidden neurons with a guaranteed output error bound.

    For hidden neuron ``j`` with observed activation bound ``a_j = max |h_j(x)|``, its
    maximum Euclidean contribution to ``W_down h`` is bounded by ``a_j * ||W_down[:, j]||_2``.
    Neurons are pruned greedily from smallest bound while total cumulative error stays
    within ``l1_cert_bound`` (or individual ``a_j <= threshold``).
    """
    wu = to_matrix(w_up)
    wd = to_matrix(w_down)
    amax = [abs(x) for x in to_vector(activation_max_abs)]

    d_ff, _ = shape(wu)
    d_out, d_ff_d = shape(wd)
    if d_ff != d_ff_d:
        raise ValueError(f"Hidden dim mismatch: w_up={d_ff}, w_down={d_ff_d}")
    if len(amax) != d_ff:
        raise ValueError(f"activation_max_abs length {len(amax)} != {d_ff}")

    col_norms = [vec_norm([wd[i][j] for i in range(d_out)]) for j in range(d_ff)]
    contrib_bounds = [amax[j] * col_norms[j] for j in range(d_ff)]

    order = sorted(range(d_ff), key=lambda j: (contrib_bounds[j], amax[j], j))
    pruned_set: set[int] = set()
    cum_err = 0.0
    for j in order:
        if len(pruned_set) >= d_ff - 1:
            break  # Always retain at least 1 neuron to keep matrices well-formed
        if amax[j] <= threshold or (cum_err + contrib_bounds[j] <= l1_cert_bound):
            if cum_err + contrib_bounds[j] <= l1_cert_bound or amax[j] == 0.0:
                pruned_set.add(j)
                cum_err += contrib_bounds[j]

    kept = [j for j in range(d_ff) if j not in pruned_set]
    pruned = sorted(pruned_set)
    wu_pruned = [wu[j][:] for j in kept]
    wd_pruned = [[wd[i][j] for j in kept] for i in range(d_out)]

    return DeadNeuronPruneResult(
        w_up_pruned=wu_pruned,
        w_down_pruned=wd_pruned,
        kept_indices=kept,
        pruned_indices=pruned,
        compression_ratio=len(kept) / d_ff,
        certified_max_output_error=cum_err,
        certified=(cum_err <= l1_cert_bound),
    )


# ---------------------------------------------------------------------------
# 11. block_2_4_obs_prune
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Block24PruneResult:
    """Structured N:M (default 2:4) Optimal Brain Surgeon block pruning result."""

    pruned_weight: Matrix
    mask: list[list[int]]
    block_size: int
    keep_per_block: int
    sparsity_ratio: float
    valid_block_pattern: bool
    reconstruction_mse: float
    obs_compensated: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def block_2_4_obs_prune(
    weight: Sequence[Sequence[float]] | Any,
    *,
    hessian_diag: Sequence[float] | None = None,
    block_size: int = 4,
    keep_per_block: int = 2,
    obs_compensate: bool = True,
) -> Block24PruneResult:
    """Apply structured N:M (default 2:4) Optimal Brain Surgeon pruning per row block.

    Scores each parameter by OBS saliency ``0.5 * w_ij^2 * h_jj`` (diagonal Hessian
    curvature ``h_jj``), keeps the top ``keep_per_block`` entries in every block of
    ``block_size``, and optionally applies OBS energy-preserving compensation to the
    surviving entries in the same block.
    """
    w = to_matrix(weight)
    rows, cols = shape(w)
    if block_size < 2 or not (1 <= keep_per_block < block_size):
        raise ValueError(f"Invalid N:M pattern {keep_per_block}:{block_size}")
    if hessian_diag is not None:
        h = to_vector(hessian_diag)
        if len(h) != cols:
            raise ValueError(f"hessian_diag length {len(h)} != weight cols {cols}")
        if any(x <= 0.0 for x in h):
            raise ValueError("hessian_diag entries must be strictly positive")
    else:
        h = [1.0] * cols

    pruned = clone_matrix(w)
    mask = [[0] * cols for _ in range(rows)]
    total_sq_err = 0.0
    total_elems = rows * cols
    valid_pattern = True

    for i in range(rows):
        for start in range(0, cols, block_size):
            end = min(start + block_size, cols)
            b_len = end - start
            k = min(keep_per_block, b_len)
            idxs = list(range(start, end))
            # OBS saliency: 0.5 * w^2 * h_jj
            ranked = sorted(idxs, key=lambda j: (-0.5 * (w[i][j] ** 2) * h[j], j))
            kept = set(ranked[:k])
            dropped = [j for j in idxs if j not in kept]

            for j in kept:
                mask[i][j] = 1
            for j in dropped:
                pruned[i][j] = 0.0

            if obs_compensate and dropped and kept:
                # Redistribute dropped weighted sum across surviving entries proportionally
                # to inverse Hessian curvature so block mean activation is preserved.
                dropped_sum = math.fsum(w[i][j] * math.sqrt(h[j]) for j in dropped)
                inv_h_sum = math.fsum(1.0 / math.sqrt(h[j]) for j in kept)
                if inv_h_sum > 1e-12:
                    for j in kept:
                        pruned[i][j] += (dropped_sum / inv_h_sum) / math.sqrt(h[j])

            if b_len == block_size and sum(mask[i][start:end]) > keep_per_block:
                valid_pattern = False

        for j in range(cols):
            diff = pruned[i][j] - w[i][j]
            total_sq_err += diff * diff * h[j]

    zeros_count = sum(1 for i in range(rows) for j in range(cols) if mask[i][j] == 0)
    return Block24PruneResult(
        pruned_weight=pruned,
        mask=mask,
        block_size=block_size,
        keep_per_block=keep_per_block,
        sparsity_ratio=zeros_count / total_elems,
        valid_block_pattern=valid_pattern,
        reconstruction_mse=total_sq_err / total_elems,
        obs_compensated=obs_compensate,
    )


# ---------------------------------------------------------------------------
# 12. rope_positional_kernel
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoPEKernelResult:
    """Analytical Rotary Positional Embedding (RoPE) frequency kernel and caches."""

    dim: int
    seq_len: int
    mode: str
    base: float
    scale_factor: float
    attention_mscale: float
    inv_freq: Vector
    wavelengths: Vector
    cos_cache: Matrix
    sin_cache: Matrix
    max_aliased_pairs: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def rope_positional_kernel(
    dim: int,
    seq_len: int,
    *,
    base: float = 10000.0,
    scale_factor: float = 1.0,
    yarn_beta_fast: float = 32.0,
    yarn_beta_slow: float = 1.0,
    mode: str = "ntk",
) -> RoPEKernelResult:
    """Synthesize analytical RoPE frequencies and cos/sin caches for context extension.

    Supported modes: ``"standard"``, ``"linear"``, ``"ntk"``, ``"yarn"``.
    """
    if dim < 2 or dim % 2 != 0:
        raise ValueError("dim must be an even integer >= 2")
    if seq_len < 1:
        raise ValueError("seq_len must be >= 1")
    if base <= 1.0:
        raise ValueError("base must be > 1.0")
    if scale_factor < 1.0:
        raise ValueError("scale_factor must be >= 1.0")
    if mode not in ("standard", "linear", "ntk", "yarn"):
        raise ValueError(f"Unsupported RoPE mode: {mode!r}")

    half = dim // 2
    effective_base = base
    if mode == "ntk" and scale_factor > 1.0 and dim > 2:
        effective_base = base * (scale_factor ** (dim / (dim - 2)))

    inv_freq: Vector = []
    for k in range(half):
        freq = 1.0 / (effective_base ** ((2.0 * k) / dim))
        if mode == "linear" and scale_factor > 1.0:
            freq /= scale_factor
        elif mode == "yarn" and scale_factor > 1.0:
            wavelength = (2.0 * math.pi) / freq
            orig_ctx = max(seq_len / scale_factor, 1.0)
            ratio = orig_ctx / wavelength
            if ratio <= yarn_beta_slow:
                ramp = 0.0
            elif ratio >= yarn_beta_fast:
                ramp = 1.0
            else:
                ramp = (ratio - yarn_beta_slow) / max(yarn_beta_fast - yarn_beta_slow, 1e-9)
            freq = freq * (ramp + (1.0 - ramp) / scale_factor)
        inv_freq.append(freq)

    wavelengths = [(2.0 * math.pi) / f for f in inv_freq]
    mscale = (0.1 * math.log(scale_factor) + 1.0) if (mode == "yarn" and scale_factor > 1.0) else 1.0

    cos_cache: Matrix = []
    sin_cache: Matrix = []
    for pos in range(seq_len):
        cos_row = [math.cos(pos * f) * mscale for f in inv_freq]
        sin_row = [math.sin(pos * f) * mscale for f in inv_freq]
        cos_cache.append(cos_row)
        sin_cache.append(sin_row)

    aliased = sum(1 for wl in wavelengths if wl < 2.0)
    return RoPEKernelResult(
        dim=dim,
        seq_len=seq_len,
        mode=mode,
        base=effective_base,
        scale_factor=scale_factor,
        attention_mscale=mscale,
        inv_freq=inv_freq,
        wavelengths=wavelengths,
        cos_cache=cos_cache,
        sin_cache=sin_cache,
        max_aliased_pairs=aliased,
    )


def apply_rope(vec: Sequence[float] | Any, pos: int, kernel: RoPEKernelResult) -> Vector:
    """Apply rotary position embedding from a ``RoPEKernelResult`` to a single vector."""
    x = to_vector(vec)
    if len(x) != kernel.dim:
        raise ValueError(f"vec length {len(x)} != kernel.dim {kernel.dim}")
    if not (0 <= pos < kernel.seq_len):
        raise IndexError(f"pos {pos} out of range [0, {kernel.seq_len})")
    cos_r = kernel.cos_cache[pos]
    sin_r = kernel.sin_cache[pos]
    half = kernel.dim // 2
    out = [0.0] * kernel.dim
    for k in range(half):
        x0 = x[2 * k]
        x1 = x[2 * k + 1]
        c = cos_r[k]
        s = sin_r[k]
        out[2 * k] = x0 * c - x1 * s
        out[2 * k + 1] = x0 * s + x1 * c
    return out


# ---------------------------------------------------------------------------
# inspect_delta_patch
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TensorDeltaSummary:
    name: str
    shape: tuple[int, int]
    frobenius_delta: float
    base_frobenius: float
    relative_norm: float
    max_abs_delta: float
    nonzero_fraction: float
    effective_rank: float
    delta_sha256: str


@dataclass(frozen=True)
class DeltaPatchReport:
    """Structured audit report over a weight-space delta patch."""

    tensor_count: int
    modified_tensors: int
    total_frobenius_delta: float
    max_relative_norm: float
    patch_sha256: str
    top_changed: list[str]
    tensors: list[TensorDeltaSummary]
    flags: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inspect_delta_patch(
    base_weights: Mapping[str, Sequence[Sequence[float]] | Any],
    edited_weights: Mapping[str, Sequence[Sequence[float]] | Any],
    *,
    top_k: int = 5,
    max_safe_rel_norm: float = 0.25,
) -> DeltaPatchReport:
    """Inspect a candidate weight-space patch before committing or publishing."""
    keys = sorted(set(base_weights.keys()) | set(edited_weights.keys()))
    if not keys:
        raise ValueError("base_weights and edited_weights must be non-empty")

    summaries: list[TensorDeltaSummary] = []
    flags: list[str] = []
    digest_inputs: list[tuple[str, str]] = []

    for name in keys:
        if name not in base_weights or name not in edited_weights:
            raise KeyError(f"Tensor {name!r} missing from base_weights or edited_weights")
        wb = to_matrix(base_weights[name])
        we = to_matrix(edited_weights[name])
        if shape(wb) != shape(we):
            raise ValueError(f"Tensor {name!r} shape mismatch: {shape(wb)} vs {shape(we)}")
        delta = sub_matrices(we, wb)
        d_frob = frobenius_norm(delta)
        b_frob = frobenius_norm(wb)
        rel = (d_frob / b_frob) if b_frob > 0.0 else (0.0 if d_frob == 0.0 else float("inf"))
        flat = [abs(x) for row in delta for x in row]
        max_abs = max(flat) if flat else 0.0
        nz_frac = sum(1 for x in flat if x > 1e-12) / max(len(flat), 1)
        svals, _ = singular_values_and_top_left(delta)
        s_sum = math.fsum(svals)
        if s_sum > 1e-12:
            p_s = [s / s_sum for s in svals if s > 1e-15]
            eff_rank = math.exp(-math.fsum(p * math.log(p) for p in p_s))
        else:
            eff_rank = 0.0
        d_sha = matrix_digest(delta)
        digest_inputs.append((name, d_sha))

        if rel > max_safe_rel_norm:
            flags.append(f"{name}: relative_norm={rel:.4f} exceeds max_safe_rel_norm={max_safe_rel_norm}")

        summaries.append(
            TensorDeltaSummary(
                name=name,
                shape=shape(wb),
                frobenius_delta=d_frob,
                base_frobenius=b_frob,
                relative_norm=rel,
                max_abs_delta=max_abs,
                nonzero_fraction=nz_frac,
                effective_rank=eff_rank,
                delta_sha256=d_sha,
            )
        )

    modified = sum(1 for s in summaries if s.frobenius_delta > 1e-12)
    total_frob = math.sqrt(math.fsum(s.frobenius_delta**2 for s in summaries))
    max_rel = max((s.relative_norm for s in summaries if math.isfinite(s.relative_norm)), default=0.0)
    top_changed = [s.name for s in sorted(summaries, key=lambda s: (-s.frobenius_delta, s.name))[:top_k]]

    return DeltaPatchReport(
        tensor_count=len(summaries),
        modified_tensors=modified,
        total_frobenius_delta=total_frob,
        max_relative_norm=max_rel,
        patch_sha256=canonical_digest(digest_inputs),
        top_changed=top_changed,
        tensors=summaries,
        flags=flags,
    )


# ---------------------------------------------------------------------------
# AtomicRollbackStore
# ---------------------------------------------------------------------------


@dataclass
class RollbackTransaction:
    tx_id: str
    label: str
    created_at: float
    status: str  # "open" | "committed" | "rolled_back"
    snapshot_digest: str
    tensor_names: list[str] = field(default_factory=list)


class AtomicRollbackStore:
    """Transactional snapshot and atomic rollback store for weight-space edits.

    Supports pure in-memory transactions as well as crash-safe atomic disk persistence
    (via temporary file write + ``os.replace``) when ``store_dir`` is provided.
    """

    def __init__(self, store_dir: str | Path | None = None) -> None:
        self._store_dir = Path(store_dir) if store_dir is not None else None
        if self._store_dir is not None:
            self._store_dir.mkdir(parents=True, exist_ok=True)
        self._snapshots: dict[str, dict[str, Matrix]] = {}
        self._transactions: dict[str, RollbackTransaction] = {}

    def begin_transaction(
        self,
        label: str,
        weights: Mapping[str, Sequence[Sequence[float]] | Any],
    ) -> RollbackTransaction:
        """Capture an immutable deep snapshot of weights and open a rollback transaction."""
        tx_id = f"tx-{uuid.uuid4().hex[:12]}"
        snap = {name: clone_matrix(to_matrix(mat)) for name, mat in weights.items()}
        digest = canonical_digest({k: matrix_digest(v) for k, v in sorted(snap.items())})
        tx = RollbackTransaction(
            tx_id=tx_id,
            label=label,
            created_at=time.time(),
            status="open",
            snapshot_digest=digest,
            tensor_names=sorted(snap.keys()),
        )
        self._snapshots[tx_id] = snap
        self._transactions[tx_id] = tx
        if self._store_dir is not None:
            self._persist_atomic(tx, snap)
        return tx

    def _persist_atomic(self, tx: RollbackTransaction, snap: dict[str, Matrix]) -> None:
        assert self._store_dir is not None
        payload = {"tx": asdict(tx), "weights": snap}
        target = self._store_dir / f"{tx.tx_id}.json"
        fd, tmp_name = tempfile.mkstemp(dir=self._store_dir, prefix=f".{tx.tx_id}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, separators=(",", ":"), allow_nan=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def verify_integrity(self, tx_id: str) -> bool:
        """Verify snapshot SHA-256 integrity for a transaction."""
        tx = self._transactions[tx_id]
        snap = self._load_snapshot(tx_id)
        digest = canonical_digest({k: matrix_digest(v) for k, v in sorted(snap.items())})
        return digest == tx.snapshot_digest

    def _load_snapshot(self, tx_id: str) -> dict[str, Matrix]:
        if tx_id in self._snapshots:
            return self._snapshots[tx_id]
        if self._store_dir is not None:
            path = self._store_dir / f"{tx_id}.json"
            if path.exists():
                raw = json.loads(path.read_text(encoding="utf-8"))
                return {k: to_matrix(v) for k, v in raw["weights"].items()}
        raise KeyError(f"Unknown rollback transaction: {tx_id!r}")

    def commit(self, tx_id: str) -> RollbackTransaction:
        """Mark an open transaction as committed."""
        tx = self._transactions[tx_id]
        if tx.status != "open":
            raise RuntimeError(f"Cannot commit transaction {tx_id} in state {tx.status!r}")
        tx.status = "committed"
        return tx

    def rollback(
        self,
        tx_id: str,
        target_weights: dict[str, Matrix] | None = None,
    ) -> dict[str, Matrix]:
        """Atomically restore weights to their exact pre-edit snapshot."""
        tx = self._transactions[tx_id]
        if not self.verify_integrity(tx_id):
            raise RuntimeError(f"Snapshot integrity check failed for transaction {tx_id}")
        restored = {k: clone_matrix(v) for k, v in self._load_snapshot(tx_id).items()}
        if target_weights is not None:
            target_weights.clear()
            target_weights.update(restored)
        tx.status = "rolled_back"
        return restored

    def list_transactions(self) -> list[RollbackTransaction]:
        return list(self._transactions.values())

    @contextmanager
    def transaction(
        self,
        label: str,
        weights: dict[str, Matrix],
    ) -> Iterator[RollbackTransaction]:
        """Context manager that rolls back ``weights`` automatically on any exception."""
        tx = self.begin_transaction(label, weights)
        try:
            yield tx
            if tx.status == "open":
                self.commit(tx.tx_id)
        except Exception:
            self.rollback(tx.tx_id, target_weights=weights)
            raise


# ---------------------------------------------------------------------------
# MCP Tool Schemas (parity with native Rust `gen wsp` MCP surface)
# ---------------------------------------------------------------------------


def mcp_tool_schemas() -> list[dict[str, Any]]:
    """Return canonical MCP JSON-Schema tool definitions for all WSP primitives."""
    return [
        {
            "name": "wsp_dominant_layer_prefix",
            "description": "Identify the dominant layer prefix concentrating signal/residual energy.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "layer_scores": {"type": "array", "items": {"type": "number"}},
                    "top_k": {"type": "integer", "minimum": 1, "default": 3},
                    "energy_threshold": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.8},
                },
                "required": ["layer_scores"],
            },
        },
        {
            "name": "wsp_contrast_residual_profile",
            "description": "Compute per-layer contrastive steering vectors and Fisher separability.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "positive_acts": {"type": "object"},
                    "negative_acts": {"type": "object"},
                    "normalize": {"type": "boolean", "default": True},
                    "top_k": {"type": "integer", "minimum": 1, "default": 5},
                },
                "required": ["positive_acts", "negative_acts"],
            },
        },
        {
            "name": "wsp_residual_rank1_edit",
            "description": "Apply a bounded rank-1 edit to a projection weight matrix.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "weight": {"type": "array"},
                    "direction_out": {"type": "array", "items": {"type": "number"}},
                    "direction_in": {"type": "array", "items": {"type": "number"}},
                    "alpha": {"type": "number", "default": 1.0},
                    "max_rel_norm": {"type": "number", "default": 0.05},
                },
                "required": ["weight", "direction_out", "direction_in"],
            },
        },
        {
            "name": "wsp_linearized_swiglu_steer",
            "description": "Apply first-order linearized steering through a gated SwiGLU MLP block.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "w_gate": {"type": "array"},
                    "w_up": {"type": "array"},
                    "w_down": {"type": "array"},
                    "input_vec": {"type": "array", "items": {"type": "number"}},
                    "target_delta": {"type": "array", "items": {"type": "number"}},
                    "step_size": {"type": "number", "default": 1.0},
                    "damping": {"type": "number", "default": 1e-6},
                },
                "required": ["w_gate", "w_up", "w_down", "input_vec", "target_delta"],
            },
        },
        {
            "name": "wsp_nullspace_projected_edit",
            "description": "Neural Edit: project weight delta into P_null(C_align) with optional Fisher weighting and leak < 1e-12 certification.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "weight": {"type": "array"},
                    "raw_delta": {"type": "array"},
                    "c_align": {"type": "array"},
                    "fisher_diag": {"type": "array", "items": {"type": "number"}},
                    "alpha": {"type": "number", "default": 1.0},
                    "leak_threshold": {"type": "number", "default": 1e-12},
                },
                "required": ["weight", "raw_delta", "c_align"],
            },
        },
        {
            "name": "wsp_gdn_timescale_tune",
            "description": "Tune Gated DeltaNet / SSM recurrence decay logits to target memory half-life.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "decay_logits": {"type": "array", "items": {"type": "number"}},
                    "target_half_life": {"type": "number"},
                    "dt": {"type": "number", "default": 1.0},
                    "blend": {"type": "number", "default": 1.0},
                },
                "required": ["decay_logits", "target_half_life"],
            },
        },
        {
            "name": "wsp_moe_expert_attribute_and_shard",
            "description": "Attribute MoE routing load and compute a balanced shard placement plan.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "router_logits": {"type": "array"},
                    "expert_norms": {"type": "array", "items": {"type": "number"}},
                    "top_k": {"type": "integer", "default": 2},
                    "num_shards": {"type": "integer", "default": 2},
                },
                "required": ["router_logits"],
            },
        },
        {
            "name": "wsp_weight_oracle_diagnostics",
            "description": "Run 17 static spectral and backdoor/trojan probes directly on model weights.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "weights": {"type": "object"},
                    "reference_weights": {"type": "object"},
                },
                "required": ["weights"],
            },
        },
        {
            "name": "wsp_analytical_scale_migrate",
            "description": "Exact invariance-preserving channel scale migration between consecutive layers.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "w_in": {"type": "array"},
                    "w_out": {"type": "array"},
                    "activation_scales": {"type": "array", "items": {"type": "number"}},
                    "alpha": {"type": "number", "default": 0.5},
                },
                "required": ["w_in", "w_out"],
            },
        },
        {
            "name": "wsp_dead_neuron_certify_prune",
            "description": "Certify and prune dead/dormant MLP neurons within a guaranteed output error bound.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "w_up": {"type": "array"},
                    "w_down": {"type": "array"},
                    "activation_max_abs": {"type": "array", "items": {"type": "number"}},
                    "threshold": {"type": "number", "default": 1e-5},
                    "l1_cert_bound": {"type": "number", "default": 1e-4},
                },
                "required": ["w_up", "w_down", "activation_max_abs"],
            },
        },
        {
            "name": "wsp_block_2_4_obs_prune",
            "description": "Structured 2:4 (or N:M) Optimal Brain Surgeon block pruning.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "weight": {"type": "array"},
                    "hessian_diag": {"type": "array", "items": {"type": "number"}},
                    "block_size": {"type": "integer", "default": 4},
                    "keep_per_block": {"type": "integer", "default": 2},
                    "obs_compensate": {"type": "boolean", "default": True},
                },
                "required": ["weight"],
            },
        },
        {
            "name": "wsp_rope_positional_kernel",
            "description": "Analytical RoPE frequency kernel synthesis (standard, linear, ntk, yarn).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "dim": {"type": "integer"},
                    "seq_len": {"type": "integer"},
                    "base": {"type": "number", "default": 10000.0},
                    "scale_factor": {"type": "number", "default": 1.0},
                    "mode": {"type": "string", "enum": ["standard", "linear", "ntk", "yarn"], "default": "ntk"},
                },
                "required": ["dim", "seq_len"],
            },
        },
        {
            "name": "wsp_inspect_delta_patch",
            "description": "Audit a weight-space delta patch with norms, effective rank, and SHA-256 digest.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "base_weights": {"type": "object"},
                    "edited_weights": {"type": "object"},
                    "top_k": {"type": "integer", "default": 5},
                    "max_safe_rel_norm": {"type": "number", "default": 0.25},
                },
                "required": ["base_weights", "edited_weights"],
            },
        },
        {
            "name": "wsp_atomic_rollback",
            "description": "Manage transactional weight snapshots and atomic rollback.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["begin", "commit", "rollback", "verify", "list"]},
                    "tx_id": {"type": "string"},
                    "label": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    ]
