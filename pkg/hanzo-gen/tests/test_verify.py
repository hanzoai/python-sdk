"""``hanzo eval verify`` in Python: every case of ``spec/fixtures/verify.json`` gets the verdict the fixture names."""

from __future__ import annotations

import copy
import hashlib
import json
import struct
from typing import Any

from hanzo_gen import chain, power, spec, verify
from hanzo_gen.ledger import Origin, RegradeSnapshot
from hanzo_gen.run_receipt import finish, output_hash, prompt_hash, receipt_hash


def read_json(rel: str) -> Any:
    return json.loads((spec.ROOT / rel).read_text(encoding="utf-8"))


def pointer(v: Any, ptr: str) -> Any:
    for part in [p for p in ptr.split("/") if p != ""]:
        if isinstance(v, list):
            v = v[int(part)] if part.isdigit() and int(part) < len(v) else None
        elif isinstance(v, dict):
            v = v.get(part)
        else:
            return None
        if v is None:
            return None
    return v


def parent_of(root: Any, ptr: str) -> tuple[Any, str]:
    head, _, last = ptr.rpartition("/")
    target = root if head == "" else pointer(root, head)
    if target is None:
        raise AssertionError(f"a patch names {ptr}, which is not in the run")
    return target, last


def set_at(root: Any, ptr: str, value: Any) -> None:
    target, last = parent_of(root, ptr)
    if isinstance(target, list):
        target[int(last)] = copy.deepcopy(value)
    else:
        target[last] = copy.deepcopy(value)


def delete_at(root: Any, ptr: str) -> None:
    target, last = parent_of(root, ptr)
    if isinstance(target, dict):
        target.pop(last, None)
    elif isinstance(target, list) and last.isdigit() and int(last) < len(target):
        del target[int(last)]


def matches(row: Any, at: Any) -> bool:
    return not isinstance(at, dict) or all(pointer(row, ptr) == want for ptr, want in at.items())


def apply(w: dict[str, Any], patch: dict[str, Any]) -> None:
    on, op, path = patch["on"], patch["op"], patch.get("path", "")
    if on == "samples":
        rows = w["receipt"]["samples"]
        if op == "set":
            for r in rows:
                if matches(r, patch.get("where")):
                    set_at(r, path, patch["value"])
        elif op == "delete":
            for r in rows:
                if matches(r, patch.get("where")):
                    delete_at(r, path)
        elif op == "remove":
            rows[:] = [r for r in rows if not matches(r, patch.get("where"))]
        elif op == "copy":
            row = copy.deepcopy(next(r for r in rows if matches(r, patch.get("where"))))
            for ptr, v in patch["set"].items():
                set_at(row, ptr, v)
            rows.append(row)
        else:
            raise AssertionError(f"unknown op {op}")
    elif on in ("receipt", "ledger", "chain", "regrade"):
        root = w[on]
        if op == "set":
            set_at(root, path, patch["value"])
        elif op == "delete":
            delete_at(root, path)
        elif op == "append":
            target = pointer(root, path)
            if isinstance(target, list):
                target.append(copy.deepcopy(pointer(root, patch["from"])))
        else:
            raise AssertionError(f"unknown op {op}")
    else:
        raise AssertionError(f"unknown target {on}")


def reseal(w: dict[str, Any]) -> None:
    """An honest harness's bookkeeping after a change: every hash re-derived, and the ledger holding the design the receipt names."""
    r = w["receipt"]
    finish(r)
    hid = r["claim"]["hypothesis_id"]
    if isinstance(hid, str) and hid in w["ledger"].get("hypotheses", {}):
        w["ledger"]["hypotheses"][hid]["dataset_refs"] = [f"sha256:{r['claim']['design_hash']}"]


def ids(report: dict[str, Any], state: str) -> list[int]:
    return [c["id"] for c in report["checks"] if c["state"] == state]


