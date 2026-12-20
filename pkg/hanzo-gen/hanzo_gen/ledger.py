"""What a verifier may ask the ledger; mirrors ``src/receipt/ledger.rs``.

A lookup is found, missing from a ledger that answered, or unreachable; unreachable is ``unknown`` in the
verdict, never a pass and never a fail. Every snapshot says where it came from: only what the verifier
fetched itself over the network from the cloud's own record is outside the run. A file anyone can write
is not.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FOUND, MISSING, UNREACHABLE = "found", "missing", "unreachable"


@dataclass(frozen=True)
class Origin:
    """``network``: fetched over https from ``at``. ``local``: a file or an unsecured address the caller supplied."""

    kind: str
    at: str

    def outside(self) -> bool:
        return self.kind == "network"

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "at": self.at}


LOCAL = Origin("local", "")


def ix(v: Any, *path: str) -> Any:
    """``v[a][b]`` as a total read: a key of a non-object, or an absent one, is null."""
    for k in path:
        v = v.get(k) if isinstance(v, dict) else None
    return v


def strings(v: Any) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _hypothesis(h: Any) -> dict[str, Any]:
    return {
        "dataset_refs": strings(ix(h, "dataset_refs")),
        "registered_at": ix(h, "registered_at") if isinstance(ix(h, "registered_at"), str) else "",
        "proposer": ix(h, "proposer") if isinstance(ix(h, "proposer"), str) else "",
    }


class Snapshot:
    """A ledger read once and held. A section absent from the snapshot was not reachable; a key absent from a
    section is not in the ledger."""

    def __init__(self, data: Any, origin: Origin = LOCAL) -> None:
        self.d, self.origin = data, origin

    def _get(self, section: str, key: str) -> tuple[str, Any]:
        s = ix(self.d, section)
        if s is None:
            return UNREACHABLE, None
        return (FOUND, s[key]) if isinstance(s, dict) and key in s else (MISSING, None)

    def hypothesis(self, hid: str) -> tuple[str, Any]:
        st, h = self._get("hypotheses", hid)
        return (FOUND, _hypothesis(h)) if st == FOUND else (st, None)

    def hypotheses(self) -> tuple[str, Any]:
        """Every hypothesis the org holds, as ``(id, hypothesis)``: the registrations a run's looks are counted from."""
        all_ = ix(self.d, "hypotheses")
        if not isinstance(all_, dict):
            return UNREACHABLE, None
        return FOUND, [(hid, _hypothesis(h)) for hid, h in all_.items()]

    def receipt(self, sha: str) -> tuple[str, Any]:
        return self._get("receipts", sha)


class RegradeSnapshot:
    """What the registry holds of a benchmark and what running the pinned grader again gave, read once and held:
    ``{graders: {<grader digest>: {<item input sha256>: {<completion sha256>: {score_micros, out_sha256}}}},
    benchmarks: [{repo, commit, items: [{id, input_sha256}], grader: {digest, kind}}]}``. An absent section is
    unreachable, an absent key or no entry for the repo at the commit missing, two entries for it unreachable. Mirrors
    ``src/receipt/regrade.rs``."""

    def __init__(self, data: Any, origin: Origin = LOCAL) -> None:
        self.d, self.origin = data, origin

    def benchmark(self, repo: str, commit: str) -> tuple[str, Any]:
        """The benchmark ``repo`` holds at ``commit``: every item as ``(id, input_sha256)``, the grader's digest and kind."""
        all_ = ix(self.d, "benchmarks")
        if not isinstance(all_, list):
            return UNREACHABLE, None
        held = [b for b in all_ if ix(b, "repo") == repo and ix(b, "commit") == commit]
        if not held:
            return MISSING, None
        if len(held) > 1:
            return UNREACHABLE, None
        b = held[0]
        rows, digest, kind = ix(b, "items"), ix(b, "grader", "digest"), ix(b, "grader", "kind")
        if isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("input_sha256"), str) for r in rows) and isinstance(digest, str) and isinstance(kind, str):
            return FOUND, {"items": [(r["id"], r["input_sha256"]) for r in rows], "grader_digest": digest, "grader_kind": kind}
        return UNREACHABLE, None

    def grade(self, grader: str, item_input: str, completion: str) -> tuple[str, Any]:
        graders = ix(self.d, "graders")
        if graders is None:
            return UNREACHABLE, None
        g = ix(graders, grader, item_input, completion)
        if g is None:
            return MISSING, None
        score, out = ix(g, "score_micros"), ix(g, "out_sha256")
        if type(score) is int and score >= 0 and isinstance(out, str):
            return FOUND, {"score_micros": score, "out_sha256": out}
        return UNREACHABLE, None
