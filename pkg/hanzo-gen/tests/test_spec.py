"""Every fixture of the vendored hanzoai/gen spec, run through the Python mirror."""

from __future__ import annotations

import json
from typing import Any

import pytest
from hanzo_gen import sse, spec, retry, split, budget, receipt, identity, autopilot

TOL = 1e-9


def fx(name: str) -> dict[str, Any]:
    return spec.fixture(name)


def close(a: float, b: float) -> bool:
    return abs(a - b) <= TOL


def test_the_vendored_spec_is_the_pinned_one() -> None:
    assert spec.digest() == spec.PINNED_DIGEST
    assert (spec.ROOT / "DIGEST").read_text().strip() == spec.PINNED_DIGEST
    assert (spec.ROOT / "ORIGIN").read_text().strip(), "ORIGIN names the gen commit the copy was taken from"


# ---------------------------------------------------------------- budget, caps, retry, sse
def test_step_budget() -> None:
    f = fx("steps")
    assert f["default_max_steps"] is None
    assert all(budget.exceeded(c["step"], c["limit"]) == c["exceeded"] for c in f["exceeded"])
    for c in f["check"]:
        if c["ok"]:
            budget.steps(c["value"], "v")
        else:
            with pytest.raises(ValueError):
                budget.steps(c["value"], "v")


def test_a_run_with_no_limit_is_never_stopped() -> None:
    assert not budget.exceeded(2**32 - 1, None)
    assert budget.default_run_caps() == {"max_cost_usd": None, "max_tokens": None, "max_wall_secs": None}


def test_caps() -> None:
    caps = fx("steps")["caps"]
    assert budget.default_run_caps() == caps["default_caps"]
    assert all(budget.cost_exceeded(c["spent"], c["cap"]) == c["message"] for c in caps["cost"])
    assert all(budget.wall_exceeded(c["elapsed_secs"], c["cap_secs"]) == c["message"] for c in caps["wall"])
    assert all(budget.tokens_exceeded(c["used"], c["cap"]) == c["message"] for c in caps["tokens"])
    for kind, check, key in (("check_seconds", budget.seconds, "secs"), ("check_usd", budget.usd, "usd"), ("check_tokens", budget.tokens, "tokens")):
        for c in caps[kind]:
            if c["ok"]:
                check(c[key], "v")
            else:
                with pytest.raises(ValueError):
                    check(c[key], "v")
    assert all(budget.normalise_command(c["command"]) == c["normalised"] for c in caps["normalise"])
    assert "run" not in caps, "no run-level budget: a score is the cloud's, and a run is bounded by what the caller sets"
    assert budget.REPEAT_NUDGE_EVERY == caps["repeat_nudge_every"]
    for c in caps["repeat"]:
        g = budget.RepeatGuard()
        for s in c["sequence"]:
            g.observe(s["command"], s["failed"])
        assert g.nudge() == c["note"], c["name"]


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


# ---------------------------------------------------------------- receipts
def test_request_id() -> None:
    for c in fx("receipt")["request_id"]:
        assert receipt.request_id([tuple(h) for h in c["headers"]], c["body"]) == c["expect"]


# ---------------------------------------------------------------- split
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


def test_identity_gate() -> None:
    f = fx("identity")
    for c in f["cases"]:
        if c["ok"]:
            identity.verify_real_identity_digests(c["base_model_sha256"], c["tokenizer_sha256"], c["model"])
        else:
            with pytest.raises(ValueError):
                identity.verify_real_identity_digests(c["base_model_sha256"], c["tokenizer_sha256"], c["model"])
    assert "pin" not in f, "the checkpoint a run is held to is the eval route's, verified by the cloud"
