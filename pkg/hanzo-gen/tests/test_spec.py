"""Every fixture and schema of the vendored hanzoai/gen spec, run through the Python mirror."""

from __future__ import annotations

import json
from typing import Any

import pytest
from hanzo_gen import rsi, sse, spec, retry, split, stats, suite, budget, receipt, identity, autopilot

TOL = 1e-9


def fx(name: str) -> dict[str, Any]:
    return spec.fixture(name)


def close(a: float, b: float) -> bool:
    return abs(a - b) <= TOL


def test_the_vendored_spec_is_the_pinned_one() -> None:
    assert spec.digest() == spec.PINNED_DIGEST
    assert (spec.ROOT / "DIGEST").read_text().strip() == spec.PINNED_DIGEST
    assert (spec.ROOT / "ORIGIN").read_text().strip(), "ORIGIN names the gen commit the copy was taken from"


def test_the_validator_applies_pattern_and_not() -> None:
    sch = {"type": ["string", "null"], "pattern": "^[0-9a-f]{4}$", "not": {"const": "0000"}}
    assert spec.check("ab12", sch) == [] and spec.check(None, sch) == []
    for bad in ("AB12", "ab1", "ab123", "zz12", "0000", ""):
        assert spec.check(bad, sch), bad
    with pytest.raises(ValueError):
        spec.check("x", {"pattern": "^(a|b)$"})


def test_the_validator_applies_conditionals() -> None:
    sch = {
        "type": "object",
        "required": ["a"],
        "allOf": [{"if": {"required": ["b"]}, "else": {"properties": {"a": {"minimum": 2}}}}],
        "properties": {"a": {"type": "integer"}, "b": {"type": ["string", "null"]}},
    }
    assert spec.check({"a": 1, "b": None}, sch) == []
    assert any("below" in m for m in spec.check({"a": 1}, sch))
    assert spec.check({"a": 2}, sch) == []
    assert spec.check({"a": True}, sch) and spec.check({}, sch)


# ---------------------------------------------------------------- stats
def test_wilson() -> None:
    for c in fx("stats")["wilson"]:
        got = stats.wilson_ci_95(c["passes"], c["total"])
        assert all(close(got[k], c[k]) for k in ("rate", "lower", "upper")), c


def test_mcnemar() -> None:
    for c in fx("stats")["mcnemar"]:
        pairs = [(True, True)] * c["n11"] + [(True, False)] * c["baseline_only_b"] + [(False, True)] * c["candidate_only_c"] + [(False, False)] * c["n00"]
        got = stats.paired_mcnemar(pairs)
        assert all(got[k] == c[k] for k in ("n11", "baseline_only_b", "candidate_only_c", "n00"))
        assert all(close(got[k], c[k]) for k in ("chi2_corrected", "exact_p_value", "delta_pp", "delta_pp_lower", "delta_pp_upper")), c


def test_an_interval_over_arms_that_agree_on_every_item_has_width() -> None:
    got = stats.paired_mcnemar([(True, True)] * 12 + [(False, False)] * 12)
    assert abs(got["delta_pp_upper"] - 7.58) < 0.01 and abs(got["delta_pp_lower"] + 7.58) < 0.01, got


def test_an_interval_over_two_hundred_thousand_pairs_is_whole() -> None:
    got = stats.paired_mcnemar([(True, True)] * 100000 + [(True, False)] * 3 + [(False, True)] * 3 + [(False, False)] * 100000)
    assert got["delta_pp_lower"] < 0.0 < got["delta_pp_upper"] and got["delta_pp_upper"] < 1.0, got


def test_efficiency_and_attribution() -> None:
    for c in fx("stats")["efficiency"]:
        got = stats.compute_efficiency(c["arm_usd"], c["arm_kwh"], c["baseline_usd"], c["baseline_kwh"], c["delta_pp"])
        assert got["delta_pp_vs_baseline"] == c["delta_pp"], c
        for k in ("usd_per_pp", "kwh_per_pp"):
            assert (got[k] is None) == (c[k] is None) and (c[k] is None or close(got[k], c[k])), c
    for c in fx("stats")["attribution"]:
        got = stats.attribution(c["rates"])
        if c["expect"] is None:
            assert got is None
        else:
            assert all(close(got[k], v) for k, v in c["expect"].items()), c


