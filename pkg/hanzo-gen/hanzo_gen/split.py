"""The selection / report split: what a loop may choose on, and what it may report.

Mirrors ``src/autopilot/split.rs``; ``spec/fixtures/split.json`` is the contract. Anything
that picks, accepts, ranks or rolls back a candidate looks only at ``select``; every
number in a report comes from ``report``; the two share no id, no family and no prompt, where a prompt
is compared as ``normalise`` reads it (case, spacing and every number folded away), exactly and by
word-trigram overlap, so a numeric twin or a light rewording is the same prompt.
"""

from __future__ import annotations

import struct
import hashlib
from typing import Sequence
from dataclasses import dataclass

SELECT = "select"
REPORT = "report"


def assign(item_id: str, seed: int, report_per_mille: int) -> str:
    """``report`` for ``report_per_mille`` of a thousand buckets, ``select`` otherwise. The bucket is
    the first eight bytes (LE) of SHA-256 over seed (u64 LE), id byte length (u64 LE) and id, mod 1000."""
    raw = item_id.encode("utf-8")
    digest = hashlib.sha256(struct.pack("<QQ", seed, len(raw)) + raw).digest()
    bucket = int.from_bytes(digest[:8], "little") % 1000
    return REPORT if bucket < report_per_mille else SELECT


def normalise(prompt: str) -> str:
    """ASCII upper case lowered, every maximal run of ASCII digits replaced by ``#``, whitespace collapsed to one space."""
    out: list[str] = []
    in_digits = False
    for c in prompt:
        if "0" <= c <= "9":
            if not in_digits:
                out.append("#")
            in_digits = True
        else:
            in_digits = False
            out.append(c.lower() if "A" <= c <= "Z" else c)
    return " ".join("".join(out).split())


def grams(normalised: str) -> frozenset[str]:
    """The word trigrams of a normalised prompt; a prompt of fewer than three words is its own one gram."""
    words = [w for w in normalised.split(" ") if w]
    if len(words) < 3:
        return frozenset({normalised})
    return frozenset(" ".join(words[i : i + 3]) for i in range(len(words) - 2))


@dataclass(frozen=True)
class Entry:
    id: str
    family: str
    digest: str
    grams: frozenset[str]

    @classmethod
    def of(cls, item_id: str, family: str, prompt: str) -> "Entry":
        normalised = normalise(prompt)
        return cls(item_id, family, hashlib.sha256(normalised.encode("utf-8")).hexdigest(), grams(normalised))

    def near(self, other: "Entry") -> bool:
        """At least 80% of the trigrams in common (Jaccard, compared in integers)."""
        inter = len(self.grams & other.grams)
        union = len(self.grams) + len(other.grams) - inter
        return union > 0 and inter * 10 >= union * 8


class Refused(ValueError):
    """A split whose report side is empty, that has an item with no family, or whose report side shares
    an id, a family or a prompt with the select side."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ensure_disjoint(select: Sequence[Entry], report: Sequence[Entry]) -> None:
    if not report:
        raise Refused("empty_report", "split refused: the report side is empty")
    for e in (*select, *report):
        if not e.family.strip():
            raise Refused("missing_family", f"split refused: item `{e.id}` names no family, so twins cannot be told apart")
    for r in report:
        if any(s.id == r.id for s in select):
            raise Refused("shared_id", f"split refused: item `{r.id}` is on both the select and the report side")
        if any(s.family == r.family for s in select):
            raise Refused("shared_family", f"split refused: item `{r.id}` is in a family that has items on the select side")
        if any(s.digest == r.digest for s in select):
            raise Refused("shared_digest", f"split refused: item `{r.id}` repeats a select-side prompt on the report side")
        if any(s.near(r) for s in select):
            raise Refused("shared_near_duplicate", f"split refused: item `{r.id}` is a near duplicate of a select-side prompt")
