"""``hanzo eval verify``: the twelve ordered checks of a run receipt; mirrors ``src/receipt/verify/``.

Each check answers pass, fail, unknown or skip; unknown never passes. Verdict: any fail is INVALID, any
unknown INCONCLUSIVE, a smoke reason SMOKE-ONLY, an insignificant contrast INCONCLUSIVE, else CONSISTENT
(internally consistent, unattested) or, when the cloud's record and the A-Chain's both came over the
network, the A-Chain backs every planned request and the pinned grader run again gives every sample's score, VERIFIED. A receipt that is not the form of a run
receipt is read by no check but the first. The verifier never reads ``stats`` except to compare it with
what it recomputes.
"""

from __future__ import annotations

import datetime
import json
import math
import re
from dataclasses import dataclass, field
from math import comb
from typing import Any

from . import chain as chain_, power, spec
from .ledger import FOUND, MISSING, UNREACHABLE, Origin, RegradeSnapshot, Snapshot, ix
from .receipt import MAX_INFRA_PER_MILLE
from .run_receipt import canon_sha256, design_core_sha256, float_at, genesis, list_sha256, nonce_of, output_hash, prompt_hash, receipt_hash, request_digest, sample_link, sha256, unhex
from .stats import MIN_DISCORDANT_PAIRS, MIN_PAIRED_ITEMS, paired_mcnemar, wilson_ci_95

__all__ = ["Snapshot", "RegradeSnapshot", "Origin", "loads", "verify", "sign_test_ppm"]

STATS, CHAIN, REGRADE = 10, 11, 12
MIN_LINEAGES = 6
EXCLUSION_MANIFEST = "gpqa-exclusion-manifest-v1"
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX40 = re.compile(r"[0-9a-fA-F]{40}")

CONSISTENT = "Internally consistent, unattested: every hash recomputes and the statistics follow from the samples as the harness recorded them. Nothing outside the harness vouches that the model calls were made or when the run began."
VERIFIED = "Verified against outside records: every planned request has one A-Chain receipt for the registered model, settled after the cloud registered the design, and the grader run again gives every sample's score, each read over the network. It does not hold against an A-Chain that settles wrong answers."


MAX_DEPTH = 127


def _int(text: str) -> int | float:
    """An integer as the Rust reader (``serde_json``) holds it: in ``[-2**63, 2**64)`` an integer, else a float; and
    ``-0`` is a float."""
    v = int(text)
    if text == "-0" or not -(1 << 63) <= v < 1 << 64:
        f = float(text)
        if math.isinf(f):
            raise ValueError(f"number out of range: {text[:20]}")
        return f
    return v


def _float(text: str) -> float:
    f = float(text)
    if not math.isfinite(f):
        raise ValueError(f"number out of range: {text[:20]}")
    return f


def _bad_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _refuse(v: Any) -> str | None:
    """Why a parsed value is not one the Rust reader would accept: nested deeper than 127, or a lone surrogate."""
    stack: list[tuple[Any, int]] = [(v, 1)]
    while stack:
        x, depth = stack.pop()
        if isinstance(x, str):
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in x):
                return "a string holds a lone surrogate"
        elif isinstance(x, (list, dict)):
            if depth > MAX_DEPTH:
                return f"nested deeper than {MAX_DEPTH}"
            for k, y in (x.items() if isinstance(x, dict) else enumerate(x)):
                if isinstance(k, str):
                    stack.append((k, depth))
                stack.append((y, depth + 1))
    return None


def loads(data: str | bytes) -> Any:
    """Parse JSON as ``hanzo eval verify`` does: UTF-8 only, an integer outside 64 bits and ``-0`` are floats (which
    a receipt may not hold), no ``NaN`` or ``Infinity``, nothing nested deeper than 127, no lone surrogate."""
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    try:
        v = json.loads(text, parse_int=_int, parse_float=_float, parse_constant=_bad_constant)
    except RecursionError as e:
        raise ValueError(f"nested deeper than {MAX_DEPTH}") from e
    why = _refuse(v)
    if why:
        raise ValueError(why)
    return v


