"""Unit tests for the native hanzo-browser backend and zero third-party browser deps."""

from __future__ import annotations

import re
import json
import asyncio
import importlib
from pathlib import Path

import pytest
from hanzo_tools.browser import (
    TOOLS,
    CdpTool,
    BrowserPool,
    BrowserTool,
    HanzoBrowserClient,
    hanzo_browser_client as client_mod,
)

bt_mod = importlib.import_module("hanzo_tools.browser.browser_tool")

REPO_ROOT = Path(__file__).resolve().parents[3]
BANNED_DEP_RE = re.compile(
    r"\b(playwright|puppeteer|selenium|browser-use|chromedriver|geckodriver|cypress|webdriverio)\b",
    re.IGNORECASE,
)


class _FakeProcess:
    def __init__(
        self,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int | None = 0,
        delay: float = 0.0,
    ):
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode
        self._delay = delay
        self.killed = False
        self.waited = False

    async def communicate(self):
        if self._delay:
            await asyncio.sleep(self._delay)
        if self.returncode is None:
            self.returncode = 0
        return self._stdout, self._stderr

    def kill(self):
        self.killed = True
        self.returncode = -9
        self._delay = 0.0

    async def wait(self):
        self.waited = True
        return self.returncode if self.returncode is not None else -9


class TestNoCompetingBrowserDependencies:
    def test_workspace_pyprojects_and_lockfiles_have_zero_competing_browser_deps(self):
        targets = [
            REPO_ROOT / "pyproject.toml",
            REPO_ROOT / "uv.lock",
            REPO_ROOT / "pkg" / "hanzo-tools-browser" / "pyproject.toml",
            REPO_ROOT / "pkg" / "hanzo-mcp" / "pyproject.toml",
            REPO_ROOT / "pkg" / "hanzo-mcp" / "uv.lock",
            REPO_ROOT / "pkg" / "hanzo-mcp" / "bench" / "latency.json",
            REPO_ROOT / "pkg" / "hanzo-agent" / "pyproject.toml",
            REPO_ROOT / "pkg" / "hanzo-agent" / "uv.lock",
            REPO_ROOT / "pkg" / "hanzo-agent" / "examples" / "tools" / "computer_use.py",
        ]
        for path in targets:
            text = path.read_text(encoding="utf-8")
            assert not BANNED_DEP_RE.search(text), f"Competing browser dependency found in {path}"
        assert not (REPO_ROOT / "docs" / "package-lock.json").exists()

    def test_playwright_tool_module_removed_and_tools_exported(self):
        pkg_dir = REPO_ROOT / "pkg" / "hanzo-tools-browser" / "hanzo_tools" / "browser"
        assert not (pkg_dir / "playwright_tool.py").exists()
        assert TOOLS == [BrowserTool, CdpTool]
        assert [t.name for t in TOOLS] == ["browser", "cdp"]

    def test_computer_use_example_has_no_hanzo_tools_browser_import(self):
        src = (
            REPO_ROOT / "pkg" / "hanzo-agent" / "examples" / "tools" / "computer_use.py"
        ).read_text(encoding="utf-8")
        assert "hanzo_tools.browser" not in src
        assert "--url=" in src
        assert "el.focus()" in src