def answer(f: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    base = f["bases"][case.get("base", "plain")]
    w = {"receipt": copy.deepcopy(base["receipt"]), "ledger": copy.deepcopy(base["ledger"]), "chain": copy.deepcopy(base["chain"]), "regrade": copy.deepcopy(base["regrade"])}
    for p in case.get("patches") or []:
        apply(w, p)
    if case.get("reseal") == "all":
        reseal(w)
    elif case.get("reseal") == "receipt":
        w["receipt"]["chain"]["receipt_sha256"] = receipt_hash(w["receipt"])
    # What a served reader reads stands outside the run; a file the caller supplied does not.
    origin = lambda name: Origin("local", f"{name}.json") if name in (case.get("local") or []) else Origin("network", f"https://fixture.invalid/{name}")  # noqa: E731
    ledger = None if case.get("no_ledger") is True else verify.Snapshot(w["ledger"], origin("ledger"))
    snap = None if case.get("no_chain") is True or w["chain"] is None else chain.ChainSnapshot(w["chain"], origin("chain"))
    regrade = None if case.get("no_regrade") is True or w["regrade"] is None else RegradeSnapshot(w["regrade"], origin("regrade"))
    r = verify.verify(w["receipt"], ledger, snap, regrade)
    return {"verdict": r["verdict"], "fails": ids(r, "fail"), "unknowns": ids(r, "unknown")}


def test_every_case_gets_its_intended_answer() -> None:
    f = read_json("fixtures/verify.json")
    assert len(f["cases"]) >= 40
    wrong = [f"{case['name']}: answered {got}, intended {case['expect']}" for case in f["cases"] if (got := answer(f, case)) != case["expect"]]
    assert not wrong, "\n".join(wrong)


def test_the_audits_ifbench_run_is_invalid() -> None:
    """100 IFBench items on two arms through the gateway alias, no checkpoint identity, no request ids, outputs or
    prompts, 11 and 10 infra errors counted and not shown, no registered design: the verifier refuses it."""
    f = spec.fixture("acceptance")
    assert f["source"]["results_sha256"] == "8bfb6725f27f45bdbed3b7c87b69b5ad088ee8899091c74cab298ede6051a03f"
    assert f["source"]["payload_sha256"] == "9a03eadac14c89f8980ae39789d54ce37e273810f7bbaa55e6718b6cbaccd025"
    r = verify.verify(f["receipt"])
    assert {"verdict": r["verdict"], "fails": ids(r, "fail"), "unknowns": ids(r, "unknown")} == f["expect"], r["reasons"]


def test_the_preimages_match_the_spec() -> None:
    """The engine layer (token ids to the digests ``usage.run`` carries) is the engine's, written out here so the fixture is
    checked end to end; the chain layer is what the verifier derives."""
    f = spec.fixture("preimage")
    for c in f["engine"]["ids"]["cases"]:
        body = c["tag"].encode() + struct.pack("<Q", len(c["ids"])) + b"".join(struct.pack("<I", t) for t in c["ids"])
        assert hashlib.sha256(body).hexdigest() == c["sha256"], c
    for c in f["engine"]["fold"]["cases"]:
        parts = c["parts"]
        folded = parts[0] if len(parts) == 1 else hashlib.sha256(b"hanzo/run/fold/v1" + struct.pack("<Q", len(parts)) + b"".join(bytes.fromhex(p) for p in parts)).hexdigest()
        assert folded == c["sha256"], c
    for c in f["prompt_hash"]["cases"]:
        assert prompt_hash(c["nonce"], c["run_prompt_sha256"]) == c["prompt_hash"], c
    for c in f["output_hash"]["cases"]:
        assert output_hash(c["completion_sha256"], c["run_output_sha256"]) == c["output_hash"], c


def test_keccak_is_the_one_ethereum_uses() -> None:
    assert chain.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert chain.keccak256(b"abc").hex() == "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"


def test_power_and_the_items_a_design_needs_match_the_fixture() -> None:
    f = spec.fixture("stats")["power"]
    for c in f["n_required"]:
        assert power.n_required(c["delta_ppt"], c["d_ppm"], c["target_ppm"]) == c["n_required"], c
    for c in f["power"]:
        assert power.power_ppm(c["n"], c["delta_ppt"], c["d_ppm"]) == c["power_ppm"], c


def test_the_sign_test_over_lineages_matches_the_fixture() -> None:
    for c in spec.fixture("stats")["sign_test"]:
        assert verify.sign_test_ppm(c["positive"], c["n"]) == c["p_ppm"], c