def test_comparisons_are_refused() -> None:
    f = fx("stats")
    assert (stats.MIN_PAIRED_ITEMS, stats.MIN_DISCORDANT_PAIRS) == (f["min_paired_items"], f["min_discordant_pairs"])
    for c in f["compare"]:
        pairs = [(p["baseline"], p["candidate"], p["same_run"]) for p in c["pairs"]]
        if c["refused"] is None:
            got = stats.compare(pairs)
            assert got["inconclusive"] == c["inconclusive"], c["name"]
            assert got["mcnemar"]["baseline_only_b"] == c["mcnemar"]["baseline_only_b"] and close(got["mcnemar"]["exact_p_value"], c["mcnemar"]["exact_p_value"]), c["name"]
            assert close(got["mcnemar"]["delta_pp_lower"], c["mcnemar"]["delta_pp_lower"]) and close(got["mcnemar"]["delta_pp_upper"], c["mcnemar"]["delta_pp_upper"]), c["name"]
        else:
            with pytest.raises(stats.ComparisonRefused) as e:
                stats.compare(pairs)
            assert e.value.code == c["refused"], c["name"]


# ---------------------------------------------------------------- budget, caps, retry, sse
def test_step_budget() -> None:
    f = fx("steps")
    assert (budget.DEFAULT_MAX_STEPS, budget.HARD_MAX_STEPS) == (f["default_max_steps"], f["hard_max_steps"])
    assert all(budget.effective(c["configured"]) == c["effective"] for c in f["effective"])
    assert all(budget.exceeded(c["step"], c["ceiling"]) == c["exceeded"] for c in f["exceeded"])
    assert all(budget.warning(c["step"], c["ceiling"]) == c["warning"] for c in f["warning"])
    for c in f["check"]:
        if c["ok"]:
            budget.check(c["value"], "v")
        else:
            with pytest.raises(ValueError):
                budget.check(c["value"], "v")


def test_caps() -> None:
    caps = fx("steps")["caps"]
    assert (budget.DEFAULT_MAX_COST_USD, budget.DEFAULT_MAX_WALL_SECS, budget.DEFAULT_MAX_REPEAT_FAILURES) == (caps["default_max_cost_usd"], caps["default_max_wall_secs"], caps["default_max_repeat_failures"])
    assert all(budget.cost_exceeded(c["spent"], c["cap"]) == c["message"] for c in caps["cost"])
    assert all(budget.wall_exceeded(c["elapsed_secs"], c["cap_secs"]) == c["message"] for c in caps["wall"])
    assert budget.DEFAULT_MAX_TOKENS == caps["default_max_tokens"] and budget.HARD_MAX_WALL_SECS == caps["hard_max_wall_secs"]
    assert all(budget.tokens_exceeded(c["used"], c["cap"]) == c["message"] for c in caps["tokens"])
    assert (budget.HARD_MAX_COST_USD, budget.HARD_MAX_TOKENS, budget.HARD_RUN_MAX_COST_USD, budget.HARD_RUN_MAX_TOKENS) == (caps["hard_max_cost_usd"], caps["hard_max_tokens"], caps["hard_run_max_cost_usd"], caps["hard_run_max_tokens"])
    for kind, check, key in (("check_wall", budget.check_wall, "secs"), ("check_usd", budget.check_usd, "usd"), ("check_tokens", budget.check_tokens, "tokens")):
        for c in caps[kind]:
            args = (c[key], c["ceiling"], "v") if "ceiling" in c else (c[key], "v")
            if c["ok"]:
                check(*args)
            else:
                with pytest.raises(ValueError):
                    check(*args)
    assert all(budget.normalise_command(c["command"]) == c["normalised"] for c in caps["normalise"])
    run = caps["run"]
    assert budget.default_run_caps() == {"max_cost_usd": run["default_max_cost_usd"], "max_tokens": run["default_max_tokens"], "max_wall_secs": run["default_max_wall_secs"]}
    assert all(budget.run_exceeded(c["spent_usd"], c["tokens"], c["elapsed_secs"], c["caps"]) == c["message"] for c in run["cases"])
    for c in caps["repeat"]:
        g = budget.RepeatGuard()
        for s in c["sequence"]:
            g.observe(s["command"], s["failed"])
        assert g.tripped(c["cap"]) == c["message"], c["name"]


