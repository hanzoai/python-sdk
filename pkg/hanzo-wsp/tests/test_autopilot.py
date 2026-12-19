"""Unit tests for ``surgical-1by1-autopilot-v1``: 7-tuple SQLite EvalCache, lexical 13-gram +
semantic TF-IDF (< 0.55) decontamination, K=5 watermark + P_reserved gate, 6-step loop,
and official Hanzo Science client helpers."""

from __future__ import annotations

import base64
import hashlib
from typing import Any
from pathlib import Path
from dataclasses import replace

from hanzo_wsp.autopilot import (
    AUTOPILOT_SCHEMA_VERSION,
    EvalCache,
    EvalCacheKey,
    AutopilotStep,
    SurgicalAutopilot,
    SurgicalCandidate,
    HanzoScienceClient,
    DecontaminationGuard,
    WatermarkSubmissionGate,
    record_run,
    upload_artifact,
    dispatch_fleet_job,
    register_expected_runs,
)


def test_eval_cache_7_tuple_invalidation(tmp_path: Path):
    db = tmp_path / "eval_cache.sqlite3"
    base_key = EvalCacheKey(
        model_sha="model_aaa",
        patch_sha="patch_000",
        benchmark_id="bench.math",
        split="dev",
        prompt_digest="prompt_111",
        seed=42,
        harness_version=AUTOPILOT_SCHEMA_VERSION,
    )
    with EvalCache(db) as cache:
        assert cache.get(base_key) is None
        cache.put(base_key, 0.725, {"guard_delta": 0.0})
        hit = cache.get(base_key)
        assert hit is not None
        assert hit.score == 0.725

        # Changing ANY single field in the 7-tuple MUST miss!
        mutations = [
            replace(base_key, model_sha="model_bbb"),
            replace(base_key, patch_sha="patch_001"),
            replace(base_key, benchmark_id="bench.code"),
            replace(base_key, split="P_reserved"),
            replace(base_key, prompt_digest="prompt_222"),
            replace(base_key, seed=43),
            replace(base_key, harness_version="surgical-1by1-autopilot-v2"),
        ]
        for mutated in mutations:
            assert cache.get(mutated) is None, f"Expected miss for {mutated}"

        assert cache.count() == 1
        assert cache.hits == 1
        assert cache.misses == 8

    # Re-open SQLite file to verify persistence + selective invalidation
    with EvalCache(db) as cache2:
        assert cache2.get(base_key) is not None
        removed = cache2.invalidate(patch_sha="patch_000")
        assert removed == 1
        assert cache2.get(base_key) is None


def test_decontamination_guard_lexical_13gram_and_semantic_tfidf():
    guard = DecontaminationGuard(ngram_size=13, semantic_threshold=0.55)
    guard.add_reference_corpus(
        {
            "item_1": (
                "Compute the exact eigenvalue decomposition of a symmetric tridiagonal matrix "
                "using the implicit QR algorithm with Wilkinson shifts for numerical stability."
            ),
            "item_2": (
                "Implement a lock-free ring buffer supporting single producer and single consumer "
                "threads with acquire release memory ordering semantics in systems programming."
            ),
        }
    )

    # 1. Clean unrelated text
    clean = guard.check("Bake sourdough bread at four hundred fifty degrees with steam for crisp crust.")
    assert clean.clean is True
    assert clean.lexical_hits == 0
    assert clean.max_semantic_cosine < 0.55

    # 2. Exact 13-gram overlap embedded in longer text -> rejected lexically
    lex = guard.check(
        "Intro prefix words here: compute the exact eigenvalue decomposition of a symmetric "
        "tridiagonal matrix using the implicit QR algorithm extra suffix words."
    )
    assert lex.clean is False
    assert lex.lexical_hits >= 1
    assert "lexical_13gram_overlap" in lex.reason

    # 3. Paraphrased / reordered tokens (zero 13-gram match) but high TF-IDF cosine >= 0.55 -> rejected semantically
    sem = guard.check(
        "Wilkinson shifts implicit QR algorithm numerical stability symmetric tridiagonal matrix "
        "eigenvalue decomposition exact."
    )
    assert sem.lexical_hits == 0
    assert sem.max_semantic_cosine >= 0.55
    assert sem.clean is False
    assert "semantic_tfidf_cosine" in sem.reason


