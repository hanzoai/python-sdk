"""``hanzo eval verify``: the eleven ordered checks of a run receipt; mirrors ``src/receipt/verify/``.

Each check answers pass, fail, unknown or skip; unknown never passes. Verdict: any fail is INVALID,
any unknown INCONCLUSIVE, a smoke reason SMOKE-ONLY, an insignificant contrast INCONCLUSIVE, else
VERIFIED@L1, or VERIFIED@L2 when the A-Chain backs every planned request. The verifier never reads
``stats`` except to compare it with what it recomputes.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from typing import Any

from . import chain as chain_, power, spec
from .receipt import MAX_INFRA_PER_MILLE
from .run_receipt import canon_sha256, float_at, genesis, list_sha256, receipt_hash, sample_link, sha256
from .stats import MIN_DISCORDANT_PAIRS, MIN_PAIRED_ITEMS, paired_mcnemar, wilson_ci_95

FOUND, MISSING, UNREACHABLE = "found", "missing", "unreachable"
HEX64 = re.compile(r"[0-9a-f]{64}")
STATS, CHAIN = 10, 11
MIN_LINEAGES = 5


class Snapshot:
    """A ledger read once. A section absent was unreachable; a key absent from a section is not in the ledger."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.d = data

    def _get(self, section: str, key: str) -> tuple[str, Any]:
        s = self.d.get(section)
        if s is None:
            return UNREACHABLE, None
        return (FOUND, s[key]) if key in s else (MISSING, None)

    def hypothesis(self, hid: str) -> tuple[str, Any]:
        return self._get("hypotheses", hid)

    def reports(self, benchmark: str) -> tuple[str, Any]:
        st, v = self._get("reports", benchmark)
        return (FOUND, []) if st == MISSING else (st, v)

    def receipt(self, sha: str) -> tuple[str, Any]:
        return self._get("receipts", sha)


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


def _ns(s: Any) -> int | None:
    try:
        t = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        return None
    d = t - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
    return (d.days * 86400 + d.seconds) * 1_000_000_000 + d.microseconds * 1000


def _under(path: str, ptr: str) -> bool:
    return ptr == path or ptr.startswith(path + "/")


def _leaf_diffs(a: Any, b: Any, at: str, out: list[str]) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            _leaf_diffs(a.get(k), b.get(k), f"{at}/{k.replace('~', '~0').replace('/', '~1')}", out)
    elif a != b:
        out.append(at)


def _ppm(x: float) -> int:
    return int(_round(x * 1e6))


def _round(x: float) -> float:
    return float(int(x + 0.5)) if x >= 0 else -float(int(-x + 0.5))


def _near(a: int, b: Any) -> bool:
    return isinstance(b, int) and abs(a - b) <= 1


class Ctx:
    def __init__(self, r: dict[str, Any], ledger: Any, chain: Any) -> None:
        self.r, self.ledger, self.chain = r, ledger, chain
        self.design = r["claim"]["design"] if isinstance(r.get("claim"), dict) else {}
        self.role = (r.get("claim") or {}).get("role", "")
        self.samples: list[dict[str, Any]] = r.get("samples") or []

    def arms(self) -> list[dict[str, Any]]:
        return self.r.get("arms") or []

    def arm(self, i: str) -> dict[str, Any] | None:
        return next((a for a in self.arms() if a["id"] == i), None)

    def side(self) -> str | None:
        return {"report": "report", "select": "select"}.get(self.role)

    def arm_samples(self, arm: str) -> list[dict[str, Any]]:
        side = self.side()
        return [s for s in self.samples if s["arm"] == arm and (side is None or s["split"] == side)]

    def items(self, arm: str) -> dict[str, tuple[str, bool]]:
        by: dict[str, list[dict[str, Any]]] = {}
        for s in self.arm_samples(arm):
            by.setdefault(s["item_id"], []).append(s)
        out = {}
        for i, rows in sorted(by.items()):
            infra = any(s["outcome"] == "infra_error" for s in rows)
            passes = sum(1 for s in rows if s["outcome"] == "pass")
            busy = any((s.get("host_contention") or {}).get("invalidated") is True for s in rows)
            out[i] = ("infra" if infra else "pass" if passes * 2 > len(rows) else "fail", busy)
        return out

    def contrasts(self) -> list[dict[str, Any]]:
        return self.design.get("contrasts") or []

    def arm_list(self, arm: str) -> tuple[str, int]:
        seen: dict[str, str] = {}
        for s in self.arm_samples(arm):
            seen.setdefault(s["item_id"], s["item_input_sha256"])
        return list_sha256(list(seen.items())), len(seen)

    def registered_list(self) -> tuple[str, int]:
        d = (self.design.get("items") or {}).get(self.side() or "report") or {}
        if isinstance(d.get("list_sha256"), str):
            return d["list_sha256"], d.get("n", 0)
        it = self.r["benchmark"]["items"]
        return it["list_sha256"], it["n"]