def test_retry() -> None:
    f = fx("retry")
    assert list(retry.BACKOFFS_MS) == f["backoffs_ms"]
    assert all(retry.is_retryable_status(c["code"]) == c["retryable"] for c in f["status"])
    assert all(retry.embedded_failure(c["body"]) == c["status"] for c in f["embedded_failure"])
    assert all(retry.is_malformed_json_body(c["code"], c["body"]) == c["malformed"] for c in f["malformed"])
    for c in f["judge"]:
        j = retry.judge(c["status"], [tuple(h) for h in c["headers"]], c["body"])
        assert j.transient == c["transient"], c["name"]
        if c["reply"] is None:
            assert j.reply is None, c["name"]
        else:
            assert j.reply[0] == c["reply"]["code"], c["name"]
            assert (json.loads(j.reply[1]) == c["reply"]["body_json"]) if "body_json" in c["reply"] else (j.reply[1] == c["reply"]["body"]), c["name"]


def test_sse() -> None:
    for c in fx("sse")["cases"]:
        if c["expect"] is None:
            with pytest.raises(sse.SseError):
                sse.reassemble(c["sse"])
        else:
            assert sse.reassemble(c["sse"]) == c["expect"], c["name"]


# ---------------------------------------------------------------- eval, receipts
def test_manifests_and_grading() -> None:
    f = fx("eval")
    for c in f["manifest"]:
        if c["tasks"] is None:
            with pytest.raises(ValueError):
                suite.parse(c["raw"], "fx")
        else:
            got = [{"id": t.id, "maxSteps": t.max_steps, "timeoutSecs": t.timeout_secs, "sealed": t.sealed, "expectedStdout": t.expected_stdout, "verifierFiles": list(t.verifier_files)} for t in suite.parse(c["raw"], "fx")]
            assert got == c["tasks"], c["name"]
    for c in f["grade"]:
        assert suite.grade(c["code"], c["stdout"], c["stderr"], c["expected_stdout"], c["marker"]) == (c["passed"], c["summary"]), c
    assert f["builtin"]["max_steps"] == budget.DEFAULT_MAX_STEPS


def test_sealed_rows_provenance_and_schema() -> None:
    f = fx("receipt")
    for c in f["conceal"]:
        assert receipt.conceal(suite.parse(json.dumps([c["task"]]), "fx")[0], c["result"]) == c["expect"]
    for c in f["trainable"]:
        tasks = [suite.task({"id": f"t{i}", "title": "", "category": "", "prompt": "", "verifyCommand": "true", "sealed": s}) for i, s in enumerate(c["sealed_flags"])]
        assert receipt.trainable(c["live"], c["verified"], c["builtin"], c["confined"], tasks) == c["trainable"], c
        assert receipt.any_sealed(tasks) == c["sealed"]
    assert all(receipt.outcome(c["passed"], c["request_ids"], c["transport_error"]) == c["outcome"] for c in f["outcome"])
    for c in f["infra_rate"]:
        if c["ok"]:
            receipt.check_infra_rate(c["infra"], c["total"])
        else:
            with pytest.raises(ValueError):
                receipt.check_infra_rate(c["infra"], c["total"])
    for c in f["contention_rate"]:
        if c["ok"]:
            receipt.check_contention_rate(c["contended"], c["total"])
        else:
            with pytest.raises(ValueError):
                receipt.check_contention_rate(c["contended"], c["total"])
    for c in f["sample"]:
        assert receipt.scored(c["outcome"], c["invalidated"]) == c["scored"], c
        assert receipt.sample_trainable(c["run_trainable"], c["invalidated"], c["outcome"]) == c["trainable"], c
    assert all(receipt.request_id([tuple(h) for h in c["headers"]], c["body"]) == c["expect"] for c in f["request_id"])
    sch = spec.schema("eval-receipt")
    assert all(spec.check(i, sch) == [] for i in f["schema"]["receipt_valid"])
    assert all(spec.check(c["instance"], sch) for c in f["schema"]["receipt_invalid"])


