#!/usr/bin/env python3
"""Remove the withheld operations (scripts/withheld.txt) from the cloud's API document.

usage: withhold.py <document.{json,yaml}> <out.json>

The generator projects whatever document it is handed, so the write that must never exist in the
client is removed from the document, not from the client. A path left with no operation is
removed with it. An entry the document no longer carries is fine: the cloud may have removed it.
"""

from __future__ import annotations

import re
import json
import sys
from pathlib import Path

LIST = Path(__file__).with_name("withheld.txt")
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


def withheld(text: str | None = None) -> set[tuple[str, str]]:
    """(METHOD, path) for each entry of the list."""
    out: set[tuple[str, str]] = set()
    for line in (LIST.read_text(encoding="utf-8") if text is None else text).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        method, _, path = line.partition(" ")
        if method not in {m.upper() for m in METHODS} or not path.startswith("/v1/"):
            raise SystemExit(f"withheld.txt: `{line}` is not `METHOD /v1/path`")
        out.add((method, path.strip()))
    return out


def shape(path: str) -> str:
    """A path with its parameter names and trailing slash taken out: `/v1/a/{id}/b` and `/v1/a/{ref}/b` are one."""
    return re.sub(r"\{[^}]*\}", "{}", path).rstrip("/")


def prune(document: dict, entries: set[tuple[str, str]] | None = None) -> int:
    """Delete the withheld operations from `document` in place; how many it carried."""
    entries = withheld() if entries is None else entries
    held = {(method.lower(), shape(path)) for method, path in entries}
    paths = document.get("paths", {})
    removed = 0
    for path in list(paths):
        item = paths[path]
        gone = [m for m in item if (m, shape(path)) in held]
        for method in gone:
            del item[method]
            removed += 1
        if gone and not any(m in item for m in METHODS):
            del paths[path]
    return removed


def load(path: str) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        import yaml  # the generator driver brings PyYAML: `uv run --with pyyaml`

        return yaml.safe_load(text)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    document = load(argv[1])
    removed = prune(document)
    Path(argv[2]).write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
    print(f"withhold: {removed} of {len(withheld())} withheld operations were in the document", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