def test_watermark_k5_and_p_reserved_gate():
    # K=5 exhaustion with zero improvements -> WITHDRAW
    gate = WatermarkSubmissionGate(baseline_dev_score=0.60, baseline_p_reserved_score=0.58, k_watermark=5)
    for step in range(4):
        keep, dec = gate.observe_dev(0.59)
        assert keep is False
        assert dec.action == "CONTINUE"
        assert dec.non_improving_streak == step + 1
    keep, dec = gate.observe_dev(0.60)
    assert keep is False
    assert dec.action == "WITHDRAW"
    assert "K=5" in dec.reason

    # Improvement resets streak; P_reserved lift -> SUBMIT; P_reserved regression -> WITHDRAW
    gate2 = WatermarkSubmissionGate(baseline_dev_score=0.60, baseline_p_reserved_score=0.58, k_watermark=5)
    keep, dec = gate2.observe_dev(0.66, guard_delta=0.0)
    assert keep is True
    assert gate2.non_improving_streak == 0

    submit_dec = gate2.evaluate_p_reserved(0.63, decontamination_clean=True, guard_delta=0.0)
    assert submit_dec.action == "SUBMIT"
    assert submit_dec.p_reserved_delta is not None and submit_dec.p_reserved_delta > 0.0

    withdraw_dec = gate2.evaluate_p_reserved(0.56, decontamination_clean=True, guard_delta=0.0)
    assert withdraw_dec.action == "WITHDRAW"

    withdraw_decon = gate2.evaluate_p_reserved(0.70, decontamination_clean=False, guard_delta=0.0)
    assert withdraw_decon.action == "WITHDRAW"
    assert withdraw_decon.reason == "decontamination_failed"


def test_hanzo_science_client_helpers():
    calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str]]] = []

    def fake_transport(
        method: str, url: str, body: dict[str, Any] | None, headers: dict[str, str]
    ) -> dict[str, Any]:
        calls.append((method, url, body, headers))
        if url.endswith("/v1/research/artifacts"):
            assert body is not None
            return {"sha256": body["sha256"], "ref": f"artifact://{body['sha256']}"}
        return {"ok": True, "url": url}

    client = HanzoScienceClient(
        base_url="https://api.hanzo.ai",
        api_key="sk-test-token",
        org="hanzo",
        project="science",
        transport=fake_transport,
    )

    register_expected_runs("study-1", [{"benchmark": "rsi.code", "split": "dev"}], client=client)
    dispatch_fleet_job(
        {"cmd": "gen wsp autopilot"},
        target="gpu-h100",
        idempotency_key="idem-123",
        worker_budget_seconds=1800,
        client=client,
    )
    raw = b'{"delta": 0.05}'
    art = upload_artifact("wsp_patch", "run-1", raw, media_type="application/json", client=client)
    record_run(
        {"id": "run-1", "benchmark": "rsi.code", "split": "P_reserved"},
        evidence_refs=[art["ref"]],
        client=client,
    )

    assert len(calls) == 4
    assert calls[0][1] == "https://api.hanzo.ai/v1/research/studies/study-1/expected-runs"
    assert calls[1][1] == "https://api.hanzo.ai/v1/workflow/namespaces/gpu-jobs/activities"
    assert calls[1][3]["Idempotency-Key"] == "idem-123"
    assert calls[2][1] == "https://api.hanzo.ai/v1/research/artifacts"
    assert calls[2][2]["content"] == base64.b64encode(raw).decode("ascii")
    assert calls[2][2]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert calls[3][1] == "https://api.hanzo.ai/v1/research/runs"
    assert calls[3][2]["runs"][0]["evidence_refs"] == [art["ref"]]


