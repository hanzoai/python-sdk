"""The language-neutral harness spec, vendored from hanzoai/gen ``spec/`` and pinned by hash.

``spec/`` here is a byte-for-byte copy of the directory of the same name in hanzoai/gen
at the commit named in ``spec/ORIGIN``. ``digest()`` is SHA-256 over the manifest of
every file but ``DIGEST`` and ``ORIGIN`` (``<sha256>  <path>\\n`` per file, sorted by path); the tests
pin the value below, so editing a fixture, or syncing a new copy, fails until the pin moves.
"""

from __future__ import annotations

import json
import hashlib
from typing import Any
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "spec"

PINNED_DIGEST = "a1dd9f0db699369fc26e3cacb018bca55277671db06e7776e999fed5c5ed9351"


def digest(root: Path = ROOT) -> str:
    lines = []
    files = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and p.name not in ("DIGEST", "ORIGIN")}
    for rel in sorted(files):
        lines.append(f"{hashlib.sha256(files[rel].read_bytes()).hexdigest()}  {rel}\n")
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def fixture(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))
