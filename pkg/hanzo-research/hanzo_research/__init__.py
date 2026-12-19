"""Hanzo Research: file measurements to `/v1/research` and `/v1/benchmark` with their provenance.

    from hanzo_research import Research, Run, capture, now

    r = Research()                                   # HANZO_API_KEY, else `hanzo auth token`
    p = capture(model="kai-1.3", weights="/models/kai-1.3", device="cpu", dtype="f32")
    run = Run(id="demo.latency-dev-cpu-kai", benchmark="demo.latency", split="dev",
              questions=200, answered=200, when=p.date)
    run.put("all", "p50_ms", 38.3, n=200, of=200)
    run.ended = now()
    p.apply(run)                                     # commit, system, version, by, notes
    r.record(runs=[run])
    r.grant(run.id, visibility="public", publishable=True)
    r.get_run(run.id, org="hanzo")                   # the public read, no credential

The Rust peer is the `hanzo-research` crate (hanzoai/ml): the same wire records, the same
RFC 8785 digests, the same lineage and WAL records.
"""

from . import (
    wal,
    wire,
    lease,
    spool,
    tasks,
    lineage,
    benchmark,
    canonical,
    controller,
    evolution,
    meta_evolution,
    provenance,
    protocol,
    testing,
    transfer,
)
from .evolution import (
    GENOME_FAMILIES,
    POPULATIONS,
    SEARCH_STRATEGIES,
    AdvancementDecision,
    AdvancementGate,
    AshaScheduler,
    FitnessMetrics,
    GenomeConfig,
    GenomeRecord,
    MapElitesArchive,
    MapElitesCell,
    PopulationLedger,
    ResourceAdmissionPolicy,
    ResourceStatus,
    SearchStrategyEngine,
    SplitMix64,
    StrategyComparisonMetrics,
    crossover_configs,
    gp_matern52_ei,
    mutate_config,
    pareto_frontier,
    seed_genome_templates,
    spawn_crossover_genome,
    spawn_mutated_genome,
    summarize_strategy_run,
    transfer_genes,
)
from .meta_evolution import (
    EVALUATION_TIERS,
    EVOLUTION_PROGRAMS,
    EXECUTABLE_DOMAINS,
    SURROGATE_KINDS,
    CostAccounting,
    EcosystemAllocation,
    EcosystemCoordinator,
    ImmutableEvaluatorSeal,
    MetaEvolutionEngine,
    MetaStrategyGenome,
    OperatorArmStats,
    OperatorBandit,
    ScientificFitnessSummary,
    TypedExecutableCandidate,
    assert_no_lockbox_in_search,
    assign_strategy_regrets,
    compute_scientific_fitness,
    crossover_meta_strategies,
    export_science_telemetry,
    mutate_meta_strategy,
    pareto_hypervolume_2d,
    seed_population_templates,
)
from .wal import ResearchWal
from .lease import CloudLeaseManager, Lease, LeaseLostError, LeaseOutcome
from .spool import SpoolCursor, SpoolReport, Spooler
from .tasks import DEFAULT_RETRY_POLICY, LinkedMachine, infer_machine_backends, parse_targets, resolve_task_queue
from .controller import (
    AutonomousController,
    CampaignRegistry,
    ExposureLedger,
    ExposureRecord,
    ObjectiveSpec,
    SearchArm,
    TrialSummary,
    arm_candidates,
    detect_host_backends,
    execute_subprocess,
    gpu_lock,
)
from .protocol import (
    CorrectnessChecks,
    CounterEvidence,
    ExperimentRecordV2,
    HardwareSpec,
    HypothesisRecord,
    LocalResearchLedger,
    Opportunity,
    OpportunityQueue,
    ResearchBudget,
    StatisticalComparison,
    SyncReceipt,
    WorkloadManifest,
    epistemic_verdict,
    research_yield,
    successor_research_lift,
)
from .testing import (
    ProgressiveAbPlan,
    ProgressiveAbResult,
    ProgressiveAbRunner,
    ProgressiveStage,
    ProgressiveStageOutput,
    beta_binomial_e_value,
    impacted_benchmarks,
    one_sided_mixture_e_value,
    paired_accuracy_look,
    paired_comparison,
    paired_mcnemar,
    paired_metric_anytime_look,
    paired_throughput_anytime_look,
    planned_looks,
    power_analysis,
    reference_accuracy_look,
    stable_order,
    student_t_ci95,
    wilson_ci95,
    student_t_one_sided_p,
    validate_dataset_manifest_sha256,
    validate_paired_binary_trace,
    verify_progressive_screen,
)
from .transfer import (
    DeadEndEntry,
    TransferCatalog,
    TransferEngine,
    generate_transfer_hypotheses,
)
from .wire import (
    IDENTITY,
    Ack,
    Gap,
    Run,
    Batch,
    Delta,
    Paper,
    Split,
    Study,
    Census,
    Record,
    Stored,
    Totals,
    Listing,
    Measure,
    Summary,
    Artifact,
    ResearchArtifact,
    Benchmark,
    KindTotal,
    Comparison,
    Difference,
    key,
    now,
    left,
    scope,
    token,
    claimed,
    completion,
)
from .client import DEFAULT_LIBS, Research, Experiment
from .errors import Error, Denied, Invalid, Limited, Missing, Unavailable
from .benchmark import Arena
from .canonical import digest, canonicalize
from .transport import VERSION
from .provenance import Provenance, capture

__version__ = VERSION