# ---------------------------------------------------------------- split, rsi
def test_split() -> None:
    f = fx("split")
    assert all(split.assign(c["item_id"], c["seed"], c["report_per_mille"]) == c["expect"] for c in f["assign"])
    assert all(split.normalise(c["prompt"]) == c["normalised"] for c in f["normalise"])
    es = lambda items: [split.Entry.of(i["id"], i["family"], i["prompt"]) for i in items]  # noqa: E731
    for c in f["disjoint"]:
        if c["error"] is None:
            split.ensure_disjoint(es(c["select"]), es(c["report"]))
        else:
            with pytest.raises(split.Refused) as e:
                split.ensure_disjoint(es(c["select"]), es(c["report"]))
            assert e.value.code == c["error"], c["name"]


def test_rsi_vocabulary_sandbox_and_checkpoint() -> None:
    f = fx("rsi")
    assert list(rsi.TRACKS) == f["tracks"]
    assert [a["id"] for a in f["arms"]] == list(rsi.ARMS)
    assert all((a["id"] in rsi.ARM_MODIFIES_WEIGHTS) == a["modifies_weights"] and (a["id"] in rsi.ARM_MODIFIES_HARNESS) == a["modifies_system_harness"] for a in f["arms"])
    for kind, parse, key in (("parse_track", rsi.parse_track, "track"), ("parse_arm", rsi.parse_arm, "arm")):
        for c in f[kind]:
            if c[key] is None:
                with pytest.raises(ValueError):
                    parse(c["raw"])
            else:
                assert parse(c["raw"]) == c[key], c
    for c in f["sandbox"]:
        if c["ok"]:
            rsi.validate_sandbox(c["runtime"])
        else:
            with pytest.raises(ValueError):
                rsi.validate_sandbox(c["runtime"])
    for kind, validate in (("checkpoint", rsi.validate_checkpoint), ("harness", rsi.validate_harness)):
        for c in f[kind]:
            if c["ok"]:
                validate(c["sha"])
            else:
                with pytest.raises(ValueError):
                    validate(c["sha"])


def test_rsi_seal_and_schemas() -> None:
    s = fx("rsi")["seal"]
    a = s["args"]
    sealed = rsi.seal(a["run_id"], a["model_id"], a["checkpoint_sha256"], a["harness_sha256"], a["sandbox_runtime"], s["outcomes"])
    assert sealed == s["expect"]
    rsi.verify_seal(sealed, s["outcomes"])
    for t in s["tamper"]:
        with pytest.raises(ValueError):
            rsi.verify_seal(sealed, t["outcomes"])
    assert all(spec.check(o, spec.schema("rsi-outcome")) == [] for o in s["outcomes"])
    assert spec.check(sealed, spec.schema("rsi-seal")) == []
    assert spec.check({**s["outcomes"][0], "model_calls": 0}, spec.schema("rsi-outcome"))
    busy = {**s["outcomes"][2], "host_contention": {"invalidated": True, "detail": "x"}}
    assert s["outcomes"][2]["trainable"] and spec.check(busy, spec.schema("rsi-outcome"))
    assert spec.check({**s["outcomes"][4], "trainable": True}, spec.schema("rsi-outcome"))