def _digests(o: Check, v: Any, at: str) -> None:
    if isinstance(v, dict):
        for k, x in v.items():
            if (k.endswith("_sha256") or k.endswith("_hash")) and isinstance(x, str) and not (HEX64.fullmatch(x) and set(x) != {"0"}):
                o.fail(f"{at}.{k}: not 64 lowercase hex")
            _digests(o, x, f"{at}.{k}")
    elif isinstance(v, list):
        for i, x in enumerate(v):
            _digests(o, x, f"{at}[{i}]")


def _chain_of_samples(c: Ctx, o: Check) -> None:
    ch = c.r["chain"]
    gen = genesis(c.r["claim"]["design_hash"], c.r["engine"].get("base_model_sha256"), c.r["harness"]["binary_sha256"])
    if gen is None:
        o.fail("the genesis cannot be computed: a digest is not 64 hex")
        return
    if gen != ch.get("genesis_sha256"):
        o.fail("chain.genesis_sha256 is not the hash of the design, the checkpoint and the binary")
    prev = gen
    for i, s in enumerate(c.samples):
        if s.get("prev_sha256") != prev or sample_link(prev, s) != s.get("sample_sha256"):
            o.fail(f"the sample chain breaks at sample {i}: it was edited, dropped or reordered")
            return
        prev = s["sample_sha256"]
    if prev != ch.get("samples_head_sha256"):
        o.fail("chain.samples_head_sha256 is not the last sample's hash")


def _receipt(c: Ctx) -> Check:
    o = Check(1, "receipt")
    for e in spec.check(c.r, spec.schema("run-receipt")):
        o.fail(e)
    _digests(o, c.r, "$")
    if (at := float_at(c.r)) is not None:
        o.fail(f"{at}: a float in a hashed object")
    chain = c.r.get("chain") if isinstance(c.r.get("chain"), dict) else {}
    if receipt_hash(c.r) != chain.get("receipt_sha256"):
        o.fail("chain.receipt_sha256 is not the hash of the receipt")
    if canon_sha256((c.r.get("claim") or {}).get("design")) != (c.r.get("claim") or {}).get("design_hash"):
        o.fail("claim.design_hash is not the hash of claim.design")
    for a in c.arms():
        if canon_sha256(a.get("config")) != a.get("config_hash"):
            o.fail(f"arm {a.get('id')}: config_hash is not the hash of its config")
    _chain_of_samples(c, o)
    claimed: set[str] = set()
    for s in c.samples:
        ids = s["calls"]["request_ids"]
        if len(ids) != s["calls"]["n"]:
            o.fail(f"sample {s['seq']}: it counts {s['calls']['n']} calls and names {len(ids)} request ids")
        dup = False
        for i in ids:
            dup |= i in claimed
            claimed.add(i)
        if dup:
            o.fail(f"sample {s['seq']}: a request id is claimed by two samples")
    if c.r["benchmark"]["dataset"]["sealed"] is True and any(s.get("trainable") is not False for s in c.samples):
        o.fail("a sample of a sealed set is trainable")
    if c.role == "report":
        g, src = c.r["benchmark"]["grader"], c.r["benchmark"]["source"]
        if not g.get("id") or g.get("digest") is None:
            o.fail("a report run names no grader and no grader digest")
        if src.get("commit") is None or src.get("dirty") is not False:
            o.fail("a report run names no clean benchmark commit")
    return o.done()


