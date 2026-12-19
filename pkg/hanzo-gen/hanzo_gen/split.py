"""The selection / report split: what a loop may choose on, and what it may report.

Mirrors ``src/rsi/split.rs``; ``spec/fixtures/split.json`` is the contract. Anything
that picks, accepts, ranks or rolls back a candidate looks only at ``select``; every
number in a report comes from ``report``; the two share no id and no prompt.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Sequence

SELECT = "select"
REPORT = "report"


def assign(item_id: str, seed: int, report_per_mille: int) -> str:
    """``report`` for ``report_per_mille`` of a thousand buckets, ``select`` otherwise. The bucket is
    the first eight bytes (LE) of SHA-256 over seed (u64 LE), id byte length (u64 LE) and id, mod 1000."""
    raw = item_id.encode("utf-8")
    digest = hashlib.sha256(struct.pack("<QQ", seed, len(raw)) + raw).digest()
    bucket = int.from_bytes(digest[:8], "little") % 1000
    return REPORT if bucket < report_per_mille else SELECT


@dataclass(frozen=True)
class Entry:
    id: str
    family: str
    digest: str

    @classmethod
    def of(cls, item_id: str, family: str, prompt: str) -> "Entry":
        return cls(item_id, family, hashlib.sha256(prompt.encode("utf-8")).hexdigest())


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
