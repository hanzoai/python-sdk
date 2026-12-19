"""Check that the vendored spec is the spec of the hanzoai/gen commit it names.

``hanzo_gen/spec/ORIGIN`` is ``hanzoai/gen <commit>``. The ``spec/DIGEST`` published at that
commit must equal the digest of the files vendored here, and the pin in ``hanzo_gen/spec.py``
must equal both. CI runs ``python pkg/hanzo-gen/check_origin.py``; it needs the network.
"""

from __future__ import annotations

import re
import sys
import urllib.request
from typing import Callable

from hanzo_gen import spec

_ORIGIN = re.compile(r"hanzoai/gen ([0-9a-f]{40})\n?")
_DIGEST = re.compile(r"[0-9a-f]{64}")


def commit(origin: str) -> str:
    """The gen commit ``ORIGIN`` names; anything but ``hanzoai/gen <40 hex>`` is refused."""
    m = _ORIGIN.fullmatch(origin)
    if m is None:
        raise ValueError(f"spec/ORIGIN must read `hanzoai/gen <40-hex commit>`, got {origin!r}")
    return m.group(1)


def url(sha: str) -> str:
    return f"https://raw.githubusercontent.com/hanzoai/gen/{sha}/spec/DIGEST"


def fetch(address: str) -> str:
    if not address.startswith("https://"):
        raise ValueError(f"refusing to fetch {address}: not https")
    with urllib.request.urlopen(address, timeout=30) as response:  # noqa: S310 - https only, checked above
        return response.read().decode("utf-8")


def check(origin: str, vendored: str, pinned: str, get: Callable[[str], str] = fetch) -> str:
    """Return the gen commit when the vendored digest, the pin and gen's published digest agree."""
    sha = commit(origin)
    if vendored != pinned:
        raise ValueError(f"the vendored spec digests to {vendored}, the pin in hanzo_gen/spec.py is {pinned}")
    published = get(url(sha)).strip()
    if _DIGEST.fullmatch(published) is None:
        raise ValueError(f"gen {sha} published {published!r} as spec/DIGEST, not a SHA-256")
    if published != vendored:
        raise ValueError(f"the vendored spec digests to {vendored}; gen {sha} publishes {published}")
    return sha


def main() -> int:
    origin = (spec.ROOT / "ORIGIN").read_text(encoding="utf-8")
    try:
        sha = check(origin, spec.digest(), spec.PINNED_DIGEST)
    except (ValueError, OSError) as e:
        print(f"FAIL {e}", file=sys.stderr)
        return 1
    print(f"ok: the vendored spec is hanzoai/gen {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