def _engine_block(o: Check, e: dict[str, Any]) -> bool:
    probes = e.get("probes") or []
    if e.get("verified") is not True:
        o.fail("engine: the engine was not verified against a checkpoint")
    if e.get("url_class") == "gateway":
        o.fail(f"engine: `{e.get('model_id')}` was reached through a gateway, which routes an alias to whatever model it chooses; the engine's own port is the only measured one")
    elif e.get("url_class") == "mock":
        o.fail("engine: the answers came from a mock; no model was measured")
    elif e.get("url_class") not in ("loopback", "lan"):
        o.fail(f"engine: url class `{e.get('url_class')}` is not the engine's own port")
    if any(p["model_id"] != e.get("model_id") for p in probes):
        o.fail(f"engine: model id `{e.get('model_id')}` is not the id its probes report: an alias")
    seen = {(p["model_id"], p["base_model_sha256"], p["tokenizer_sha256"], p["engine_build"]) for p in probes}
    if len(seen) > 1:
        o.fail("engine: the probes disagree: the engine drifted during the run")
    for _, base, tok, build in list(seen)[:1]:
        if (base, tok, build) != (e.get("base_model_sha256"), e.get("tokenizer_sha256"), e.get("engine_build")):
            o.fail("engine: the engine block is not what its probes report")
    return len(probes) >= 2


def _engine(c: Ctx) -> Check:
    o = Check(2, "engine identity")
    e = c.r["engine"]
    enough = _engine_block(o, e)
    probe = (e.get("probes") or [{}])[0]
    for s in c.samples:
        if s["checkpoint_sha256"] != e.get("base_model_sha256") or s["engine_build"] != probe.get("engine_build"):
            o.fail(f"sample {s['seq']}: checkpoint or build is not the engine's")
            break
    pin = c.design.get("engine")
    if isinstance(pin, dict) and (pin.get("base_model_sha256") != e.get("base_model_sha256") or pin.get("model_id") != e.get("model_id")):
        o.fail("the engine is not the one the design pinned")
    if not enough:
        o.unknown("fewer than 2 identity probes: the engine was not checked at the start and the end")
    return o.done()


def _registration(c: Ctx) -> Check:
    o = Check(3, "pre-registration")
    if c.role != "report":
        return o.skip("only a report run is registered first")
    hid = c.r["claim"].get("hypothesis_id") or ""
    if not hid:
        o.fail("a report run names no hypothesis")
        return o.done()
    d = c.design
    if {(a["id"], a["role"]) for a in d.get("arms") or []} != {(a["id"], a["role"]) for a in c.arms()}:
        o.fail("the arms of the run are not the arms of the design")
    for a in d.get("arms") or []:
        arm = c.arm(a["id"])
        if arm is not None and arm["config"] != a.get("config"):
            o.fail(f"arm {a['id']}: its config is not the registered one")
    rep = c.r["benchmark"]["split"]["report"]
    if rep["list_sha256"] != d["items"]["report"]["list_sha256"] or rep["n"] != d["items"]["report"]["n"]:
        o.fail("the report list is not the registered one")
    repeats = max((s["repeat"] + 1 for s in c.samples), default=0)
    if repeats != d.get("repeats"):
        o.fail(f"{repeats} repeats were run, {d.get('repeats')} registered")
    if (d.get("repeats") or 0) % 2 == 0:
        o.fail("an even number of repeats has no majority")
    if c.ledger is None:
        o.unknown("no ledger: the order of registration and the start of the run is not known")
        return o.done()
    st, h = c.ledger.hypothesis(hid)
    if st == FOUND:
        if h.get("design_hash") != c.r["claim"]["design_hash"]:
            o.fail("the ledger's hypothesis hashes another design")
        reg, start = _ns(h.get("registered_at")), _ns(c.r.get("started_at"))
        if reg is None or start is None:
            o.fail("a time of the order is not RFC 3339")
        elif reg >= start:
            o.fail("the hypothesis was not registered before the run started")
    elif st == MISSING:
        o.fail("the ledger has no such hypothesis")
    else:
        o.unknown("the ledger could not be reached")
    return o.done()