class TestHanzoBrowserClient:
    @pytest.mark.asyncio
    async def test_json_envelope_and_exact_evaluate_values(self, monkeypatch):
        calls: list[tuple[str, ...]] = []
        eval_replies = [
            {"data": {"value": 42}},
            {"data": {}},  # JS undefined -> None (NEVER {"ok": True})
            {"data": {"value": ""}},
            {"data": {"value": False}},
            {"data": {"value": 0}},
            {"data": {"value": None}},
            {"data": {"value": {"result": "keep", "value": "nested", "text": "raw"}}},
        ]

        async def fake_exec(*argv, **kwargs):
            calls.append(argv)
            if argv[1] == "start":
                payload = {
                    "data": {
                        "state": "running",
                        "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/abc",
                    }
                }
                return _FakeProcess(stdout=json.dumps(payload).encode())
            if argv[1] == "navigate":
                payload = {"data": {"url": "https://hanzo.ai/redirected", "title": "Hanzo AI"}}
                return _FakeProcess(stdout=json.dumps(payload).encode())
            if argv[1] == "evaluate":
                return _FakeProcess(stdout=json.dumps(eval_replies.pop(0)).encode())
            return _FakeProcess(stdout=b'{"data": {"ok": true}}')

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

        client = HanzoBrowserClient(
            binary="/usr/local/bin/hanzo-browser",
            headless=True,
            engine="chrome",
        )
        started = await client.start("https://hanzo.ai/")
        assert started["state"] == "running"
        assert client.cdp_endpoint == "ws://127.0.0.1:9222/devtools/browser/abc"
        assert calls[0] == (
            "/usr/local/bin/hanzo-browser",
            "start",
            "--url=https://hanzo.ai/",
            "--headless",
            "--json",
            "--engine=chrome",
        )

        nav = await client.navigate("https://hanzo.ai/")
        assert nav == {"url": "https://hanzo.ai/redirected", "title": "Hanzo AI"}
        assert client.current_url == "https://hanzo.ai/redirected"
        assert calls[1] == (
            "/usr/local/bin/hanzo-browser",
            "navigate",
            "https://hanzo.ai/",
            "--json",
            "--cdp=ws://127.0.0.1:9222/devtools/browser/abc",
            "--engine=chrome",
        )

        assert await client.evaluate("21 * 2") == 42
        assert await client.evaluate("undefined") is None
        assert await client.evaluate("''") == ""
        assert await client.evaluate("false") is False
        assert await client.evaluate("0") == 0
        assert await client.evaluate("null") is None
        # User JS objects containing "result"/"value"/"text" must NEVER be silently unwrapped.
        assert await client.evaluate("({result:'keep',value:'nested',text:'raw'})") == {
            "result": "keep",
            "value": "nested",
            "text": "raw",
        }

    @pytest.mark.asyncio
    async def test_headless_without_cdp_always_passes_headless_flag(self, monkeypatch):
        calls: list[tuple[str, ...]] = []

        async def fake_exec(*argv, **kwargs):
            calls.append(argv)
            return _FakeProcess(stdout=b'{"data": {"tabs": []}}')

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        client = HanzoBrowserClient(
            binary="/usr/local/bin/hanzo-browser",
            headless=True,
            cdp_endpoint=None,
            engine="chrome",
        )
        await client.tabs()
        assert "--headless" in calls[0]
        assert "--json" in calls[0]

    @pytest.mark.asyncio
    async def test_type_without_selector_and_flag_prefix_safety(self, monkeypatch):
        calls: list[tuple[str, ...]] = []

        async def fake_exec(*argv, **kwargs):
            calls.append(argv)
            return _FakeProcess(stdout=b'{"data": {"value": true}}')

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        client = HanzoBrowserClient(binary="/usr/local/bin/hanzo-browser", headless=True)

        # `type` without selector MUST use `evaluate` on document.activeElement, never `hanzo-browser type <text>`.
        res = await client.type("hello world")
        assert res["ok"] is True
        assert calls[-1][1] == "evaluate"
        assert "document.activeElement" in calls[-1][2]
        assert "HTMLInputElement" in calls[-1][2]
        assert "isContentEditable" in calls[-1][2]

        # `--`-prefixed values must NEVER be passed as raw CLI positionals.
        await client.fill("#q", "--headless")
        assert calls[-1][1] == "evaluate"
        assert not calls[-1][2].startswith("--")
        assert '"--headless"' in calls[-1][2]

        await client.type("--cdp=evil", selector="#q")
        assert calls[-1][1] == "evaluate"
        assert not calls[-1][2].startswith("--")

        await client.evaluate("--counter")
        assert calls[-1][1] == "evaluate"
        assert calls[-1][2] == " --counter"
        assert not calls[-1][2].startswith("--")

        with pytest.raises(ValueError, match="Invalid URL"):
            await client.navigate("--headless")

    @pytest.mark.asyncio
    async def test_nonzero_exit_raises_runtime_error(self, monkeypatch):
        async def fake_exec(*argv, **kwargs):
            return _FakeProcess(stderr=b"target closed", returncode=1)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        client = HanzoBrowserClient(binary="/usr/local/bin/hanzo-browser")
        with pytest.raises(RuntimeError, match="target closed"):
            await client.click("#missing")

    @pytest.mark.asyncio
    async def test_timeout_and_cancel_kill_and_reap_process(self, monkeypatch):
        timeout_proc = _FakeProcess(returncode=None, delay=5.0)

        async def fake_exec_timeout(*argv, **kwargs):
            return timeout_proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_timeout)
        client = HanzoBrowserClient(binary="/usr/local/bin/hanzo-browser")
        with pytest.raises(TimeoutError):
            await client.evaluate("1 + 1", timeout_ms=20)
        assert timeout_proc.killed is True
        assert timeout_proc.waited is True

        cancel_proc = _FakeProcess(returncode=None, delay=5.0)

        async def fake_exec_cancel(*argv, **kwargs):
            return cancel_proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_cancel)
        task = asyncio.create_task(client.status())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancel_proc.killed is True
        assert cancel_proc.waited is True

    @pytest.mark.asyncio
    async def test_missing_binary_reports_install_command(self, monkeypatch):
        monkeypatch.setattr(client_mod, "find_hanzo_browser_bin", lambda: None)
        client = HanzoBrowserClient(binary=None)
        with pytest.raises(RuntimeError, match="bun add -g @hanzo/browser"):
            await client.status()


