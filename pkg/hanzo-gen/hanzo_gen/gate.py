"""The improvement loop's gate: whether a candidate's runs let it go up for qualification.

Mirrors ``decide`` in ``src/autopilot/gate.rs``; ``spec/fixtures/gate.json`` is the contract. Each run is
``{"reference", "receipt", "report"}``: a run receipt and ``hanzo eval verify --json``'s report on it.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

PROMOTABLE = ("CONSISTENT", "VERIFIED")

Run = Mapping[str, Any]


def _get(v: Any, *path: str) -> Any:
    for k in path:
        v = v.get(k) if isinstance(v, Mapping) else None
    return v


def _s(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _rows(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _arm_config(receipt: Any, role: str) -> Any:
    for a in _rows(_get(receipt, "claim", "design", "arms")):
        if _s(_get(a, "role")) == role:
            return ("found", _get(a, "config"))
    return None


def _items(receipt: Any) -> set[str]:
    out: set[str] = set()
    for x in _rows(_get(receipt, "samples")):
        out.update(v for v in (_s(_get(x, "item_id")), _s(_get(x, "item_input_sha256"))) if v)
    return out


def _sealed(run: Run) -> bool:
    return _get(run["receipt"], "benchmark", "dataset", "sealed") is True


def decide(primary: Run, guards: Sequence[Run]) -> list[str]:
    """Why the runs do not let the candidate go up, or nothing."""
    why: list[str] = []

    def name(j: Run) -> str:
        return f"{j['reference']} ({_s(_get(j['receipt'], 'benchmark', 'id'))})"

    verdict = _s(_get(primary["report"], "verdict"))
    if verdict not in PROMOTABLE:
        reasons = _rows(_get(primary["report"], "reasons"))
        first = f": {_s(reasons[0])}" if reasons else ""
        why.append(f"primary {name(primary)} is {verdict}{first}")
    for c in _rows(_get(primary["report"], "stats", "contrasts")):
        d = _int(_get(c, "delta_ppt_milli"))
        if d is None or d <= 0:
            why.append(f"primary {name(primary)}: {_s(_get(c, 'treatment'))} does not beat {_s(_get(c, 'control'))}")
    if not guards:
        why.append("no guard run: the held-out set and the other benchmarks were not measured")
    if not any(_sealed(g) for g in guards):
        why.append("no guard is a sealed held-out set")
    primary_items = _items(primary["receipt"])
    for g in guards:
        for c in _rows(_get(g["report"], "checks")):
            if _s(_get(c, "state")) not in ("pass", "skip"):
                cid = _get(c, "id")
                cid_text = "null" if cid is None else str(cid)
                why.append(f"guard {name(g)}: check {cid_text} {_s(_get(c, 'name'))} is {_s(_get(c, 'state'))}")
        for m in _rows(_get(g["report"], "stats", "smoke")):
            why.append(f"guard {name(g)}: {_s(m)}")
        contrasts = _rows(_get(g["receipt"], "claim", "design", "contrasts"))
        for c in _rows(_get(g["report"], "stats", "contrasts")):
            reg = next(
                (d for d in contrasts if _get(d, "treatment") == _get(c, "treatment") and _get(d, "control") == _get(c, "control")),
                None,
            )
            if reg is None or _s(_get(reg, "direction")) != "two_sided":
                why.append(f"guard {name(g)}: {_s(_get(c, 'treatment'))} vs {_s(_get(c, 'control'))} is not a registered two_sided contrast")
                continue
            margin = (_int(_get(reg, "min_effect_ppt")) or 0) * 1000
            lo = _int(_get(c, "lo_ppt_milli"))
            if lo is None or lo < -margin:
                shown = "unknown" if lo is None else str((-lo) // 1000)
                why.append(
                    f"guard {name(g)}: {_s(_get(c, 'treatment'))} may regress by {shown} pp against {_s(_get(c, 'control'))}, beyond the registered {margin // 1000} pp"
                )
        if _sealed(g) and _items(g["receipt"]) & primary_items:
            why.append(f"held-out {name(g)} shares items with the primary run")
    runs, benches = set(), set()
    p_model = _get(primary["receipt"], "engine", "base_model_sha256")
    for j in [primary, *guards]:
        run_id, bench = _s(_get(j["receipt"], "run_id")), _s(_get(j["receipt"], "benchmark", "id"))
        if run_id in runs or bench in benches:
            why.append(f"{name(j)} repeats a run or a benchmark already given")
        runs.add(run_id)
        benches.add(bench)
        model = _get(j["receipt"], "engine", "base_model_sha256")
        if model is None or model != p_model:
            why.append(f"{name(j)} does not measure the primary run's model")
        for role in ("control", "treatment"):
            mine = _arm_config(j["receipt"], role)
            if mine is None or mine != _arm_config(primary["receipt"], role):
                why.append(f"{name(j)} does not measure the primary run's {role} arm")
    return why