def _completeness(c: Ctx) -> Check:
    o = Check(4, "completeness")
    want_hash, want_n = c.registered_list()
    repeats = c.design["repeats"] if isinstance(c.design.get("repeats"), int) else max((s["repeat"] + 1 for s in c.samples), default=1)
    for a in c.arms():
        i = a["id"]
        count: dict[tuple[str, int], int] = {}
        for s in c.arm_samples(i):
            k = (s["item_id"], s["repeat"])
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
            o.fail(f"arm {i}: its {n} items are not the registered list of {want_n}")
    return o.done()


def _ratio_ok(t: int, k: int) -> bool:
    return t * 5 >= k * 4 and t * 4 <= k * 5


def _parity(c: Ctx) -> Check:
    o = Check(5, "arm parity")
    e = c.r["engine"]
    weights_treated = any(_under(p, "/config/weights") for d in c.design.get("arms") or [] for p in d.get("treatment_paths") or [])
    for a in c.arms():
        w = (a["config"].get("weights") or {}).get("checkpoint_sha256")
        if isinstance(w, str) and w != e.get("base_model_sha256") and not weights_treated:
            o.fail(f"arm {a['id']}: a different checkpoint than the engine's, and weights are not a declared treatment")
    for ct in c.contrasts():
        t, k = ct["treatment"], ct["control"]
        ta, ka = c.arm(t), c.arm(k)
        if ta is None or ka is None:
            o.fail(f"contrast {t} vs {k} names an arm the run does not have")
            continue
        if c.arm_list(t) != c.arm_list(k):
            o.fail(f"{t} and {k} were not run on the same items")
        d = next((d for d in c.design.get("arms") or [] if d["id"] == t), None)
        paths = list(d.get("treatment_paths") or []) if d else []
        diffs: list[str] = []
        _leaf_diffs({"config": ta["config"]}, {"config": ka["config"]}, "", diffs)
        stray = [x for x in diffs if not any(_under(p, x) for p in paths)]
        if stray:
            o.fail(f"{t} differs from {k} outside the declared treatment: {', '.join(stray)}")
        passes = lambda a: a["config"].get("passes") if isinstance(a["config"].get("passes"), int) and a["config"]["passes"] >= 0 else 1  # noqa: E731
        if passes(ta) != passes(ka) and c.design.get("compute_matched") is not True:
            o.fail(f"{t} makes {passes(ta)} model calls per item and {k} makes {passes(ka)}, and the design has no equal-compute control")

        def rate(arm: str) -> tuple[int, int]:
            rows = c.arm_samples(arm)
            return sum(1 for s in rows if s["limit_hit"] is not None), len(rows)

        (a1, n1), (a2, n2) = rate(t), rate(k)
        if n1 > 0 and n2 > 0 and 20 * abs(a1 * n2 - a2 * n1) > n1 * n2:
            o.fail(f"{t} and {k} hit a limit at rates more than 5 points apart")
        if c.design.get("compute_matched") is True:
            def total(arm: str) -> tuple[int, int]:
                rows = c.arm_samples(arm)
                return sum(s["tokens"]["in"] + s["tokens"]["out"] for s in rows), sum(s["calls"]["n"] for s in rows)

            (tt, tn), (kt, kn) = total(t), total(k)
            if not (_ratio_ok(tt, kt) and _ratio_ok(tn, kn)):
                o.fail(f"compute is not matched: {t} used {tt} tokens in {tn} calls, {k} {kt} in {kn}")
            o.evidence[f"{t}_vs_{k}"] = {"calls": [tn, kn], "tokens": [tt, kt]}
    return o.done()


