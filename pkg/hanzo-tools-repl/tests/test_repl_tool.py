"""Unit & parity tests for canonical `hanzo-tools-repl` (`py|ts|js|rs|go|cpp|sh`, rejecting `p`)."""

from __future__ import annotations

import asyncio
import shutil

import pytest

from hanzo_tools.repl import (
    DEFAULT_LANG,
    LANGUAGE_KERNELS,
    REPL_INPUT_SCHEMA,
    REPL_LANGS,
    KernelManager,
    ReplTool,
    parse_repl_lang,
)


def test_canonical_lang_enum_defaults_to_py_and_rejects_p():
    assert DEFAULT_LANG == "py"
    assert REPL_LANGS == ("py", "ts", "js", "rs", "go", "cpp", "sh")
    assert tuple(LANGUAGE_KERNELS.keys()) == REPL_LANGS
    assert parse_repl_lang(None) == "py"
    for lang in REPL_LANGS:
        assert parse_repl_lang(lang) == lang
        assert parse_repl_lang(f"  {lang}  ") == lang

    for bad in ("p", "", "   ", "python", "python3", "bash", "node", "rust", "c++", "ruby", 123):
        with pytest.raises(ValueError, match="invalid repl lang"):
            parse_repl_lang(bad)


def test_schema_matches_hanzo_mcp_and_gen_contract():
    schema = ReplTool.schema()
    assert schema["name"] == "repl"
    assert '"p"' in schema["description"]
    inp = schema["inputSchema"]
    assert inp is REPL_INPUT_SCHEMA
    assert inp["type"] == "object"
    assert inp["required"] == ["code"]
    assert inp["additionalProperties"] is False
    assert inp["properties"]["lang"]["enum"] == ["py", "ts", "js", "rs", "go", "cpp", "sh"]
    assert inp["properties"]["lang"]["default"] == "py"
    assert inp["properties"]["reset"]["default"] is False
    assert inp["properties"]["timeout_secs"]["minimum"] == 1
    assert set(inp["properties"].keys()) == {"code", "lang", "reset", "timeout_secs", "cwd"}


def test_repl_py_default_persists_state_resets_and_rejects_p():
    async def _run() -> None:
        tool = ReplTool()
        try:
            # Explicit rejection of "p"
            bad = await tool.call(lang="p", code="1 + 1")
            assert bad["ok"] is False
            assert bad["error"]["code"] == "INVALID_ARGS"
            assert "invalid repl lang 'p'" in bad["error"]["message"]

            # Unknown extra argument rejected (additionalProperties: false)
            extra = await tool.call(code="1 + 1", language="python")
            assert extra["ok"] is False
            assert extra["error"]["code"] == "INVALID_ARGS"

            # Default lang is "py" and evaluates last expression
            r1 = await tool.call(code="x = 21\nx * 2")
            assert r1["ok"] is True
            assert r1["data"]["lang"] == "py"
            assert r1["data"]["exit_code"] == 0
            assert r1["data"]["stdout"].strip() == "42"

            # Persistent state across turns
            r2 = await tool.call(code="x + 8")
            assert r2["ok"] is True
            assert r2["data"]["stdout"].strip() == "29"

            # Reset clears globals
            r3 = await tool.call(code="'x' in globals()", reset=True)
            assert r3["ok"] is True
            assert r3["data"]["reset"] is True
            assert r3["data"]["stdout"].strip() == "False"

            # Shell worker keeps env state across turns
            sh1 = await tool.call(lang="sh", code="export HZ_REPL_TEST_VAR=ok_sh")
            assert sh1["ok"] is True and sh1["data"]["exit_code"] == 0
            sh2 = await tool.call(lang="sh", code='printf "%s" "$HZ_REPL_TEST_VAR"')
            assert sh2["ok"] is True and sh2["data"]["stdout"] == "ok_sh"

            # Node JS worker when node is available
            if shutil.which("node"):
                js1 = await tool.call(lang="js", code="var n = 7; n * 6")
                assert js1["ok"] is True and js1["data"]["stdout"].strip() == "42"
                js2 = await tool.call(lang="js", code="n + 1")
                assert js2["ok"] is True and js2["data"]["stdout"].strip() == "8"

            # Invalid timeout_secs / cwd fail closed
            bad_to = await tool.call(code="1", timeout_secs=0)
            assert bad_to["ok"] is False and bad_to["error"]["code"] == "INVALID_ARGS"
            bad_bool_to = await tool.call(code="1", timeout_secs=True)
            assert bad_bool_to["ok"] is False and bad_bool_to["error"]["code"] == "INVALID_ARGS"
            bad_cwd = await tool.call(code="1", cwd="/nonexistent-hanzo-repl-dir-xyz")
            assert bad_cwd["ok"] is False and bad_cwd["error"]["code"] == "INVALID_ARGS"
        finally:
            await tool.aclose()

    asyncio.run(_run())


def test_kernel_manager_rejects_p_before_starting():
    async def _run() -> None:
        km = KernelManager()
        with pytest.raises(ValueError, match="invalid repl lang 'p'"):
            await km.start_kernel("p")

    asyncio.run(_run())
