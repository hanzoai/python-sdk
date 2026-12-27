"""Unit tests for ZAP-native defaults and schema tooling (Track 14)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from click.testing import CliRunner

from hanzo.commands.events import events_group
from hanzo.infra.vector import VectorConfig


def test_vector_config_defaults_off_grpc(monkeypatch):
    for key in ("QDRANT_HOST", "QDRANT_PORT", "QDRANT_GRPC_PORT", "QDRANT_PREFER_GRPC", "QDRANT_ZAP_URL"):
        monkeypatch.delenv(key, raising=False)

    cfg = VectorConfig()
    assert cfg.prefer_grpc is False
    assert cfg.grpc_port is None

    env_cfg = VectorConfig.from_env()
    assert env_cfg.prefer_grpc is False
    assert env_cfg.grpc_port is None


def test_vector_config_accepts_zap_url(monkeypatch):
    monkeypatch.setenv("QDRANT_ZAP_URL", "zap+pq://qdrant.hanzo.svc:6333")
    env_cfg = VectorConfig.from_env()
    assert env_cfg.zap_url == "zap+pq://qdrant.hanzo.svc:6333"
    assert env_cfg.prefer_grpc is False


def test_events_schema_register_defaults_to_zap_not_protobuf():
    runner = CliRunner()
    res = runner.invoke(events_group, ["schema", "register", "--help"])
    assert res.exit_code == 0, res.output
    assert "zap" in res.output
    assert "protobuf" not in res.output


def test_hanzo_mcp_guard_fmt_lint_support_zap_schemas():
    mcp_pkg = Path(__file__).resolve().parents[2] / "hanzo-mcp"
    if str(mcp_pkg) not in sys.path:
        sys.path.insert(0, str(mcp_pkg))

    from hanzo_mcp.tools.dev_tools import DevToolBase
    from hanzo_mcp.tools.dev_tools_mcp import BACKEND_PARAM
    from hanzo_mcp.tools.fmt_tool import FmtTool
    from hanzo_mcp.tools.guard_tool import HANZO_DEFAULT_RULES
    from hanzo_mcp.tools.lint_tool import LintTool

    rule_ids = {r["id"] for r in HANZO_DEFAULT_RULES}
    assert "protect-generated-zap" in rule_ids
    assert "protect-generated-pb" not in rule_ids
    assert "protect-generated-capnp" not in rule_ids

    assert "zap" in BACKEND_PARAM["enum"]
    assert "buf" not in BACKEND_PARAM["enum"]
    assert "capnp" not in BACKEND_PARAM["enum"]

    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp).resolve()
        zap_file = root_dir / "api" / "schema.zap"
        zap_file.parent.mkdir(parents=True)
        zap_file.write_text("struct Ping { id: uint64; }\n")

        auto_tool = DevToolBase(target=f"file:{zap_file}", root=str(root_dir), dry_run=True)
        assert auto_tool.language == "schema"
        assert auto_tool.backend == "zap"

        fmt_tool = FmtTool(target=f"file:{zap_file}", language="schema", root=str(root_dir), dry_run=True)
        fmt_res = asyncio.run(fmt_tool.execute())
        assert fmt_res.ok
        assert fmt_res.backend_used == "zap"
        assert "zap fmt -w" in fmt_res.stdout

        lint_tool = LintTool(target=f"file:{zap_file}", language="schema", root=str(root_dir), dry_run=True)
        lint_res = asyncio.run(lint_tool.execute())
        assert lint_res.ok
        assert lint_res.backend_used == "zap"
        assert "zap lint" in lint_res.stdout