def _infra(c: Ctx) -> Check:
    o = Check(6, "infra errors")
    empty = sha256(b"")
    for a in c.arms():
        i = a["id"]
        rows = c.arm_samples(i)
        infra = max(sum(1 for s in rows if s["outcome"] == "infra_error"), a["infra_reported"] if isinstance(a.get("infra_reported"), int) else 0)
        if infra * 1000 > len(rows) * MAX_INFRA_PER_MILLE:
            o.fail(f"arm {i}: {infra} of {len(rows)} samples are infra errors, more than 5%")
        busy = sum(1 for s in rows if (s.get("host_contention") or {}).get("invalidated") is True)
        if busy * 1000 > len(rows) * MAX_INFRA_PER_MILLE:
            o.fail(f"arm {i}: {busy} of {len(rows)} samples ran on a busy host")
        if any(not (s.get("host_contention") or {}).get("detail") for s in rows):
            o.unknown(f"arm {i}: a sample has no host measurement")
        for s in rows:
            if s["outcome"] == "fail" and (s["calls"]["n"] == 0 or s["completion_sha256"] == empty):
                o.fail(f"arm {i} item {s['item_id']}: a fail with no call or an empty answer is an infra error counted as a result")
            n, sc = s.get("native_score_micros"), s.get("score_micros")
            if n is not None and sc is not None and n != sc:
                o.fail(f"arm {i} item {s['item_id']}: the native score {n} is not the recorded score {sc}")
    for ct in c.contrasts():
        a, b = c.items(ct["treatment"]), c.items(ct["control"])
        pairs = sum(1 for k in a if k in b)
        dropped = sum(1 for k, v in a.items() if k in b and (v[0] == "infra" or b[k][0] == "infra"))
        if dropped * 1000 > pairs * MAX_INFRA_PER_MILLE:
            o.fail(f"contrast {ct['treatment']} vs {ct['control']}: {dropped} of {pairs} pairs lost to infra errors")
    return o.done()


def _rows(c: Ctx, split: str) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for s in c.samples:
        if s["split"] == split and s["item_id"] not in seen:
            f = s.get("family")
            seen[s["item_id"]] = {"id": s["item_id"], "family": f if isinstance(f, str) and f.strip() else None, "digest": s.get("norm_prompt_sha256")}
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


def _selection(c: Ctx) -> Check:
    o = Check(8, "selection")
    lineages = [a for a in c.arms() if isinstance(a.get("lineage"), dict)]
    rule = c.design.get("selection_rule") or ""
    if not lineages and not rule:
        return o.skip("no lineage and no selection rule")
    report_items = {s["item_input_sha256"] for s in c.samples if s["split"] == "report"}
    report_families = {s["family"] for s in c.samples if s["split"] == "report" and isinstance(s.get("family"), str)}
    for arm in lineages:
        lin, i = arm["lineage"], arm["id"]
        tried = lin.get("tried") or []
        gens = {t["generation"] for t in tried}
        mx = max(gens, default=0)
        if len(gens) != mx or lin.get("generation") not in gens or any(g not in gens for g in range(1, mx + 1)):
            o.unknown(f"arm {i}: the lineage does not list every generation it tried")
            continue
        final = next(t for t in tried if t["generation"] == lin["generation"])
        if final["config_hash"] != arm["config_hash"]:
            o.fail(f"arm {i}: the arm is not the generation its lineage names")
        pick: int | None = None
        if rule == "last_generation":
            pick = mx
        elif rule == "best_select_score":
            best = tried[0]
            for t in tried[1:]:
                lhs, rhs = t["select_passes"] * max(best["select_total"], 1), best["select_passes"] * max(t["select_total"], 1)
                if lhs > rhs or (lhs == rhs and t["generation"] < best["generation"]):
                    best = t
            pick = best["generation"]
        if pick is None:
            o.unknown(f"arm {i}: the design registers no selection rule this verifier reads")
        elif pick != lin["generation"]:
            o.fail(f"arm {i}: generation {lin['generation']} was reported, the rule `{rule}` picks generation {pick}")
        for law in lin.get("laws") or []:
            if any(f in report_families for f in law.get("source_families") or []):
                o.fail(f"arm {i}: a law was derived from a family that is on the report side")
        for t in tried:
            st, rec = c.ledger.receipt(t["select_receipt_sha256"]) if c.ledger is not None else (UNREACHABLE, None)
            if st != FOUND:
                o.unknown(f"arm {i}: generation {t['generation']}'s select receipt could not be read")
                continue
            rows = rec.get("samples") or []
            if rec["claim"]["role"] != "select" or any(s["split"] != "select" or s["item_input_sha256"] in report_items for s in rows):
                o.fail(f"arm {i}: generation {t['generation']}'s select receipt is not a select run, or read report items")
            if sum(1 for s in rows if s["outcome"] == "pass") != t["select_passes"] or len(rows) != t["select_total"]:
                o.fail(f"arm {i}: generation {t['generation']}'s select score is not its receipt's")
    o.evidence["rule"] = rule
    return o.done()