def test_rsi_analysis() -> None:
    a = fx("rsi")["analyze"]
    got = rsi.analyze(a["tracks"], a["arms"], a["outcomes"])
    assert len(got["summaries"]) == len(a["expect"])
    for s, w in zip(got["summaries"], a["expect"], strict=True):
        assert (s["track"], s["arm"]) == (w["track"], w["arm"])
        assert (s["wilson_95"]["passes"], s["wilson_95"]["total"]) == (w["passes"], w["total"])
        assert close(s["wilson_95"]["lower"], w["lower"]) and close(s["wilson_95"]["upper"], w["upper"])
        assert (s["infra_errors"], s["contended"], s["comparison_refused"], s["inconclusive"]) == (w["infra_errors"], w["contended"], w["comparison_refused"], w["inconclusive"])
        got_delta, want_delta = s["efficiency"]["delta_pp_vs_baseline"], w["delta_pp_vs_baseline"]
        assert (got_delta is None) == (want_delta is None) and (got_delta is None or close(got_delta, want_delta))
        m = s["mcnemar_vs_baseline"]
        assert (m is None) == (w["b"] is None)
        if m:
            assert (m["baseline_only_b"], m["candidate_only_c"]) == (w["b"], w["c"]) and close(m["exact_p_value"], w["exact_p_value"]) and close(m["delta_pp"], w["delta_pp"])
            assert close(m["delta_pp_lower"], w["delta_pp_lower"]) and close(m["delta_pp_upper"], w["delta_pp_upper"])
        assert (s["efficiency"]["total_usd"] is None) == (w["total_usd"] is None)
        assert (s["efficiency"]["usd_per_pp"] is None) == (w["usd_per_pp"] is None)
    assert got["per_track_attribution"] == {} and got["global_attribution"] is None
    needles = {"no_model_call": "no model call behind it", "infra_rate": "never reached the model", "contended_rate": "contended or unmeasured host", "duplicate_outcome": "more than one outcome"}
    for c in fx("rsi")["analyze_refused"]:
        with pytest.raises(ValueError, match=needles[c["error"]]):
            rsi.analyze(["RSI-Code"], ["frozen_baseline", "rag"], c["outcomes"])


# ---------------------------------------------------------------- autopilot, identity
def test_autopilot() -> None:
    f = fx("autopilot")
    for c in f["cache_key"]:
        assert autopilot.CacheKey(**c["key"]).digest() == c["digest"]
    for c in f["config"]:
        args = (c["max_tensors"], c["max_rel_frob"], c["max_calign_leak"], c["lora_forbidden"], c["watermark_interval_k"])
        if c["ok"]:
            autopilot.validate_config(*args)
        else:
            with pytest.raises(ValueError):
                autopilot.validate_config(*args)
    assert all(autopilot.watermark_regressed(c["previous"], c["observed"]) == c["regressed"] for c in f["watermark"])
    for c in f["decontam"]:
        got, w = autopilot.verify_decontamination(c["dev"], c["reserved"], c["ngram_size"], c["max_tfidf_cosine"]), c["expect"]
        assert (got["clean"], got["duplicate_ids"], got["lexical_hits"], got["semantic_hits"]) == (w["clean"], w["duplicate_ids"], w["lexical_hits"], w["semantic_hits"]), c["name"]
        assert close(got["max_observed_cosine"], w["max_observed_cosine"]), c["name"]
        assert [(h["dev_id"], h["reserved_id"], h["kind"], h["lexical_13gram_matches"]) for h in got["hits"]] == [(h["dev_id"], h["reserved_id"], h["kind"], h["lexical_13gram_matches"]) for h in w["hits"]], c["name"]


def test_identity_gate_and_pin() -> None:
    f = fx("identity")
    for c in f["cases"]:
        if c["ok"]:
            identity.verify_real_identity_digests(c["base_model_sha256"], c["tokenizer_sha256"], c["model"])
        else:
            with pytest.raises(ValueError):
                identity.verify_real_identity_digests(c["base_model_sha256"], c["tokenizer_sha256"], c["model"])
    for c in f["pin"]:
        if c["ok"]:
            got = identity.pin(c["identity"], c["expected_sha256"], c["requested_model"])
            assert (got["build"], got["base_model_sha256"]) == (c["build"], c["base_model_sha256"]), c["name"]
        else:
            with pytest.raises(ValueError):
                identity.pin(c["identity"], c["expected_sha256"], c["requested_model"])