__all__ = [
    "Research",
    "Experiment",
    "Arena",
    "DEFAULT_LIBS",
    "Split",
    "Benchmark",
    "Measure",
    "Run",
    "Study",
    "Paper",
    "Difference",
    "Delta",
    "Comparison",
    "Census",
    "Gap",
    "Listing",
    "Batch",
    "Stored",
    "Artifact",
    "ResearchArtifact",
    "Record",
    "Ack",
    "KindTotal",
    "Totals",
    "Summary",
    "completion",
    "IDENTITY",
    "key",
    "token",
    "claimed",
    "left",
    "scope",
    "now",
    "canonicalize",
    "digest",
    "Provenance",
    "capture",
    "ResearchWal",
    "LinkedMachine",
    "DEFAULT_RETRY_POLICY",
    "infer_machine_backends",
    "parse_targets",
    "resolve_task_queue",
    "ResearchBudget",
    "HypothesisRecord",
    "CounterEvidence",
    "research_yield",
    "successor_research_lift",
    "SpoolCursor",
    "SpoolReport",
    "Spooler",
    "Lease",
    "LeaseOutcome",
    "LeaseLostError",
    "CloudLeaseManager",
    "HardwareSpec",
    "WorkloadManifest",
    "StatisticalComparison",
    "CorrectnessChecks",
    "ExperimentRecordV2",
    "Opportunity",
    "OpportunityQueue",
    "SyncReceipt",
    "LocalResearchLedger",
    "epistemic_verdict",
    "TransferCatalog",
    "DeadEndEntry",
    "TransferEngine",
    "generate_transfer_hypotheses",
    "ObjectiveSpec",
    "SearchArm",
    "CampaignRegistry",
    "ExposureRecord",
    "ExposureLedger",
    "TrialSummary",
    "AutonomousController",
    "arm_candidates",
    "detect_host_backends",
    "gpu_lock",
    "execute_subprocess",
    "planned_looks",
    "stable_order",
    "student_t_ci95",
    "wilson_ci95",
    "student_t_one_sided_p",
    "paired_comparison",
    "paired_mcnemar",
    "beta_binomial_e_value",
    "one_sided_mixture_e_value",
    "validate_dataset_manifest_sha256",
    "validate_paired_binary_trace",
    "paired_accuracy_look",
    "power_analysis",
    "paired_metric_anytime_look",
    "paired_throughput_anytime_look",
    "verify_progressive_screen",
    "impacted_benchmarks",
    "ProgressiveStage",
    "ProgressiveStageOutput",
    "ProgressiveAbPlan",
    "ProgressiveAbResult",
    "ProgressiveAbRunner",
    "Error",
    "Denied",
    "Missing",
    "Invalid",
    "Limited",
    "Unavailable",
    "benchmark",
    "canonical",
    "controller",
    "evolution",
    "lineage",
    "protocol",
    "provenance",
    "testing",
    "transfer",
    "wal",
    "wire",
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
    "configure",
    "client",
    "experiment",
    "query",
    "totals",
    "record",
    "benchmarks",
    "runs",
    "studies",
    "papers",
    "compare",
    "measure",
]

_default: Research | None = None


def configure(**kwargs) -> Research:  # type: ignore[no-untyped-def]
    """Set the process-wide default client (base, api_key, project, repo, libs, timeout, org)."""
    global _default
    _default = Research(**kwargs)
    return _default


def client() -> Research:
    """The process-wide default client, built from the environment on first use."""
    global _default
    if _default is None:
        _default = Research()
    return _default


def experiment(
    kind: str,
    subject: str,
    task: str,
    metric: str = "accuracy",
    n_total: int = 0,
    note: str = "",
    hypothesis: str = "",
    predict: str = "",
) -> Experiment:
    """An experiment handle on the default client (see `Experiment`)."""
    return client().experiment(
        kind, subject, task, metric=metric, n_total=n_total, note=note, hypothesis=hypothesis, predict=predict
    )


def query(project: str | None = None, kind: str | None = None) -> list[Record]:
    """Canonical experiments on the default client."""
    return client().query(project=project, kind=kind)


def totals(project: str | None = None) -> Totals:
    """The headline totals on the default client."""
    return client().totals(project=project)


def record(benchmarks=(), runs=(), studies=(), papers=()) -> dict[str, Batch]:  # type: ignore[no-untyped-def]
    """File benchmarks, studies, runs and papers on the default client (see `Research.record`)."""
    return client().record(benchmarks=benchmarks, runs=runs, studies=studies, papers=papers)


def benchmarks(**filters) -> list[Benchmark]:  # type: ignore[no-untyped-def]
    """Canonical benchmark definitions on the default client."""
    return client().benchmarks(**filters)


def runs(**filters) -> Listing:  # type: ignore[no-untyped-def]
    """Canonical runs on the default client; `org=` reads another org's public runs."""
    return client().runs(**filters)


def studies(**filters) -> list[Study]:  # type: ignore[no-untyped-def]
    """Canonical studies on the default client."""
    return client().studies(**filters)


def papers(**filters) -> list[Paper]:  # type: ignore[no-untyped-def]
    """Canonical papers on the default client."""
    return client().papers(**filters)


def compare(a: str, b: str) -> Comparison:
    """Two runs side by side on the default client."""
    return client().compare(a, b)


def measure(identity, fn, force: bool = False) -> Run:  # type: ignore[no-untyped-def]
    """The org's complete run under `key(identity)`, else `fn`'s results recorded (see `Research.measure`)."""
    return client().measure(identity, fn, force=force)
