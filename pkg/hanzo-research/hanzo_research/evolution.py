"""Evolutionary research engine: populations, genetic operators, MAP-Elites, ASHA, GP-BO, and cross-task gene transfer.

The Python peer of `evolution.rs` in the `hanzo-research` Rust crate (`hanzoai/ml`).
Every wire record (`GenomeConfig`, `FitnessMetrics`, `GenomeRecord`, `AdvancementGate`,
`StrategyComparisonMetrics`) shares exact field names, defaults, and RFC 8785 canonical JSON
SHA-256 digests (`digest()`) across Python and Rust.

Supports:
  - 5 independent domain populations (`sentiment`, `evidence_reasoning`, `multiple_choice`,
    `multilingual`, `rubric_judgment`)
  - 12 canonical genome families (`G00`..`G11`) spanning frozen representation heads, learned
    layer pooling, MLP/hierarchical readers, LoRA, top-layer/full FT, teacher distillation,
    multi-task transfer, and hard-negative curricula
  - Deterministic `SplitMix64` PRNG for reproducible cross-language mutation & crossover
  - Multi-objective Pareto frontier (`primary_score`, `-gpu_seconds`, `-artifact_bytes`),
    MAP-Elites behavioral illumination archive, and ASHA multi-fidelity rung allocation
  - 6 controlled search strategies under matched budgets:
      1. `sequential_finetuning`
      2. `random_search`
      3. `bayesian_optimization` (Matérn-5/2 Gaussian Process + Expected Improvement)
      4. `regularized_evolution` (aging tournament evolution)
      5. `map_elites_asha` (quality-diversity + successive halving)
      6. `hanzo_hybrid` (cached-repr screening + GP-EI + MAP-Elites/RegEvo + gene transfer)
  - Durable WAL persistence (`ResearchWal`), memory-aware GPU admission (`ResourceAdmissionPolicy`),
    `CloudLeaseManager` leases, and `hanzoai/tasks` (`hanzod`) dispatch helpers.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from . import canonical
from .controller import ExposureLedger
from .lineage import ContaminationError, DataPurpose, LineagePolicy
from .transfer import DeadEndEntry
from .wal import ResearchWal
from .wire import Wire, load, now

if TYPE_CHECKING:
    from .client import Research
    from .lease import CloudLeaseManager

__all__ = [
    "POPULATIONS",
    "GENOME_FAMILIES",
    "SEARCH_STRATEGIES",
    "SplitMix64",
    "GenomeConfig",
    "FitnessMetrics",
    "GenomeRecord",
    "AdvancementGate",
    "AdvancementDecision",
    "MapElitesCell",
    "MapElitesArchive",
    "AshaScheduler",
    "ResourceAdmissionPolicy",
    "ResourceStatus",
    "StrategyComparisonMetrics",
    "PopulationLedger",
    "SearchStrategyEngine",
    "seed_genome_templates",
    "mutate_config",
    "crossover_configs",
    "spawn_mutated_genome",
    "spawn_crossover_genome",
    "transfer_genes",
    "pareto_frontier",
    "gp_matern52_ei",
    "summarize_strategy_run",
]

POPULATIONS: tuple[str, ...] = (
    "sentiment",
    "evidence_reasoning",
    "multiple_choice",
    "multilingual",
    "rubric_judgment",
)

GENOME_FAMILIES: dict[str, str] = {
    "G00": "Frozen UltraBERT + linear head",
    "G01": "Frozen UltraBERT + learned layer pooling",
    "G02": "Frozen UltraBERT + MLP reader",
    "G03": "Top-layer fine-tuning",
    "G04": "LoRA rank 8",
    "G05": "LoRA rank 16",
    "G06": "Full fine-tuning",
    "G07": "Teacher distillation",
    "G08": "Multi-task sentiment",
    "G09": "Distillation + multi-task",
    "G10": "Hard-negative curriculum",
    "G11": "Hierarchical long-context reader",
}

SEARCH_STRATEGIES: tuple[str, ...] = (
    "sequential_finetuning",
    "random_search",
    "bayesian_optimization",
    "regularized_evolution",
    "map_elites_asha",
    "hanzo_hybrid",
)

_ADAPTATION_MODES: tuple[str, ...] = (
    "frozen_linear",
    "layer_pool",
    "mlp_reader",
    "hierarchical_reader",
    "top_layers",
    "lora",
    "full_ft",
)
_SUPERVISION_MODES: tuple[str, ...] = ("gold_only", "hybrid", "teacher_only")
_LOSS_TYPES: tuple[str, ...] = ("ce", "label_smoothing", "focal")
_CURRICULA: tuple[str, ...] = ("uniform", "hard_negative", "length_stratified")
_POOL_MODES: tuple[str, ...] = ("last", "learned_softmax", "top4_mean", "cls_plus_mean")


class SplitMix64:
    """Deterministic 64-bit PRNG matching `SplitMix64` in `evolution.rs` bit for bit."""

    def __init__(self, seed: int = 0x9E3779B97F4A7C15):
        self.state = seed & 0xFFFFFFFFFFFFFFFF

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF

    def next_f64(self) -> float:
        return (self.next_u64() >> 11) * (1.0 / (1 << 53))

    def rand_index(self, n: int) -> int:
        if n <= 0:
            raise ValueError("n must be positive")
        return self.next_u64() % n

    def choice(self, seq: Sequence[Any]) -> Any:
        return seq[self.rand_index(len(seq))]


class _Digest(Wire):
    def digest(self) -> str:
        """Lowercase hex SHA-256 of the record's RFC 8785 canonical JSON bytes."""
        return canonical.digest(self)


@dataclass
class GenomeConfig(_Digest):
    """Heritable architectural, supervision, optimization, and fidelity genes."""

    backbone: str = "kai-2.0-s3"
    family: str = "G00"
    adaptation: str = "frozen_linear"
    supervision: str = "gold_only"
    multitask: bool = False
    layer_pool_mode: str = "last"
    reader_hidden: int = 0
    lora_rank: int = 0
    unfreeze_top_k: int = 0
    kd_alpha: float = 0.0
    kd_temperature: float = 2.0
    lr: float = 1e-3
    weight_decay: float = 0.01
    dropout: float = 0.1
    loss_type: str = "ce"
    label_smoothing: float = 0.0
    focal_gamma: float = 0.0
    curriculum: str = "uniform"
    hard_negative_boost: float = 1.0
    max_len: int = 512
    max_chunks: int = 1
    chunk_stride: int = 384
    epochs: int = 5
    batch_size: int = 64
    fidelity_rung: int = 0
    use_cached_repr: bool = True
    warm_start_genome_id: str = ""

    def structural_fingerprint(self) -> str:
        """Canonical SHA-256 of functional genes (excludes `warm_start_genome_id` and `fidelity_rung`? No: includes `fidelity_rung` for rung-specific dedup, excludes `warm_start_genome_id` when comparing pure configs)."""
        payload = self.dump()
        payload.pop("warm_start_genome_id", None)
        return canonical.digest(payload)

    def config_fingerprint(self) -> str:
        """Full canonical SHA-256 of `GenomeConfig`."""
        return self.digest()

    def requires_gpu_backbone(self) -> bool:
        return (not self.use_cached_repr) or self.adaptation in ("top_layers", "lora", "full_ft")

    def to_feature_vector(self) -> list[float]:
        """11D normalized `[0, 1]` vector for Gaussian Process surrogate modeling."""
        adapt_idx = _ADAPTATION_MODES.index(self.adaptation) if self.adaptation in _ADAPTATION_MODES else 0
        sup_idx = _SUPERVISION_MODES.index(self.supervision) if self.supervision in _SUPERVISION_MODES else 0
        pool_idx = _POOL_MODES.index(self.layer_pool_mode) if self.layer_pool_mode in _POOL_MODES else 0
        loss_idx = _LOSS_TYPES.index(self.loss_type) if self.loss_type in _LOSS_TYPES else 0
        curr_idx = _CURRICULA.index(self.curriculum) if self.curriculum in _CURRICULA else 0
        log_lr = (math.log10(max(1e-6, min(1e-1, self.lr))) + 6.0) / 5.0
        return [
            adapt_idx / max(1, len(_ADAPTATION_MODES) - 1),
            sup_idx / max(1, len(_SUPERVISION_MODES) - 1),
            1.0 if self.multitask else 0.0,
            pool_idx / max(1, len(_POOL_MODES) - 1),
            min(1.0, max(0.0, self.reader_hidden / 1024.0)),
            min(1.0, max(0.0, self.lora_rank / 32.0)),
            min(1.0, max(0.0, self.kd_alpha)),
            min(1.0, max(0.0, (self.kd_temperature - 0.5) / 5.5)),
            min(1.0, max(0.0, log_lr)),
            loss_idx / max(1, len(_LOSS_TYPES) - 1),
            curr_idx / max(1, len(_CURRICULA) - 1),
        ]