def test_surgical_autopilot_6_step_loop_submit_and_rollback(tmp_path: Path):
    recorded_calls: list[str] = []

    def fake_transport(
        method: str, url: str, body: dict[str, Any] | None, headers: dict[str, str]
    ) -> dict[str, Any]:
        recorded_calls.append(url)
        if url.endswith("/v1/research/artifacts") and body is not None:
            return {"sha256": body["sha256"]}
        return {"ok": True}

    guard = DecontaminationGuard()
    guard.add_reference("ref0", "secret reserved benchmark problem statement about prime factorization proofs")

    client = HanzoScienceClient(api_key="sk-test", transport=fake_transport)
    cache = EvalCache(tmp_path / "autopilot.db")
    autopilot = SurgicalAutopilot(
        model_sha="model-v1",
        benchmark_id="bench.reasoning",
        prompt_digest="prompt-abc",
        seed=7,
        cache=cache,
        decontamination_guard=guard,
        science_client=client,
        k_watermark=5,
    )

    initial_w = {"layer0.down": [[1.0, 0.0], [0.0, 1.0]]}

    def eval_fn(weights: dict[str, list[list[float]]], split: str) -> tuple[float, float, dict[str, Any]]:
        # Reward increases with weights["layer0.down"][0][1] up to 0.5, penalizes negative values
        val = weights["layer0.down"][0][1]
        base = 0.50 if split == "dev" else 0.48
        return base + 0.20 * val, 0.0, {"split": split}

    candidates = [
        # Good surgical edit -> accepted & committed
        SurgicalCandidate(
            candidate_id="cand-good",
            hypothesis="Increase off-diagonal coupling +0.5",
            probe_texts=["Clean synthetic calibration prompt about sorting arrays."],
            edit_fn=lambda w: {"layer0.down": [[w["layer0.down"][0][0], w["layer0.down"][0][1] + 0.5], w["layer0.down"][1]]},
        ),
        # Bad edit -> evaluated then atomically rolled back!
        SurgicalCandidate(
            candidate_id="cand-bad",
            hypothesis="Harmful negative shift",
            probe_texts=["Another clean synthetic prompt about graph traversal."],
            edit_fn=lambda w: {"layer0.down": [[w["layer0.down"][0][0], w["layer0.down"][0][1] - 1.0], w["layer0.down"][1]]},
        ),
        # Repeat of bad edit -> hits 7-tuple SQLite EvalCache!
        SurgicalCandidate(
            candidate_id="cand-bad-repeat",
            hypothesis="Same harmful shift should hit cache",
            probe_texts=["Clean synthetic prompt for repeat test."],
            edit_fn=lambda w: {"layer0.down": [[w["layer0.down"][0][0], w["layer0.down"][0][1] - 1.0], w["layer0.down"][1]]},
        ),
    ]

    result = autopilot.run(initial_w, candidates, eval_fn)
    assert result.schema_version == AUTOPILOT_SCHEMA_VERSION
    assert result.final_decision.action == "SUBMIT"
    assert result.accepted_count == 1
    assert result.rollback_count == 2
    assert result.final_weights["layer0.down"][0][1] == 0.5
    assert result.steps[0].steps_executed == [
        AutopilotStep.DIAGNOSE.value,
        AutopilotStep.DECONTAMINATE.value,
        AutopilotStep.SURGICAL_EDIT.value,
        AutopilotStep.EVALUATE_CACHED.value,
        AutopilotStep.GATE_AND_ROLLBACK.value,
    ]
    assert result.steps[2].cache_hit is True
    assert result.cache_stats["hits"] >= 1
    assert len(result.evidence_refs) == 1
    assert any(u.endswith("/v1/research/artifacts") for u in recorded_calls)
    assert any(u.endswith("/v1/research/runs") for u in recorded_calls)
    cache.close()