def _touches(c: Ctx) -> Check:
    o = Check(9, "touches and multiplicity")
    if c.role != "report":
        return o.skip("only a report run spends the report items")
    if c.ledger is None:
        o.unknown("no ledger: other looks at these items cannot be counted")
        return o.done()
    mine = {s["item_input_sha256"] for s in c.samples if s["split"] == "report"}
    st, others = c.ledger.reports(c.r["benchmark"]["id"])
    if st == FOUND:
        own = c.r["claim"]["design_hash"]
        prior = {t["design_hash"] for t in others if t["design_hash"] != own and sum(1 for i in t["items"] if i in mine) * 2 >= len(mine)}
        m = 1 + len(prior)
        declared = (c.design.get("multiplicity") or {}).get("declared_m", 1)
        o.evidence.update({"prior_designs": len(prior), "m": m, "declared_m": declared})
        if prior and declared < m:
            o.fail(f"{len(prior)} other designs read these report items and the design declares m = {declared}, not {m}")
    elif st == UNREACHABLE:
        o.unknown("the ledger's record of reports could not be read")
    return o.done()


def _measured(c: Ctx, arm: str) -> dict[str, bool]:
    return {k: v[0] == "pass" for k, v in c.items(arm).items() if v[0] != "infra" and not v[1]}