@dataclass
class FitnessMetrics(_Digest):
    """Multi-objective validation fitness, calibration, and resource cost."""

    primary_score: float = 0.0
    jev_ref: float = 0.0
    margin_vs_jev: float = 0.0
    baseline_score: float = 0.0
    gain_vs_baseline: float = 0.0
    lockbox_score: float | None = None
    nll: float | None = None
    ece: float | None = None
    evaluated_n: int = 0
    gpu_seconds: float = 0.0
    cpu_seconds: float = 0.0
    wall_seconds: float = 0.0
    artifact_bytes: int = 0
    per_task_scores: dict[str, float] = field(default_factory=dict)


@dataclass
class GenomeRecord(_Digest):
    """An immutable, lineage-checked evolutionary individual."""

    genome_id: str = ""
    population: str = "sentiment"
    benchmark: str = ""
    generation: int = 0
    parent_ids: list[str] = field(default_factory=list)
    operator: str = "seed"
    strategy: str = "hanzo_hybrid"
    hypothesis: str = ""
    config: GenomeConfig = field(default_factory=GenomeConfig)
    config_fingerprint: str = ""
    fitness: FitnessMetrics = field(default_factory=FitnessMetrics)
    evaluated: bool = False
    verdict: str = "pending"
    lineage: LineagePolicy = field(default_factory=lambda: LineagePolicy.root(DataPurpose.TRAIN, True))
    checkpoint_uri: str = ""
    evidence_sha256: str = ""
    notes: str = ""
    created_at: str = ""

    def finalize(self) -> GenomeRecord:
        """Ensure lineage permits training/dev selection and populate derived fingerprints."""
        self.lineage.assert_trainable(self.genome_id or "genome")
        self.config_fingerprint = self.config.config_fingerprint()
        if not self.created_at:
            self.created_at = now()
        if not self.genome_id:
            seed_hash = canonical.digest(
                {
                    "population": self.population,
                    "benchmark": self.benchmark,
                    "strategy": self.strategy,
                    "generation": self.generation,
                    "parent_ids": self.parent_ids,
                    "operator": self.operator,
                    "config_fingerprint": self.config_fingerprint,
                }
            )
            self.genome_id = f"gen{self.generation:02d}-{self.config.family.lower()}-{seed_hash[:12]}"
        return self


@dataclass
class AdvancementGate(_Digest):
    """Principled pre-qualification gate. Never permits a threshold at or below `jev_ref`."""

    gate_id: str = ""
    benchmark: str = ""
    jev_ref: float = 0.0
    min_margin_above_jev: float = 0.001
    z_sampling: float = 1.0
    shift_margin: float = 0.0
    require_lockbox: bool = False
    require_unexposed_sealed: bool = True

    def threshold(self, evaluated_n: int) -> float:
        floor = max(1e-6, self.min_margin_above_jev)
        se = 0.0
        if evaluated_n > 0 and 0.0 < self.jev_ref < 1.0:
            se = math.sqrt(self.jev_ref * (1.0 - self.jev_ref) / float(evaluated_n))
        thr = self.jev_ref + max(floor, self.z_sampling * se + max(0.0, self.shift_margin))
        return min(0.999999, thr)

    def check(
        self,
        fitness: FitnessMetrics,
        *,
        sealed_eval_sha: str = "",
        exposure_ledger: ExposureLedger | None = None,
    ) -> AdvancementDecision:
        if self.jev_ref <= 0.0:
            return AdvancementDecision(False, 0.0, "invalid_jev_ref")
        thr = self.threshold(fitness.evaluated_n)
        if thr <= self.jev_ref:
            return AdvancementDecision(False, thr, "threshold_not_strictly_above_jev")
        if fitness.primary_score < thr:
            return AdvancementDecision(
                False,
                thr,
                f"dev_below_gate:{fitness.primary_score:.6f}<{thr:.6f}",
            )
        if self.require_lockbox:
            if fitness.lockbox_score is None:
                return AdvancementDecision(False, thr, "missing_lockbox_score")
            if fitness.lockbox_score <= self.jev_ref:
                return AdvancementDecision(
                    False,
                    thr,
                    f"lockbox_not_above_jev:{fitness.lockbox_score:.6f}<={self.jev_ref:.6f}",
                )
        if self.require_unexposed_sealed and exposure_ledger is not None and sealed_eval_sha:
            if exposure_ledger.is_exposed(self.benchmark, sealed_eval_sha):
                return AdvancementDecision(False, thr, "sealed_split_previously_exposed")
        return AdvancementDecision(True, thr, "passed_advancement_gate")


@dataclass
class AdvancementDecision(_Digest):
    passed: bool = False
    threshold: float = 0.0
    reason: str = ""


def _niche_coords(genome: GenomeRecord) -> tuple[str, str, str]:
    cfg = genome.config
    if cfg.use_cached_repr and not cfg.requires_gpu_backbone() and genome.fitness.gpu_seconds <= 0.0:
        compute_tier = "cpu_cached"
    elif genome.fitness.gpu_seconds <= 180.0 and cfg.adaptation != "full_ft":
        compute_tier = "gpu_light"
    else:
        compute_tier = "gpu_full"

    sup = cfg.supervision if cfg.supervision in _SUPERVISION_MODES else "gold_only"
    if cfg.adaptation in ("frozen_linear", "layer_pool", "mlp_reader", "hierarchical_reader"):
        arch = "frozen_reader"
    elif cfg.adaptation in ("top_layers", "lora"):
        arch = "peft_layers"
    else:
        arch = "full_backbone"
    return (compute_tier, sup, arch)


@dataclass
class MapElitesCell(_Digest):
    niche_key: str = ""
    compute_tier: str = ""
    supervision: str = ""
    arch_group: str = ""
    genome: GenomeRecord = field(default_factory=GenomeRecord)
    visits: int = 0


class MapElitesArchive:
    """3D behavioral quality-diversity grid (`3 x 3 x 3 = 27` canonical niches)."""

    TOTAL_NICHES = 27

    def __init__(self) -> None:
        self.cells: dict[str, MapElitesCell] = {}

    def insert(self, genome: GenomeRecord) -> bool:
        if not genome.evaluated:
            return False
        ct, sup, arch = _niche_coords(genome)
        key = f"{ct}|{sup}|{arch}"
        cur = self.cells.get(key)
        if cur is None:
            self.cells[key] = MapElitesCell(
                niche_key=key,
                compute_tier=ct,
                supervision=sup,
                arch_group=arch,
                genome=genome,
                visits=1,
            )
            return True
        cur.visits += 1
        cur_f = cur.genome.fitness
        new_f = genome.fitness
        better = (new_f.primary_score > cur_f.primary_score + 1e-9) or (
            abs(new_f.primary_score - cur_f.primary_score) <= 1e-9 and new_f.gpu_seconds < cur_f.gpu_seconds
        )
        if better:
            cur.genome = genome
            return True
        return False

    def elites(self) -> list[GenomeRecord]:
        return [self.cells[k].genome for k in sorted(self.cells.keys())]

    def coverage(self) -> float:
        return len(self.cells) / float(self.TOTAL_NICHES)

    def qd_score(self) -> float:
        return sum(max(0.0, c.genome.fitness.primary_score) for c in self.cells.values())


