"""base — Base subsystem health and per-org Base status.

    GET /v1/base/health       get_base_health      public liveness probe
    GET /v1/base/bases        get_base_bases       list caller's org Bases
    GET /v1/base/bases/{org}  get_base_bases_by_org  inspect one org's Base

``/v1/base/health`` requires no credential. Listing and inspecting org Bases
require IAM credentials (``HANZO_CLIENT_ID`` and ``HANZO_CLIENT_SECRET``).

    python -m examples.base
"""

from __future__ import annotations

import os

from hanzoai.cloud import BaseApi
from examples.client import BASE_URL, run, client, public


def main() -> None:
    with public() as pub_api:
        health = BaseApi(pub_api).get_base_health()
    print(f"{BASE_URL} base health: {health.service or 'base'} = {health.status or 'unknown'}")

    if not (os.environ.get("HANZO_CLIENT_ID") and os.environ.get("HANZO_CLIENT_SECRET")):
        print("skipping org Base listing (set HANZO_CLIENT_ID and HANZO_CLIENT_SECRET to query /v1/base/bases)")
        return

    with client() as auth_api:
        base_api = BaseApi(auth_api)
        bases = base_api.get_base_bases() or []
        print(f"{len(bases)} accessible Base(s)")
        for view in bases:
            print(f"  {view.org} · exists={view.exists} · bytes={view.bytes or 0}")
        if bases and bases[0].org:
            detail = base_api.get_base_bases_by_org(bases[0].org)
            print(f"detail {detail.org}: exists={detail.exists} · bytes={detail.bytes or 0}")


if __name__ == "__main__":
    run(main)