# Total reads: what Rust's `st`, `num` and `list` give for a value of any type.
def _st(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _num(v: Any) -> int:
    return v if type(v) is int and 0 <= v < 1 << 64 else 0


def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _obj(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _eq(a: Any, b: Any) -> bool:
    """JSON equality: a boolean is not a number, as in every other reader."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_eq(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_eq(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


@dataclass
class Check:
    id: int
    name: str
    state: str = "pass"
    evidence: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    fails: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)

    def fail(self, why: str) -> None:
        self.fails.append(why)

    def unknown(self, why: str) -> None:
        self.unknowns.append(why)

    def skip(self, why: str) -> "Check":
        self.state, self.reasons = "skip", [why]
        return self

    def done(self) -> "Check":
        self.state = "fail" if self.fails else "unknown" if self.unknowns else "pass"
        self.reasons = _capped(self.fails) + _capped(self.unknowns)
        return self

    def done_level(self) -> "Check":
        """The check that decides a level: a violation fails, a fact not shown only keeps the level down."""
        self.state = "fail" if self.fails else "skip" if self.unknowns else "pass"
        self.reasons = _capped(self.fails) + _capped(self.unknowns)
        return self


def _capped(why: list[str]) -> list[str]:
    """Offending items can be many: the first twenty are enough to act on, and the rest are counted."""
    return why[:20] + ([f"and {len(why) - 20} more"] if len(why) > 20 else [])


_RFC3339 = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,9}))?(?:Z|([+-])([0-9]{2}):([0-9]{2}))")


def _ns(s: Any) -> int | None:
    """Epoch nanoseconds of a time written ``YYYY-MM-DDTHH:MM:SS[.f]`` with one to nine fraction digits and ``Z`` or
    ``+HH:MM``/``-HH:MM``: capital ``T`` and ``Z``, years 0001 to 9999, a real calendar date, seconds 00 to 59 (no leap
    second), an offset under 24 hours. Anything else is no time; mirrors ``epoch_ns`` of ``src/receipt/verify/mod.rs``."""
    m = _RFC3339.fullmatch(s) if isinstance(s, str) else None
    if m is None:
        return None
    y, mo, d, h, mi, sec = (int(x) for x in m.groups()[:6])
    try:
        t = datetime.datetime(y, mo, d, h, mi, sec, tzinfo=datetime.timezone.utc)
    except ValueError:
        return None
    off = 0
    if m.group(8) is not None:
        oh, om = int(m.group(9)), int(m.group(10))
        if oh > 23 or om > 59:
            return None
        off = (1 if m.group(8) == "+" else -1) * (oh * 3600 + om * 60)
    frac = int((m.group(7) or "0").ljust(9, "0"))
    secs = (t - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)).days * 86400 + t.hour * 3600 + t.minute * 60 + t.second - off
    return secs * 1_000_000_000 + frac


def _under(path: str, ptr: str) -> bool:
    return ptr == path or ptr.startswith(path + "/")


def _leaf_diffs(a: Any, b: Any, at: str, out: list[str]) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            _leaf_diffs(a.get(k), b.get(k), f"{at}/{k.replace('~', '~0').replace('/', '~1')}", out)
    elif not _eq(a, b):
        out.append(at)


def _round(x: float) -> float:
    return float(int(x + 0.5)) if x >= 0 else -float(int(-x + 0.5))


def _ppm(x: float) -> int:
    return int(_round(x * 1e6))


def _near(a: int, b: Any) -> bool:
    return type(b) is int and abs(a - b) <= 1


def infra_shown(s: dict[str, Any]) -> bool:
    """An infra error the harness can show: it made no call, or kept the error text whose digest it names."""
    i = s.get("infra")
    detail = ix(i, "detail")
    return s.get("outcome") == "infra_error" and (_num(ix(s, "calls", "n")) == 0 or (isinstance(detail, str) and detail != "" and sha256(detail.encode()) == _st(ix(i, "detail_sha256"))))


def busy(s: dict[str, Any]) -> bool:
    return ix(s, "host_contention", "invalidated") is True


class Ctx:
    def __init__(self, r: dict[str, Any], ledger: Any, chain: Any, regrade: Any = None) -> None:
        self.r, self.ledger, self.chain, self.regrade = r, ledger, chain, regrade
        self.design = ix(r, "claim", "design")
        self.role = _st(ix(r, "claim", "role"))
        self.samples: list[dict[str, Any]] = _list(r.get("samples"))

    def arms(self) -> list[dict[str, Any]]:
        return _list(self.r.get("arms"))

    def arm(self, i: str) -> dict[str, Any] | None:
        return next((a for a in self.arms() if _st(a.get("id")) == i), None)

    def side(self) -> str | None:
        return {"report": "report", "select": "select"}.get(self.role)

    def arm_samples(self, arm: str) -> list[dict[str, Any]]:
        side = self.side()
        return [s for s in self.samples if _st(s.get("arm")) == arm and (side is None or _st(s.get("split")) == side)]

    def items(self, arm: str) -> dict[str, tuple[str, bool]]:
        """Per item of an arm: pass, fail (majority; a tie fails) or infra (not measured), and whether the host was busy."""
        by: dict[str, list[dict[str, Any]]] = {}
        for s in self.arm_samples(arm):
            by.setdefault(_st(s.get("item_id")), []).append(s)
        out = {}
        for i, rows in sorted(by.items()):
            passes = sum(1 for s in rows if s.get("outcome") == "pass")
            kind = "infra" if any(infra_shown(s) for s in rows) else "pass" if passes * 2 > len(rows) else "fail"
            out[i] = (kind, any(busy(s) for s in rows))
        return out

    def contrasts(self) -> list[dict[str, Any]]:
        return _list(ix(self.design, "contrasts"))

    def arm_list(self, arm: str) -> tuple[str, int]:
        seen: dict[str, str] = {}
        for s in self.arm_samples(arm):
            seen.setdefault(_st(s.get("item_id")), _st(s.get("item_input_sha256")))
        return list_sha256(list(seen.items())), len(seen)

    def registered_list(self) -> tuple[str, int]:
        d = ix(self.design, "items", self.side() or "report")
        if isinstance(ix(d, "list_sha256"), str):
            return d["list_sha256"], _num(d.get("n"))
        it = ix(self.r, "benchmark", "items")
        return _st(ix(it, "list_sha256")), _num(ix(it, "n"))


def _is_hex64(s: str) -> bool:
    return HEX64.fullmatch(s) is not None and set(s) != {"0"}


def _digests(v: Any, at: str, out: list[str]) -> None:
    if isinstance(v, dict):
        for k, x in v.items():
            if (k.endswith("_sha256") or k.endswith("_hash")) and isinstance(x, str) and not _is_hex64(x):
                out.append(f"{at}.{k}: not 64 lowercase hex")
            _digests(x, f"{at}.{k}", out)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            _digests(x, f"{at}[{i}]", out)


def _form(c: Ctx) -> list[str]:
    """Why this is not a run receipt: the schema, the digests and the floats."""
    bad = list(spec.check(c.r, spec.schema("run-receipt")))
    _digests(c.r, "$", bad)
    if (at := float_at(c.r)) is not None:
        bad.append(f"{at}: a float in a hashed object")
    return bad


def _malformed(why: list[str]) -> Check:
    o = Check(1, "receipt")
    for w in why:
        o.fail(w)
    return o.done()


def _chain_of_samples(c: Ctx, o: Check) -> None:
    ch = c.r["chain"]
    gen = genesis(_st(ix(c.r, "claim", "design_hash")), _st(ix(c.r, "engine", "base_model_sha256")), _st(ix(c.r, "harness", "binary_sha256")))
    if gen is None:
        o.fail("the genesis cannot be computed: a digest is not 64 hex")
        return
    if gen != _st(ch.get("genesis_sha256")):
        o.fail("chain.genesis_sha256 is not the hash of the design, the checkpoint and the binary")
    prev = gen
    for i, s in enumerate(c.samples):
        if _st(s.get("prev_sha256")) != prev or sample_link(prev, s) != s.get("sample_sha256"):
            o.fail(f"the sample chain breaks at sample {i}: it was edited, dropped or reordered")
            return
        prev = _st(s.get("sample_sha256"))
    if prev != _st(ch.get("samples_head_sha256")):
        o.fail("chain.samples_head_sha256 is not the last sample's hash")


def _receipt(c: Ctx) -> Check:
    o = Check(1, "receipt")
    if receipt_hash(c.r) != _st(ix(c.r, "chain", "receipt_sha256")):
        o.fail("chain.receipt_sha256 is not the hash of the receipt")
    if canon_sha256(ix(c.r, "claim", "design")) != _st(ix(c.r, "claim", "design_hash")):
        o.fail("claim.design_hash is not the hash of claim.design")
    for a in c.arms():
        if canon_sha256(a.get("config")) != _st(a.get("config_hash")):
            o.fail(f"arm {_st(a.get('id'))}: config_hash is not the hash of its config")
    _chain_of_samples(c, o)
    claimed: set[str] = set()
    for s in c.samples:
        ids, n = _list(ix(s, "calls", "request_ids")), _num(ix(s, "calls", "n"))
        if len(ids) != n:
            o.fail(f"sample {_num(s.get('seq'))}: it counts {n} calls and names {len(ids)} request ids")
        dup = False
        for i in ids:
            dup |= _st(i) in claimed
            claimed.add(_st(i))
        if dup:
            o.fail(f"sample {_num(s.get('seq'))}: a request id is claimed by two samples")
    if ix(c.r, "benchmark", "dataset", "sealed") is True and any(s.get("trainable") is not False for s in c.samples):
        o.fail("a sample of a sealed set is trainable")
    if c.role == "report":
        g, src = ix(c.r, "benchmark", "grader"), ix(c.r, "benchmark", "source")
        if not _st(ix(g, "id")) or ix(g, "digest") is None:
            o.fail("a report run names no grader and no grader digest")
        if ix(src, "commit") is None:
            o.fail("a report run names no benchmark commit")
    # A receipt is written after the last of its samples: the window in which looks at the items are counted
    # ends no earlier than the run does.
    made, start = _ns(_st(c.r.get("created_at"))), _ns(_st(c.r.get("started_at")))
    if made is not None and start is not None:
        longest = max((_num(s.get("duration_ms")) for s in c.samples), default=0)
        if made < start + longest * 1_000_000:
            o.fail("created_at is before started_at plus the longest sample: the receipt was made before its run could have ended")
    return o.done()


def _engine_block(o: Check, who: str, e: dict[str, Any]) -> bool:
    probes = _list(e.get("probes"))
    if e.get("verified") is not True:
        o.fail(f"{who}: the engine was not verified against a checkpoint")
    if _st(e.get("url_class")) == "gateway":
        o.fail(f"{who}: `{_st(e.get('model_id'))}` was reached through a gateway, which routes an alias to whatever model it chooses; the engine's own port is the only measured one")
    elif _st(e.get("url_class")) == "mock":
        o.fail(f"{who}: the answers came from a mock; no model was measured")
    elif _st(e.get("url_class")) not in ("loopback", "lan"):
        o.fail(f"{who}: url class `{_st(e.get('url_class'))}` is not the engine's own port")
    if any(_st(p.get("model_id")) != _st(e.get("model_id")) for p in probes):
        o.fail(f"{who}: model id `{_st(e.get('model_id'))}` is not the id its probes report: an alias")
    seen = sorted({(_st(p.get("model_id")), _st(p.get("base_model_sha256")), _st(p.get("tokenizer_sha256")), _st(p.get("engine_build"))) for p in probes})
    if len(seen) > 1:
        o.fail(f"{who}: the probes disagree: the engine drifted during the run")
    if seen:
        _, base, tok, build = seen[0]
        if (base, tok, build) != (_st(e.get("base_model_sha256")), _st(e.get("tokenizer_sha256")), _st(e.get("engine_build"))):
            o.fail(f"{who}: the engine block is not what its probes report")
    return len(probes) >= 2


def _engine(c: Ctx) -> Check:
    o = Check(2, "engine identity")
    e = _obj(c.r.get("engine"))
    enough = _engine_block(o, "engine", e)
    probe = _obj(next(iter(_list(e.get("probes"))), None))
    # The checkpoint a run registered: the engine's base, and for an arm that trained new weights those.
    pin = c.design.get("engine") if isinstance(c.design, dict) else None
    base = _st(pin.get("base_model_sha256")) if isinstance(pin, dict) else _st(e.get("base_model_sha256"))
    # What served each arm, by identity.
    served: dict[str, dict[str, list[int]]] = {}
    for s in c.samples:
        by = served.setdefault(_st(s.get("arm")), {}).setdefault(_st(s.get("served_identity")), [0, 0])
        by[0] += 1
        by[1] += 1 if s.get("outcome") == "pass" else 0
        if _st(s.get("engine_build")) != _st(probe.get("engine_build")):
            o.fail(f"sample {_num(s.get('seq'))}: it was served by a build other than the engine's")
            break
    for arm_id in sorted(served):
        by = served[arm_id]
        a = c.arm(arm_id)
        if a is None:
            continue
        w = ix(a, "config", "weights", "checkpoint_sha256")
        want = w if isinstance(w, str) else base
        other = sum(n for ident, (n, _) in by.items() if ident != want)
        if other > 0:
            o.fail(f"arm {arm_id}: {other} of its samples were served an identity other than the registered checkpoint ({len(by)} identities served it)")
    o.evidence["served_identity"] = {arm_id: {ident: {"n": n, "pass": p} for ident, (n, p) in sorted(by.items())} for arm_id, by in sorted(served.items())}
    if isinstance(pin, dict) and (_st(pin.get("base_model_sha256")) != _st(e.get("base_model_sha256")) or _st(pin.get("model_id")) != _st(e.get("model_id"))):
        o.fail("the engine is not the one the design pinned")
    if not enough:
        o.unknown("fewer than 2 identity probes: the engine was not checked at the start and the end")
    return o.done()


def _registration(c: Ctx) -> Check:
    o = Check(3, "pre-registration")
    if c.role != "report":
        return o.skip("only a report run is registered first")
    hid = _st(ix(c.r, "claim", "hypothesis_id"))
    if not hid:
        o.fail("a report run names no hypothesis")
        return o.done()
    d = c.design
    ids = lambda v: {(_st(a.get("id")), _st(a.get("role"))) for a in _list(v)}  # noqa: E731
    if ids(ix(d, "arms")) != ids(c.r.get("arms")):
        o.fail("the arms of the run are not the arms of the design")
    for a in _list(ix(d, "arms")):
        arm = c.arm(_st(a.get("id")))
        if arm is not None and not _eq(arm.get("config"), a.get("config")):
            o.fail(f"arm {_st(a.get('id'))}: its config is not the registered one")
    want, have = ix(d, "benchmark"), ix(c.r, "benchmark")
    if not (_eq(ix(want, "id"), ix(have, "id")) and _eq(ix(want, "grader", "digest"), ix(have, "grader", "digest")) and _eq(ix(want, "grader", "kind"), ix(have, "grader", "kind")) and _eq(ix(want, "source", "repo"), ix(have, "source", "repo")) and _eq(ix(want, "source", "commit"), ix(have, "source", "commit"))):
        o.fail("the benchmark, grader, repo or commit the run names is not the registered one")
    rep = ix(c.r, "benchmark", "split", "report")
    if _st(ix(rep, "list_sha256")) != _st(ix(d, "items", "report", "list_sha256")) or _num(ix(rep, "n")) != _num(ix(d, "items", "report", "n")):
        o.fail("the report list is not the registered one")
    repeats = max((_num(s.get("repeat")) + 1 for s in c.samples), default=0)
    if repeats != _num(ix(d, "repeats")):
        o.fail(f"{repeats} repeats were run, {_num(ix(d, 'repeats'))} registered")
    if _num(ix(d, "repeats")) % 2 == 0:
        o.fail("an even number of repeats has no majority")
    if c.ledger is None:
        o.unknown("no ledger: the order of registration and the start of the run is not known")
        return o.done()
    st, h = c.ledger.hypothesis(hid)
    if st == FOUND:
        if f"sha256:{_st(ix(c.r, 'claim', 'design_hash'))}" not in h["dataset_refs"] or f"sha256:{_st(ix(d, 'items', 'report', 'list_sha256'))}" not in h["dataset_refs"]:
            o.fail("the ledger's hypothesis does not commit to this design and its report list")
        reg, start = _ns(h["registered_at"]), _ns(_st(c.r.get("started_at")))
        if reg is None or start is None:
            o.fail("a time of the order is not RFC 3339")
        else:
            o.evidence.update({"registered_at_ns": str(reg), "started_at_ns": str(start)})
            if reg >= start:
                o.fail("the hypothesis was not registered before the run started")
    elif st == MISSING:
        o.fail("the ledger has no such hypothesis")
    else:
        o.unknown("the ledger could not be reached")
    return o.done()


def _completeness(c: Ctx) -> Check:
    o = Check(4, "completeness")
    want_hash, want_n = c.registered_list()
    reps = ix(c.design, "repeats")
    repeats = reps if type(reps) is int and reps >= 0 else max((_num(s.get("repeat")) + 1 for s in c.samples), default=1)
    for a in c.arms():
        i = _st(a.get("id"))
        count: dict[tuple[str, int], int] = {}
        for s in c.arm_samples(i):
            k = (_st(s.get("item_id")), _num(s.get("repeat")))
            count[k] = count.get(k, 0) + 1
        dup = [k for k, n in sorted(count.items()) if n > 1]
        if dup:
            o.fail(f"arm {i}: item {dup[0][0]} repeat {dup[0][1]} appears more than once")
        for item in sorted({k[0] for k in count}):
            got = sum(1 for r in range(repeats) if (item, r) in count)
            if got != repeats:
                o.fail(f"arm {i}: item {item} has {got} of {repeats} repeats")
                break
        if any(k[1] >= repeats for k in count):
            o.fail(f"arm {i}: a repeat beyond the registered {repeats}")
        h, n = c.arm_list(i)
        if n != want_n or h != want_hash:
            o.fail(f"arm {i}: its {n} items are not the registered list of {want_n} (an item dropped, added or changed)")
    return o.done()


def _ratio_ok(t: int, k: int) -> bool:
    return t * 5 >= k * 4 and t * 4 <= k * 5


def _parity(c: Ctx) -> Check:
    o = Check(5, "arm parity")
    e = _obj(c.r.get("engine"))
    weights_treated = any(_under(_st(p), "/config/weights") for d in _list(ix(c.design, "arms")) for p in _list(ix(d, "treatment_paths")))
    for a in c.arms():
        w = ix(a, "config", "weights", "checkpoint_sha256")
        if isinstance(w, str) and w != _st(e.get("base_model_sha256")) and not weights_treated:
            o.fail(f"arm {_st(a.get('id'))}: a different checkpoint than the engine's, and weights are not a declared treatment")
    for ct in c.contrasts():
        t, k = _st(ct.get("treatment")), _st(ct.get("control"))
        ta, ka = c.arm(t), c.arm(k)
        if ta is None or ka is None:
            o.fail(f"contrast {t} vs {k} names an arm the run does not have")
            continue
        if c.arm_list(t) != c.arm_list(k):
            o.fail(f"{t} and {k} were not run on the same items")
        d = next((d for d in _list(ix(c.design, "arms")) if _st(ix(d, "id")) == t), None)
        paths = [_st(p) for p in _list(ix(d, "treatment_paths"))] if d else []
        diffs: list[str] = []
        _leaf_diffs({"config": ta.get("config")}, {"config": ka.get("config")}, "", diffs)
        stray = [x for x in diffs if not any(_under(p, x) for p in paths)]
        if stray:
            o.fail(f"{t} differs from {k} outside the declared treatment: {', '.join(stray)}")
        passes = lambda a: ix(a, "config", "passes") if type(ix(a, "config", "passes")) is int and ix(a, "config", "passes") >= 0 else 1  # noqa: E731
        if passes(ta) != passes(ka) and ix(c.design, "compute_matched") is not True:
            o.fail(f"{t} makes {passes(ta)} model calls per item and {k} makes {passes(ka)}, and the design has no equal-compute control")

        def rate(arm: str) -> tuple[int, int]:
            rows = c.arm_samples(arm)
            return sum(1 for s in rows if s.get("limit_hit") is not None), len(rows)

        (a1, n1), (a2, n2) = rate(t), rate(k)
        if n1 > 0 and n2 > 0 and 20 * abs(a1 * n2 - a2 * n1) > n1 * n2:
            o.fail(f"{t} and {k} hit a limit at rates more than 5 points apart")
        if ix(c.design, "compute_matched") is True:
            def total(arm: str) -> tuple[int, int]:
                rows = c.arm_samples(arm)
                return sum(_num(ix(s, "tokens", "in")) + _num(ix(s, "tokens", "out")) for s in rows), sum(_num(ix(s, "calls", "n")) for s in rows)

            (tt, tn), (kt, kn) = total(t), total(k)
            if not (_ratio_ok(tt, kt) and _ratio_ok(tn, kn)):
                o.fail(f"compute is not matched: {t} used {tt} tokens in {tn} calls, {k} {kt} in {kn}")
            o.evidence[f"{t}_vs_{k}"] = {"calls": [str(tn), str(kn)], "tokens": [str(tt), str(kt)]}
    return o.done()


def _infra(c: Ctx) -> Check:
    o = Check(6, "infra errors")
    empty, unrecorded = sha256(b""), sha256(b"not recorded")
    # A program is a pure function of the item input and the completion: a verdict on no completion is no verdict.
    registered = ix(c.design, "benchmark", "grader")
    program = _st(ix(registered if isinstance(registered, dict) else ix(c.r, "benchmark", "grader"), "kind")) == "program"
    for a in c.arms():
        i = _st(a.get("id"))
        rows = c.arm_samples(i)
        # One cap for every sample left out of the statistics. Errors the harness counted but could not
        # tie to an item count as well.
        shown = sum(1 for s in rows if infra_shown(s))
        busy_only = sum(1 for s in rows if busy(s) and not infra_shown(s))
        dropped = max(shown, _num(a.get("infra_reported"))) + busy_only
        if dropped * 1000 > len(rows) * MAX_INFRA_PER_MILLE:
            o.fail(f"arm {i}: {dropped} of {len(rows)} samples were left out as infra errors or busy-host runs, more than 5% together")
        unshown = sum(1 for s in rows if s.get("outcome") == "infra_error" and not infra_shown(s))
        if unshown:
            o.evidence[f"{i}_infra_errors_without_evidence"] = unshown
        if any(not _st(ix(s, "host_contention", "detail")) for s in rows):
            o.unknown(f"arm {i}: a sample has no host measurement")
        for s in rows:
            item = _st(s.get("item_id"))
            outcome, completion = s.get("outcome"), _st(s.get("completion_sha256"))
            if program and outcome in ("pass", "fail") and completion in (empty, unrecorded):
                o.fail(f"arm {i} item {item}: a program graded a completion that is empty or was not recorded, whatever the number of calls")
            elif outcome == "fail" and (_num(ix(s, "calls", "n")) == 0 or completion == empty):
                o.fail(f"arm {i} item {item}: a fail with no call or an empty answer is an infra error counted as a result")
            elif outcome == "pass" and s.get("run") is not None and completion == empty:
                o.fail(f"arm {i} item {item}: a pass whose one model call answered nothing")
            n, sc = s.get("native_score_micros"), s.get("score_micros")
            if type(n) is int and n >= 0 and type(sc) is int and sc >= 0 and n != sc:
                o.fail(f"arm {i} item {item}: the native score {n} is not the recorded score {sc}")
    for ct in c.contrasts():
        a, b = c.items(_st(ct.get("treatment"))), c.items(_st(ct.get("control")))
        pairs = sum(1 for k in a if k in b)
        out = lambda v: v[0] == "infra" or v[1]  # noqa: E731
        dropped = sum(1 for k, v in a.items() if k in b and (out(v) or out(b[k])))
        if dropped * 1000 > pairs * MAX_INFRA_PER_MILLE:
            o.fail(f"contrast {_st(ct.get('treatment'))} vs {_st(ct.get('control'))}: {dropped} of {pairs} pairs lost to infra errors or a busy host")
    return o.done()


def _rows(c: Ctx, split: str) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for s in c.samples:
        if _st(s.get("split")) == split and _st(s.get("item_id")) not in seen:
            f = s.get("family")
            d = s.get("norm_prompt_sha256")
            seen[_st(s.get("item_id"))] = {"id": _st(s.get("item_id")), "family": f if isinstance(f, str) and f.strip() else None, "digest": d if isinstance(d, str) else None}
    return list(seen.values())


def _split(c: Ctx) -> Check:
    o = Check(7, "select/report split")
    sel, rep = _rows(c, "select"), _rows(c, "report")
    if not sel or not rep:
        return o.skip("the receipt holds one side of the split")
    for r in rep:
        if any(s["id"] == r["id"] for s in sel):
            o.fail(f"item {r['id']} is on both sides of the split")
        if r["family"] is None:
            o.unknown(f"item {r['id']} names no family")
        elif any(s["family"] == r["family"] for s in sel):
            o.fail(f"item {r['id']}: its family `{r['family']}` has items on the select side")
        if r["digest"] is None:
            o.unknown(f"item {r['id']} has no normalised prompt digest")
        elif any(s["digest"] == r["digest"] for s in sel):
            o.fail(f"item {r['id']} repeats a select prompt, numbers aside")
    return o.done()


def _trains(arm: dict[str, Any]) -> bool:
    """An arm that changes the weights the model answers with."""
    return ix(arm, "config", "modifies_weights") is True or isinstance(ix(arm, "config", "weights"), dict)


def _training(c: Ctx, trainers: list[dict[str, Any]], o: Check) -> None:
    """A run that trained names the weights it trained and the decontamination gate it passed."""
    if not trainers:
        return
    for a in trainers:
        w = _st(ix(a, "config", "weights", "checkpoint_sha256"))
        if not _is_hex64(w) or w == _st(ix(c.r, "engine", "base_model_sha256")):
            o.fail(f"arm {_st(a.get('id'))}: it trains, and records no digest of the weights it trained")
    d = ix(c.design, "decontam")
    if isinstance(d, dict):
        methods = [_st(m) for m in _list(d.get("methods"))]
        if _st(d.get("manifest")) != EXCLUSION_MANIFEST or not all(m in methods for m in ("13gram", "embedding")):
            o.fail(f"the decontamination gate cited is not a 13-gram and embedding match against {EXCLUSION_MANIFEST}")
    else:
        o.unknown("an arm trains and the design cites no decontamination gate receipt: leakage of sealed items into training is not excluded")


def _selection(c: Ctx) -> Check:
    o = Check(8, "selection")
    lineages = [a for a in c.arms() if isinstance(a.get("lineage"), dict)]
    rule = _st(ix(c.design, "selection_rule"))
    trainers = [a for a in c.arms() if _trains(a)]
    if not lineages and not rule and not trainers:
        return o.skip("no lineage, no selection rule and no arm that trains")
    _training(c, trainers, o)
    report_items = {_st(s.get("item_input_sha256")) for s in c.samples if _st(s.get("split")) == "report"}
    report_families = {s["family"] for s in c.samples if _st(s.get("split")) == "report" and isinstance(s.get("family"), str)}
    for arm in lineages:
        lin, i = arm["lineage"], _st(arm.get("id"))
        tried = _list(lin.get("tried"))
        gens = {_num(t.get("generation")) for t in tried}
        mx = max(gens, default=0)
        if len(gens) != mx or _num(lin.get("generation")) not in gens or any(g not in gens for g in range(1, mx + 1)):
            o.unknown(f"arm {i}: the lineage does not list every generation it tried")
            continue
        final = next(t for t in tried if _num(t.get("generation")) == _num(lin.get("generation")))
        if _st(final.get("config_hash")) != _st(arm.get("config_hash")):
            o.fail(f"arm {i}: the arm is not the generation its lineage names")
        pick: int | None = None
        if rule == "last_generation":
            pick = mx
        elif rule == "best_select_score":
            best = tried[0]
            for t in tried[1:]:
                lhs, rhs = _num(t.get("select_passes")) * max(_num(best.get("select_total")), 1), _num(best.get("select_passes")) * max(_num(t.get("select_total")), 1)
                if lhs > rhs or (lhs == rhs and _num(t.get("generation")) <= _num(best.get("generation"))):
                    best = t
            pick = _num(best.get("generation"))
        if pick is None:
            o.unknown(f"arm {i}: the design registers no selection rule this verifier reads")
        elif pick != _num(lin.get("generation")):
            o.fail(f"arm {i}: generation {_num(lin.get('generation'))} was reported, the rule `{rule}` picks generation {pick}")
        for law in _list(lin.get("laws")):
            if any(_st(f) in report_families for f in _list(ix(law, "source_families"))):
                o.fail(f"arm {i}: a law was derived from a family that is on the report side")
        for t in tried:
            st, rec = c.ledger.receipt(_st(t.get("select_receipt_sha256"))) if c.ledger is not None else (UNREACHABLE, None)
            if st != FOUND:
                o.unknown(f"arm {i}: generation {_num(t.get('generation'))}'s select receipt could not be read")
                continue
            rows = _list(ix(rec, "samples"))
            if _st(ix(rec, "claim", "role")) != "select" or any(_st(ix(s, "split")) != "select" or _st(ix(s, "item_input_sha256")) in report_items for s in rows):
                o.fail(f"arm {i}: generation {_num(t.get('generation'))}'s select receipt is not a select run, or read report items")
            if sum(1 for s in rows if ix(s, "outcome") == "pass") != _num(t.get("select_passes")) or len(rows) != _num(t.get("select_total")):
                o.fail(f"arm {i}: generation {_num(t.get('generation'))}'s select score is not its receipt's")
    o.evidence["rule"] = rule
    return o.done()


def _touches(c: Ctx) -> Check:
    o = Check(9, "touches and multiplicity")
    if c.role != "report":
        return o.skip("only a report run spends the report items")
    if c.ledger is None:
        o.unknown("no ledger: other looks at these items cannot be counted")
        return o.done()
    # A look is a registration the cloud stamped, by its own clock and from the authenticated principal; a label
    # the registrant chose names none and hides none. Every other hypothesis of the principal who registered this
    # one is a look at what it was registered on, and so is every other that names the list.
    own = _st(ix(c.r, "claim", "hypothesis_id"))
    st, mine = c.ledger.hypothesis(own)
    if st == UNREACHABLE:
        o.unknown("the ledger's record of this registration could not be read")
        return o.done()
    registrant = mine["proposer"] if st == FOUND and mine["proposer"] else None
    listed = f"sha256:{c.registered_list()[0]}"
    st, all_ = c.ledger.hypotheses()
    if st == FOUND:
        made = _ns(_st(c.r.get("created_at")))
        prior = sum(1 for hid, h in all_ if hid != own and (registrant == h["proposer"] or listed in h["dataset_refs"]) and (made is None or (t := _ns(h["registered_at"])) is None or t <= made))
        m = 1 + prior
        d = ix(c.design, "multiplicity", "declared_m")
        declared = d if type(d) is int and d >= 0 else 1
        o.evidence.update({"prior_looks": prior, "m": m, "declared_m": declared})
        if declared < m:
            o.fail(f"{prior} other hypotheses were registered by the registrant or on these report items and the design declares m = {declared}, not {m}")
    elif st == UNREACHABLE:
        o.unknown("the ledger's record of registrations could not be read")
    return o.done()


def _measured(c: Ctx, arm: str) -> dict[str, bool]:
    return {k: v[0] == "pass" for k, v in c.items(arm).items() if v[0] != "infra" and not v[1]}


def sign_test_ppm(pos: int, n: int) -> int | None:
    """The exact two-sided sign test in parts per million; None above 100 lineages."""
    if n > 100:
        return None
    tail = sum(comb(n, k) for k in range(max(pos, n - pos), n + 1))
    return min(tail * 2 * 1_000_000 // (1 << n), 1_000_000)


def _method(c: Ctx, o: Check, deltas: list[int], alpha_ppm: int, smoke: list[str], why_not: list[str]) -> bool | None:
    """At least six independent lineages, each against a control of its own, and an exact sign test."""
    arms = [a for a in c.arms() if isinstance(a.get("lineage"), dict)]
    lineages = {_st(a["lineage"].get("lineage_id")) for a in arms}
    configs = {_st(a.get("config_hash")) for a in arms}
    if len(lineages) != len(arms) or len(configs) != len(arms):
        o.fail("two lineages are one: they share a lineage id or a config, so the sign test would count one run twice")
    controls = [_st(ct.get("control")) for ct in c.contrasts()]
    own = set(controls)
    control_configs = {_st(a.get("config_hash")) for a in (c.arm(i) for i in own) if a is not None}
    if len(own) != len(controls) or len(control_configs) != len(own):
        o.fail("lineages share a control or controls share a config: their deltas move together and are not independent")
    if len(lineages) < MIN_LINEAGES:
        smoke.append(f"a method claim needs {MIN_LINEAGES} independent lineages, the receipt has {len(lineages)}")
    n, pos = sum(1 for d in deltas if d != 0), sum(1 for d in deltas if d > 0)
    p = sign_test_ppm(pos, n)
    if p is None:
        o.unknown("more than 100 lineages: the sign test is not computed")
        return None
    o.evidence["sign_test"] = {"lineages": len(lineages), "positive": pos, "n": n, "p_ppm": p}
    why_not.clear()
    significant = n > 0 and p <= alpha_ppm
    if not significant:
        why_not.append(f"{pos} of {n} lineages beat the control: the sign test's p of {p} ppm is not under {alpha_ppm} ppm")
    return significant


def _u64(v: Any, default: int) -> int:
    return v if type(v) is int and 0 <= v < 1 << 64 else default


def _statistics(c: Ctx) -> Check:
    o = Check(STATS, "statistics")
    claimed = c.r.get("stats")
    arms_ev = []
    for a in c.arms():
        i = _st(a.get("id"))
        m = _measured(c, i)
        passes = sum(m.values())
        w = wilson_ci_95(passes, len(m))
        row = {"arm": i, "passes": passes, "total": len(m), "wilson_lo_ppm": _ppm(w["lower"]), "wilson_hi_ppm": _ppm(w["upper"])}
        if isinstance(claimed, dict):
            r = next((x for x in _list(claimed.get("arms")) if _st(ix(x, "arm")) == i), None)
            if not (r and _num(r.get("passes")) == passes and _num(r.get("total")) == len(m) and _near(row["wilson_lo_ppm"], r.get("wilson_lo_ppm")) and _near(row["wilson_hi_ppm"], r.get("wilson_hi_ppm"))):
                o.fail(f"arm {i}: the receipt's statistics are not what its samples give")
        arms_ev.append(row)
    design_m = max(_u64(ix(c.design, "multiplicity", "declared_m"), 1), 1)
    n_contrasts = max(len(c.contrasts()), 1)
    smoke: list[str] = []
    why_not: list[str] = []
    significant = True
    deltas: list[int] = []
    contrasts_ev = []
    pw = ix(c.design, "power")
    for idx, ct in enumerate(c.contrasts()):
        t, k = _st(ct.get("treatment")), _st(ct.get("control"))
        a, b = _measured(c, t), _measured(c, k)
        pairs = [(base, a[item]) for item, base in sorted(b.items()) if item in a]
        r = paired_mcnemar(pairs)
        alpha_adj = _u64(ct.get("alpha_ppm"), 50_000) // (design_m * n_contrasts)
        p_ppb = int(_round(r["exact_p_value"] * 1e9))
        disc = r["baseline_only_b"] + r["candidate_only_c"]
        lo, hi, delta = int(_round(r["delta_pp_lower"] * 1000)), int(_round(r["delta_pp_upper"] * 1000)), int(_round(r["delta_pp"] * 1000))
        row = {"treatment": t, "control": k, "n": len(pairs), "n11": r["n11"], "b": r["baseline_only_b"], "c": r["candidate_only_c"], "n00": r["n00"], "p_ppb": p_ppb, "delta_ppt_milli": delta, "lo_ppt_milli": lo, "hi_ppt_milli": hi, "alpha_adj_ppm": alpha_adj}
        if isinstance(claimed, dict):
            x = next((x for x in _list(claimed.get("contrasts")) if _st(ix(x, "treatment")) == t and _st(ix(x, "control")) == k), None)
            if not (x and _num(x.get("n")) == len(pairs) and _num(x.get("n11")) == r["n11"] and _num(x.get("b")) == r["baseline_only_b"] and _num(x.get("c")) == r["candidate_only_c"] and _num(x.get("n00")) == r["n00"] and _near(p_ppb, x.get("p_ppb")) and _near(delta, x.get("delta_ppt_milli")) and _near(lo, x.get("lo_ppt_milli")) and _near(hi, x.get("hi_ppt_milli"))):
                o.fail(f"contrast {t} vs {k}: the receipt's statistics are not what its samples give")
        if idx == 0:
            if len(pairs) < MIN_PAIRED_ITEMS:
                smoke.append(f"{len(pairs)} paired items, fewer than {MIN_PAIRED_ITEMS}")
            if isinstance(pw, dict):
                have = power.power_ppm(len(pairs), _num(pw.get("delta_ppt")), _num(pw.get("discordance_ppm")))
                if have < _num(pw.get("target_ppm")):
                    smoke.append(f"power {have} ppm at {len(pairs)} items is under the registered {_num(pw.get('target_ppm'))} ppm")
            else:
                smoke.append("the design registers no power")
        if isinstance(pw, dict) and _num(ct.get("min_effect_ppt")) < _num(pw.get("delta_ppt")):
            o.fail(f"{t} vs {k}: the registered effect is smaller than the {_num(pw.get('delta_ppt'))} points the design is powered to detect")
        greater = _st(ct.get("direction")) != "two_sided"
        if p_ppb // 1000 > alpha_adj or (greater and r["delta_pp"] <= 0.0) or int(_round(r["delta_pp"])) < _num(ct.get("min_effect_ppt")):
            significant = False
            why_not.append(f"{t} vs {k}: p {p_ppb} ppb is not under alpha {alpha_adj} ppm after {design_m} looks and {n_contrasts} contrasts, or the effect is not the registered one")
        if disc < MIN_DISCORDANT_PAIRS:
            significant = False
            why_not.append(f"{t} vs {k}: {disc} discordant pairs, fewer than {MIN_DISCORDANT_PAIRS}")
        if lo <= 0 <= hi:
            significant = False
            why_not.append(f"{t} vs {k}: the interval spans zero")
        deltas.append(delta)
        contrasts_ev.append(row)
    if _st(ix(c.design, "claim_class")) == "method":
        alpha = (_u64(c.contrasts()[0].get("alpha_ppm"), 50_000) if c.contrasts() else 50_000) // design_m
        verdict = _method(c, o, deltas, alpha, smoke, why_not)
        if verdict is not None:
            significant = verdict
    if not c.contrasts():
        limit = _u64(ix(c.design, "precision_ppt"), 10) * 10_000
        for r in arms_ev:
            if (r["wilson_hi_ppm"] - r["wilson_lo_ppm"]) // 2 > limit:
                smoke.append(f"arm {r['arm']}: the interval is wider than the registered precision")
    if c.role != "report":
        smoke.append(f"the run is a `{c.role}` run")
    o.evidence.update({"arms": arms_ev, "contrasts": contrasts_ev, "smoke": smoke, "significant": significant, "not_significant": why_not})
    return o.done()


def _hash32(v: Any) -> bytes | None:
    return chain_._bytes(v, 32)


def _address(v: Any) -> bytes | None:
    """The 20 bytes of a bare hex address, or of the chain's ``0x``-prefixed one."""
    return chain_._bytes(v, 20)


def _chain(c: Ctx) -> Check:
    """What the harness cannot say for itself: every planned request has exactly one A-Chain receipt, bound to
    the request by prompt, model, requester, output and time."""
    o = Check(CHAIN, "chain receipts")
    plan, pin = _list(ix(c.design, "requests")), ix(c.design, "chain")
    if not plan or not isinstance(pin, dict):
        return o.skip("the design plans no requests on the A-Chain")
    if c.chain is None:
        return o.skip("no A-Chain reader: its receipts were not read")
    key = lambda p: (_st(ix(p, "arm")), _st(ix(p, "item")), _num(ix(p, "repeat")))  # noqa: E731
    planned = {key(p) for p in plan}
    side = c.side()
    ran = {(_st(s.get("arm")), _st(s.get("item_id")), _num(s.get("repeat"))) for s in c.samples if side is None or _st(s.get("split")) == side}
    if planned != ran or len(planned) != len(plan):
        o.fail("the planned requests are not the samples that ran, one to one")
    def sample_of(p: dict[str, Any]) -> dict[str, Any] | None:
        arm, item, repeat = key(p)
        return next((s for s in c.samples if _st(s.get("arm")) == arm and _st(s.get("item_id")) == item and _num(s.get("repeat")) == repeat), None)

    # A nonce belongs to this design and this request, so one chain receipt backs one design.
    core = design_core_sha256(c.design)
    for p in plan:
        if nonce_of(core, _st(ix(p, "arm")), _st(ix(p, "item")), _num(ix(p, "repeat"))) != ix(p, "nonce"):
            o.fail(f"{_st(ix(p, 'arm'))} item {_st(ix(p, 'item'))} repeat {_num(ix(p, 'repeat'))}: its nonce is not the one this design derives for it")
    # What each request's prompt hash is: its nonce, what the engine says it read, the registered item input
    # and the request the registered arm sends.
    registered_arm = lambda i: next((a for a in _list(ix(c.design, "arms")) if _st(ix(a, "id")) == i), None)  # noqa: E731
    derived: list[str | None] = []
    for p in plan:
        s, a = sample_of(p), registered_arm(_st(ix(p, "arm")))
        request = ix(a, "config", "request")
        derived.append(None if s is None or not isinstance(request, dict) else prompt_hash(_st(ix(p, "nonce")), _st(ix(s, "run", "input_ids_sha256")), _st(s.get("item_input_sha256")), request_digest(request)))
    prompts = {d for d in derived if d is not None}
    if len(prompts) != sum(d is not None for d in derived):
        o.fail("two planned requests share a prompt hash: one receipt could stand for both")
    model, weight, requester = _hash32(pin.get("model_spec_hash")), _hash32(pin.get("weight_hash")), _address(pin.get("requester"))
    if model is None or weight is None or requester is None:
        o.fail("the design pins no model spec hash, weight hash and requester")
        return o.done_level()
    # The cloud's record of who registered the design and when: the chain's receipts are held to it.
    registered: int | None = None
    if c.ledger is None:
        o.unknown("the cloud's record of the registration was not read: the order of registration and settlement is not shown")
    else:
        st, h = c.ledger.hypothesis(_st(ix(c.r, "claim", "hypothesis_id")))
        if st == FOUND:
            if not h["proposer"] or h["proposer"] != _st(pin.get("registrant")):
                o.fail("the registrant the design names is not the principal the cloud stamped on the hypothesis")
            registered = _ns(h["registered_at"])
            if registered is None:
                o.unknown("the cloud's registration time is not RFC 3339")
        elif st == MISSING:
            o.fail("the cloud holds no such hypothesis")
        else:
            o.unknown("the cloud's record of the registration was not read: the order of registration and settlement is not shown")
    created = _ns(_st(c.r.get("created_at")))
    if created is None:
        o.fail("the receipt's creation time is not RFC 3339")
    settled: set[bytes] = set()
    st, w = c.chain.weight_hash(model)
    if st == FOUND and w == weight:
        pass
    elif st == FOUND:
        o.fail("the model registry's weight hash is not the registered one")
    elif st == MISSING:
        o.fail("the model registry holds no such model")
    else:
        o.unknown("the model registry could not be read")
    for p, d in zip(plan, derived):
        arm, item, repeat = key(p)
        who = f"{arm} item {item} repeat {repeat}"
        sample = sample_of(p)
        if sample is None:
            continue
        if _num(ix(sample, "calls", "n")) != 1:
            o.fail(f"{who}: the sample made {_num(ix(sample, 'calls', 'n'))} model calls and the plan binds one request to it")
        prompt = unhex(d)
        expected = unhex(output_hash(_st(sample.get("completion_sha256")), _st(ix(sample, "run", "output_ids_sha256"))))
        if prompt is None or expected is None:
            o.fail(f"{who}: the sample holds no engine run record and no completion digest, or its arm registers no request digest: its prompt and output hashes cannot be derived")
            continue
        st, rows = c.chain.receipts(prompt)
        if st == UNREACHABLE:
            o.unknown(f"{who}: the chain could not be read")
            continue
        if st != FOUND or not rows:
            o.unknown(f"{who}: the chain holds no receipt")
            continue
        if len(rows) > 1:
            o.fail(f"{who}: {len(rows)} receipts for one planned request, the extra ones are attempts")
            continue
        ex = rows[0]
        r = ex["receipt"]
        if isinstance(r, dict) and (rh := chain_.receipt_hash(r)) is not None:
            settled.add(rh)
        if _hash32(ix(r, "promptHash")) != prompt:
            o.fail(f"{who}: the receipt is for another prompt")
        if _hash32(ix(r, "modelSpecHash")) != model:
            o.fail(f"{who}: the receipt is for another model than the registered one")
        if _address(ix(r, "requester")) != requester:
            o.fail(f"{who}: the receipt was requested by another account than the registrant's")
        status = ix(r, "status")
        said_pass = sample.get("outcome") == "pass"
        if type(status) is int and status == chain_.COMPLETED:
            # The chain settled one output; it must be the one the sample's completion and the engine's run give.
            if _hash32(ix(r, "canonicalOutputHash")) != expected:
                o.fail(f"{who}: the chain settled another output than the sample's completion")
            if sample.get("outcome") == "infra_error":
                o.fail(f"{who}: the chain settled an answer to a call the harness says failed")
        elif type(status) is int and status == chain_.FAILED:
            if said_pass:
                o.fail(f"{who}: the chain failed this task and the sample says it passed")
        else:
            o.unknown(f"{who}: the task did not settle")
        h = chain_.receipt_hash(r) if isinstance(r, dict) else None
        if h is None or not chain_.proof_holds(h, ex["proof"], ex["root"]):
            o.fail(f"{who}: the receipt's proof does not hold under its root")
        st, ok = c.chain.root_committed(ex["root"])
        if st == UNREACHABLE:
            o.unknown(f"{who}: the chain's roots could not be read")
        elif not (st == FOUND and ok):
            o.fail(f"{who}: the chain never committed the root the proof is under")
        height = _num(ix(r, "settledAtHeight"))
        st, ok = c.chain.attested_at(height)
        if st == FOUND and ok is True:
            pass
        elif st == FOUND:
            o.fail(f"{who}: the hardware attestation was not valid when the task settled")
        else:
            o.unknown(f"{who}: the hardware attestation at the settle height is not shown")
        st, t = c.chain.block_time(height)
        if st == FOUND and registered is not None:
            at = _ns(t)
            if at is None:
                o.fail(f"{who}: the block time is not RFC 3339")
            elif at <= registered:
                o.fail(f"{who}: the chain settled it before the cloud registered the design")
            elif created is not None and at > created:
                o.fail(f"{who}: the chain settled it after the receipt says it was made")
        elif st != FOUND:
            o.unknown(f"{who}: the chain's time at the settle height is not shown")
    _attempts(o, c.chain, requester, model, settled, registered)
    return o.done_level()


def _attempts(o: Check, chain: Any, requester: bytes, model: bytes, settled: set[bytes], registered: int | None) -> None:
    """The requester's account holds no receipt for the registered model that the plan does not hold. One settled
    after the registration is an attempt: a retry under a perturbed prompt has another prompt hash and no plan entry,
    but it is on the account, at whatever time the receipt says it was made. One settled before it is a peek the chain
    cannot tie to other items: the run is not attested."""
    st, rows = chain.by_requester(requester)
    if st != FOUND:
        return o.unknown("the requester's receipts could not be listed: attempts beyond the plan are not ruled out")
    if registered is None:
        return
    extra = peeks = 0
    for ex in rows:
        r = ex["receipt"]
        rh = chain_.receipt_hash(r) if isinstance(r, dict) else None
        if _hash32(ix(r, "modelSpecHash")) != model or (rh is not None and rh in settled):
            continue
        tst, t = chain.block_time(_num(ix(r, "settledAtHeight")))
        if tst != FOUND:
            o.unknown("the chain's time of one of the requester's receipts is not shown")
            continue
        at = _ns(t)
        if at is None:
            o.fail("a block time of the requester's receipts is not RFC 3339")
        elif at > registered:
            extra += 1
        else:
            peeks += 1
    if extra > 0:
        o.fail(f"the requester's account settled {extra} receipts for the registered model after the registration that the plan does not hold: attempts hidden from it")
    if peeks > 0:
        o.unknown(f"the requester's account settled {peeks} receipts for the registered model before the registration: what they asked is not shown, so the account is not a dedicated one")


def _anchor(c: Ctx, grader: Any, o: Check) -> None:
    """The items and the grader of the run, against the benchmark at the registered commit."""
    repo, commit = _st(ix(c.r, "benchmark", "source", "repo")), _st(ix(c.r, "benchmark", "source", "commit"))
    if not commit:
        return o.unknown("the run names no benchmark commit: its items and its grader are anchored to nothing")
    st, b = c.regrade.benchmark(repo, commit)
    if st == FOUND:
        if list_sha256(b["items"]) != _st(ix(c.r, "benchmark", "items", "list_sha256")):
            o.fail(f"the item list the run names is not the one {repo} holds at {commit}")
        held = set(b["items"])
        strays = sorted({_st(s.get("item_id")) for s in c.samples if (_st(s.get("item_id")), _st(s.get("item_input_sha256"))) not in held})
        if strays:
            o.fail(f"{len(strays)} items the run measured are not items of {repo} at {commit}, or have another input: {', '.join(strays[:5])}")
        if b["grader_digest"] != _st(ix(grader, "digest")) or b["grader_kind"] != _st(ix(grader, "kind")):
            o.fail(f"the grader the run names is not the one {repo} holds at {commit}")
    elif st == MISSING:
        o.unknown(f"the benchmark registry holds no {repo} at {commit}")
    else:
        o.unknown("the benchmark registry could not be read")


def _regrade(c: Ctx) -> Check:
    """The benchmark and the verdict reproduced. The items and the grader a run names are held to the benchmark the
    registry holds at the commit the design registered; then a deterministic grader run again on the recorded item input
    and completion gives every sample's score and grader output. A judge, a rubric or a workspace cannot be run again and
    caps the run."""
    o = Check(REGRADE, "regrade")
    # The grader the design registered; a run with no design (a smoke run) names its own.
    registered = ix(c.design, "benchmark", "grader")
    grader = registered if isinstance(registered, dict) else ix(c.r, "benchmark", "grader")
    if c.regrade is None:
        return o.skip("no regrader: the benchmark was not read and the grader was not run again")
    _anchor(c, grader, o)
    if _st(ix(grader, "kind")) != "program":
        o.unknown(f"the grader is a {_st(ix(grader, 'kind'))}: its verdicts are not reproducible, so none is run again")
        return o.done_level()
    digest = _st(ix(grader, "digest"))
    side = c.side()
    for s in c.samples:
        if (side is not None and _st(s.get("split")) != side) or _st(s.get("outcome")) not in ("pass", "fail"):
            continue
        who = f"{_st(s.get('arm'))} item {_st(s.get('item_id'))} repeat {_num(s.get('repeat'))}"
        st, g = c.regrade.grade(digest, _st(s.get("item_input_sha256")), _st(s.get("completion_sha256")))
        if st == FOUND:
            score = s.get("score_micros")
            same = type(score) is int and score == g["score_micros"]
            if not same or g["out_sha256"] != _st(s.get("grader_out_sha256")) or (g["score_micros"] == 1_000_000) != (_st(s.get("outcome")) == "pass"):
                o.fail(f"{who}: the grader run again gave score {g['score_micros']} and another output than the sample records")
        elif st == MISSING:
            o.unknown(f"{who}: the regrader holds no run of this grader on this item and completion")
        else:
            o.unknown(f"{who}: the regrader could not be read")
    return o.done_level()


CHECKS = (_receipt, _engine, _registration, _completeness, _parity, _infra, _split, _selection, _touches, _statistics, _chain, _regrade)


def _source(origin: Origin | None) -> dict[str, str]:
    return {"kind": "none"} if origin is None else origin.to_json()


def _attestation(checks: list[Check], ledger: Any, chain: Any, regrade: Any) -> tuple[list[str], dict[str, Any]]:
    """Why this run is not backed from outside, and where each outside fact came from."""
    why: list[str] = []
    for cid in (CHAIN, REGRADE):
        k = next((k for k in checks if k.id == cid and k.state != "pass"), None)
        if k is not None:
            why += [f"{cid} {k.name}: {r}" for r in k.reasons]
    for name, reader in (("ledger", ledger), ("A-Chain", chain), ("grader rerun", regrade)):
        if reader is not None and not reader.origin.outside():
            why.append(f"the {name} was read from {reader.origin.at}, which the caller supplied: not an outside source")
    if ledger is None:
        why.append("the cloud's record of the registration was not read")
    return why, {"ledger": _source(ledger.origin if ledger is not None else None), "chain": _source(chain.origin if chain is not None else None), "regrade": _source(regrade.origin if regrade is not None else None)}


def _fold(checks: list[Check], ledger: Any, chain: Any, regrade: Any) -> dict[str, Any]:
    stats_ev = next((k.evidence for k in checks if k.id == STATS), None)
    stats = _obj(stats_ev)
    unattested, sources = _attestation(checks, ledger, chain, regrade)
    reasons = lambda cs: [f"{k.id} {k.name}: {r}" for k in cs for r in k.reasons]  # noqa: E731
    failed, unknown = [k for k in checks if k.state == "fail"], [k for k in checks if k.state == "unknown"]
    smoke = [x for x in _list(stats.get("smoke")) if isinstance(x, str)]
    if failed:
        verdict, codes, why = "INVALID", [k.id for k in failed], reasons(failed)
    elif unknown:
        verdict, codes, why = "INCONCLUSIVE", [k.id for k in unknown], reasons(unknown)
    elif smoke:
        verdict, codes, why = "SMOKE-ONLY", [STATS], smoke
    elif stats.get("significant") is not True:
        verdict, codes, why = "INCONCLUSIVE", [STATS], [x for x in _list(stats.get("not_significant")) if isinstance(x, str)] or ["the claim has no contrast to decide it"]
    else:
        verdict, codes, why = ("VERIFIED" if not unattested else "CONSISTENT"), [], []
    return {
        "verdict": verdict, "codes": codes, "reasons": why,
        "checks": [{"id": k.id, "name": k.name, "state": k.state, "evidence": k.evidence, "reasons": k.reasons} for k in checks],
        "stats": stats_ev, "scope": {"VERIFIED": VERIFIED, "CONSISTENT": CONSISTENT}.get(verdict, ""),
        "unattested": unattested if verdict == "CONSISTENT" else [], "sources": sources,
    }


def verify(receipt: dict[str, Any], ledger: Any = None, chain: Any = None, regrade: Any = None) -> dict[str, Any]:
    """The checks and the verdict, as ``hanzo eval verify --json`` prints them. A receipt nested deeper than 127 or
    holding a lone surrogate is refused (``ValueError``), as the CLI refuses a file it cannot parse."""
    why = _refuse(receipt)
    if why:
        raise ValueError(why)
    if not isinstance(receipt, dict):
        return _fold([_malformed(["$: expected object"])], ledger, chain, regrade)
    c = Ctx(receipt, ledger, chain, regrade)
    form = _form(c)
    checks = [_malformed(form)] if form else [fn(c) for fn in CHECKS]
    return _fold(checks, ledger, chain, regrade)
