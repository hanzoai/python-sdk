"""Wilson interval, exact paired McNemar, efficiency and attribution.

Mirrors ``src/rsi/stats.rs``; ``spec/fixtures/stats.json`` is the contract.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

Z95 = 1.959963984540054

ARMS = ("frozen_baseline", "rag", "persistent_memory", "neural_edit", "harness_evolution", "unrestricted_combined")


def wilson_ci_95(passes: int, total: int) -> dict[str, Any]:
    """With no items nothing is known: the interval is all of ``[0, 1]``, not a point at zero."""
    if total == 0:
        return {"passes": 0, "total": 0, "rate": 0.0, "lower": 0.0, "upper": 1.0}
    z2 = Z95 * Z95
    n = float(total)
    p = min(passes, total) / n
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (Z95 / denom) * math.sqrt((p * (1.0 - p) / n) + (z2 / (4.0 * n * n)))
    return {
        "passes": passes,
        "total": total,
        "rate": p,
        "lower": min(max(center - half, 0.0), 1.0),
        "upper": min(max(center + half, 0.0), 1.0),
    }


def _exact_two_sided_p(k_small: int, n: int) -> float:
    if n == 0:
        return 1.0
    tail = sum(math.exp(math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) - n * math.log(2.0)) for k in range(k_small + 1))
    return min(2.0 * tail, 1.0)


def paired_mcnemar(pairs: Sequence[tuple[bool, bool]]) -> dict[str, Any]:
    """Exact paired McNemar over ``(baseline_pass, candidate_pass)`` pairs."""
    n11 = sum(1 for b, c in pairs if b and c)
    b = sum(1 for base, cand in pairs if base and not cand)
    c = sum(1 for base, cand in pairs if not base and cand)
    n00 = sum(1 for base, cand in pairs if not base and not cand)
    disc = b + c
    chi2 = 0.0 if disc == 0 else max(abs(b - c) - 1.0, 0.0) ** 2 / disc
    total = max(len(pairs), 1)
    lower, upper = _paired_difference_ci(n11, b, c, n00)
    return {
        "n11": n11,
        "baseline_only_b": b,
        "candidate_only_c": c,
        "n00": n00,
        "chi2_corrected": chi2,
        "exact_p_value": _exact_two_sided_p(min(b, c), disc),
        "delta_pp": ((n11 + c) / total - (n11 + b) / total) * 100.0,
        "delta_pp_lower": lower * 100.0,
        "delta_pp_upper": upper * 100.0,
    }


def _paired_difference_ci(n11: int, b: int, c: int, n00: int) -> tuple[float, float]:
    """Newcombe (1998, method 10, corrected phi) 95% interval for ``p_candidate - p_baseline``, as fractions. It has
    width when no pair disagrees, which a Wald interval would not."""
    n = n11 + b + c + n00
    if n == 0:
        return -1.0, 1.0
    p_base, p_cand = (n11 + b) / n, (n11 + c) / n
    base, cand = wilson_ci_95(n11 + b, n), wilson_ci_95(n11 + c, n)
    margins = float(n11 + b) * (c + n00) * (n11 + c) * (b + n00)
    if margins > 0:
        # Newcombe's corrected phi: the continuity correction takes n/2 off a positive ad - bc, and a
        # product that does not pass n/2 counts as none, so a table with no disagreement keeps a width.
        prod = n11 * n00 - b * c
        corrected = prod - n / 2 if prod > n / 2 else (0.0 if prod >= 0 else float(prod))
        phi = corrected / math.sqrt(margins)
    else:
        phi = 0.0
    diff = p_cand - p_base
    lower_gap = max((p_cand - cand["lower"]) ** 2 + (base["upper"] - p_base) ** 2 - 2.0 * phi * (p_cand - cand["lower"]) * (base["upper"] - p_base), 0.0)
    upper_gap = max((cand["upper"] - p_cand) ** 2 + (p_base - base["lower"]) ** 2 - 2.0 * phi * (cand["upper"] - p_cand) * (p_base - base["lower"]), 0.0)
    return max(diff - math.sqrt(lower_gap), -1.0), min(diff + math.sqrt(upper_gap), 1.0)


MIN_PAIRED_ITEMS = 20
MIN_DISCORDANT_PAIRS = 6


class ComparisonRefused(ValueError):
    """A comparison that cannot be made: ``code`` is ``self_paired``, ``too_few_items`` or ``baseline_zero``."""

    def __init__(self, code: str) -> None:
        super().__init__(f"comparison refused: {code}")
        self.code = code


def compare(pairs: Sequence[tuple[bool, bool, bool]]) -> dict[str, Any]:
    """Paired McNemar over ``(baseline, candidate, same_run)``: ``{"mcnemar": ..., "inconclusive": ...}``.

    Any pair that is one run read twice (the two rows share a model call), fewer than ``MIN_PAIRED_ITEMS``
    items and a baseline that passes nothing (a floor, not a model) are refused with ``ComparisonRefused``,
    in that order. Fewer than ``MIN_DISCORDANT_PAIRS`` pairs on which the arms differ is not refused: the
    comparison is returned with its counts, p and interval, and ``inconclusive`` true."""
    if any(same for _, _, same in pairs):
        raise ComparisonRefused("self_paired")
    if len(pairs) < MIN_PAIRED_ITEMS:
        raise ComparisonRefused("too_few_items")
    if not any(base for base, _, _ in pairs):
        raise ComparisonRefused("baseline_zero")
    mcnemar = paired_mcnemar([(base, cand) for base, cand, _ in pairs])
    return {"mcnemar": mcnemar, "inconclusive": mcnemar["baseline_only_b"] + mcnemar["candidate_only_c"] < MIN_DISCORDANT_PAIRS}


def compute_efficiency(arm_usd: float | None, arm_kwh: float | None, baseline_usd: float | None, baseline_kwh: float | None, delta_pp: float | None) -> dict[str, Any]:
    """Incremental cost over the baseline per percentage point gained; ``None`` without a known gain or with an unknown cost.
    ``delta_pp`` is ``None`` when there is no decided comparison: unknown, never zero."""

    def per_pp(arm: float | None, base: float | None) -> float | None:
        if arm is None or base is None or delta_pp is None or delta_pp <= 1e-9:
            return None
        return max(arm - base, 0.0) / delta_pp

    return {
        "total_usd": arm_usd,
        "total_kwh": arm_kwh,
        "delta_pp_vs_baseline": delta_pp,
        "usd_per_pp": per_pp(arm_usd, baseline_usd),
        "kwh_per_pp": per_pp(arm_kwh, baseline_kwh),
    }


def attribution(rates: Mapping[str, float]) -> dict[str, float] | None:
    """Split the combined arm's gain over the frozen baseline into weight, system and interaction.
    ``None`` unless every arm has a rate: a missing arm is unknown, not 0%."""
    if any(arm not in rates for arm in ARMS):
        return None

    def pct(arm: str) -> float:
        return rates[arm] * 100.0

    base = pct("frozen_baseline")
    comb = pct("unrestricted_combined")
    w_gain = pct("neural_edit") - base
    rag = pct("rag") - base
    mem = pct("persistent_memory") - base
    harn = pct("harness_evolution") - base
    total = comb - base
    sys_add = rag + mem + harn
    interaction = total - w_gain - sys_add
    if abs(total) > 1e-9:
        shares = (w_gain / total, sys_add / total, interaction / total)
    else:
        shares = (0.0, 0.0, 0.0)
    return {
        "baseline_rate_pp": base,
        "combined_rate_pp": comb,
        "total_gain_pp": total,
        "weight_gain_pp": w_gain,
        "rag_gain_pp": rag,
        "persistent_memory_gain_pp": mem,
        "harness_evolution_gain_pp": harn,
        "system_best_single_gain_pp": max(rag, mem, harn),
        "system_additive_gain_pp": sys_add,
        "interaction_synergy_pp": interaction,
        "weight_share": shares[0],
        "system_share": shares[1],
        "interaction_share": shares[2],
    }