class AshaScheduler:
    """Asynchronous Successive Halving across multi-fidelity rungs `0..max_rung`."""

    def __init__(self, reduction_factor: int = 3, min_rung_samples: int = 3, max_rung: int = 3):
        self.reduction_factor = max(2, int(reduction_factor))
        self.min_rung_samples = max(2, int(min_rung_samples))
        self.max_rung = max(1, int(max_rung))
        self.rungs: dict[int, list[GenomeRecord]] = {r: [] for r in range(self.max_rung + 1)}
        self.promoted_ids: set[str] = set()

    def record(self, genome: GenomeRecord) -> None:
        if not genome.evaluated:
            return
        r = max(0, min(self.max_rung, int(genome.config.fidelity_rung)))
        self.rungs[r].append(genome)

    def promotable(self, rung: int) -> GenomeRecord | None:
        if rung < 0 or rung >= self.max_rung:
            return None
        done = self.rungs.get(rung, [])
        if len(done) < self.min_rung_samples:
            return None
        ranked = sorted(
            done,
            key=lambda g: (g.fitness.primary_score, -g.fitness.gpu_seconds, g.genome_id),
            reverse=True,
        )
        k = max(1, len(ranked) // self.reduction_factor)
        for cand in ranked[:k]:
            if cand.genome_id not in self.promoted_ids:
                return cand
        return None

    def promote(self, cand: GenomeRecord) -> GenomeRecord:
        self.promoted_ids.add(cand.genome_id)
        next_rung = min(self.max_rung, cand.config.fidelity_rung + 1)
        cfg_dict = cand.config.dump()
        cfg_dict["fidelity_rung"] = next_rung
        if next_rung == 1:
            cfg_dict["epochs"] = max(cand.config.epochs * 2, 12)
        elif next_rung == 2:
            cfg_dict["use_cached_repr"] = False
            if cfg_dict["adaptation"] in ("frozen_linear", "layer_pool", "mlp_reader"):
                cfg_dict["adaptation"] = "lora"
                cfg_dict["lora_rank"] = 16
                cfg_dict["family"] = "G05" if cfg_dict["supervision"] == "gold_only" else "G09"
                cfg_dict["lr"] = min(float(cfg_dict["lr"]), 2e-4)
            cfg_dict["epochs"] = 2
            cfg_dict["warm_start_genome_id"] = cand.genome_id
        elif next_rung >= 3:
            cfg_dict["use_cached_repr"] = False
            cfg_dict["adaptation"] = "full_ft"
            cfg_dict["family"] = "G09" if (cfg_dict["multitask"] and cfg_dict["supervision"] != "gold_only") else "G06"
            cfg_dict["lr"] = min(float(cfg_dict["lr"]), 2e-5)
            cfg_dict["epochs"] = 3
            cfg_dict["warm_start_genome_id"] = cand.genome_id
        new_cfg = GenomeConfig.load(cfg_dict)
        child = GenomeRecord(
            population=cand.population,
            benchmark=cand.benchmark,
            generation=cand.generation + 1,
            parent_ids=[cand.genome_id],
            operator=f"asha_promote:r{cand.config.fidelity_rung}->r{next_rung}",
            strategy=cand.strategy,
            hypothesis=f"ASHA promotion of top rung-{cand.config.fidelity_rung} survivor {cand.genome_id} ({cand.fitness.primary_score:.4f})",
            config=new_cfg,
            lineage=LineagePolicy.derive(DataPurpose.TRAIN, True, [cand.lineage]),
        )
        return child.finalize()


def pareto_frontier(genomes: Iterable[GenomeRecord]) -> list[GenomeRecord]:
    """Non-dominated Pareto set maximizing `primary_score` and minimizing `gpu_seconds` and `artifact_bytes`."""
    evaled = [g for g in genomes if g.evaluated]
    frontier: list[GenomeRecord] = []
    for a in evaled:
        dominated = False
        fa = a.fitness
        for b in evaled:
            if a.genome_id == b.genome_id:
                continue
            fb = b.fitness
            no_worse = (
                fb.primary_score >= fa.primary_score - 1e-12
                and fb.gpu_seconds <= fa.gpu_seconds + 1e-9
                and fb.artifact_bytes <= fa.artifact_bytes
            )
            strictly_better = (
                fb.primary_score > fa.primary_score + 1e-9
                or fb.gpu_seconds < fa.gpu_seconds - 1e-6
                or fb.artifact_bytes < fa.artifact_bytes
            )
            if no_worse and strictly_better:
                dominated = True
                break
        if not dominated:
            frontier.append(a)
    frontier.sort(key=lambda g: (-g.fitness.primary_score, g.fitness.gpu_seconds, g.genome_id))
    return frontier


def seed_genome_templates(backbone: str = "kai-2.0-s3") -> list[GenomeConfig]:
    """The 12 canonical seed genome configurations (`G00`..`G11`)."""
    return [
        GenomeConfig(backbone=backbone, family="G00", adaptation="frozen_linear", supervision="gold_only", lr=3e-3, epochs=15, use_cached_repr=True, fidelity_rung=1),
        GenomeConfig(backbone=backbone, family="G01", adaptation="layer_pool", layer_pool_mode="learned_softmax", supervision="gold_only", lr=3e-3, epochs=18, use_cached_repr=True, fidelity_rung=1),
        GenomeConfig(backbone=backbone, family="G02", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=512, dropout=0.15, supervision="gold_only", lr=2e-3, epochs=20, use_cached_repr=True, fidelity_rung=1),
        GenomeConfig(backbone=backbone, family="G03", adaptation="top_layers", unfreeze_top_k=4, supervision="gold_only", lr=5e-5, epochs=2, batch_size=16, use_cached_repr=False, fidelity_rung=2),
        GenomeConfig(backbone=backbone, family="G04", adaptation="lora", lora_rank=8, supervision="gold_only", lr=2e-4, epochs=2, batch_size=16, use_cached_repr=False, fidelity_rung=2),
        GenomeConfig(backbone=backbone, family="G05", adaptation="lora", lora_rank=16, supervision="gold_only", lr=1.5e-4, epochs=2, batch_size=16, use_cached_repr=False, fidelity_rung=2),
        GenomeConfig(backbone=backbone, family="G06", adaptation="full_ft", supervision="gold_only", lr=2e-5, epochs=2, batch_size=16, use_cached_repr=False, fidelity_rung=3),
        GenomeConfig(backbone=backbone, family="G07", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=512, supervision="hybrid", kd_alpha=0.6, kd_temperature=2.0, lr=2e-3, epochs=22, use_cached_repr=True, fidelity_rung=1),
        GenomeConfig(backbone=backbone, family="G08", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=512, multitask=True, supervision="gold_only", lr=2e-3, epochs=20, use_cached_repr=True, fidelity_rung=1),
        GenomeConfig(backbone=backbone, family="G09", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=512, multitask=True, supervision="hybrid", kd_alpha=0.65, kd_temperature=2.0, lr=2e-3, epochs=24, use_cached_repr=True, fidelity_rung=1),
        GenomeConfig(backbone=backbone, family="G10", adaptation="mlp_reader", layer_pool_mode="learned_softmax", reader_hidden=512, multitask=True, supervision="hybrid", kd_alpha=0.5, curriculum="hard_negative", hard_negative_boost=2.5, loss_type="focal", focal_gamma=1.5, lr=1.5e-3, epochs=24, use_cached_repr=True, fidelity_rung=1),
        GenomeConfig(backbone=backbone, family="G11", adaptation="hierarchical_reader", layer_pool_mode="learned_softmax", reader_hidden=512, max_len=2048, max_chunks=6, chunk_stride=384, supervision="hybrid", kd_alpha=0.5, lr=1.5e-3, epochs=22, use_cached_repr=True, fidelity_rung=1),
    ]


def _infer_family_tag(cfg: GenomeConfig) -> str:
    if cfg.adaptation == "hierarchical_reader" or cfg.max_chunks > 1:
        return "G11"
    if cfg.curriculum == "hard_negative":
        return "G10"
    if cfg.multitask and cfg.supervision in ("hybrid", "teacher_only"):
        return "G09"
    if cfg.multitask:
        return "G08"
    if cfg.supervision in ("hybrid", "teacher_only") and cfg.adaptation in ("frozen_linear", "layer_pool", "mlp_reader"):
        return "G07"
    if cfg.adaptation == "full_ft":
        return "G06"
    if cfg.adaptation == "lora":
        return "G05" if cfg.lora_rank >= 12 else "G04"
    if cfg.adaptation == "top_layers":
        return "G03"
    if cfg.adaptation == "mlp_reader":
        return "G02"
    if cfg.adaptation == "layer_pool":
        return "G01"
    return "G00"


def mutate_config(parent: GenomeConfig, rng: SplitMix64, *, allow_gpu_escalation: bool = False) -> tuple[GenomeConfig, str]:
    """Point or structural mutation returning `(mutated_config, mutation_locus)`."""
    d = parent.dump()
    loci = [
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
    ]
    if allow_gpu_escalation:
        loci.append("adaptation")
    locus = loci[rng.rand_index(len(loci))]

    if locus == "lr":
        factors = (0.5, 0.7, 1.4, 2.0)
        f = factors[rng.rand_index(len(factors))]
        d["lr"] = round(max(5e-6, min(2e-2, float(d["lr"]) * f)), 8)
    elif locus == "supervision":
        d["supervision"] = _SUPERVISION_MODES[rng.rand_index(len(_SUPERVISION_MODES))]
        if d["supervision"] == "gold_only":
            d["kd_alpha"] = 0.0
        elif d["supervision"] == "teacher_only":
            d["kd_alpha"] = 1.0
        else:
            alphas = (0.35, 0.5, 0.65, 0.8)
            d["kd_alpha"] = alphas[rng.rand_index(len(alphas))]
    elif locus == "kd_params":
        d["supervision"] = "hybrid"
        alphas = (0.25, 0.4, 0.55, 0.7, 0.85)
        temps = (1.0, 1.5, 2.0, 3.0, 4.0)
        d["kd_alpha"] = alphas[rng.rand_index(len(alphas))]
        d["kd_temperature"] = temps[rng.rand_index(len(temps))]
    elif locus == "layer_pool_mode":
        d["layer_pool_mode"] = _POOL_MODES[rng.rand_index(len(_POOL_MODES))]
        if d["adaptation"] == "frozen_linear" and d["layer_pool_mode"] != "last":
            d["adaptation"] = "layer_pool"
    elif locus == "reader_hidden":
        hiddens = (0, 256, 512, 768, 1024)
        h = hiddens[rng.rand_index(len(hiddens))]
        d["reader_hidden"] = h
        if h > 0 and d["adaptation"] in ("frozen_linear", "layer_pool"):
            d["adaptation"] = "mlp_reader"
        elif h == 0 and d["adaptation"] == "mlp_reader":
            d["adaptation"] = "layer_pool" if d["layer_pool_mode"] != "last" else "frozen_linear"
    elif locus == "loss_type":
        lt = _LOSS_TYPES[rng.rand_index(len(_LOSS_TYPES))]
        d["loss_type"] = lt
        d["label_smoothing"] = 0.05 if lt == "label_smoothing" else 0.0
        d["focal_gamma"] = 1.5 if lt == "focal" else 0.0
    elif locus == "curriculum":
        cur = _CURRICULA[rng.rand_index(len(_CURRICULA))]
        d["curriculum"] = cur
        d["hard_negative_boost"] = 2.5 if cur == "hard_negative" else 1.0
    elif locus == "multitask":
        d["multitask"] = not bool(d["multitask"])
    elif locus == "dropout_wd":
        drops = (0.05, 0.1, 0.2, 0.3)
        wds = (0.001, 0.01, 0.05, 0.1)
        d["dropout"] = drops[rng.rand_index(len(drops))]
        d["weight_decay"] = wds[rng.rand_index(len(wds))]
    elif locus == "hierarchical":
        if d["max_chunks"] <= 1:
            d["adaptation"] = "hierarchical_reader"
            d["max_chunks"] = 6
            d["max_len"] = 2048
            if int(d["reader_hidden"]) == 0:
                d["reader_hidden"] = 512
        else:
            d["adaptation"] = "mlp_reader" if int(d["reader_hidden"]) > 0 else "layer_pool"
            d["max_chunks"] = 1
            d["max_len"] = 512
    elif locus == "adaptation":
        gpu_modes = ("top_layers", "lora", "lora", "full_ft")
        m = gpu_modes[rng.rand_index(len(gpu_modes))]
        d["adaptation"] = m
        d["use_cached_repr"] = False
        if m == "top_layers":
            d["unfreeze_top_k"] = 4
            d["lr"] = 5e-5
            d["fidelity_rung"] = 2
            d["epochs"] = 2
            d["batch_size"] = 16
        elif m == "lora":
            ranks = (8, 16)
            d["lora_rank"] = ranks[rng.rand_index(2)]
            d["lr"] = 1.5e-4
            d["fidelity_rung"] = 2
            d["epochs"] = 2
            d["batch_size"] = 16
        else:
            d["lr"] = 2e-5
            d["fidelity_rung"] = 3
            d["epochs"] = 2
            d["batch_size"] = 16

    cfg = GenomeConfig.load(d)
    cfg.family = _infer_family_tag(cfg)
    return cfg, locus


def crossover_configs(parent_a: GenomeConfig, parent_b: GenomeConfig, rng: SplitMix64) -> GenomeConfig:
    """Homologous uniform crossover between two compatible backbone configurations."""
    if parent_a.backbone != parent_b.backbone:
        raise ValueError(f"Incompatible backbones for crossover: {parent_a.backbone} vs {parent_b.backbone}")
    da = parent_a.dump()
    db = parent_b.dump()
    merged: dict[str, Any] = {"backbone": parent_a.backbone}
    # Group linked gene blocks so crossover never creates invalid half-states
    blocks: list[tuple[str, ...]] = [
        ("adaptation", "reader_hidden", "lora_rank", "unfreeze_top_k", "use_cached_repr", "fidelity_rung", "epochs", "batch_size", "max_len", "max_chunks", "chunk_stride"),
        ("supervision", "kd_alpha", "kd_temperature"),
        ("layer_pool_mode",),
        ("multitask",),
        ("lr", "weight_decay", "dropout"),
        ("loss_type", "label_smoothing", "focal_gamma"),
        ("curriculum", "hard_negative_boost"),
    ]
    for block in blocks:
        src = da if (rng.next_u64() & 1) == 0 else db
        for k in block:
            merged[k] = src[k]
    merged["warm_start_genome_id"] = ""
    cfg = GenomeConfig.load(merged)
    # Keep LR compatible with backbone training vs head-only
    if cfg.requires_gpu_backbone() and cfg.lr > 5e-4:
        cfg.lr = 1.5e-4 if cfg.adaptation == "lora" else 3e-5
    elif not cfg.requires_gpu_backbone() and cfg.lr < 2e-4:
        cfg.lr = 1.5e-3
    cfg.family = _infer_family_tag(cfg)
    return cfg


def spawn_mutated_genome(
    parent: GenomeRecord,
    rng: SplitMix64,
    *,
    strategy: str = "hanzo_hybrid",
    allow_gpu_escalation: bool = False,
) -> GenomeRecord:
    cfg, locus = mutate_config(parent.config, rng, allow_gpu_escalation=allow_gpu_escalation)
    if cfg.requires_gpu_backbone() and parent.checkpoint_uri:
        cfg.warm_start_genome_id = parent.genome_id
    child = GenomeRecord(
        population=parent.population,
        benchmark=parent.benchmark,
        generation=parent.generation + 1,
        parent_ids=[parent.genome_id],
        operator=f"mutate:{locus}",
        strategy=strategy,
        hypothesis=f"Mutate `{locus}` from parent {parent.genome_id} ({parent.fitness.primary_score:.4f}) -> {cfg.family}",
        config=cfg,
        lineage=LineagePolicy.derive(DataPurpose.TRAIN, True, [parent.lineage]),
    )
    return child.finalize()


def spawn_crossover_genome(
    parent_a: GenomeRecord,
    parent_b: GenomeRecord,
    rng: SplitMix64,
    *,
    strategy: str = "hanzo_hybrid",
) -> GenomeRecord:
    cfg = crossover_configs(parent_a.config, parent_b.config, rng)
    better_parent = parent_a if parent_a.fitness.primary_score >= parent_b.fitness.primary_score else parent_b
    if cfg.requires_gpu_backbone() and better_parent.checkpoint_uri:
        cfg.warm_start_genome_id = better_parent.genome_id
    gen = max(parent_a.generation, parent_b.generation) + 1
    child = GenomeRecord(
        population=better_parent.population,
        benchmark=better_parent.benchmark,
        generation=gen,
        parent_ids=[parent_a.genome_id, parent_b.genome_id],
        operator="crossover:homologous",
        strategy=strategy,
        hypothesis=f"Crossover {parent_a.genome_id} ({parent_a.config.family}) x {parent_b.genome_id} ({parent_b.config.family}) -> {cfg.family}",
        config=cfg,
        lineage=LineagePolicy.derive(DataPurpose.TRAIN, True, [parent_a.lineage, parent_b.lineage]),
    )
    return child.finalize()


def transfer_genes(
    donor: GenomeRecord,
    target_population: str,
    target_benchmark: str,
    recipient_base: GenomeConfig | None = None,
    *,
    strategy: str = "hanzo_hybrid",
) -> GenomeRecord:
    """Transplant winning supervision, pooling, reader, loss, and curriculum genes across benchmarks."""
    if donor.verdict in ("refuted", "dead_end", "failed"):
        raise ValueError(f"Refusing to transfer genes from refuted/failed genome {donor.genome_id}")
    base = (recipient_base or GenomeConfig(backbone=donor.config.backbone)).dump()
    dc = donor.config.dump()
    for gene in (
        "layer_pool_mode",
        "reader_hidden",
        "supervision",
        "kd_alpha",
        "kd_temperature",
        "loss_type",
        "label_smoothing",
        "focal_gamma",
        "curriculum",
        "hard_negative_boost",
        "dropout",
        "weight_decay",
    ):
        base[gene] = dc[gene]
    if int(base["reader_hidden"]) > 0 and base["adaptation"] in ("frozen_linear", "layer_pool"):
        base["adaptation"] = "mlp_reader"
    elif base["layer_pool_mode"] != "last" and base["adaptation"] == "frozen_linear":
        base["adaptation"] = "layer_pool"
    cfg = GenomeConfig.load(base)
    cfg.family = _infer_family_tag(cfg)
    child = GenomeRecord(
        population=target_population,
        benchmark=target_benchmark,
        generation=donor.generation + 1,
        parent_ids=[donor.genome_id],
        operator=f"gene_transfer:{donor.benchmark}->{target_benchmark}",
        strategy=strategy,
        hypothesis=(
            f"Cross-task transfer of {donor.config.family} genes (pool={cfg.layer_pool_mode}, "
            f"sup={cfg.supervision}, loss={cfg.loss_type}, curr={cfg.curriculum}) from "
            f"{donor.benchmark} ({donor.fitness.primary_score:.4f}) to {target_benchmark}"
        ),
        config=cfg,
        lineage=LineagePolicy.derive(DataPurpose.TRAIN, True, [donor.lineage]),
    )
    return child.finalize()


# ── Exact Matérn-5/2 Gaussian Process + Expected Improvement (zero external deps) ──


def _matern52(a: Sequence[float], b: Sequence[float], length_scale: float = 0.65) -> float:
    sq = 0.0
    for x, y in zip(a, b):
        d = (x - y) / length_scale
        sq += d * d
    r = math.sqrt(sq)
    s5 = math.sqrt(5.0) * r
    return (1.0 + s5 + (5.0 / 3.0) * sq) * math.exp(-s5)


def _cholesky(mat: list[list[float]]) -> list[list[float]]:
    n = len(mat)
    low = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            s = sum(low[i][k] * low[j][k] for k in range(j))
            if i == j:
                val = mat[i][i] - s
                low[i][j] = math.sqrt(max(1e-12, val))
            else:
                low[i][j] = (mat[i][j] - s) / low[j][j]
    return low


def _solve_lower(low: list[list[float]], rhs: Sequence[float]) -> list[float]:
    n = len(low)
    y = [0.0] * n
    for i in range(n):
        s = sum(low[i][k] * y[k] for k in range(i))
        y[i] = (rhs[i] - s) / low[i][i]
    return y


def _solve_upper_t(low: list[list[float]], rhs: Sequence[float]) -> list[float]:
    n = len(low)
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = sum(low[k][i] * x[k] for k in range(i + 1, n))
        x[i] = (rhs[i] - s) / low[i][i]
    return x


def _norm_pdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def gp_matern52_ei(
    observed_x: Sequence[Sequence[float]],
    observed_y: Sequence[float],
    candidates_x: Sequence[Sequence[float]],
    *,
    noise_var: float = 1e-4,
    xi: float = 0.002,
) -> list[float]:
    """Expected Improvement under a zero-mean standardized Matérn-5/2 Gaussian Process."""
    n = len(observed_x)
    if n == 0 or not candidates_x:
        return [1.0 for _ in candidates_x]
    mean_y = sum(observed_y) / float(n)
    var_y = sum((y - mean_y) ** 2 for y in observed_y) / float(max(1, n))
    std_y = math.sqrt(var_y) if var_y > 1e-12 else 1.0
    norm_y = [(y - mean_y) / std_y for y in observed_y]
    best_y = max(norm_y)

    k_mat = [
        [
            _matern52(observed_x[i], observed_x[j]) + (noise_var if i == j else 0.0)
            for j in range(n)
        ]
        for i in range(n)
    ]
    low = _cholesky(k_mat)
    alpha = _solve_upper_t(low, _solve_lower(low, norm_y))

    eis: list[float] = []
    for cx in candidates_x:
        k_star = [_matern52(cx, ox) for ox in observed_x]
        mu = sum(ks * a for ks, a in zip(k_star, alpha))
        v = _solve_lower(low, k_star)
        sigma2 = max(1e-12, 1.0 - sum(vi * vi for vi in v))
        sigma = math.sqrt(sigma2)
        imp = mu - best_y - (xi / std_y)
        z = imp / sigma
        ei = imp * _norm_cdf(z) + sigma * _norm_pdf(z)
        eis.append(max(0.0, ei * std_y))
    return eis


# ── Resource Admission & Durable Population Ledger ──


@dataclass
class ResourceStatus(_Digest):
    admitted: bool = False
    available_ram_gib: float = 0.0
    available_vram_gib: float = 0.0
    reason: str = ""


@dataclass
class ResourceAdmissionPolicy(_Digest):
    """Memory-aware GPU/CPU admission gate. Never disables host OOM protection."""

    min_available_ram_gib: float = 12.0
    min_available_vram_gib: float = 4.0

    def check_host(self, *, require_gpu: bool = True, free_vram_bytes: int | None = None) -> ResourceStatus:
        avail_kb = 0
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                if line.startswith("MemAvailable:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        avail_kb = int(parts[1])
                    break
        ram_gib = avail_kb / (1024.0 * 1024.0) if avail_kb > 0 else 64.0
        if ram_gib < self.min_available_ram_gib:
            return ResourceStatus(False, round(ram_gib, 3), 0.0, f"insufficient_ram:{ram_gib:.2f}GiB<{self.min_available_ram_gib:.2f}GiB")
        if not require_gpu:
            return ResourceStatus(True, round(ram_gib, 3), 0.0, "admitted_cpu")

        vram_gib = 0.0
        if free_vram_bytes is not None:
            vram_gib = free_vram_bytes / float(1 << 30)
        else:
            # Query torch.cuda without failing if torch is absent
            try:
                import torch  # type: ignore[import-not-found]

                if torch.cuda.is_available():
                    free_b, _ = torch.cuda.mem_get_info()
                    vram_gib = free_b / float(1 << 30)
            except Exception:
                vram_gib = ram_gib  # Unified memory fallback (e.g., GB10)
        if vram_gib < self.min_available_vram_gib:
            return ResourceStatus(False, round(ram_gib, 3), round(vram_gib, 3), f"insufficient_vram:{vram_gib:.2f}GiB<{self.min_available_vram_gib:.2f}GiB")
        return ResourceStatus(True, round(ram_gib, 3), round(vram_gib, 3), "admitted_gpu")


class SearchStrategyEngine:
    """Unified evolutionary & baseline search controller implementing all 6 strategies."""

    def __init__(
        self,
        strategy: str,
        population: str,
        benchmark: str,
        *,
        backbone: str = "kai-2.0-s3",
        seed: int = 20261128,
        reg_evo_window: int = 24,
        reg_evo_tournament: int = 6,
        crossover_prob: float = 0.30,
        exploration_xi: float = 0.002,
        migration_prob: float = 0.25,
        forbid_search_lockbox: bool = False,
        operator_weights: Mapping[str, float] | None = None,
    ):
        if strategy not in SEARCH_STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy!r}; expected one of {SEARCH_STRATEGIES}")
        if population not in POPULATIONS:
            raise ValueError(f"Unknown population {population!r}; expected one of {POPULATIONS}")
        self.strategy = strategy
        self.population = population
        self.benchmark = benchmark
        self.backbone = backbone
        self.rng = SplitMix64(seed)
        self.reg_evo_window = max(4, reg_evo_window)
        self.reg_evo_tournament = max(2, reg_evo_tournament)
        self.crossover_prob = max(0.0, min(1.0, float(crossover_prob)))
        self.exploration_xi = max(1e-6, float(exploration_xi))
        self.migration_prob = max(0.0, min(1.0, float(migration_prob)))
        self.forbid_search_lockbox = bool(forbid_search_lockbox)
        self.operator_weights: dict[str, float] = dict(operator_weights or {})

        self.history: list[GenomeRecord] = []
        self.aging_queue: deque[GenomeRecord] = deque(maxlen=self.reg_evo_window)
        self.archive = MapElitesArchive()
        self.asha = AshaScheduler()
        self.seen_fingerprints: set[str] = set()
        self.dead_end_fingerprints: set[str] = set()
        self.donor_pool: list[GenomeRecord] = []
        self._seq_cursor = 0

    def register_dead_end(self, fingerprint: str) -> None:
        if fingerprint:
            self.dead_end_fingerprints.add(fingerprint)

    def register_donor(self, donor: GenomeRecord) -> None:
        if donor.evaluated and donor.verdict not in ("refuted", "dead_end", "failed"):
            self.donor_pool.append(donor)

    def observe(self, genome: GenomeRecord) -> None:
        if self.forbid_search_lockbox and genome.fitness.lockbox_score is not None:
            raise ContaminationError(
                f"Lockbox hygiene violation: genome {genome.genome_id!r} passed to SearchStrategyEngine.observe() "
                "with non-None `lockbox_score` while `forbid_search_lockbox=True`."
            )
        genome.finalize()
        self.seen_fingerprints.add(genome.config.structural_fingerprint())
        self.seen_fingerprints.add(genome.config_fingerprint)
        if genome.verdict in ("refuted", "dead_end", "failed"):
            self.dead_end_fingerprints.add(genome.config.structural_fingerprint())
        self.history.append(genome)
        if genome.evaluated:
            self.aging_queue.append(genome)
            self.archive.insert(genome)
            self.asha.record(genome)

    def _is_novel(self, cfg: GenomeConfig) -> bool:
        sfp = cfg.structural_fingerprint()
        return sfp not in self.seen_fingerprints and sfp not in self.dead_end_fingerprints

    def _wrap_seed(self, cfg: GenomeConfig, op: str = "seed") -> GenomeRecord:
        g = GenomeRecord(
            population=self.population,
            benchmark=self.benchmark,
            generation=0,
            parent_ids=[],
            operator=op,
            strategy=self.strategy,
            hypothesis=f"Seed {cfg.family}: {GENOME_FAMILIES.get(cfg.family, cfg.adaptation)}",
            config=cfg,
        ).finalize()
        return g

    def _random_config(self, *, cached_only: bool = False, allow_gpu: bool = False) -> GenomeConfig:
        seeds = seed_genome_templates(self.backbone)
        if cached_only:
            seeds = [s for s in seeds if s.use_cached_repr and not s.requires_gpu_backbone()]
        base = seeds[self.rng.rand_index(len(seeds))]
        cfg, _ = mutate_config(base, self.rng, allow_gpu_escalation=allow_gpu and not cached_only)
        if cached_only and cfg.requires_gpu_backbone():
            cfg.use_cached_repr = True
            cfg.adaptation = "mlp_reader" if cfg.reader_hidden > 0 else "layer_pool"
            cfg.family = _infer_family_tag(cfg)
        return cfg

    def propose_one(self, *, allow_gpu: bool = True) -> GenomeRecord:
        seeds = seed_genome_templates(self.backbone)
        if not allow_gpu:
            seeds = [s for s in seeds if not s.requires_gpu_backbone()]

        # 1. Sequential fine-tuning control: fixed linear schedule without population feedback
        if self.strategy == "sequential_finetuning":
            ordered = [
                GenomeConfig(backbone=self.backbone, family="G00", adaptation="frozen_linear", lr=3e-3, epochs=15, use_cached_repr=True, fidelity_rung=1),
                GenomeConfig(backbone=self.backbone, family="G02", adaptation="mlp_reader", reader_hidden=512, lr=2e-3, epochs=20, use_cached_repr=True, fidelity_rung=1),
                GenomeConfig(backbone=self.backbone, family="G01", adaptation="layer_pool", layer_pool_mode="learned_softmax", lr=3e-3, epochs=18, use_cached_repr=True, fidelity_rung=1),
                GenomeConfig(backbone=self.backbone, family="G08", adaptation="mlp_reader", reader_hidden=512, multitask=True, lr=2e-3, epochs=20, use_cached_repr=True, fidelity_rung=1),
                GenomeConfig(backbone=self.backbone, family="G07", adaptation="mlp_reader", reader_hidden=512, supervision="hybrid", kd_alpha=0.5, lr=2e-3, epochs=20, use_cached_repr=True, fidelity_rung=1),
                GenomeConfig(backbone=self.backbone, family="G09", adaptation="mlp_reader", reader_hidden=512, multitask=True, supervision="hybrid", kd_alpha=0.6, lr=2e-3, epochs=22, use_cached_repr=True, fidelity_rung=1),
            ]
            if allow_gpu:
                ordered.extend([
                    GenomeConfig(backbone=self.backbone, family="G04", adaptation="lora", lora_rank=8, lr=2e-4, epochs=2, use_cached_repr=False, fidelity_rung=2),
                    GenomeConfig(backbone=self.backbone, family="G06", adaptation="full_ft", lr=2e-5, epochs=2, use_cached_repr=False, fidelity_rung=3),
                ])
            while self._seq_cursor < len(ordered):
                cand = ordered[self._seq_cursor]
                self._seq_cursor += 1
                if self._is_novel(cand):
                    self.seen_fingerprints.add(cand.structural_fingerprint())
                    return self._wrap_seed(cand, op=f"sequential_step:{self._seq_cursor}")
            # Linear LR grid continuation
            for step in range(1, 200):
                base = ordered[(self._seq_cursor + step) % len(ordered)]
                d = base.dump()
                d["lr"] = round(max(1e-5, float(d["lr"]) * (0.85 ** (step % 7 + 1))), 8)
                d["dropout"] = round(0.05 + 0.05 * ((step // 7) % 5), 3)
                cand = GenomeConfig.load(d)
                if self._is_novel(cand):
                    self._seq_cursor += 1
                    self.seen_fingerprints.add(cand.structural_fingerprint())
                    return self._wrap_seed(cand, op=f"sequential_grid:{self._seq_cursor}")

        # 2. Random search baseline
        if self.strategy == "random_search":
            for _ in range(128):
                cand = self._random_config(cached_only=not allow_gpu, allow_gpu=allow_gpu)
                if self._is_novel(cand):
                    self.seen_fingerprints.add(cand.structural_fingerprint())
                    return self._wrap_seed(cand, op="random_sample")

        # Initial warmup (< 4 evaluated genomes) for model/population-based strategies
        evaled = [g for g in self.history if g.evaluated]
        if len(evaled) < 4:
            for s in seeds:
                if self._is_novel(s):
                    self.seen_fingerprints.add(s.structural_fingerprint())
                    return self._wrap_seed(s, op="population_seed")

        # 3. Bayesian Optimization (Matérn-5/2 GP + Expected Improvement)
        if self.strategy == "bayesian_optimization":
            obs_x = [g.config.to_feature_vector() for g in evaled]
            obs_y = [g.fitness.primary_score for g in evaled]
            pool: list[GenomeConfig] = []
            for _ in range(64):
                c = self._random_config(cached_only=not allow_gpu, allow_gpu=allow_gpu)
                if self._is_novel(c):
                    pool.append(c)
            if pool:
                eis = gp_matern52_ei(obs_x, obs_y, [c.to_feature_vector() for c in pool], xi=self.exploration_xi)
                best_idx = max(range(len(pool)), key=lambda i: eis[i])
                chosen = pool[best_idx]
                self.seen_fingerprints.add(chosen.structural_fingerprint())
                best_parent = max(evaled, key=lambda g: g.fitness.primary_score)
                return GenomeRecord(
                    population=self.population,
                    benchmark=self.benchmark,
                    generation=best_parent.generation + 1,
                    parent_ids=[best_parent.genome_id],
                    operator=f"gp_ei:ei={eis[best_idx]:.5f}",
                    strategy=self.strategy,
                    hypothesis=f"GP-Matérn52 Expected Improvement max candidate ({chosen.family}, EI={eis[best_idx]:.5f})",
                    config=chosen,
                    lineage=LineagePolicy.derive(DataPurpose.TRAIN, True, [best_parent.lineage]),
                ).finalize()

        # 4. Regularized Evolution (aging population + tournament selection + mutation/crossover)
        if self.strategy == "regularized_evolution":
            window = list(self.aging_queue) or evaled
            for _ in range(64):
                k = min(len(window), self.reg_evo_tournament)
                sample = [window[self.rng.rand_index(len(window))] for _ in range(k)]
                sample.sort(key=lambda g: g.fitness.primary_score, reverse=True)
                if len(sample) >= 2 and self.rng.next_f64() < self.crossover_prob and sample[0].config.backbone == sample[1].config.backbone:
                    child = spawn_crossover_genome(sample[0], sample[1], self.rng, strategy=self.strategy)
                else:
                    child = spawn_mutated_genome(sample[0], self.rng, strategy=self.strategy, allow_gpu_escalation=allow_gpu)
                if not allow_gpu and child.config.requires_gpu_backbone():
                    continue
                if self._is_novel(child.config):
                    self.seen_fingerprints.add(child.config.structural_fingerprint())
                    return child

        # 5. MAP-Elites + ASHA
        if self.strategy == "map_elites_asha":
            for rung in (0, 1, 2):
                if rung >= 1 and not allow_gpu:
                    break
                prom = self.asha.promotable(rung)
                if prom is not None:
                    child = self.asha.promote(prom)
                    if not allow_gpu and child.config.requires_gpu_backbone():
                        continue
                    if self._is_novel(child.config):
                        self.seen_fingerprints.add(child.config.structural_fingerprint())
                        return child
            elites = self.archive.elites() or evaled
            for _ in range(64):
                parent = elites[self.rng.rand_index(len(elites))]
                if len(elites) >= 2 and self.rng.next_f64() < self.crossover_prob:
                    other = elites[self.rng.rand_index(len(elites))]
                    if other.genome_id != parent.genome_id and other.config.backbone == parent.config.backbone:
                        child = spawn_crossover_genome(parent, other, self.rng, strategy=self.strategy)
                    else:
                        child = spawn_mutated_genome(parent, self.rng, strategy=self.strategy, allow_gpu_escalation=False)
                else:
                    child = spawn_mutated_genome(parent, self.rng, strategy=self.strategy, allow_gpu_escalation=False)
                # Start fresh explorations at Rung 0 (cheap CPU cache) so ASHA filters before higher rungs
                if child.config.use_cached_repr and len(self.asha.rungs[0]) >= 0 and self.rng.next_f64() < 0.7:
                    child.config.fidelity_rung = 0
                    child.config.epochs = min(child.config.epochs, 6)
                    child.finalize()
                if self._is_novel(child.config):
                    self.seen_fingerprints.add(child.config.structural_fingerprint())
                    return child

        # 6. Hanzo Hybrid Evolutionary Search:
        #    (a) Cross-task gene transfer from proven donor genomes,
        #    (b) ASHA multi-fidelity rung promotion of proven top-quantile Rung-0/1 winners,
        #    (c) Generate candidate brood via MAP-Elites + Regularized Evolution mutation & crossover,
        #    (d) Prescreen candidate brood with Matérn-5/2 GP Expected Improvement on Rung-0/1 CPU cache!
        if self.strategy == "hanzo_hybrid":
            if self.migration_prob > 0.0:
                for donor in self.donor_pool:
                    if donor.benchmark != self.benchmark:
                        best_local = max(evaled, key=lambda g: g.fitness.primary_score)
                        transferred = transfer_genes(
                            donor,
                            self.population,
                            self.benchmark,
                            best_local.config,
                            strategy=self.strategy,
                        )
                        if not allow_gpu and transferred.config.requires_gpu_backbone():
                            transferred.config.use_cached_repr = True
                            transferred.config.adaptation = "mlp_reader"
                            transferred.config.fidelity_rung = 1
                            transferred.finalize()
                        if self._is_novel(transferred.config):
                            self.seen_fingerprints.add(transferred.config.structural_fingerprint())
                            return transferred

            for rung in (0, 1, 2):
                if rung >= 1 and not allow_gpu:
                    break
                prom = self.asha.promotable(rung)
                if prom is not None:
                    child = self.asha.promote(prom)
                    if (allow_gpu or not child.config.requires_gpu_backbone()) and self._is_novel(child.config):
                        self.seen_fingerprints.add(child.config.structural_fingerprint())
                        return child

            elites = self.archive.elites()
            window = list(self.aging_queue) or evaled
            brood: list[GenomeRecord] = []
            for _ in range(32):
                # 50% tournament from aging queue, 50% elite from MAP-Elites
                if elites and self.rng.next_f64() < 0.5:
                    p1 = elites[self.rng.rand_index(len(elites))]
                else:
                    k = min(len(window), self.reg_evo_tournament)
                    tourn = [window[self.rng.rand_index(len(window))] for _ in range(k)]
                    p1 = max(tourn, key=lambda g: g.fitness.primary_score)
                if len(elites) >= 2 and self.rng.next_f64() < self.crossover_prob:
                    p2 = elites[self.rng.rand_index(len(elites))]
                    if p2.genome_id != p1.genome_id and p2.config.backbone == p1.config.backbone:
                        cand = spawn_crossover_genome(p1, p2, self.rng, strategy=self.strategy)
                    else:
                        cand = spawn_mutated_genome(p1, self.rng, strategy=self.strategy, allow_gpu_escalation=False)
                else:
                    cand = spawn_mutated_genome(p1, self.rng, strategy=self.strategy, allow_gpu_escalation=False)
                if not allow_gpu and cand.config.requires_gpu_backbone():
                    continue
                if self._is_novel(cand.config):
                    brood.append(cand)
            if brood:
                obs_x = [g.config.to_feature_vector() for g in evaled]
                obs_y = [g.fitness.primary_score for g in evaled]
                eis = gp_matern52_ei(obs_x, obs_y, [b.config.to_feature_vector() for b in brood], xi=self.exploration_xi)
                best_idx = max(range(len(brood)), key=lambda i: eis[i])
                winner = brood[best_idx]
                self.seen_fingerprints.add(winner.config.structural_fingerprint())
                return winner

        # Fallback guaranteed novel mutation
        fallback = self._random_config(cached_only=not allow_gpu, allow_gpu=allow_gpu)
        fallback.lr = round(fallback.lr * (1.0 + 1e-3 * len(self.history)), 8)
        self.seen_fingerprints.add(fallback.structural_fingerprint())
        return self._wrap_seed(fallback, op="fallback_explore")


@dataclass
class StrategyComparisonMetrics(_Digest):
    """Controlled head-to-head search efficiency metrics under matched resource budgets."""

    strategy: str = ""
    population: str = ""
    benchmark: str = ""
    trials_evaluated: int = 0
    generations_reached: int = 0
    validated_improvements: int = 0
    advancement_gate_passes: int = 0
    best_score: float = 0.0
    baseline_score: float = 0.0
    jev_ref: float = 0.0
    margin_vs_jev: float = 0.0
    total_gpu_seconds: float = 0.0
    total_cpu_seconds: float = 0.0
    total_wall_seconds: float = 0.0
    improvements_per_gpu_hour: float = 0.0
    improvements_per_compute_hour: float = 0.0
    qd_diversity_score: float = 0.0
    niches_filled: int = 0
    pareto_size: int = 0
    transfer_attempts: int = 0
    transfer_improvements: int = 0
    transfer_yield: float = 0.0
    time_to_first_improvement_sec: float | None = None
    gpu_sec_to_first_improvement: float | None = None


def summarize_strategy_run(
    strategy: str,
    population: str,
    benchmark: str,
    genomes: Sequence[GenomeRecord],
    *,
    baseline_score: float,
    jev_ref: float,
    gate: AdvancementGate | None = None,
    min_improvement_delta: float = 0.001,
) -> StrategyComparisonMetrics:
    evaled = [g for g in genomes if g.evaluated]
    archive = MapElitesArchive()
    for g in evaled:
        archive.insert(g)
    p_front = pareto_frontier(evaled)

    running_best = baseline_score
    validated_imps = 0
    gate_passes = 0
    cum_wall = 0.0
    cum_gpu = 0.0
    first_wall: float | None = None
    first_gpu: float | None = None
    transfer_attempts = 0
    transfer_imps = 0

    for g in evaled:
        cum_wall += max(0.0, g.fitness.wall_seconds)
        cum_gpu += max(0.0, g.fitness.gpu_seconds)
        is_transfer = g.operator.startswith("gene_transfer:")
        if is_transfer:
            transfer_attempts += 1
        if g.fitness.primary_score >= baseline_score + min_improvement_delta and g.fitness.primary_score > running_best + 1e-6:
            validated_imps += 1
            running_best = g.fitness.primary_score
            if first_wall is None:
                first_wall = round(cum_wall, 4)
                first_gpu = round(cum_gpu, 4)
            if is_transfer:
                transfer_imps += 1
        elif is_transfer and g.fitness.primary_score >= baseline_score + min_improvement_delta:
            transfer_imps += 1
        if gate is not None and gate.check(g.fitness).passed:
            gate_passes += 1

    total_cpu = sum(max(0.0, g.fitness.cpu_seconds) for g in evaled)
    best_score = max((g.fitness.primary_score for g in evaled), default=baseline_score)
    max_gen = max((g.generation for g in evaled), default=0)

    gpu_hours = cum_gpu / 3600.0
    # Effective compute hours = GPU hours + 0.1 * CPU hours (so pure CPU representation-cache runs also have finite denominator)
    eff_hours = max(1e-6, gpu_hours + 0.1 * (total_cpu / 3600.0))
    imp_per_gpu_h = (validated_imps / gpu_hours) if gpu_hours > 1e-6 else (validated_imps / eff_hours)
    imp_per_eff_h = validated_imps / eff_hours
    t_yield = (transfer_imps / float(transfer_attempts)) if transfer_attempts > 0 else 0.0

    return StrategyComparisonMetrics(
        strategy=strategy,
        population=population,
        benchmark=benchmark,
        trials_evaluated=len(evaled),
        generations_reached=max_gen,
        validated_improvements=validated_imps,
        advancement_gate_passes=gate_passes,
        best_score=round(best_score, 6),
        baseline_score=round(baseline_score, 6),
        jev_ref=round(jev_ref, 6),
        margin_vs_jev=round(best_score - jev_ref, 6),
        total_gpu_seconds=round(cum_gpu, 4),
        total_cpu_seconds=round(total_cpu, 4),
        total_wall_seconds=round(cum_wall, 4),
        improvements_per_gpu_hour=round(imp_per_gpu_h, 4),
        improvements_per_compute_hour=round(imp_per_eff_h, 4),
        qd_diversity_score=round(archive.qd_score(), 6),
        niches_filled=len(archive.cells),
        pareto_size=len(p_front),
        transfer_attempts=transfer_attempts,
        transfer_improvements=transfer_imps,
        transfer_yield=round(t_yield, 4),
        time_to_first_improvement_sec=first_wall,
        gpu_sec_to_first_improvement=first_gpu,
    )


class PopulationLedger:
    """Durable multi-population store backed by `ResearchWal`, atomic JSON snapshots, leases, and `hanzoai/tasks`."""

    def __init__(self, root_dir: str | Path, *, worker_id: str = "evo-worker-0"):
        self.root = Path(root_dir).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.wal = ResearchWal.open(str(self.root), "kai-evolution", worker_id=worker_id)
        self.populations: dict[str, dict[str, GenomeRecord]] = {p: {} for p in POPULATIONS}
        self.dead_ends: list[DeadEndEntry] = []
        self._load_existing()

    def _snapshot_path(self, population: str) -> Path:
        return self.root / f"population_{population}.json"

    def _dead_ends_path(self) -> Path:
        return self.root / "dead_ends.json"

    def _load_existing(self) -> None:
        for pop in POPULATIONS:
            p = self._snapshot_path(pop)
            if p.is_file():
                raw = json.loads(p.read_text(encoding="utf-8"))
                for row in raw.get("genomes", []):
                    g = load(GenomeRecord, row)
                    self.populations[pop][g.genome_id] = g
        dp = self._dead_ends_path()
        if dp.is_file():
            raw = json.loads(dp.read_text(encoding="utf-8"))
            self.dead_ends = [load(DeadEndEntry, r) for r in raw.get("dead_ends", [])]

    def _persist_population(self, population: str) -> None:
        rows = [self.populations[population][gid].dump() for gid in sorted(self.populations[population])]
        data = json.dumps({"population": population, "count": len(rows), "genomes": rows}, indent=2, sort_keys=True).encode("utf-8")
        target = self._snapshot_path(population)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)

    def record_genome(self, genome: GenomeRecord) -> GenomeRecord:
        genome.finalize()
        if genome.population not in self.populations:
            raise ValueError(f"Unknown population {genome.population!r}")
        self.wal.append("genome_recorded", {"genome_id": genome.genome_id, "digest": genome.digest(), "genome": genome.dump()})
        self.populations[genome.population][genome.genome_id] = genome
        self._persist_population(genome.population)
        if genome.verdict in ("refuted", "dead_end", "failed"):
            de = DeadEndEntry(
                experiment_id=genome.genome_id,
                study=f"evo:{genome.population}:{genome.benchmark}",
                backend="CUDA" if genome.config.requires_gpu_backbone() else "CPU",
                shapes=[genome.config.family, genome.config.structural_fingerprint()[:16]],
                failure_diagnosis=genome.notes or f"verdict={genome.verdict} score={genome.fitness.primary_score:.4f}",
                next_hypothesis="Avoid duplicate structural fingerprint; mutate orthogonal locus",
            )
            self.dead_ends.append(de)
            data = json.dumps({"dead_ends": [x.dump() for x in self.dead_ends]}, indent=2, sort_keys=True).encode("utf-8")
            dp = self._dead_ends_path()
            tmp = dp.with_name(dp.name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, dp)
        return genome

    def list_population(self, population: str, *, benchmark: str = "") -> list[GenomeRecord]:
        items = list(self.populations.get(population, {}).values())
        if benchmark:
            items = [g for g in items if g.benchmark == benchmark]
        items.sort(key=lambda g: (g.generation, g.genome_id))
        return items

    def dispatch_via_tasks(
        self,
        client: Research,
        genome: GenomeRecord,
        command: Sequence[str],
        *,
        target: str = "local",
        lease_manager: CloudLeaseManager | None = None,
    ) -> dict[str, Any]:
        """Dispatch a genome evaluation durably through `hanzoai/tasks` (`hanzod`) with optional lease claim."""
        from . import tasks as sdk_tasks

        genome.finalize()
        lease_info: dict[str, Any] = {}
        if lease_manager is not None:
            outcome = lease_manager.acquire_lease(genome.population, genome.genome_id, ttl_sec=3600)
            acquired = outcome.lease is not None
            lease_info = {
                "acquired": acquired,
                "status": outcome.status,
                "holder": outcome.holder_worker_id,
                "fencing_token": outcome.fencing_token,
            }
            if not acquired:
                return {"dispatched": False, "reason": "lease_held_by_peer", "lease": lease_info}
        payload = {
            "genome_id": genome.genome_id,
            "digest": genome.digest(),
            "population": genome.population,
            "benchmark": genome.benchmark,
            "command": list(command),
        }
        resp = sdk_tasks.dispatch_task(
            client,
            payload,
            target=target or None,
            job_id=f"evo-{genome.genome_id}",
            required_backend="CUDA" if genome.config.requires_gpu_backbone() else "CPU",
        )
        self.wal.append("genome_dispatched", {"genome_id": genome.genome_id, "target": target, "lease": lease_info})
        return {"dispatched": True, "task": resp, "lease": lease_info}

