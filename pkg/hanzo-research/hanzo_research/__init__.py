"""Hanzo Research: read `/v1/research` and `/v1/benchmark`, and run evals on the cloud.

    from hanzo_research import Research, eval

    run = eval.run("gpqa-diamond", "zen7", arms=["claude-sonnet"], n=100)   # the cloud picks, runs and grades
    print(run.status, run.arms[0].accuracy, run.pair and run.pair.p)

    r = Research()                                   # HANZO_API_KEY, else `hanzo auth token`
    r.get_run(run.arms[0].run)                       # the scored run the ledger filed
    r.grant(run.arms[0].run, visibility="public", publishable=True)

No client scores a run: `eval.run` names a benchmark, a model and how many items, and the
cloud does the rest. The ledger takes no number, no time and no receipt from a caller.

The Rust peer is the `hanzo-research` crate (hanzoai/ml): the same wire records, the same
RFC 8785 digests, the same lineage and WAL records.
"""

from . import (
    wal,
    eval,
    wire,
    lease,
    spool,
    tasks,
    lineage,
    testing,
    protocol,
    transfer,
    benchmark,
    canonical,
    evolution,
    controller,
    provenance,
    meta_evolution,
)
from .wal import ResearchWal
from .eval import Eval, EvalRun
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
    Benchmark,
    KindTotal,
    Comparison,
    Difference,
    ResearchArtifact,
    key,
    now,
    left,
    scope,
    token,
    claimed,
    completion,
)
from .lease import Lease, LeaseOutcome, LeaseLostError, CloudLeaseManager
from .spool import Spooler, SpoolCursor, SpoolReport
from .tasks import (
    FLOW_WS_PATH,
    FLOW_ZAP_PATH,
    FLOW_GPU_TOPIC,
    FLOW_EVENTS_PATH,
    FLOW_EVENTS_TOPIC,
    FLEET_WORKERS_PATH,
    DEFAULT_RETRY_POLICY,
    DEFAULT_JOBS_NAMESPACE,
    LinkedMachine,
    parse_targets,
    resolve_task_queue,
    infer_machine_backends,
)
from .client import DEFAULT_LIBS, Research, Experiment
from .errors import Error, Denied, Invalid, Limited, Missing, Unavailable
from .testing import (
    ProgressiveStage,
    ProgressiveAbPlan,
    ProgressiveAbResult,
    ProgressiveAbRunner,
    ProgressiveStageOutput,
    wilson_ci95,
    stable_order,
    planned_looks,
    paired_mcnemar,
    power_analysis,
    student_t_ci95,
    paired_comparison,
    impacted_benchmarks,
    paired_accuracy_look,
    beta_binomial_e_value,
    student_t_one_sided_p,
    reference_accuracy_look,
    one_sided_mixture_e_value,
    verify_progressive_screen,
    paired_metric_anytime_look,
    validate_paired_binary_trace,
    paired_throughput_anytime_look,
    validate_dataset_manifest_sha256,
)
from .protocol import (
    Opportunity,
    SyncReceipt,
    HardwareSpec,
    ResearchBudget,
    CounterEvidence,
    HypothesisRecord,
    OpportunityQueue,
    WorkloadManifest,
    CorrectnessChecks,
    ExperimentRecordV2,
    LocalResearchLedger,
    StatisticalComparison,
    research_yield,
    epistemic_verdict,
    successor_research_lift,
)
from .transfer import (
    DeadEndEntry,
    TransferEngine,
    TransferCatalog,
    generate_transfer_hypotheses,
)
from .benchmark import Arena
from .canonical import digest, canonicalize
from .evolution import (
    POPULATIONS,
    GENOME_FAMILIES,
    SEARCH_STRATEGIES,
    SplitMix64,
    GenomeConfig,
    GenomeRecord,
    AshaScheduler,
    MapElitesCell,
    FitnessMetrics,
    ResourceStatus,
    AdvancementGate,
    MapElitesArchive,
    PopulationLedger,
    AdvancementDecision,
    SearchStrategyEngine,
    ResourceAdmissionPolicy,
    StrategyComparisonMetrics,
    mutate_config,
    gp_matern52_ei,
    transfer_genes,
    pareto_frontier,
    crossover_configs,
    spawn_mutated_genome,
    seed_genome_templates,
    spawn_crossover_genome,
    summarize_strategy_run,
)
from .transport import VERSION
from .controller import (
    SearchArm,
    TrialSummary,
    ObjectiveSpec,
    ExposureLedger,
    ExposureRecord,
    CampaignRegistry,
    AutonomousController,
    gpu_lock,
    arm_candidates,
    execute_subprocess,
    detect_host_backends,
)
from .provenance import Provenance, capture
from .meta_evolution import (
    SURROGATE_KINDS,
    EVALUATION_TIERS,
    EVOLUTION_PROGRAMS,
    EXECUTABLE_DOMAINS,
    CostAccounting,
    OperatorBandit,
    OperatorArmStats,
    MetaStrategyGenome,
    EcosystemAllocation,
    MetaEvolutionEngine,
    EcosystemCoordinator,
    ImmutableEvaluatorSeal,
    ScientificFitnessSummary,
    TypedExecutableCandidate,
    mutate_meta_strategy,
    pareto_hypervolume_2d,
    assign_strategy_regrets,
    export_science_telemetry,
    crossover_meta_strategies,
    seed_population_templates,
    compute_scientific_fitness,
    assert_no_lockbox_in_search,
)

__version__ = VERSION

__all__ = [
    "Research",
    "Experiment",
    "Eval",
    "EvalRun",
    "eval",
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
    "DEFAULT_JOBS_NAMESPACE",
    "FLOW_ZAP_PATH",
    "FLOW_WS_PATH",
    "FLOW_EVENTS_PATH",
    "FLOW_EVENTS_TOPIC",
    "FLOW_GPU_TOPIC",
    "FLEET_WORKERS_PATH",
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


def record(benchmarks=(), studies=(), papers=()) -> dict[str, Batch]:  # type: ignore[no-untyped-def]
    """File benchmark definitions, studies and papers on the default client (see `Research.record`)."""
    return client().record(benchmarks=benchmarks, studies=studies, papers=papers)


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
