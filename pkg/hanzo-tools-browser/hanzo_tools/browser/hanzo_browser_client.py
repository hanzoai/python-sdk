"""Native ``hanzo-browser`` CLI / CDP client for headless browser automation.

Drives Hanzo's sovereign ``@hanzo/browser`` (``hanzo-browser``) CLI over native
Chrome DevTools Protocol and ZAP with zero third-party browser driver
dependencies in Python.
"""

from __future__ import annotations

import os
import json
import shutil
import asyncio
import logging
import tempfile
from typing import Any, Optional
from pathlib import Path

logger = logging.getLogger(__name__)


def find_hanzo_browser_bin() -> Optional[str]:
    """Locate the native ``hanzo-browser`` executable if installed."""
    explicit = os.environ.get("HANZO_BROWSER_BIN", "").strip()
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit

    found = shutil.which("hanzo-browser")
    if found:
        return found

    home = Path.home()
    for candidate in (
        home / ".hanzo" / "bin" / "hanzo-browser",
        home / ".bun" / "bin" / "hanzo-browser",
        home / ".local" / "bin" / "hanzo-browser",
        Path("/usr/local/bin/hanzo-browser"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)

    return None


HANZO_BROWSER_AVAILABLE: bool = find_hanzo_browser_bin() is not None


def _build_type_active_js(text: str, selector: Optional[str] = None) -> str:
    payload = json.dumps(text)
    focus_snippet = (
        f"const target = document.querySelector({json.dumps(selector)});"
        " if (!target) throw new Error('Element not found');"
        " if (target instanceof HTMLElement) target.focus();"
        " const el = target;"
        if selector is not None
        else "const el = document.activeElement;"
    )
    return (
        f"(() => {{ const t = {payload}; {focus_snippet}"
        " if (!el) return false;"
        " if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {"
        " const proto = el instanceof HTMLTextAreaElement"
        " ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;"
        " const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;"
        " const start = el.selectionStart ?? el.value.length;"
        " const end = el.selectionEnd ?? el.value.length;"
        " const next = el.value.slice(0, start) + t + el.value.slice(end);"
        " if (setter) setter.call(el, next); else el.value = next;"
        " if (typeof el.setSelectionRange === 'function') {"
        " const pos = start + t.length; el.setSelectionRange(pos, pos); }"
        " el.dispatchEvent(new InputEvent('input', {bubbles:true,data:t,inputType:'insertText'}));"
        " return true; }"
        " if (el instanceof HTMLElement && el.isContentEditable) {"
        " if (document.execCommand && document.execCommand('insertText', false, t)) return true;"
        " el.textContent = (el.textContent || '') + t;"
        " el.dispatchEvent(new InputEvent('input', {bubbles:true,data:t,inputType:'insertText'}));"
        " return true; }"
        " return false; })()"
    )


def _build_fill_js(selector: str, text: str) -> str:
    return (
        f"(() => {{ const el = document.querySelector({json.dumps(selector)});"
        " if (!el) throw new Error('Element not found');"
        f" const val = {json.dumps(text)};"
        " if (el instanceof HTMLElement) el.focus();"
        " if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {"
        " const proto = el instanceof HTMLTextAreaElement"
        " ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;"
        " const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;"
        " const tracker = el._valueTracker;"
        " if (tracker && typeof tracker.setValue === 'function') tracker.setValue('');"
        " if (setter) setter.call(el, val); else el.value = val;"
        " el.dispatchEvent(new Event('input', {bubbles:true}));"
        " el.dispatchEvent(new Event('change', {bubbles:true}));"
        " return true; }"
        " if (el instanceof HTMLElement && el.isContentEditable) {"
        " el.textContent = val;"
        " el.dispatchEvent(new Event('input', {bubbles:true}));"
        " return true; }"
        " throw new Error('Element is not fillable'); })()"
    )


class HanzoBrowserClient:
    """Async subprocess adapter for the native ``hanzo-browser`` CLI."""

    def __init__(
        self,
        *,
        binary: Optional[str] = None,
        headless: bool = True,
        cdp_endpoint: Optional[str] = None,
        engine: Optional[str] = None,
    ) -> None:
        self.binary = binary or find_hanzo_browser_bin()
        self.headless = headless
        self.cdp_endpoint = cdp_endpoint
        self.engine = engine or os.environ.get("HANZO_BROWSER_ENGINE") or "chrome"
        self.current_url: str = "about:blank"
        self.started: bool = False

    def _base_flags(self, *, for_lifecycle: bool = False) -> list[str]:
        flags: list[str] = ["--json"]
        if not for_lifecycle:
            if self.cdp_endpoint:
                flags.append(f"--cdp={self.cdp_endpoint}")
            elif self.headless:
                flags.append("--headless")
        if self.engine:
            flags.append(f"--engine={self.engine}")
        return flags

    async def _run_raw(
        self,
        subcommand: str,
        *args: str,
        timeout_ms: int = 30_000,
        include_base_flags: bool = True,
        for_lifecycle: bool = False,
    ) -> Any:
        """Execute ``hanzo-browser <subcommand> ... --json`` and return the unwrapped ``data`` payload."""
        binary = self.binary or find_hanzo_browser_bin()
        if not binary:
            raise RuntimeError(
                "hanzo-browser CLI not installed. Install with: bun add -g @hanzo/browser"
            )

        argv = [binary, subcommand, *args]
        if include_base_flags:
            argv.extend(self._base_flags(for_lifecycle=for_lifecycle))
        else:
            argv.append("--json")

        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        timeout_s = max(0.05, timeout_ms / 1000.0)
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_s
            )
        except asyncio.TimeoutError:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise TimeoutError(
                f"hanzo-browser {subcommand} timed out after {timeout_ms}ms"
            ) from None
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise

        stdout = stdout_b.decode("utf-8", errors="replace").strip()
        stderr = stderr_b.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            raise RuntimeError(
                stderr or stdout or f"hanzo-browser {subcommand} exited {proc.returncode}"
            )

        if not stdout:
            return None

        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError:
            return stdout

        # `@hanzo/browser --json` emits `{ "data": <payload> }`.
        if isinstance(parsed, dict) and "data" in parsed and len(parsed) == 1:
            return parsed["data"]
        return parsed

    async def run(
        self,
        subcommand: str,
        *args: str,
        timeout_ms: int = 30_000,
        include_base_flags: bool = True,
        for_lifecycle: bool = False,
    ) -> dict[str, Any]:
        """Execute a dict-returning ``hanzo-browser`` subcommand safely without a shell."""
        payload = await self._run_raw(
            subcommand,
            *args,
            timeout_ms=timeout_ms,
            include_base_flags=include_base_flags,
            for_lifecycle=for_lifecycle,
        )
        if isinstance(payload, dict):
            return payload
        if payload is None:
            return {}
        return {"value": payload}

    async def start(self, url: Optional[str] = None) -> dict[str, Any]:
        args: list[str] = []
        if url:
            args.append(f"--url={url}")
        if self.headless:
            args.append("--headless")
        res = await self.run("start", *args, for_lifecycle=True)
        self.started = True
        ws_url = res.get("webSocketDebuggerUrl")
        if isinstance(ws_url, str) and ws_url and not self.cdp_endpoint:
            self.cdp_endpoint = ws_url
        if url:
            self.current_url = url
        return res

    async def stop(self) -> dict[str, Any]:
        self.started = False
        return await self.run("stop", include_base_flags=False)

    async def status(self) -> dict[str, Any]:
        return await self.run("status", include_base_flags=False)

    async def navigate(self, url: str, timeout_ms: int = 30_000) -> dict[str, Any]:
        if url.startswith("--"):
            raise ValueError(f"Invalid URL: {url!r}")
        res = await self.run("navigate", url, timeout_ms=timeout_ms)
        self.current_url = str(res.get("url") or url)
        return res

    async def snapshot(
        self,
        *,
        interactive: bool = False,
        compact: bool = False,
        selector: Optional[str] = None,
        timeout_ms: int = 30_000,
    ) -> dict[str, Any]:
        args: list[str] = []
        if interactive:
            args.append("--interactive")
        if compact:
            args.append("--compact")
        if selector:
            args.append(f"--selector={selector}")
        return await self.run("snapshot", *args, timeout_ms=timeout_ms)

    async def click(self, selector: str, timeout_ms: int = 30_000) -> dict[str, Any]:
        if selector.startswith("--"):
            expr = (
                f"(() => {{ const el = document.querySelector({json.dumps(selector)});"
                " if (!el) throw new Error('Element not found');"
                " if (el instanceof HTMLElement) el.focus();"
                " el.click(); return true; })()"
            )
            await self.evaluate(expr, timeout_ms=timeout_ms)
            return {"clicked": selector}
        return await self.run("click", selector, timeout_ms=timeout_ms)

    async def fill(self, selector: str, text: str, timeout_ms: int = 30_000) -> dict[str, Any]:
        # `@hanzo/browser`'s `parseArgv` treats any `--*` token as a flag.
        if selector.startswith("--") or text.startswith("--"):
            await self.evaluate(_build_fill_js(selector, text), timeout_ms=timeout_ms)
            return {"filled": selector}
        return await self.run("fill", selector, text, timeout_ms=timeout_ms)

    async def type(
        self,
        text: str,
        selector: Optional[str] = None,
        timeout_ms: int = 30_000,
    ) -> dict[str, Any]:
        # `@hanzo/browser type` requires `<ref|selector> <text>` and parses `--*` as flags.
        if selector is None or selector.startswith("--") or text.startswith("--"):
            ok = await self.evaluate(
                _build_type_active_js(text, selector=selector),
                timeout_ms=timeout_ms,
            )
            return {"typed": len(text), "ok": bool(ok)}
        return await self.run("type", selector, text, timeout_ms=timeout_ms)

    async def press(
        self,
        key: str,
        selector: Optional[str] = None,
        timeout_ms: int = 30_000,
    ) -> dict[str, Any]:
        if key.startswith("--") or (selector and selector.startswith("--")):
            expr = (
                f"(() => {{ const el = {f'document.querySelector({json.dumps(selector)})' if selector else 'document.activeElement || document.body'};"
                " if (!el) throw new Error('Element not found');"
                " if (el instanceof HTMLElement) el.focus();"
                f" const k = {json.dumps(key)};"
                " el.dispatchEvent(new KeyboardEvent('keydown', {key: k, bubbles: true}));"
                " el.dispatchEvent(new KeyboardEvent('keyup', {key: k, bubbles: true}));"
                " return true; })()"
            )
            await self.evaluate(expr, timeout_ms=timeout_ms)
            return {"pressed": key}
        args = [key] if not selector else [key, selector]
        return await self.run("press", *args, timeout_ms=timeout_ms)

    async def read(
        self,
        selector: Optional[str] = None,
        timeout_ms: int = 30_000,
    ) -> dict[str, Any]:
        args = [f"--selector={selector}"] if selector else []
        return await self.run("read", *args, timeout_ms=timeout_ms)

    async def screenshot(
        self,
        path: Optional[str] = None,
        *,
        full_page: bool = False,
        timeout_ms: int = 30_000,
    ) -> bytes:
        tmp_path: Optional[Path] = None
        if path and not path.startswith("--"):
            target = Path(path)
        else:
            fd, tmp_name = tempfile.mkstemp(prefix="hanzo-browser-", suffix=".png")
            os.close(fd)
            tmp_path = Path(tmp_name)
            target = tmp_path

        try:
            args = [str(target)]
            if full_page:
                args.append("--full-page")
            await self.run("screenshot", *args, timeout_ms=timeout_ms)
            data = target.read_bytes()
            if path and path.startswith("--"):
                Path(path).write_bytes(data)
            return data
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    async def evaluate(self, code: str, timeout_ms: int = 30_000) -> Any:
        # Leading space prevents `parseArgv` from treating `--expr` as a CLI flag
        # while remaining valid JavaScript for both expressions and statements.
        safe_code = f" {code}" if code.startswith("--") else code
        payload = await self._run_raw("evaluate", safe_code, timeout_ms=timeout_ms)
        # `@hanzo/browser evaluate --json` emits `{ "data": { "value": <v> } }`
        # (or `{ "data": {} }` when JS returns `undefined`).
        if isinstance(payload, dict):
            return payload.get("value", None)
        return payload

    async def tabs(self, timeout_ms: int = 30_000) -> dict[str, Any]:
        return await self.run("tabs", timeout_ms=timeout_ms)