def sign_test_ppm(pos: int, n: int) -> int | None:
    """The exact two-sided sign test in parts per million; None above 100 lineages."""
    if n > 100:
        return None
    from math import comb

    tail = sum(comb(n, k) for k in range(max(pos, n - pos), n + 1))
    return min(tail * 2 * 1_000_000 // (1 << n), 1_000_000)


def _method(c: Ctx, o: Check, deltas: list[int], alpha_ppm: int, smoke: list[str], why_not: list[str]) -> bool | None:
    lineages = {a["lineage"].get("lineage_id") for a in c.arms() if isinstance(a.get("lineage"), dict) and isinstance(a["lineage"].get("lineage_id"), str)}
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


def _statistics(c: Ctx) -> Check:
    o = Check(STATS, "statistics")
    claimed = c.r.get("stats")
    arms_ev = []
    for a in c.arms():
        m = _measured(c, a["id"])
        passes = sum(m.values())
        w = wilson_ci_95(passes, len(m))
        row = {"arm": a["id"], "passes": passes, "total": len(m), "wilson_lo_ppm": _ppm(w["lower"]), "wilson_hi_ppm": _ppm(w["upper"])}
        if isinstance(claimed, dict):
            r = next((x for x in claimed.get("arms") or [] if x.get("arm") == a["id"]), None)
            if not (r and r.get("passes") == passes and r.get("total") == len(m) and _near(row["wilson_lo_ppm"], r.get("wilson_lo_ppm")) and _near(row["wilson_hi_ppm"], r.get("wilson_hi_ppm"))):
                o.fail(f"arm {a['id']}: the receipt's statistics are not what its samples give")
        arms_ev.append(row)
    design_m = max((c.design.get("multiplicity") or {}).get("declared_m", 1), 1)
    n_contrasts = max(len(c.contrasts()), 1)
    smoke: list[str] = []
    why_not: list[str] = []
    significant = True
    deltas: list[int] = []
    contrasts_ev = []
    for i, ct in enumerate(c.contrasts()):
        t, k = ct["treatment"], ct["control"]
        a, b = _measured(c, t), _measured(c, k)
        pairs = [(base, a[item]) for item, base in sorted(b.items()) if item in a]
        r = paired_mcnemar(pairs)
        alpha_adj = ct.get("alpha_ppm", 50_000) // (design_m * n_contrasts)
        p_ppb = int(_round(r["exact_p_value"] * 1e9))
        disc = r["baseline_only_b"] + r["candidate_only_c"]
        lo, hi, delta = int(_round(r["delta_pp_lower"] * 1000)), int(_round(r["delta_pp_upper"] * 1000)), int(_round(r["delta_pp"] * 1000))
        row = {"treatment": t, "control": k, "n": len(pairs), "n11": r["n11"], "b": r["baseline_only_b"], "c": r["candidate_only_c"], "n00": r["n00"], "p_ppb": p_ppb, "delta_ppt_milli": delta, "lo_ppt_milli": lo, "hi_ppt_milli": hi, "alpha_adj_ppm": alpha_adj}
        if isinstance(claimed, dict):
            x = next((x for x in claimed.get("contrasts") or [] if x.get("treatment") == t and x.get("control") == k), None)
            if not (x and x.get("n") == len(pairs) and x.get("n11") == r["n11"] and x.get("b") == r["baseline_only_b"] and x.get("c") == r["candidate_only_c"] and x.get("n00") == r["n00"] and _near(p_ppb, x.get("p_ppb")) and _near(delta, x.get("delta_ppt_milli")) and _near(lo, x.get("lo_ppt_milli")) and _near(hi, x.get("hi_ppt_milli"))):
                o.fail(f"contrast {t} vs {k}: the receipt's statistics are not what its samples give")
        if i == 0:
            if len(pairs) < MIN_PAIRED_ITEMS:
                smoke.append(f"{len(pairs)} paired items, fewer than {MIN_PAIRED_ITEMS}")
            pw = c.design.get("power")
            if isinstance(pw, dict):
                have = power.power_ppm(len(pairs), pw["delta_ppt"], pw["discordance_ppm"])
                if have < pw["target_ppm"]:
                    smoke.append(f"power {have} ppm at {len(pairs)} items is under the registered {pw['target_ppm']} ppm")
            else:
                smoke.append("the design registers no power")
        greater = ct.get("direction") != "two_sided"
        if p_ppb // 1000 > alpha_adj or (greater and r["delta_pp"] <= 0.0) or int(_round(r["delta_pp"])) < ct.get("min_effect_ppt", 0):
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
    if c.design.get("claim_class") == "method":
        alpha = (c.contrasts()[0].get("alpha_ppm", 50_000) if c.contrasts() else 50_000) // design_m
        verdict = _method(c, o, deltas, alpha, smoke, why_not)
        if verdict is not None:
            significant = verdict
    if not c.contrasts():
        limit = c.design.get("precision_ppt", 10) * 10_000
        for r in arms_ev:
            if (r["wilson_hi_ppm"] - r["wilson_lo_ppm"]) // 2 > limit:
                smoke.append(f"arm {r['arm']}: the interval is wider than the registered precision")
    if c.role != "report":
        smoke.append(f"the run is a `{c.role}` run")
    o.evidence.update({"arms": arms_ev, "contrasts": contrasts_ev, "smoke": smoke, "significant": significant, "not_significant": why_not})
    return o.done()


def _hash32(v: Any) -> bytes | None:
    return chain_._bytes(v, 32)


def _chain(c: Ctx) -> Check:
    o = Check(CHAIN, "chain receipts")
    plan, pin = c.design.get("requests") or [], c.design.get("chain")
    if not plan or not isinstance(pin, dict):
        return o.skip("the design plans no requests on the A-Chain")
    if c.chain is None:
        return o.skip("no A-Chain reader: its receipts were not read")
    planned = [(p["arm"], p["item"], p["repeat"]) for p in plan]
    side = c.side()
    ran = {(s["arm"], s["item_id"], s["repeat"]) for s in c.samples if side is None or s["split"] == side}
    if set(planned) != ran or len(set(planned)) != len(planned):
        o.fail("the planned requests are not the samples that ran, one to one")
    model, weight = _hash32(pin.get("model_spec_hash")), _hash32(pin.get("weight_hash"))
    if model is None or weight is None:
        o.fail("the design pins no model spec hash and weight hash")
        return o.done_level()
    st, w = c.chain.weight_hash(model)
    if st == FOUND and w != weight:
        o.fail("the model registry's weight hash is not the registered one")
    elif st == MISSING:
        o.fail("the model registry holds no such model")
    elif st == UNREACHABLE:
        o.unknown("the model registry could not be read")
    for p in plan:
        who = f"{p['arm']} item {p['item']} repeat {p['repeat']}"
        prompt = _hash32(p.get("prompt_hash"))
        if prompt is None:
            o.fail(f"{who}: the plan has no prompt hash")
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
        if _hash32(r.get("promptHash")) != prompt:
            o.fail(f"{who}: the receipt is for another prompt")
        if _hash32(r.get("modelSpecHash")) != model:
            o.fail(f"{who}: the receipt is for another model than the registered one")
        if r.get("status") != chain_.COMPLETED:
            o.unknown(f"{who}: the task did not settle to an output")
        h = chain_.receipt_hash(r)
        if h is None or not chain_.proof_holds(h, ex["proof"], ex["root"]):
            o.fail(f"{who}: the receipt's proof does not hold under its root")
        st, ok = c.chain.root_committed(ex["root"])
        if st == UNREACHABLE:
            o.unknown(f"{who}: the chain's roots could not be read")
        elif not (st == FOUND and ok):
            o.fail(f"{who}: the chain never committed the root the proof is under")
        st, ok = c.chain.attested_at(r["settledAtHeight"] if isinstance(r.get("settledAtHeight"), int) else 0)
        if st == FOUND and ok is False:
            o.fail(f"{who}: the hardware attestation was not valid when the task settled")
        elif not (st == FOUND and ok):
            o.unknown(f"{who}: the hardware attestation at the settle height is not shown")
    return o.done_level()


CHECKS = (_receipt, _engine, _registration, _completeness, _parity, _infra, _split, _selection, _touches, _statistics, _chain)

L1 = "L1 holds as far as the harness's own record goes: every hash recomputes, the engine named is the one probed, the run is the design registered before it started, and the statistics follow from the samples. Nothing but the harness vouches that the model calls were made."
L2 = "L2 holds against a cheating client or harness: every planned request has one A-Chain receipt for the registered model. It does not hold against an A-Chain that settles wrong answers."


def verify(receipt: dict[str, Any], ledger: Any = None, chain: Any = None) -> dict[str, Any]:
    """The checks and the verdict, as ``hanzo eval verify --json`` prints them."""
    c = Ctx(receipt, ledger, chain)
    checks = [fn(c) for fn in CHECKS]
    stats = next(k.evidence for k in checks if k.id == STATS)
    on_chain = next(k for k in checks if k.id == CHAIN)
    level = "L2" if on_chain.state == "pass" else "L1"
    failed, unknown = [k for k in checks if k.state == "fail"], [k for k in checks if k.state == "unknown"]
    reasons = lambda cs: [f"{k.id} {k.name}: {r}" for k in cs for r in k.reasons]  # noqa: E731
    if failed:
        verdict, codes, why = "INVALID", [k.id for k in failed], reasons(failed)
    elif unknown:
        verdict, codes, why = "INCONCLUSIVE", [k.id for k in unknown], reasons(unknown)
    elif stats.get("smoke"):
        verdict, codes, why = "SMOKE-ONLY", [STATS], list(stats["smoke"])
    elif stats.get("significant") is not True:
        verdict, codes, why = "INCONCLUSIVE", [STATS], list(stats.get("not_significant") or ["the claim has no contrast to decide it"])
    else:
        verdict, codes, why = f"VERIFIED@{level}", [], []
    held = verdict.startswith("VERIFIED")  # a level and what it holds against are stated for a verified run, and for no other
    return {
        "verdict": verdict, "level": level if held else "", "codes": codes, "reasons": why, "stats": stats,
        "scope": (L2 if level == "L2" else L1) if held else "",
        "l2": on_chain.reasons if held and level == "L1" else [],
        "checks": [{"id": k.id, "name": k.name, "state": k.state, "evidence": k.evidence, "reasons": k.reasons} for k in checks],
    }
