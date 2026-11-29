"""Tests for `hanzo_research.evolution` and Python <-> Rust RFC 8785 digest parity."""
from __future__ import annotations

from pathlib import Path
import pytest

from hanzo_research import (
    GENOME_FAMILIES,
    POPULATIONS,
    SEARCH_STRATEGIES,
    AdvancementGate,
    AshaScheduler,
    ExposureLedger,
    FitnessMetrics,
    GenomeConfig,
    GenomeRecord,
    MapElitesArchive,
    PopulationLedger,
    ResourceAdmissionPolicy,
    SearchStrategyEngine,
    SplitMix64,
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
from hanzo_research.lineage import ContaminationError, DataPurpose, LineagePolicy


def test_splitmix64_and_rust_digest_parity() -> None:
    rng = SplitMix64(20261128)
    assert rng.next_u64() == 9673600648236664131
    assert rng.next_u64() == 2523342066295045869

    cfg = GenomeConfig()
    assert cfg.digest() == "1a7b6167d88afe5d6d62f78adbf805ca3b55a55a371b9574cc18118044f9c277"

    g0 = GenomeRecord(
        genome_id="gen00-g00-fixed",
        population="sentiment",
        benchmark="rotten_tomatoes",
        generation=0,
        config=cfg,
        fitness=FitnessMetrics(
            primary_score=0.915,
            jev_ref=0.933396,
            margin_vs_jev=-0.018396,
            evaluated_n=659,
            cpu_seconds=1.25,
            wall_seconds=1.25,
        ),
        evaluated=True,
        verdict="promising",
        created_at="2026-11-28T04:00:00Z",
    ).finalize()
    assert g0.digest() == "58ed5a54711c4a9638903967492d488e3a1f3ab4a81150fab61be4e6d5d6b84f"


def test_twelve_canonical_genome_families_present() -> None:
    assert len(GENOME_FAMILIES) == 12
    seeds = seed_genome_templates("kai-2.0-s3")
    assert [s.family for s in seeds] == [f"G{i:02d}" for i in range(12)]
    assert set(POPULATIONS) == {
        "sentiment",
        "evidence_reasoning",
        "multiple_choice",
        "multilingual",
        "rubric_judgment",
    }


def test_advancement_gate_blocks_sub_jev_and_exposed_splits(tmp_path: Path) -> None:
    ledger = ExposureLedger(tmp_path / "exposure.json")
    ledger.record_exposure("rotten_tomatoes", "sha_rt_v1", "cand_v1", "trial_rt_v1")

    gate = AdvancementGate(
        gate_id="rt_gate_v3",
        benchmark="rotten_tomatoes",
        jev_ref=0.933396,
        min_margin_above_jev=0.002,
        z_sampling=1.0,
        shift_margin=0.0,
        require_lockbox=True,
        require_unexposed_sealed=True,
    )
    thr = gate.threshold(659)
    assert thr > 0.933396

    # 0.930 (< Jev 0.933396) MUST fail
    sub_jev = FitnessMetrics(primary_score=0.930, jev_ref=0.933396, evaluated_n=659, lockbox_score=0.940)
    assert not gate.check(sub_jev, sealed_eval_sha="sha_fresh", exposure_ledger=ledger).passed

    # High dev, missing/low lockbox MUST fail
    low_lb = FitnessMetrics(primary_score=0.950, jev_ref=0.933396, evaluated_n=659, lockbox_score=0.932)
    assert not gate.check(low_lb, sealed_eval_sha="sha_fresh", exposure_ledger=ledger).passed

    # High dev + high lockbox on previously exposed split MUST fail when require_unexposed_sealed=True
    good = FitnessMetrics(primary_score=0.950, jev_ref=0.933396, evaluated_n=659, lockbox_score=0.945)
    dec_exp = gate.check(good, sealed_eval_sha="sha_rt_v1", exposure_ledger=ledger)
    assert not dec_exp.passed
    assert dec_exp.reason == "sealed_split_previously_exposed"

    # Fresh unexposed split passes
    dec_ok = gate.check(good, sealed_eval_sha="sha_fresh", exposure_ledger=ledger)
    assert dec_ok.passed


def test_lineage_contamination_rejected_in_genome() -> None:
    bad = GenomeRecord(
        population="sentiment",
        benchmark="imdb",
        lineage=LineagePolicy.root(DataPurpose.SEALED_EVAL, False),
    )
    with pytest.raises(ContaminationError):
        bad.finalize()


def test_mutation_crossover_transfer_pareto_and_asha() -> None:
    rng = SplitMix64(7)
    seeds = seed_genome_templates("kai-2.0-s3")
    p_a = GenomeRecord(
        population="sentiment",
        benchmark="rotten_tomatoes",
        generation=0,
        config=seeds[2],  # G02
        fitness=FitnessMetrics(primary_score=0.920, gpu_seconds=0.0, cpu_seconds=1.2, artifact_bytes=2_000_000),
        evaluated=True,
        verdict="proven",
        checkpoint_uri="/tmp/ckpt_a",
    ).finalize()
    p_b = GenomeRecord(
        population="sentiment",
        benchmark="rotten_tomatoes",
        generation=0,
        config=seeds[9],  # G09
        fitness=FitnessMetrics(primary_score=0.936, gpu_seconds=0.0, cpu_seconds=1.8, artifact_bytes=2_100_000),
        evaluated=True,
        verdict="proven",
        checkpoint_uri="/tmp/ckpt_b",
    ).finalize()

    mut_child = spawn_mutated_genome(p_b, rng)
    assert mut_child.generation == 1
    assert mut_child.parent_ids == [p_b.genome_id]

    xo_child = spawn_crossover_genome(p_a, p_b, rng)
    assert xo_child.generation == 1
    assert xo_child.parent_ids == [p_a.genome_id, p_b.genome_id]

    tx = transfer_genes(p_b, "sentiment", "sst2")
    assert tx.benchmark == "sst2"
    assert tx.operator == "gene_transfer:rotten_tomatoes->sst2"
    assert tx.config.supervision == "hybrid"

    # Pareto frontier: p_a has smaller artifact_bytes (2.0MB vs 2.1MB), p_b has higher score (0.936 vs 0.920)
    dominated = GenomeRecord(
        population="sentiment",
        benchmark="rotten_tomatoes",
        config=seeds[0],
        fitness=FitnessMetrics(primary_score=0.900, gpu_seconds=10.0, artifact_bytes=5_000_000),
        evaluated=True,
    ).finalize()
    front = pareto_frontier([p_a, p_b, dominated])
    front_ids = {g.genome_id for g in front}
    assert p_b.genome_id in front_ids
    assert p_a.genome_id in front_ids
    assert dominated.genome_id not in front_ids

    # ASHA promotion
    asha = AshaScheduler(reduction_factor=3, min_rung_samples=3, max_rung=3)
    for i, sc in enumerate([0.90, 0.91, 0.935]):
        gi = GenomeRecord(
            population="sentiment",
            benchmark="imdb",
            config=GenomeConfig(fidelity_rung=0, epochs=4),
            fitness=FitnessMetrics(primary_score=sc),
            evaluated=True,
            operator=f"r0_{i}",
        ).finalize()
        asha.record(gi)
    top = asha.promotable(0)
    assert top is not None and top.fitness.primary_score == 0.935
    promoted = asha.promote(top)
    assert promoted.config.fidelity_rung == 1
    assert promoted.parent_ids == [top.genome_id]


def test_all_six_strategies_and_durable_ledger(tmp_path: Path) -> None:
    ledger = PopulationLedger(tmp_path / "evo_state")
    donor = GenomeRecord(
        population="sentiment",
        benchmark="rotten_tomatoes",
        config=seed_genome_templates()[9],
        fitness=FitnessMetrics(primary_score=0.941, jev_ref=0.9334),
        evaluated=True,
        verdict="proven",
    ).finalize()
    ledger.record_genome(donor)

    for strat in SEARCH_STRATEGIES:
        eng = SearchStrategyEngine(strat, "sentiment", "imdb", seed=123)
        eng.register_donor(donor)
        trace: list[GenomeRecord] = []
        for step in range(8):
            cand = eng.propose_one(allow_gpu=True)
            cand.evaluated = True
            cand.fitness = FitnessMetrics(
                primary_score=0.945 + 0.0035 * step,
                jev_ref=0.9652,
                margin_vs_jev=(0.945 + 0.0035 * step) - 0.9652,
                evaluated_n=1000,
                cpu_seconds=1.2,
                wall_seconds=1.2,
            )
            cand.verdict = "proven" if cand.fitness.primary_score > 0.9652 else "promising"
            eng.observe(cand)
            ledger.record_genome(cand)
            trace.append(cand)
        summary = summarize_strategy_run(
            strat,
            "sentiment",
            "imdb",
            trace,
            baseline_score=0.945,
            jev_ref=0.9652,
        )
        assert summary.trials_evaluated == 8
        assert summary.validated_improvements >= 1
        assert len(summary.digest()) == 64

    # Reload ledger from disk and verify persistence
    reloaded = PopulationLedger(tmp_path / "evo_state")
    assert len(reloaded.list_population("sentiment")) >= 1 + 6 * 8

    # ResourceAdmissionPolicy sanity
    adm = ResourceAdmissionPolicy(min_available_ram_gib=0.1, min_available_vram_gib=0.1)
    assert adm.check_host(require_gpu=False).admitted


def test_lockbox_hygiene_guard_blocks_search_leakage() -> None:
    from hanzo_research import assert_no_lockbox_in_search

    leaked = GenomeRecord(
        genome_id="gen01-leaked",
        population="sentiment",
        benchmark="imdb",
        fitness=FitnessMetrics(primary_score=0.955, lockbox_score=0.948),
        evaluated=True,
    ).finalize()
    with pytest.raises(ContaminationError):
        assert_no_lockbox_in_search(leaked)

    eng = SearchStrategyEngine("regularized_evolution", "sentiment", "imdb", forbid_search_lockbox=True)
    with pytest.raises(ContaminationError):
        eng.observe(leaked)

    clean = GenomeRecord(
        genome_id="gen01-clean",
        population="sentiment",
        benchmark="imdb",
        fitness=FitnessMetrics(primary_score=0.955, lockbox_score=None),
        evaluated=True,
    ).finalize()
    assert_no_lockbox_in_search(clean)
    eng.observe(clean)


def test_nine_metric_scientific_fitness_and_meta_and_ecosystem_evolution(tmp_path: Path) -> None:
    from hanzo_research import (
        EVALUATION_TIERS,
        EVOLUTION_PROGRAMS,
        CostAccounting,
        EcosystemCoordinator,
        ImmutableEvaluatorSeal,
        MetaEvolutionEngine,
        MetaStrategyGenome,
        TypedExecutableCandidate,
        assign_strategy_regrets,
        compute_scientific_fitness,
        export_science_telemetry,
        seed_population_templates,
    )

    assert EVALUATION_TIERS == (
        "training",
        "search_development",
        "independent_validation",
        "sealed_lockbox",
        "fresh_ood_challenge",
    )
    assert len(EVOLUTION_PROGRAMS) == 18
    for pop in POPULATIONS:
        assert len(seed_population_templates(pop)) >= 4

    gate = AdvancementGate(
        gate_id="imdb_gate",
        benchmark="imdb",
        jev_ref=0.9652,
        min_margin_above_jev=0.001,
        z_sampling=0.5,
        require_unexposed_sealed=True,
    )
    seal = ImmutableEvaluatorSeal.from_gate("seal-imdb-v2", gate, max_trials=24, max_gpu_seconds=3600.0)
    meta_eng = MetaEvolutionEngine(seal, seed=20261129)
    assert len(meta_eng.population) == 6
    assert CostAccounting().digest() == "5b664732232c29db95ff33aa27a10c4820ae886040bb0ca0af0bd57f97041b37"
    assert (
        __import__("hanzo_research").ScientificFitnessSummary().digest()
        == "056cd94da728802c52ee2b63fbca17bc99bbbc49e2063b90834fce9284854c35"
    )
    assert ImmutableEvaluatorSeal().digest() == "1e069a36e570a7b5fd63286f089edda02e140cfd788585e3ee7531f9ff79c435"
    assert MetaStrategyGenome().digest() == "7dbf950b6f1282857e4a8fcc18a631e7b1f0b934f5822c4e99fde57235528614"
    assert TypedExecutableCandidate().digest() == "44861be3214651d8ca5ae6562a1cac8b05b3ea80b329761a29763539ecf34f54"
    assert (
        __import__("hanzo_research").EcosystemAllocation().digest()
        == "07abe6349e19317b9187460e8d134102068e987acdd7d8f812b6b74d04055e83"
    )

    # Gate tampering MUST raise ContaminationError
    tampered = AdvancementGate(gate_id="imdb_gate", benchmark="imdb", jev_ref=0.90)
    with pytest.raises(ContaminationError):
        meta_eng.score_meta_strategy(meta_eng.population[0], [], tampered)

    # Compare a noisy tiny-step strategy vs a true breakthrough strategy under full cost accounting
    overhead = CostAccounting(
        teacher_gpu_seconds=210.0,
        repr_cache_gpu_seconds=881.41,
        preprocessing_cpu_seconds=35.0,
        failed_gpu_seconds=18.0,
        interrupted_gpu_seconds=12.0,
        cache_storage_bytes=512_000_000,
    )
    g_seq = GenomeRecord(
        genome_id="seq-1",
        population="sentiment",
        benchmark="imdb",
        fitness=FitnessMetrics(primary_score=0.949, cpu_seconds=10.0, wall_seconds=10.0),
        evaluated=True,
    ).finalize()
    g_hyb = GenomeRecord(
        genome_id="hyb-1",
        population="sentiment",
        benchmark="imdb",
        operator="gene_transfer:sst2->imdb",
        fitness=FitnessMetrics(primary_score=0.960, cpu_seconds=10.0, wall_seconds=10.0),
        evaluated=True,
    ).finalize()

    s_seq = compute_scientific_fitness(
        "sequential_finetuning",
        "sentiment",
        "imdb",
        [g_seq],
        baseline_val_score=0.928,
        target_threshold=0.9652,
        independent_val_scores={"seq-1": 0.948},
        replicated_finalist_flags=[True, False, True],
        shared_overhead=overhead,
    )
    s_hyb = compute_scientific_fitness(
        "hanzo_hybrid",
        "sentiment",
        "imdb",
        [g_hyb],
        baseline_val_score=0.928,
        target_threshold=0.9652,
        independent_val_scores={"hyb-1": 0.9665},
        replicated_finalist_flags=[True, True, True],
        shared_overhead=overhead,
    )
    regrets = assign_strategy_regrets([s_seq, s_hyb])
    assert regrets[0].regret == pytest.approx(0.9665 - 0.948, abs=1e-6)
    assert regrets[1].regret == 0.0
    assert regrets[1].pareto_hypervolume > regrets[0].pareto_hypervolume
    assert regrets[1].end_to_end_research_yield > regrets[0].end_to_end_research_yield
    assert regrets[1].marginal_research_yield > regrets[1].end_to_end_research_yield
    assert regrets[1].end_to_end_compute_to_threshold_hours is not None
    assert regrets[0].end_to_end_compute_to_threshold_hours is None

    scored_seq = meta_eng.score_meta_strategy(meta_eng.population[0], [regrets[0]], gate)
    scored_hyb = meta_eng.score_meta_strategy(meta_eng.population[5], [regrets[1]], gate)
    assert scored_hyb.meta_fitness > scored_seq.meta_fitness

    evolved_strategies = meta_eng.evolve_next_generation(brood_size=4)
    assert len(evolved_strategies) == 4
    assert all(m.generation >= 1 for m in evolved_strategies)

    # Evolution III: TypedExecutableCandidate & EcosystemCoordinator
    exec_cand = TypedExecutableCandidate(
        domain="kai_inference_policy",
        generation=1,
        parameters={"max_batch_tokens": 2560, "dynamic_chunk_early_exit": 0.97},
        expression_ast="route(ctx_len <= 512 ? fast_pool : hier_6chunk)",
        evaluator_seal_digest=seal.digest(),
        sandbox_verified=True,
        correctness_passed=True,
        max_abs_error=1e-5,
        primary_metric=14.8,
    ).finalize()
    assert exec_cand.is_promotable()

    coord = EcosystemCoordinator(total_gpu_budget_seconds=3600.0, total_trial_budget=20)
    allocs = coord.allocate(
        [
            ("imdb", "sentiment", 0.005, 0.08, 4),
            ("arc", "multiple_choice", 0.12, 0.01, 2),
        ]
    )
    assert allocs[0].system_id == "imdb"

    ledger = PopulationLedger(tmp_path / "telemetry_state")
    ledger.record_genome(g_hyb)
    telem = export_science_telemetry(ledger, meta_engine=meta_eng, strategy_summaries=regrets)
    assert telem["schema_version"] == "hanzo.science.evolution_telemetry.v2"
    assert telem["populations"]["sentiment"]["count"] == 1