class TestBrowserToolNativeDispatch:
    @pytest.mark.asyncio
    async def test_native_hanzo_browser_backend_dispatch_and_no_fake_noops(self, monkeypatch, tmp_path):
        recorded: list[tuple[str, tuple, dict]] = []
        stop_count = 0

        class FakeClient:
            current_url = "https://hanzo.ai/"

            async def start(self):
                recorded.append(("start", (), {}))
                return {"started": True}

            async def stop(self):
                nonlocal stop_count
                stop_count += 1
                recorded.append(("stop", (), {}))
                return {"stopped": True}

            async def navigate(self, url: str, timeout_ms: int = 30000):
                recorded.append(("navigate", (url,), {}))
                self.current_url = url
                return {"url": url, "title": "Hanzo"}

            async def snapshot(self, **kwargs):
                recorded.append(("snapshot", (), kwargs))
                return {"title": "Hanzo", "url": self.current_url, "tree": '- button "Go"'}

            async def click(self, selector: str, timeout_ms: int = 30000):
                recorded.append(("click", (selector,), {}))
                return {"clicked": selector}

            async def fill(self, selector: str, text: str, timeout_ms: int = 30000):
                recorded.append(("fill", (selector, text), {}))
                return {"filled": selector}

            async def evaluate(self, code: str, timeout_ms: int = 30000):
                recorded.append(("evaluate", (code,), {}))
                if code == "location.href":
                    return self.current_url
                if code == "document.title":
                    return "Hanzo"
                if "window.innerWidth" in code:
                    return {"width": 1280, "height": 800}
                if code == "document.readyState === 'complete'":
                    return False
                if "innerText" in code:
                    return "Welcome to Hanzo"
                if "querySelectorAll" in code:
                    return 3
                if "e.options" in code:
                    return ["weekly"]
                return True

            async def tabs(self, timeout_ms: int = 30000):
                recorded.append(("tabs", (), {}))
                return {"tabs": [{"id": "t1", "url": self.current_url}]}

        await BrowserPool.shutdown()
        monkeypatch.setattr(bt_mod, "HANZO_BROWSER_AVAILABLE", True)
        monkeypatch.setattr(bt_mod, "find_hanzo_browser_bin", lambda: "/usr/local/bin/hanzo-browser")
        monkeypatch.setattr(bt_mod, "HanzoBrowserClient", lambda **kw: FakeClient())

        tool = BrowserTool(backend="hanzo-browser")
        try:
            nav = await tool.execute(action="navigate", url="https://hanzo.ai/docs")
            assert nav["success"] is True
            assert nav["source"] == "hanzo-browser"

            snap = await tool.execute(action="snapshot", interactive=True)
            assert isinstance(snap, str) and "(hanzo-browser)" in snap

            assert (await tool.execute(action="click", selector="#go"))["clicked"] == "#go"
            assert (await tool.execute(action="fill", selector="#q", text="hi"))["filled"] == "#q"
            assert (await tool.execute(action="select", selector="#plan", value="Weekly"))["selected"] == ["weekly"]
            assert (await tool.execute(action="viewport"))["viewport"] == {"width": 1280, "height": 800}

            assert (await tool.execute(action="expect_url", expected="https://hanzo.ai/*"))["passed"] is True
            assert (await tool.execute(action="expect_text", selector="h1", expected="Hanzo"))["passed"] is True
            assert (await tool.execute(action="expect_count", selector="li", index=3))["passed"] is True

            # `wait_for_load` actually polls readyState and fails on timeout instead of faking success.
            w = await tool.execute(action="wait_for_load", timeout=50)
            assert w["success"] is False and "Timed out" in w["error"]

            # `storage_state` load actually applies cookies & localStorage.
            state_file = tmp_path / "auth.json"
            state_file.write_text(
                json.dumps({"cookies": "sid=abc; theme=dark", "localStorage": {"tok": "123"}}),
                encoding="utf-8",
            )
            loaded = await tool.execute(action="storage_state", auth_file=str(state_file))
            assert loaded["success"] is True
            assert loaded["cookies_applied"] == 2
            assert loaded["localStorage_applied"] == 1

            # Zero fake-success no-ops: unsupported stateless CLI actions must return success=False + error.
            for action, kwargs in (
                ("emulate", {"device": "iphone_14"}),
                ("viewport", {"width": 800, "height": 600}),
                ("geolocation", {"latitude": 37.7, "longitude": -122.4}),
                ("permissions", {"permission": "clipboard-read"}),
                ("route", {"pattern": "**/api/**"}),
                ("unroute", {"pattern": "**/api/**"}),
                ("console", {}),
                ("errors", {}),
                ("new_tab", {"url": "https://hanzo.ai"}),
                ("close_tab", {}),
                ("select_tab", {"tab_index": 0}),
                ("trace_start", {}),
                ("trace_stop", {}),
            ):
                res = await tool.execute(action=action, **kwargs)
                assert res.get("success") is False and "error" in res, (action, res)

            # Pool mode switch must stop previous client cleanly.
            pool = await BrowserPool.get_instance()
            before_stops = stop_count
            await pool.ensure_client(headless=False)
            assert stop_count == before_stops + 1
        finally:
            await BrowserPool.shutdown()

    @pytest.mark.asyncio
    async def test_missing_hanzo_browser_returns_actionable_error(self, monkeypatch):
        monkeypatch.setattr(bt_mod, "HANZO_BROWSER_AVAILABLE", False)
        monkeypatch.setattr(bt_mod, "find_hanzo_browser_bin", lambda: None)

        async def no_ext(**kwargs):
            return False

        monkeypatch.setattr(bt_mod, "_check_extension", no_ext)
        out = await BrowserTool(backend="hanzo-browser").execute(action="navigate", url="https://hanzo.ai")
        assert "bun add -g @hanzo/browser" in out["error"]
