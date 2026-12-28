"""Hatch build hook to bundle canonical `pkg/hanzoai/zap_v2.py` into standalone wheels/sdists."""

from __future__ import annotations

from typing import Any
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class ZapV2BundleHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        src = Path(self.root).resolve().parent / "hanzoai" / "zap_v2.py"
        if src.is_file():
            build_data.setdefault("force_include", {})[str(src)] = "hanzo_research/_zap_v2.py"
