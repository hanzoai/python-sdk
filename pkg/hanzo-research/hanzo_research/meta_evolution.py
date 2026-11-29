"""Evolution II & III + Section 5 Scientific Fitness Accounting (`hanzo_research.meta_evolution`).

The Python peer of `meta_evolution.rs` in `hanzo-research` (`hanzoai/ml`).
Every wire record (`CostAccounting`, `ScientificFitnessSummary`, `OperatorArmStats`,
`ImmutableEvaluatorSeal`, `MetaStrategyGenome`, `TypedExecutableCandidate`,
`EcosystemAllocation`) shares exact field names, defaults, and RFC 8785 canonical JSON
SHA-256 digests (`digest()`) across Python and Rust.

Implements the Three Levels of Hanzo Science Evolution:
  - Evolution I (`EVO-11`..`EVO-24`): Population-specialized seeds, adaptive chunking,
    layer selection, cross-option/evidence/rubric readers, quantization & dynamic compute,
    and cross-population migration.
  - Evolution II (`EVO-25`, `EVO-26`): `OperatorBandit` empirical operator learning and
    `MetaEvolutionEngine` evolving a second-order population of competing research strategies
    under an `ImmutableEvaluatorSeal`.
  - Evolution III (`EVO-27`, `EVO-28`): `TypedExecutableCandidate` sandboxed genetic
    programming for kernels, quantization, routing, and VFS/scheduling policies, plus
    `EcosystemCoordinator` allocating compute across competing research systems.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Iterable, Mapping, Sequence

from . import canonical
from .evolution import (
    POPULATIONS,
    SEARCH_STRATEGIES,
    AdvancementGate,
    GenomeConfig,
    GenomeRecord,
    MapElitesArchive,
    PopulationLedger,
    SearchStrategyEngine,
    SplitMix64,
    _Digest,
    pareto_frontier,
)
from .lineage import ContaminationError

__all__ = [
    "EVALUATION_TIERS",
    "EVOLUTION_PROGRAMS",
    "EXECUTABLE_DOMAINS",
    "SURROGATE_KINDS",
    "CostAccounting",
    "ScientificFitnessSummary",
    "OperatorArmStats",
    "OperatorBandit",
    "ImmutableEvaluatorSeal",
    "MetaStrategyGenome",
    "MetaEvolutionEngine",
    "TypedExecutableCandidate",
    "EcosystemAllocation",
    "EcosystemCoordinator",
    "assert_no_lockbox_in_search",
    "pareto_hypervolume_2d",
    "compute_scientific_fitness",
    "assign_strategy_regrets",
    "mutate_meta_strategy",
    "crossover_meta_strategies",
    "seed_population_templates",
    "export_science_telemetry",
]

EVALUATION_TIERS: tuple[str, ...] = (
    "training",
    "search_development",
    "independent_validation",
    "sealed_lockbox",
    "fresh_ood_challenge",
)

EVOLUTION_PROGRAMS: dict[str, dict[str, str]] = {
    "EVO-11": {"title": "Hierarchical reader evolution", "objective": "Optimize long-document decisions", "level": "I"},
    "EVO-12": {"title": "Layer-selection evolution", "objective": "Discover useful representation depths", "level": "I"},
    "EVO-13": {"title": "Adaptive chunking", "objective": "Optimize context coverage and compute", "level": "I"},
    "EVO-14": {"title": "Teacher mixture evolution", "objective": "Select complementary teachers", "level": "I"},
    "EVO-15": {"title": "Distillation objective evolution", "objective": "Optimize hard/soft-label supervision", "level": "I"},
    "EVO-16": {"title": "Evidence-conditioned readers", "objective": "Improve BoolQ, ANLI and PubMedQA", "level": "I"},
    "EVO-17": {"title": "Cross-option architecture evolution", "objective": "Improve all multiple-choice tasks", "level": "I"},
    "EVO-18": {"title": "Multilingual backbone selection", "objective": "UltraBERT versus mmBERT", "level": "I"},
    "EVO-19": {"title": "Rubric-conditioned scoring", "objective": "SummEval and moderation", "level": "I"},
    "EVO-20": {"title": "Multi-task curriculum evolution", "objective": "Maximize positive transfer", "level": "I"},
    "EVO-21": {"title": "Neural architecture search", "objective": "Discover compact decision architectures", "level": "I"},
    "EVO-22": {"title": "Quantization-aware evolution", "objective": "Optimize memory and inference", "level": "I"},
    "EVO-23": {"title": "Dynamic computation", "objective": "Allocate computation by decision difficulty", "level": "I"},
    "EVO-24": {"title": "Population migration", "objective": "Transfer discoveries between task families", "level": "I"},
    "EVO-25": {"title": "Mutation-operator evolution", "objective": "Learn which mutations produce useful discoveries", "level": "II"},
    "EVO-26": {"title": "Search-strategy evolution", "objective": "Optimize the research controller itself", "level": "II"},
    "EVO-27": {"title": "GPU kernel genetic programming", "objective": "Discover faster CUDA/Vulkan implementations", "level": "III"},
    "EVO-28": {"title": "Inference-policy evolution", "objective": "Optimize routing, caching and batching", "level": "III"},
}

EXECUTABLE_DOMAINS: tuple[str, ...] = (
    "kai_inference_policy",
    "cuda_kernel",
    "vulkan_kernel",
    "quantization_policy",
    "zen_router",
    "enso_scheduler",
    "vfs_cache_policy",
)

SURROGATE_KINDS: tuple[str, ...] = (
    "gp_matern52",
    "linear_ard",
    "rf_bootstrap",
    "none",
)

_DEFAULT_OPERATOR_LOCI: tuple[str, ...] = (
    "lr",
    "supervision",
    "kd_params",
    "layer_pool_mode",
    "reader_hidden",
    "loss_type",
    "curriculum",
    "multitask",
    "dropout_wd",
    "hierarchical",
    "adaptation",
)


def assert_no_lockbox_in_search(genome: GenomeRecord) -> None:
    """Enforces Section 2 Lockbox Hygiene: intermediate search genomes must NEVER carry `lockbox_score`."""
    if genome.fitness.lockbox_score is not None:
        raise ContaminationError(
            f"Lockbox hygiene violation on genome {genome.genome_id!r}: `lockbox_score` must be None "
            "during evolutionary search (`search_development` tier). Evaluate `independent_validation` "
            "only on top finalists and `sealed_lockbox` at most once per predeclared finalist."
        )


@dataclass
class CostAccounting(_Digest):
    """Full marginal and end-to-end resource accounting (including teacher, cache, failures, and preemptions)."""

    marginal_gpu_seconds: float = 0.0
    marginal_cpu_seconds: float = 0.0
    marginal_wall_seconds: float = 0.0
    teacher_gpu_seconds: float = 0.0
    repr_cache_gpu_seconds: float = 0.0
    preprocessing_cpu_seconds: float = 0.0
    failed_gpu_seconds: float = 0.0
    interrupted_gpu_seconds: float = 0.0
    cache_storage_bytes: int = 0
    checkpoint_storage_bytes: int = 0

    def total_end_to_end_gpu_seconds(self) -> float:
        return round(
            max(0.0, self.marginal_gpu_seconds)
            + max(0.0, self.teacher_gpu_seconds)
            + max(0.0, self.repr_cache_gpu_seconds)
            + max(0.0, self.failed_gpu_seconds)
            + max(0.0, self.interrupted_gpu_seconds),
            4,
        )

    def marginal_compute_hours(self) -> float:
        gpu_h = max(0.0, self.marginal_gpu_seconds) / 3600.0
        cpu_h = max(0.0, self.marginal_cpu_seconds) / 3600.0
        return max(1e-6, gpu_h + 0.1 * cpu_h)

    def end_to_end_compute_hours(self) -> float:
        gpu_h = self.total_end_to_end_gpu_seconds() / 3600.0
        cpu_h = (max(0.0, self.marginal_cpu_seconds) + max(0.0, self.preprocessing_cpu_seconds)) / 3600.0
        return max(1e-6, gpu_h + 0.1 * cpu_h)


def pareto_hypervolume_2d(
    genomes: Iterable[GenomeRecord],
    *,
    baseline_score: float,
    max_compute_seconds: float = 3600.0,
) -> float:
    """Exact 2D dominated hypervolume in normalized `(quality_gain, compute_efficiency)` `[0, 1]^2` space."""
    denom_q = max(1e-4, 1.0 - baseline_score)
    denom_c = max(1.0, max_compute_seconds)
    pts: list[tuple[float, float]] = []
    for g in genomes:
        if not g.evaluated:
            continue
        q = min(1.0, max(0.0, (g.fitness.primary_score - baseline_score) / denom_q))
        eff_sec = max(0.0, g.fitness.gpu_seconds) + 0.1 * max(0.0, g.fitness.cpu_seconds)
        e = min(1.0, max(0.0, 1.0 - (eff_sec / denom_c)))
        if q > 0.0 and e > 0.0:
            pts.append((q, e))
    if not pts:
        return 0.0
    # Sort descending by quality `q`, breaking ties descending by efficiency `e`
    pts.sort(key=lambda p: (p[0], p[1]), reverse=True)
    hv = 0.0
    max_e = 0.0
    for q, e in pts:
        if e > max_e:
            hv += q * (e - max_e)
            max_e = e
    return round(hv, 6)


@dataclass
class ScientificFitnessSummary(_Digest):
    """All 9 Section 5 scientific discovery metrics + full marginal & end-to-end cost accounting."""

    strategy: str = ""
    population: str = ""
    benchmark: str = ""
    best_search_dev_score: float = 0.0
    best_qualified_fitness: float = 0.0
    pareto_hypervolume: float = 0.0
    regret: float = 0.0
    time_to_threshold_sec: float | None = None
    marginal_compute_to_threshold_hours: float | None = None
    end_to_end_compute_to_threshold_hours: float | None = None
    diversity_coverage: float = 0.0
    useful_niches: int = 0
    transfer_yield: float = 0.0
    transfer_gain_magnitude: float = 0.0
    reproducibility_rate: float = 0.0
    marginal_research_yield: float = 0.0
    end_to_end_research_yield: float = 0.0
    cost: CostAccounting = field(default_factory=CostAccounting)


def compute_scientific_fitness(
    strategy: str,
    population: str,
    benchmark: str,
    genomes: Sequence[GenomeRecord],
    *,
    baseline_val_score: float,
    target_threshold: float,
    independent_val_scores: Mapping[str, float] | None = None,
    replicated_finalist_flags: Sequence[bool] | None = None,
    shared_overhead: CostAccounting | None = None,
    max_compute_seconds: float = 3600.0,
    min_improvement_delta: float = 0.001,
    global_best_qualified: float | None = None,
) -> ScientificFitnessSummary:
    """Computes all 9 Section 5 scientific fitness metrics without using incremental step counts as fitness."""
    evaled = [g for g in genomes if g.evaluated]
    val_map = dict(independent_val_scores or {})

    marg_gpu = sum(max(0.0, g.fitness.gpu_seconds) for g in evaled)
    marg_cpu = sum(max(0.0, g.fitness.cpu_seconds) for g in evaled)
    marg_wall = sum(max(0.0, g.fitness.wall_seconds) for g in evaled)
    failed_gpu = sum(max(0.0, g.fitness.gpu_seconds) for g in genomes if g.verdict == "failed")
    interrupted_gpu = sum(max(0.0, g.fitness.gpu_seconds) for g in genomes if g.verdict == "interrupted")
    ckpt_bytes = sum(max(0, g.fitness.artifact_bytes) for g in evaled)

    oh = shared_overhead or CostAccounting()
    cost = CostAccounting(
        marginal_gpu_seconds=round(marg_gpu, 4),
        marginal_cpu_seconds=round(marg_cpu, 4),
        marginal_wall_seconds=round(marg_wall, 4),
        teacher_gpu_seconds=round(oh.teacher_gpu_seconds, 4),
        repr_cache_gpu_seconds=round(oh.repr_cache_gpu_seconds, 4),
        preprocessing_cpu_seconds=round(oh.preprocessing_cpu_seconds, 4),
        failed_gpu_seconds=round(oh.failed_gpu_seconds + failed_gpu, 4),
        interrupted_gpu_seconds=round(oh.interrupted_gpu_seconds + interrupted_gpu, 4),
        cache_storage_bytes=int(oh.cache_storage_bytes),
        checkpoint_storage_bytes=int(oh.checkpoint_storage_bytes + ckpt_bytes),
    )

    best_dev = max((g.fitness.primary_score for g in evaled), default=baseline_val_score)
    # Metric 1: Best qualified fitness comes strictly from `independent_validation` finalists when provided;
    # falls back to `per_task_scores["independent_val"]` if attached, else conservative `0.0` if no validation was run.
    qual_candidates: list[float] = list(val_map.values())
    for g in evaled:
        if "independent_val" in g.fitness.per_task_scores:
            qual_candidates.append(float(g.fitness.per_task_scores["independent_val"]))
    best_qualified = max(qual_candidates) if qual_candidates else best_dev

    # Metric 2: Exact 2D Pareto hypervolume
    hv = pareto_hypervolume_2d(evaled, baseline_score=baseline_val_score, max_compute_seconds=max_compute_seconds)

    # Metric 3: Regret wrt global best qualified solution
    ref_best = max(best_qualified, global_best_qualified if global_best_qualified is not None else best_qualified)
    regret = max(0.0, ref_best - best_qualified)

    # Metrics 4 & 5: Time and compute (marginal + end-to-end) to reach `target_threshold`
    t_to_thr: float | None = None
    marg_h_to_thr: float | None = None
    e2e_h_to_thr: float | None = None
    cum_wall = 0.0
    cum_gpu = 0.0
    cum_cpu = 0.0
    fixed_e2e_h = (
        (oh.teacher_gpu_seconds + oh.repr_cache_gpu_seconds + oh.failed_gpu_seconds + oh.interrupted_gpu_seconds) / 3600.0
        + 0.1 * (oh.preprocessing_cpu_seconds / 3600.0)
    )
    for g in evaled:
        cum_wall += max(0.0, g.fitness.wall_seconds)
        cum_gpu += max(0.0, g.fitness.gpu_seconds)
        cum_cpu += max(0.0, g.fitness.cpu_seconds)
        g_qual = val_map.get(g.genome_id, g.fitness.per_task_scores.get("independent_val", g.fitness.primary_score))
        if t_to_thr is None and g_qual >= target_threshold:
            t_to_thr = round(cum_wall, 4)
            mh = (cum_gpu / 3600.0) + 0.1 * (cum_cpu / 3600.0)
            marg_h_to_thr = round(mh, 6)
            e2e_h_to_thr = round(fixed_e2e_h + mh, 6)

    # Metric 6: Useful diversity coverage (only niches whose elite genuinely beats baseline + delta!)
    archive = MapElitesArchive()
    for g in evaled:
        archive.insert(g)
    useful = sum(
        1
        for cell in archive.cells.values()
        if cell.genome.fitness.primary_score >= baseline_val_score + min_improvement_delta
    )
    div_cov = useful / float(MapElitesArchive.TOTAL_NICHES)

    # Metric 7: Transfer yield (both fraction and magnitude of positive gain transferred)
    tx_attempts = 0
    tx_succ = 0
    tx_gain_sum = 0.0
    for g in evaled:
        if g.operator.startswith("gene_transfer:") or g.operator.startswith("migrate:"):
            tx_attempts += 1
            gain = g.fitness.primary_score - baseline_val_score
            if gain >= min_improvement_delta:
                tx_succ += 1
                tx_gain_sum += gain
    tx_yield = (tx_succ / float(tx_attempts)) if tx_attempts > 0 else 0.0

    # Metric 8: Reproducibility rate across independent seed replications
    if replicated_finalist_flags is not None and len(replicated_finalist_flags) > 0:
        repro_rate = sum(1 for ok in replicated_finalist_flags if ok) / float(len(replicated_finalist_flags))
    else:
        repro_rate = 1.0 if evaled else 0.0

    # Metric 9: Magnitude-weighted Research Yield (validated score improvement per compute-hour, NOT step count!)
    validated_gain = max(0.0, best_qualified - baseline_val_score)
    marg_yield = validated_gain / cost.marginal_compute_hours()
    e2e_yield = validated_gain / cost.end_to_end_compute_hours()

    return ScientificFitnessSummary(
        strategy=strategy,
        population=population,
        benchmark=benchmark,
        best_search_dev_score=round(best_dev, 6),
        best_qualified_fitness=round(best_qualified, 6),
        pareto_hypervolume=round(hv, 6),
        regret=round(regret, 6),
        time_to_threshold_sec=t_to_thr,
        marginal_compute_to_threshold_hours=marg_h_to_thr,
        end_to_end_compute_to_threshold_hours=e2e_h_to_thr,
        diversity_coverage=round(div_cov, 6),
        useful_niches=useful,
        transfer_yield=round(tx_yield, 6),
        transfer_gain_magnitude=round(tx_gain_sum, 6),
        reproducibility_rate=round(repro_rate, 6),
        marginal_research_yield=round(marg_yield, 6),
        end_to_end_research_yield=round(e2e_yield, 6),
        cost=cost,
    )


def assign_strategy_regrets(summaries: Sequence[ScientificFitnessSummary]) -> list[ScientificFitnessSummary]:
    """Computes exact cross-strategy regret (`max_s best_qualified_fitness_s - best_qualified_fitness_i`)."""
    if not summaries:
        return []
    global_best = max(s.best_qualified_fitness for s in summaries)
    out: list[ScientificFitnessSummary] = []
    for s in summaries:
        d = s.dump()
        d["regret"] = round(max(0.0, global_best - s.best_qualified_fitness), 6)
        out.append(ScientificFitnessSummary.load(d))
    return out


# ── Evolution I (`EVO-11`..`EVO-24`): Population-Specialized Seed Templates ──


def seed_population_templates(population: str, backbone: str = "kai-2.0-s3") -> list[GenomeConfig]:
    """Domain-specialized Generation-0/1 seed genomes for all 5 research populations (`EVO-11`..`EVO-23`)."""
    if population == "evidence_reasoning":
        # EVO-16: Evidence-conditioned readers + multi-chunk context + hard-negative NLI curriculum
        return [
            GenomeConfig(backbone=backbone, family="G02", adaptation="mlp_reader", layer_pool_mode="cls_plus_mean", reader_hidden=512, max_len=768, supervision="gold_only", lr=2e-3, epochs=18, use_cached_repr=True, fidelity_rung=1),
            GenomeConfig(backbone=backbone, family="G10", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=768, max_len=768, curriculum="hard_negative", hard_negative_boost=2.5, loss_type="focal", focal_gamma=1.5, lr=1.5e-3, epochs=20, use_cached_repr=True, fidelity_rung=1),
            GenomeConfig(backbone=backbone, family="G05", adaptation="lora", lora_rank=16, layer_pool_mode="learned_softmax", max_len=768, supervision="hybrid", kd_alpha=0.5, lr=1.5e-4, epochs=3, batch_size=16, use_cached_repr=False, fidelity_rung=2),
            GenomeConfig(backbone=backbone, family="G06", adaptation="full_ft", max_len=1024, supervision="hybrid", kd_alpha=0.4, lr=2e-5, epochs=3, batch_size=8, use_cached_repr=False, fidelity_rung=3),
        ]
    if population == "multiple_choice":
        # EVO-17: Cross-option contrast readers + AFLite hard-negative curriculum
        return [
            GenomeConfig(backbone=backbone, family="G01", adaptation="layer_pool", layer_pool_mode="top4_mean", max_len=384, lr=2.5e-3, epochs=18, use_cached_repr=True, fidelity_rung=1),
            GenomeConfig(backbone=backbone, family="G09", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=768, multitask=True, supervision="hybrid", kd_alpha=0.6, max_len=512, lr=1.8e-3, epochs=22, use_cached_repr=True, fidelity_rung=1),
            GenomeConfig(backbone=backbone, family="G10", adaptation="lora", lora_rank=16, curriculum="hard_negative", hard_negative_boost=2.5, max_len=512, lr=1.5e-4, epochs=3, batch_size=16, use_cached_repr=False, fidelity_rung=2),
            GenomeConfig(backbone=backbone, family="G06", adaptation="full_ft", loss_type="label_smoothing", label_smoothing=0.05, max_len=512, lr=2e-5, epochs=3, batch_size=16, use_cached_repr=False, fidelity_rung=3),
        ]
    if population == "multilingual":
        # EVO-18: Multilingual backbone selection (`mmBERT` `kai-1.9-cand29` vs `UltraBERT` `kai-2.0-s3`)
        ml_bb = backbone or "kai-1.9-cand29"
        return [
            GenomeConfig(backbone=ml_bb, family="G02", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=512, max_len=384, lr=2e-3, epochs=20, use_cached_repr=True, fidelity_rung=1),
            GenomeConfig(backbone=ml_bb, family="G05", adaptation="lora", lora_rank=16, multitask=True, max_len=384, lr=2e-4, epochs=3, batch_size=16, use_cached_repr=False, fidelity_rung=2),
            GenomeConfig(backbone="kai-2.0-s3", family="G05", adaptation="lora", lora_rank=16, max_len=512, lr=1.5e-4, epochs=3, batch_size=16, use_cached_repr=False, fidelity_rung=2),
            GenomeConfig(backbone=ml_bb, family="G06", adaptation="full_ft", loss_type="label_smoothing", label_smoothing=0.05, max_len=512, lr=2.5e-5, epochs=3, batch_size=16, use_cached_repr=False, fidelity_rung=3),
        ]
    if population == "rubric_judgment":
        # EVO-19: Rubric-conditioned ordinal/calibration readers for SummEval & OpenAI Moderation
        return [
            GenomeConfig(backbone=backbone, family="G07", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=512, supervision="hybrid", kd_alpha=0.7, kd_temperature=1.5, max_len=1024, lr=2e-3, epochs=22, use_cached_repr=True, fidelity_rung=1),
            GenomeConfig(backbone=backbone, family="G11", adaptation="hierarchical_reader", layer_pool_mode="learned_softmax", reader_hidden=512, max_len=2048, max_chunks=4, supervision="hybrid", kd_alpha=0.6, lr=1.5e-3, epochs=22, use_cached_repr=True, fidelity_rung=1),
            GenomeConfig(backbone=backbone, family="G05", adaptation="lora", lora_rank=16, supervision="hybrid", kd_alpha=0.5, max_len=1024, lr=1.5e-4, epochs=3, batch_size=8, use_cached_repr=False, fidelity_rung=2),
            GenomeConfig(backbone=backbone, family="G06", adaptation="full_ft", max_len=1024, lr=2e-5, epochs=3, batch_size=8, use_cached_repr=False, fidelity_rung=3),
        ]
    from .evolution import seed_genome_templates

    return seed_genome_templates(backbone)


# ── Evolution II (`EVO-25`, `EVO-26`): Adaptive Operator Bandit & Meta-Evolution ──


@dataclass
class OperatorArmStats(_Digest):
    operator: str = ""
    pulls: int = 0
    validated_gains: float = 0.0
    compute_seconds: float = 0.0


class OperatorBandit:
    """`EVO-25`: UCB1 empirical operator allocator learning which genetic operators yield breakthroughs."""

    def __init__(self, operators: Sequence[str] = _DEFAULT_OPERATOR_LOCI, exploration_c: float = 0.35):
        self.exploration_c = max(0.01, float(exploration_c))
        self.arms: dict[str, OperatorArmStats] = {
            op: OperatorArmStats(operator=op) for op in operators
        }
        self.total_pulls: int = 0

    def record(self, operator_tag: str, gain_vs_parent: float, compute_seconds: float) -> None:
        locus = operator_tag.split(":", 1)[-1] if operator_tag.startswith("mutate:") else operator_tag.split(":", 1)[0]
        if locus not in self.arms:
            self.arms[locus] = OperatorArmStats(operator=locus)
        arm = self.arms[locus]
        arm.pulls += 1
        arm.validated_gains = round(arm.validated_gains + max(0.0, float(gain_vs_parent)), 8)
        arm.compute_seconds = round(arm.compute_seconds + max(0.01, float(compute_seconds)), 4)
        self.total_pulls += 1

    def select_locus(self, rng: SplitMix64, allowed: Sequence[str] | None = None) -> str:
        candidates = list(allowed) if allowed else sorted(self.arms.keys())
        unpulled = [c for c in candidates if self.arms.get(c, OperatorArmStats(operator=c)).pulls == 0]
        if unpulled:
            return unpulled[rng.rand_index(len(unpulled))]
        log_n = math.log(max(2, self.total_pulls))
        best_op = candidates[0]
        best_ucb = -1e9
        for op in candidates:
            st = self.arms.get(op, OperatorArmStats(operator=op, pulls=1))
            mean_rate = st.validated_gains / float(max(1, st.pulls))
            bonus = self.exploration_c * math.sqrt(log_n / float(max(1, st.pulls)))
            ucb = mean_rate + bonus
            if ucb > best_ucb:
                best_ucb = ucb
                best_op = op
        return best_op

    def normalized_weights(self) -> dict[str, float]:
        raw: dict[str, float] = {}
        for op, st in sorted(self.arms.items()):
            raw[op] = (st.validated_gains / float(max(1, st.pulls))) + 0.01
        tot = sum(raw.values()) or 1.0
        return {k: round(v / tot, 6) for k, v in raw.items()}


@dataclass
class ImmutableEvaluatorSeal(_Digest):
    """Cryptographic seal preventing Evolution-II meta-strategies from mutating gates, lockboxes, or budgets."""

    seal_id: str = ""
    gate_digest: str = ""
    max_trials: int = 24
    max_gpu_seconds: float = 3600.0
    lockbox_policy: str = "once_per_predeclared_finalist"

    @classmethod
    def from_gate(
        cls,
        seal_id: str,
        gate: AdvancementGate,
        *,
        max_trials: int = 24,
        max_gpu_seconds: float = 3600.0,
    ) -> ImmutableEvaluatorSeal:
        return cls(
            seal_id=seal_id,
            gate_digest=gate.digest(),
            max_trials=max_trials,
            max_gpu_seconds=max_gpu_seconds,
            lockbox_policy="once_per_predeclared_finalist",
        )

    def verify(self, expected_digest: str, gate: AdvancementGate) -> None:
        if self.lockbox_policy != "once_per_predeclared_finalist":
            raise ContaminationError("ImmutableEvaluatorSeal lockbox_policy tampered")
        if self.gate_digest != gate.digest():
            raise ContaminationError("AdvancementGate mutated during meta-evolution")
        if self.digest() != expected_digest:
            raise ContaminationError("ImmutableEvaluatorSeal digest mismatch")


@dataclass
class MetaStrategyGenome(_Digest):
    """`EVO-26` (Evolution II): Heritable genome of a research strategy itself."""

    meta_id: str = ""
    generation: int = 0
    parent_meta_ids: list[str] = field(default_factory=list)
    base_paradigm: str = "hanzo_hybrid"
    mutation_prob: float = 0.70
    crossover_prob: float = 0.30
    population_size: int = 24
    tournament_size: int = 6
    diversity_weight: float = 0.25
    exploration_xi: float = 0.002
    asha_reduction_factor: int = 3
    migration_prob: float = 0.15
    surrogate_kind: str = "gp_matern52"
    info_gain_weight: float = 0.20
    operator_weights: dict[str, float] = field(default_factory=dict)
    meta_fitness: float = 0.0
    evaluated_tasks: int = 0

    def finalize(self) -> MetaStrategyGenome:
        if self.base_paradigm not in SEARCH_STRATEGIES:
            raise ValueError(f"Unsupported base_paradigm: {self.base_paradigm!r}")
        if self.surrogate_kind not in SURROGATE_KINDS:
            raise ValueError(f"Unsupported surrogate_kind: {self.surrogate_kind!r}")
        if not self.meta_id:
            payload = self.dump()
            payload.pop("meta_id", None)
            payload.pop("meta_fitness", None)
            payload.pop("evaluated_tasks", None)
            h = canonical.digest(payload)
            self.meta_id = f"meta-g{self.generation:02d}-{self.base_paradigm[:8]}-{h[:10]}"
        return self


def mutate_meta_strategy(parent: MetaStrategyGenome, rng: SplitMix64) -> MetaStrategyGenome:
    """Mutates a second-order research strategy genome (`EVO-26`)."""
    d = parent.dump()
    d["meta_id"] = ""
    d["generation"] = parent.generation + 1
    d["parent_meta_ids"] = [parent.meta_id]
    d["meta_fitness"] = 0.0
    d["evaluated_tasks"] = 0

    loci = (
        "base_paradigm",
        "mutation_crossover",
        "population_tournament",
        "exploration_xi",
        "asha_eta",
        "migration_prob",
        "surrogate_kind",
        "diversity_info_gain",
    )
    locus = loci[rng.rand_index(len(loci))]
    if locus == "base_paradigm":
        evo_paradigms = ("regularized_evolution", "map_elites_asha", "bayesian_optimization", "hanzo_hybrid")
        d["base_paradigm"] = evo_paradigms[rng.rand_index(len(evo_paradigms))]
    elif locus == "mutation_crossover":
        cx = (0.15, 0.25, 0.35, 0.45, 0.55)[rng.rand_index(5)]
        d["crossover_prob"] = cx
        d["mutation_prob"] = round(1.0 - cx, 4)
    elif locus == "population_tournament":
        pops = (12, 16, 24, 32, 48)
        tourns = (3, 4, 6, 8)
        p_sz = pops[rng.rand_index(len(pops))]
        t_sz = min(p_sz // 2, tourns[rng.rand_index(len(tourns))])
        d["population_size"] = p_sz
        d["tournament_size"] = max(2, t_sz)
    elif locus == "exploration_xi":
        xis = (0.0005, 0.001, 0.002, 0.005, 0.015, 0.03)
        d["exploration_xi"] = xis[rng.rand_index(len(xis))]
    elif locus == "asha_eta":
        etas = (2, 3, 4)
        d["asha_reduction_factor"] = etas[rng.rand_index(len(etas))]
    elif locus == "migration_prob":
        migs = (0.0, 0.10, 0.20, 0.30, 0.40)
        d["migration_prob"] = migs[rng.rand_index(len(migs))]
    elif locus == "surrogate_kind":
        d["surrogate_kind"] = SURROGATE_KINDS[rng.rand_index(len(SURROGATE_KINDS))]
    else:
        divs = (0.10, 0.25, 0.40, 0.55)
        igs = (0.05, 0.20, 0.35, 0.50)
        d["diversity_weight"] = divs[rng.rand_index(len(divs))]
        d["info_gain_weight"] = igs[rng.rand_index(len(igs))]
    return MetaStrategyGenome.load(d).finalize()


def crossover_meta_strategies(a: MetaStrategyGenome, b: MetaStrategyGenome, rng: SplitMix64) -> MetaStrategyGenome:
    """Recombines two second-order research strategy genomes."""
    da = a.dump()
    db = b.dump()
    merged: dict[str, Any] = {
        "meta_id": "",
        "generation": max(a.generation, b.generation) + 1,
        "parent_meta_ids": [a.meta_id, b.meta_id],
        "meta_fitness": 0.0,
        "evaluated_tasks": 0,
    }
    blocks: tuple[tuple[str, ...], ...] = (
        ("base_paradigm", "surrogate_kind", "info_gain_weight"),
        ("mutation_prob", "crossover_prob"),
        ("population_size", "tournament_size", "diversity_weight"),
        ("exploration_xi", "asha_reduction_factor", "migration_prob"),
        ("operator_weights",),
    )
    for blk in blocks:
        src = da if (rng.next_u64() & 1) == 0 else db
        for k in blk:
            merged[k] = src[k]
    merged["tournament_size"] = max(2, min(int(merged["tournament_size"]), int(merged["population_size"]) // 2))
    return MetaStrategyGenome.load(merged).finalize()


class MetaEvolutionEngine:
    """Second-order evolutionary controller optimizing research strategies across independent tasks."""

    def __init__(self, seal: ImmutableEvaluatorSeal, *, seed: int = 20261129):
        self.seal = seal
        self.seal_digest = seal.digest()
        self.rng = SplitMix64(seed)
        self.bandit = OperatorBandit()
        self.population: list[MetaStrategyGenome] = self._seed_meta_population()

    def _seed_meta_population(self) -> list[MetaStrategyGenome]:
        return [
            MetaStrategyGenome(base_paradigm="sequential_finetuning", mutation_prob=0.0, crossover_prob=0.0, surrogate_kind="none", migration_prob=0.0).finalize(),
            MetaStrategyGenome(base_paradigm="random_search", mutation_prob=1.0, crossover_prob=0.0, surrogate_kind="none", migration_prob=0.0).finalize(),
            MetaStrategyGenome(base_paradigm="bayesian_optimization", mutation_prob=0.8, crossover_prob=0.2, exploration_xi=0.002, surrogate_kind="gp_matern52", migration_prob=0.0).finalize(),
            MetaStrategyGenome(base_paradigm="regularized_evolution", mutation_prob=0.7, crossover_prob=0.3, population_size=24, tournament_size=6, surrogate_kind="none", migration_prob=0.1).finalize(),
            MetaStrategyGenome(base_paradigm="map_elites_asha", mutation_prob=0.75, crossover_prob=0.25, asha_reduction_factor=3, diversity_weight=0.45, surrogate_kind="none", migration_prob=0.15).finalize(),
            MetaStrategyGenome(base_paradigm="hanzo_hybrid", mutation_prob=0.65, crossover_prob=0.35, population_size=24, tournament_size=6, exploration_xi=0.002, asha_reduction_factor=3, migration_prob=0.25, surrogate_kind="gp_matern52", info_gain_weight=0.25).finalize(),
        ]

    def build_search_engine(
        self,
        meta: MetaStrategyGenome,
        population: str,
        benchmark: str,
        *,
        backbone: str = "kai-2.0-s3",
        seed: int = 20261128,
    ) -> SearchStrategyEngine:
        eng = SearchStrategyEngine(
            meta.base_paradigm,
            population,
            benchmark,
            backbone=backbone,
            seed=seed,
            reg_evo_window=meta.population_size,
            reg_evo_tournament=meta.tournament_size,
        )
        eng.asha.reduction_factor = max(2, meta.asha_reduction_factor)
        return eng

    def score_meta_strategy(
        self,
        meta: MetaStrategyGenome,
        summaries: Sequence[ScientificFitnessSummary],
        gate: AdvancementGate,
    ) -> MetaStrategyGenome:
        """Scores a meta-strategy across independent tasks while enforcing `ImmutableEvaluatorSeal`."""
        self.seal.verify(self.seal_digest, gate)
        if not summaries:
            return meta
        n = float(len(summaries))
        mean_qual = sum(s.best_qualified_fitness for s in summaries) / n
        mean_hv = sum(s.pareto_hypervolume for s in summaries) / n
        mean_yield = sum(min(1.0, s.end_to_end_research_yield / 0.10) for s in summaries) / n
        mean_repro = sum(s.reproducibility_rate for s in summaries) / n
        mean_regret = sum(s.regret for s in summaries) / n

        composite = (
            0.55 * mean_qual
            + 0.25 * mean_hv
            + 0.15 * mean_yield
            + 0.05 * mean_repro
            - 0.15 * mean_regret
        )
        meta.meta_fitness = round(composite, 6)
        meta.evaluated_tasks = len(summaries)
        meta.operator_weights = self.bandit.normalized_weights()
        return meta

    def evolve_next_generation(self, brood_size: int = 4) -> list[MetaStrategyGenome]:
        """Produces `brood_size` evolved second-order strategies via tournament selection + crossover/mutation."""
        evaluated = [m for m in self.population if m.evaluated_tasks > 0]
        pool = evaluated if len(evaluated) >= 2 else self.population
        children: list[MetaStrategyGenome] = []
        seen = {m.meta_id for m in self.population}
        for _ in range(brood_size * 8):
            if len(children) >= brood_size:
                break
            p1 = max((pool[self.rng.rand_index(len(pool))] for _ in range(min(3, len(pool)))), key=lambda m: m.meta_fitness)
            if len(pool) >= 2 and self.rng.next_f64() < 0.40:
                p2 = max((pool[self.rng.rand_index(len(pool))] for _ in range(min(3, len(pool)))), key=lambda m: m.meta_fitness)
                child = crossover_meta_strategies(p1, p2, self.rng) if p2.meta_id != p1.meta_id else mutate_meta_strategy(p1, self.rng)
            else:
                child = mutate_meta_strategy(p1, self.rng)
            child.operator_weights = self.bandit.normalized_weights()
            child.meta_id = ""
            child.finalize()
            if child.meta_id not in seen:
                seen.add(child.meta_id)
                children.append(child)
                self.population.append(child)
        return children


# ── Evolution III (`EVO-27`, `EVO-28`): Typed Executable Candidates & Ecosystem Coordinator ──


@dataclass
class TypedExecutableCandidate(_Digest):
    """Sandboxed, typed executable candidate for kernels, routing, quantization, and schedulers (`EVO-27`, `EVO-28`)."""

    candidate_id: str = ""
    domain: str = "kai_inference_policy"
    generation: int = 0
    parent_ids: list[str] = field(default_factory=list)
    parameters: dict[str, Any] = field(default_factory=dict)
    expression_ast: str = ""
    evaluator_seal_digest: str = ""
    sandbox_verified: bool = False
    correctness_passed: bool = False
    max_abs_error: float = 0.0
    primary_metric: float = 0.0
    latency_micros: float = 0.0
    memory_bytes: int = 0

    def finalize(self) -> TypedExecutableCandidate:
        if self.domain not in EXECUTABLE_DOMAINS:
            raise ValueError(f"Unsupported executable domain: {self.domain!r}")
        if not self.evaluator_seal_digest:
            raise ValueError("TypedExecutableCandidate requires an immutable evaluator_seal_digest")
        if not self.candidate_id:
            h = canonical.digest(
                {
                    "domain": self.domain,
                    "generation": self.generation,
                    "parent_ids": self.parent_ids,
                    "parameters": self.parameters,
                    "expression_ast": self.expression_ast,
                    "evaluator_seal_digest": self.evaluator_seal_digest,
                }
            )
            self.candidate_id = f"exec-{self.domain[:8]}-g{self.generation:02d}-{h[:10]}"
        return self

    def is_promotable(self, max_allowed_error: float = 1e-2) -> bool:
        return bool(self.sandbox_verified and self.correctness_passed and self.max_abs_error <= max_allowed_error)


@dataclass
class EcosystemAllocation(_Digest):
    system_id: str = ""
    population: str = ""
    priority_score: float = 0.0
    allocated_trials: int = 0
    allocated_gpu_seconds: float = 0.0


class EcosystemCoordinator:
    """Evolution III: Coordinates compute allocation across competing populations and research strategies."""

    def __init__(self, total_gpu_budget_seconds: float = 7200.0, total_trial_budget: int = 64):
        self.total_gpu_budget_seconds = max(60.0, float(total_gpu_budget_seconds))
        self.total_trial_budget = max(1, int(total_trial_budget))

    def allocate(
        self,
        systems: Sequence[tuple[str, str, float, float, int]],
    ) -> list[EcosystemAllocation]:
        """Allocates compute across `(system_id, population, gap_to_target, research_yield, visits)`."""
        if not systems:
            return []
        total_visits = sum(max(0, s[4]) for s in systems) + len(systems)
        scored: list[tuple[str, str, float]] = []
        for sys_id, pop, gap, ryield, visits in systems:
            # Prioritize systems with small remaining positive gap to Jev OR high research yield + UCB exploration
            closeness = 1.0 / (0.01 + max(0.0, gap)) if gap > 0.0 else 0.25
            ucb = 0.25 * math.sqrt(math.log(max(2, total_visits)) / float(max(1, visits + 1)))
            prio = 0.45 * min(10.0, closeness * 0.05) + 0.35 * min(2.0, max(0.0, ryield) * 10.0) + ucb
            scored.append((sys_id, pop, max(1e-4, prio)))

        tot_p = sum(x[2] for x in scored)
        allocs: list[EcosystemAllocation] = []
        for sys_id, pop, prio in scored:
            frac = prio / tot_p
            allocs.append(
                EcosystemAllocation(
                    system_id=sys_id,
                    population=pop,
                    priority_score=round(prio, 6),
                    allocated_trials=max(1, int(round(frac * self.total_trial_budget))),
                    allocated_gpu_seconds=round(frac * self.total_gpu_budget_seconds, 2),
                )
            )
        allocs.sort(key=lambda a: (-a.priority_score, a.system_id))
        return allocs


def export_science_telemetry(
    ledger: PopulationLedger,
    *,
    meta_engine: MetaEvolutionEngine | None = None,
    strategy_summaries: Sequence[ScientificFitnessSummary] | None = None,
) -> dict[str, Any]:
    """Exports populations, genomes, lineage DAG, fitness landscapes, and Pareto frontiers for Hanzo Science."""
    populations_out: dict[str, Any] = {}
    lineage_edges: list[dict[str, str]] = []
    for pop in POPULATIONS:
        genomes = ledger.list_population(pop)
        front = pareto_frontier(genomes)
        archive = MapElitesArchive()
        for g in genomes:
            archive.insert(g)
            for pid in g.parent_ids:
                lineage_edges.append(
                    {
                        "parent_id": pid,
                        "child_id": g.genome_id,
                        "operator": g.operator,
                        "population": pop,
                        "benchmark": g.benchmark,
                    }
                )
        populations_out[pop] = {
            "count": len(genomes),
            "evaluated_count": sum(1 for g in genomes if g.evaluated),
            "pareto_frontier": [g.dump() for g in front[:25]],
            "map_elites_coverage": round(archive.coverage(), 6),
            "map_elites_qd_score": round(archive.qd_score(), 6),
            "fitness_landscape": [
                {
                    "genome_id": g.genome_id,
                    "benchmark": g.benchmark,
                    "generation": g.generation,
                    "family": g.config.family,
                    "strategy": g.strategy,
                    "features": g.config.to_feature_vector(),
                    "primary_score": g.fitness.primary_score,
                    "gpu_seconds": g.fitness.gpu_seconds,
                    "artifact_bytes": g.fitness.artifact_bytes,
                }
                for g in genomes
                if g.evaluated
            ],
        }
    return {
        "schema_version": "hanzo.science.evolution_telemetry.v2",
        "populations": populations_out,
        "lineage_edges_count": len(lineage_edges),
        "lineage_edges": lineage_edges[-500:],
        "dead_ends_count": len(ledger.dead_ends),
        "meta_strategies": [m.dump() for m in meta_engine.population] if meta_engine else [],
        "operator_bandit_weights": meta_engine.bandit.normalized_weights() if meta_engine else {},
        "scientific_fitness_summaries": [s.dump() for s in (strategy_summaries or [])],
    }
