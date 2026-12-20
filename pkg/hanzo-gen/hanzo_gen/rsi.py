"""RecursiveSI v1: tracks, ablation arms, the isolation gate, and the report.

Mirrors ``src/rsi/{spec,runner}.rs``; ``spec/fixtures/rsi.json`` is the contract. Statistics read ``report`` outcomes only; ``select`` outcomes are in the receipt with
the rest but never counted, so nothing reported was chosen on.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import split as splits, stats

SPEC_VERSION = "RecursiveSI-v1"

TRACKS = ("RSI-Code", "RSI-Enterprise", "RSI-Science", "RSI-Agent", "RSI-Engine", "RSI-Transfer")
ARMS = stats.ARMS
ARM_MODIFIES_WEIGHTS = {"neural_edit", "unrestricted_combined"}
ARM_MODIFIES_HARNESS = {"rag", "persistent_memory", "harness_evolution", "unrestricted_combined"}

_TRACK_ALIASES = {t.lower(): t for t in TRACKS} | {t.lower()[4:]: t for t in TRACKS}
_ARM_ALIASES = {a: a for a in ARMS} | {"baseline": "frozen_baseline", "memory": "persistent_memory", "harness": "harness_evolution", "combined": "unrestricted_combined"}

_FORBIDDEN = ("docker", "runc", "orbstack", "colima", "podman", "containerd", "lima", "nerdctl", "none", "host", "unsafe")
_ALLOWED = ("hanzo-vm", "hanzo-vm-microvm", "hanzo-vm-firecracker")


def parse_track(raw: str) -> str:
    try:
        return _TRACK_ALIASES[raw.strip().lower()]
    except KeyError:
        raise ValueError(f"unknown RecursiveSI track '{raw.strip().lower()}' (expected one of: {', '.join(TRACKS)})") from None


def parse_arm(raw: str) -> str:
    try:
        return _ARM_ALIASES[raw.strip().lower()]
    except KeyError:
        raise ValueError(f"unknown RecursiveSI ablation arm '{raw.strip().lower()}' (expected one of: {', '.join(ARMS)})") from None


def validate_sandbox(runtime: str) -> None:
    """Fail closed: only native ``hanzo-vm`` isolation; docker, runc and every other runtime are refused."""
    rt = runtime.strip().lower()
    if not rt:
        raise ValueError("sandbox runtime must be non-empty (only native hanzo-vm is permitted)")
    if any(rt == bad or bad in rt for bad in _FORBIDDEN):
        raise ValueError(f"sandbox runtime '{runtime}' is FORBIDDEN by RecursiveSI v1 isolation policy")
    if rt not in _ALLOWED:
        raise ValueError(f"unsupported sandbox runtime '{runtime}' (fail-closed: must be one of {list(_ALLOWED)})")


MAX_INFRA_PER_MILLE = 50


def infra(o: Mapping[str, Any]) -> bool:
    """The model never answered (not: the host was busy)."""
    return o.get("infra_error") is not None


def scored(o: Mapping[str, Any]) -> bool:
    """The model answered and the host was quiet."""
    return not infra(o) and not o["host_contention"]["invalidated"]


def check_evidence(o: Mapping[str, Any]) -> None:
    """An outcome that claims a result must carry the model call behind it."""
    if not infra(o) and (o["model_calls"] == 0 or not o["request_ids"]):
        raise ValueError(f"outcome for item `{o['item_id']}` has no model call behind it; refusing to count it")


def validate_digest(what: str, sha: str) -> None:
    """The checkpoint or the harness: a real 64-hex SHA-256, never a placeholder or all zeros."""
    if len(sha) != 64 or any(c not in "0123456789abcdefABCDEF" for c in sha) or set(sha) == {"0"}:
        raise ValueError(f"{what} `{sha}` is not a real 64-hex SHA-256")


def validate_checkpoint(sha: str) -> None:
    validate_digest("checkpoint_sha256", sha)


def validate_harness(sha: str) -> None:
    validate_digest("harness_sha256", sha)


def analyze(tracks: Sequence[str], arms: Sequence[str], outcomes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Summaries, per-track and global attribution. Only scored ``report`` outcomes are counted; infra
    errors and contended items are counted apart and each, above 5% of the reported items, refuses the
    run. Two outcomes for one item are refused."""
    seen: set[tuple[str, str, str]] = set()
    for o in outcomes:
        check_evidence(o)
        key = (o["track"], o["arm"], o["item_id"])
        if key in seen:
            raise ValueError(f"item `{o['item_id']}` has more than one outcome for {o['track']} / {o['arm']}; refusing to pick one")
        seen.add(key)
    reported = [o for o in outcomes if o.get("split", splits.REPORT) == splits.REPORT]
    n_infra = sum(1 for o in reported if infra(o))
    n_contended = sum(1 for o in reported if not infra(o) and o["host_contention"]["invalidated"])
    if n_infra * 1000 > len(reported) * MAX_INFRA_PER_MILLE:
        raise ValueError(f"{n_infra} of {len(reported)} reported items never reached the model (infra errors, more than 5%)")
    if n_contended * 1000 > len(reported) * MAX_INFRA_PER_MILLE:
        raise ValueError(f"{n_contended} of {len(reported)} reported items ran on a contended or unmeasured host (more than 5%)")
    by: dict[tuple[str, str], dict[str, Mapping[str, Any]]] = {}
    infra_by: dict[tuple[str, str], int] = {}
    contended_by: dict[tuple[str, str], int] = {}
    for o in reported:
        cell = (o["track"], o["arm"])
        if scored(o):
            by.setdefault(cell, {})[o["item_id"]] = o
        elif infra(o):
            infra_by[cell] = infra_by.get(cell, 0) + 1
        else:
            contended_by[cell] = contended_by.get(cell, 0) + 1

    def spend(items: Sequence[Mapping[str, Any]]) -> tuple[float | None, float | None]:
        usd = [o["usd_cost_micros"] for o in items]
        kwh = [o["watt_hours_micros"] for o in items]
        return (None if None in usd else sum(usd) / 1e6, None if None in kwh else sum(kwh) / 1e9)

    summaries: list[dict[str, Any]] = []
    per_track: dict[str, Any] = {}
    totals: dict[str, tuple[int, int]] = {}
    unlabelled: set[str] = set()
    for track in tracks:
        base = by.get((track, "frozen_baseline"))
        base_usd, base_kwh = spend(list(base.values())) if base else (None, None)
        rates: dict[str, float] = {}
        for arm in arms:
            items = by.get((track, arm))
            if items is None:
                continue
            passes = sum(1 for o in items.values() if o["passed"])
            wilson = stats.wilson_ci_95(passes, len(items))
            comparison, refused = None, None
            if arm != "frozen_baseline":
                pairs = [(base[i]["passed"], o["passed"], bool(set(base[i]["request_ids"]) & set(o["request_ids"]))) for i, o in items.items() if base and i in base]
                try:
                    comparison = stats.compare(pairs)
                except stats.ComparisonRefused as e:
                    refused = e.code
            inconclusive = bool(comparison and comparison["inconclusive"])
            if arm == "frozen_baseline" or (comparison is not None and not inconclusive):
                rates[arm] = wilson["rate"]
                p, n = totals.get(arm, (0, 0))
                totals[arm] = (p + passes, n + len(items))
            else:
                unlabelled.add(arm)
            arm_usd, arm_kwh = spend(list(items.values()))
            summaries.append(
                {
                    "track": track,
                    "arm": arm,
                    "wilson_95": wilson,
                    "mcnemar_vs_baseline": comparison["mcnemar"] if comparison else None,
                    "comparison_refused": refused,
                    "inconclusive": inconclusive,
                    "infra_errors": infra_by.get((track, arm), 0),
                    "contended": contended_by.get((track, arm), 0),
                    "efficiency": stats.compute_efficiency(arm_usd, arm_kwh, base_usd, base_kwh, comparison["mcnemar"]["delta_pp"] if comparison and not inconclusive else None),
                }
            )
        attr = stats.attribution(rates)
        if attr is not None:
            per_track[track] = attr
    global_rates = {arm: p / n for arm, (p, n) in totals.items() if n and arm not in unlabelled}
    return {"summaries": summaries, "per_track_attribution": per_track, "global_attribution": stats.attribution(global_rates)}
