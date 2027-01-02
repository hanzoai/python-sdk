"""The ``browser`` tool: the user's own browser through the Hanzo extension, or
native ``hanzo-browser`` CLI / CDP when none is connected.

An agent drives a page with the extension's snapshot → ref engine: ``snapshot``
prints the accessibility tree with a ref on every actionable node, and click,
fill, type, press … take those refs. The surface is progressive: the schema
carries the core actions, and ``help`` serves the rest from ACTIONS, the one
table that names, routes and documents every action.

PARALLEL AGENTS ARCHITECTURE:
- BrowserPool is a singleton backed by native ``hanzo-browser`` CLI / CDP
- For multi-process sharing, launch a browser with CDP and connect:
    BROWSER_CDP_ENDPOINT=http://localhost:9222 hanzo-mcp
"""

from __future__ import annotations

import os
import re
import json
import base64
import asyncio
import fnmatch
import inspect
import logging
from typing import Any, Union, ClassVar, Optional, Annotated
from pathlib import Path
from dataclasses import field, dataclass

from pydantic import Field
from mcp.server import FastMCP

from hanzo_tools.core import BaseTool, capture
from hanzo_tools.core.unified import _result_to_mcp
from hanzo_tools.browser.hanzo_browser_client import (
    HANZO_BROWSER_AVAILABLE,
    HanzoBrowserClient,
    find_hanzo_browser_bin,
)

logger = logging.getLogger(__name__)


def _load_config() -> dict:
    """Load browser config from ~/.hanzo/extension/config.json."""
    config_path = Path.home() / ".hanzo" / "extension" / "config.json"
    try:
        if config_path.exists():
            return json.loads(config_path.read_text())
    except Exception:
        pass
    return {}


def _save_config(config: dict) -> None:
    """Save browser config to ~/.hanzo/extension/config.json."""
    config_dir = Path.home() / ".hanzo" / "extension"
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "config.json"
    try:
        config_path.write_text(json.dumps(config, indent=2))
    except Exception as e:
        logger.warning(f"Failed to save config: {e}")


def _extract_b64(text: str) -> Optional[str]:
    """Pull the base64 payload out of a screenshot response — whether it's raw
    base64, a data: URL, or JSON under data/base64/screenshot (incl. a nested
    CDP ``{"result": {"data": ...}}``). Returns None when no payload is found."""
    if not text:
        return None
    t = text.strip()
    if t.startswith("{"):
        try:
            obj = json.loads(t)
        except Exception:
            return None
        if isinstance(obj, dict):
            for k in ("data", "base64", "screenshot"):
                v = obj.get(k)
                if isinstance(v, str) and v:
                    return v.split(",", 1)[-1] if v.startswith("data:") else v
            r = obj.get("result")
            if isinstance(r, dict):
                for k in ("data", "base64", "screenshot"):
                    v = r.get(k)
                    if isinstance(v, str) and v:
                        return v.split(",", 1)[-1] if v.startswith("data:") else v
        return None
    if t.startswith("data:image"):
        return t.split(",", 1)[-1]
    _alpha = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=\n\r")
    if len(t) > 100 and set(t[:256]) <= _alpha:
        return t
    return None


_VALID_BACKENDS = ("firefox", "chrome", "extension", "hanzo-browser", "headless", "auto")


def get_backend() -> str:
    """Get configured browser backend.

    Priority: BROWSER_BACKEND env var > ~/.hanzo/extension/config.json > "auto"

    Values: firefox | chrome | extension | hanzo-browser | headless | auto
    """
    env_val = os.environ.get("BROWSER_BACKEND", "").strip().lower()
    if env_val in _VALID_BACKENDS:
        return env_val

    config = _load_config()
    file_val = config.get("backend", "").strip().lower()
    if file_val in _VALID_BACKENDS:
        return file_val

    return "auto"


def _normalize_tab_id(tab_id: Union[str, int, None]) -> Union[str, int, None]:
    """Strip ``tab-`` prefix and coerce to int when possible."""
    if tab_id is None:
        return None
    t = tab_id
    if isinstance(t, str) and t.startswith("tab-"):
        t = t[4:]
    try:
        return int(t)
    except (TypeError, ValueError):
        return t


async def _check_extension(browser: Optional[str] = None) -> bool:
    """Whether a browser is on this user's ZAP router."""
    from hanzo_tools.browser.zapd_consumer import get_consumer

    try:
        return await asyncio.to_thread(get_consumer().resolve_browser, browser, None) is not None
    except Exception:
        return False


def _zap_method_for(action: str) -> str:
    """The extension method that serves ``action`` (``annotate``: a labelled screenshot)."""
    return "hanzo.annotate" if action == "annotate" else ACTIONS[action].wire


def _zap_params(
    action: str,
    *,
    tab_id: Union[str, int, None] = None,
    url: Optional[str] = None,
    selector: Optional[str] = None,
    text: Optional[str] = None,
    label: Optional[str] = None,
    value: Optional[str] = None,
    code: Optional[str] = None,
    expression: Optional[str] = None,
    full_page: Optional[bool] = None,
    max_width: Optional[int] = None,
    quality: Optional[int] = None,
    full_res: Optional[bool] = None,
    **rest,
) -> dict:
    """Translate the extension-tool kwargs into wire params."""
    params: dict[str, Any] = {}
    if action in ("screenshot", "annotate"):
        params["format"] = "png" if full_res else "jpeg"
        if quality is not None:
            params["quality"] = quality
        if max_width is not None and not full_res:
            params["maxWidth"] = max_width
    if url is not None:
        params["url"] = url
    if selector is not None:
        params["selector"] = selector
    if value is not None:
        params["value"] = value
    if text is not None:
        params["text"] = text
    if label is not None:
        params["label"] = label
    expr = code or expression
    if expr is not None:
        params["expression"] = expr
    if full_page:
        params["fullPage"] = full_page
    norm_tab = _normalize_tab_id(tab_id)
    if norm_tab is not None:
        params["tabId"] = norm_tab
    op = ACTIONS[action].act if action in ACTIONS else None
    if op:
        params["op"] = op
    wire_names = {"delta_x": "dx", "delta_y": "dy"}
    for k, v in rest.items():
        if v is None or v is False:
            continue
        if k in {
            "key", "index", "tab_index", "timeout", "state", "level", "attribute",
            "interactive", "compact", "depth", "urls", "outline", "filter", "delta_x", "delta_y",
        }:
            params[wire_names.get(k, k)] = v
    return {k: ("true" if v else "false") if isinstance(v, bool) else v for k, v in params.items()}


_bidi_current_context: Optional[str] = None


async def _bidi_dispatch(
    action: str,
    *,
    url: Optional[str] = None,
    selector: Optional[str] = None,
    text: Optional[str] = None,
    code: Optional[str] = None,
    key: Optional[str] = None,
    detail: Optional[dict] = None,
) -> Optional[dict[str, Any]]:
    """Drive Firefox via WebDriver BiDi (real navigation + trusted input).

    Returns a normalized result dict, or ``None`` to fall through to the
    extension / native ``hanzo-browser`` backends when BiDi isn't available
    or the action isn't BiDi-mapped.
    """
    global _bidi_current_context
    try:
        from hanzo_tools.browser.bidi_client import get_or_connect
    except Exception:
        return None
    client = await get_or_connect(port=9222)
    if client is None:
        return None

    async def _ctx() -> str:
        global _bidi_current_context
        ctxs = await client.list_contexts()
        ids = [c.get("context") for c in ctxs if c.get("context")]
        if _bidi_current_context in ids:
            return _bidi_current_context
        _bidi_current_context = ids[0] if ids else await client.create_context("tab")
        return _bidi_current_context

    def _val(ev: dict) -> Any:
        return (ev or {}).get("result", {}).get("value")

    try:
        if action == "navigate":
            c = await _ctx()
            await client.navigate(c, url or "about:blank")
            return {"success": True, "source": "bidi", "url": await client.get_url(c)}
        if action == "new_tab":
            _bidi_current_context = await client.create_context("tab")
            if url:
                await client.navigate(_bidi_current_context, url)
            return {"success": True, "source": "bidi", "tab": _bidi_current_context}
        if action == "click":
            c = await _ctx()
            r = await client.click_selector(c, selector or "")
            return {"success": bool(r.get("clicked")), "source": "bidi", **r}
        if action in ("type", "fill"):
            c = await _ctx()
            if selector:
                await client.click_selector(c, selector)
            await client.input_insert_text(c, text or "")
            return {"success": True, "source": "bidi"}
        if action == "press":
            c = await _ctx()
            await client.input_key_press(c, key or "Enter")
            return {"success": True, "source": "bidi"}
        if action == "screenshot":
            c = await _ctx()
            data = base64.b64decode(await client.capture_screenshot(c))
            return {**capture(data, fmt="png", **(detail or {})), "source": "bidi"}
        if action == "evaluate":
            c = await _ctx()
            return {"success": True, "source": "bidi", "result": _val(await client.script_evaluate(c, code or ""))}
        if action == "get_text":
            c = await _ctx()
            return {"success": True, "source": "bidi", "text": _val(await client.script_evaluate(c, "document.body ? document.body.innerText : ''"))}
        if action == "get_html":
            c = await _ctx()
            return {"success": True, "source": "bidi", "html": _val(await client.script_evaluate(c, "document.documentElement.outerHTML"))}
        if action == "url":
            c = await _ctx()
            return {"success": True, "source": "bidi", "url": await client.get_url(c)}
        if action == "title":
            c = await _ctx()
            return {"success": True, "source": "bidi", "title": _val(await client.script_evaluate(c, "document.title"))}
        if action == "tabs":
            ctxs = await client.list_contexts()
            return {"success": True, "source": "bidi",
                    "tabs": [{"context": c.get("context"), "url": c.get("url")} for c in ctxs]}
    except Exception as e:
        return {"error": str(e), "source": "bidi"}
    return None


async def _extension_command(
    action: str,
    browser: Optional[str] = None,
    tab_id: Optional[Union[str, int]] = None,
    client_id: Optional[str] = None,
    detail: Optional[dict] = None,
    **kwargs,
) -> Optional[dict]:
    """Route a browser command to a ``browser/…`` node on this user's ZAP router."""
    from hanzo_tools.browser.zapd_consumer import UNPAIRED, get_consumer

    try:
        consumer = get_consumer()
        provider = await asyncio.to_thread(consumer.resolve_browser, browser, client_id)
    except Exception as e:
        return {"error": str(e), "transport": "native-zap"}
    if not provider:
        return {"error": UNPAIRED, "transport": "native-zap"}

    detail = detail or {}
    method = _zap_method_for(action)
    params = _zap_params(action, tab_id=tab_id, **detail, **kwargs) or {}
    str_params = {k: (v if isinstance(v, str) else str(v)) for k, v in params.items() if v is not None}
    try:
        raw = await asyncio.to_thread(consumer.route, provider, method, str_params)
    except Exception as e:
        return {"error": str(e), "transport": "native-zap"}

    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else raw
    if action in ("screenshot", "annotate") and isinstance(text, str):
        b64 = _extract_b64(text)
        if b64:
            try:
                data = base64.b64decode(b64)
                meta = {"transport": "native-zap", "source": "zapd", "provider": provider}
                fmt = "jpeg" if data[:3] == b"\xff\xd8\xff" else "png"
                out = {**capture(data, fmt=fmt, path=kwargs.get("path"), **detail), **meta}
                if action == "annotate":
                    out["legend"] = json.loads(text).get("legend", [])
                return out
            except Exception as e:
                logger.warning(f"native-zap capture decode failed ({e}); returning raw")
    return {"success": True, "transport": "native-zap", "source": "zapd", "provider": provider, "result": text}


DEVICES = {
    "mobile": {
        "viewport": {"width": 390, "height": 844},
        "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
        "device_scale_factor": 3,
        "is_mobile": True,
        "has_touch": True,
    },
    "tablet": {
        "viewport": {"width": 1024, "height": 1366},
        "user_agent": "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
        "device_scale_factor": 2,
        "is_mobile": True,
        "has_touch": True,
    },
    "laptop": {
        "viewport": {"width": 1440, "height": 900},
        "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "device_scale_factor": 2,
        "is_mobile": False,
        "has_touch": False,
    },
    "desktop": {
        "viewport": {"width": 1920, "height": 1080},
        "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "device_scale_factor": 1,
        "is_mobile": False,
        "has_touch": False,
    },
    "iphone_14": {
        "viewport": {"width": 390, "height": 844},
        "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1",
        "device_scale_factor": 3,
        "is_mobile": True,
        "has_touch": True,
    },
    "iphone_15_pro": {
        "viewport": {"width": 393, "height": 852},
        "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
        "device_scale_factor": 3,
        "is_mobile": True,
        "has_touch": True,
    },
    "pixel_7": {
        "viewport": {"width": 412, "height": 915},
        "user_agent": "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
        "device_scale_factor": 2.625,
        "is_mobile": True,
        "has_touch": True,
    },
    "ipad_pro": {
        "viewport": {"width": 1024, "height": 1366},
        "user_agent": "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
        "device_scale_factor": 2,
        "is_mobile": True,
        "has_touch": True,
    },
    "galaxy_s23": {
        "viewport": {"width": 360, "height": 780},
        "user_agent": "Mozilla/5.0 (Linux; Android 13; SM-S911B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
        "device_scale_factor": 3,
        "is_mobile": True,
        "has_touch": True,
    },
}


@dataclass(frozen=True)
class Op:
    """One browser action: its help topic, one-line usage, and the extension
    method that serves it (``None``: headless ``hanzo-browser`` only). ``act``
    names the page-engine op for actions the extension answers with ``hanzo.act``."""

    topic: str
    usage: str
    wire: Optional[str] = None
    act: Optional[str] = None


ACTIONS: dict[str, Op] = {
    "navigate": Op("core", "url: open a URL; returns once it has loaded", "hanzo.navigate"),
    "snapshot": Op("core", "[interactive] [compact] [depth] [selector] [args.urls]: the accessibility tree, [ref=eN] on every node you can act on", "hanzo.snapshot"),
    "click": Op("core", "selector: click a ref (@e2) or CSS selector; refused when another element covers it", "hanzo.act", "click"),
    "fill": Op("core", "selector, text: replace a field's value", "hanzo.act", "fill"),
    "type": Op("core", "text [selector]: type key by key into the element, or the focused one", "hanzo.act", "type"),
    "press": Op("core", "key [selector]: Enter, Tab, Escape, ArrowDown, Control+a", "hanzo.act", "press"),
    "read": Op("core", "[outline] [filter]: the page as markdown, as the signed-in user sees it", "hanzo.read"),
    "screenshot": Op("core", "[annotate] [args.full_page] [args.full_res] [args.path]: the viewport, downscaled unless full_res; annotate boxes each ref, label [N] = @eN, and returns the legend", "hanzo.screenshot"),
    "evaluate": Op("core", "code: run JavaScript in the page and return its value", "Runtime.evaluate"),
    "wait": Op("core", "selector | text [args.state=hidden] | timeout: until it shows (or goes), or for ms", "hanzo.wait"),
    "tabs": Op("core", "open tabs; tab_id targets one in any action", "Target.getTargets"),
    "help": Op("core", "[topic]: every other action, with how to call it"),
    "dblclick": Op("interact", "selector", "hanzo.act", "dblclick"),
    "hover": Op("interact", "selector", "hanzo.act", "hover"),
    "focus": Op("interact", "selector", "hanzo.act", "focus"),
    "select": Op("interact", "selector, args.value: choose a <select> option by value or label", "hanzo.act", "select"),
    "check": Op("interact", "selector: check a checkbox or radio (no-op when already checked)", "hanzo.act", "check"),
    "uncheck": Op("interact", "selector: uncheck a checkbox", "hanzo.act", "uncheck"),
    "scroll": Op("interact", "args.delta_x, args.delta_y [selector]: scroll the page, or an element, by pixels", "hanzo.act", "scroll"),
    "scroll_into_view": Op("interact", "selector", "hanzo.act", "scrollIntoView"),
    "get_text": Op("interact", "selector: rendered text; a field's value", "hanzo.act", "text"),
    "get_attribute": Op("interact", "selector, args.attribute", "hanzo.act", "attribute"),
    "count": Op("interact", "selector: how many elements a CSS selector matches", "hanzo.act", "count"),
    "upload": Op("interact", "selector, args.files: set a file input's files"),
    "drag": Op("interact", "selector, args.target_selector"),
    "blur": Op("interact", "selector"),
    "tap": Op("interact", "selector: a touch tap"),
    "swipe": Op("interact", "selector, args.direction [args.distance]"),
    "pinch": Op("interact", "selector [args.scale]"),
    "mouse_move": Op("interact", "args.x, args.y"),
    "mouse_down": Op("interact", "[args.button]"),
    "mouse_up": Op("interact", "[args.button]"),
    "go_back": Op("navigation", "back one page", "Page.goBack"),
    "go_forward": Op("navigation", "forward one page", "Page.goForward"),
    "reload": Op("navigation", "reload the page", "Page.reload"),
    "url": Op("navigation", "the tab's URL", "hanzo.url"),
    "title": Op("navigation", "the tab's title", "hanzo.title"),
    "set_content": Op("navigation", "args.html: replace the page's HTML"),
    "new_tab": Op("tabs", "[url]: open a tab", "Target.createTarget"),
    "close_tab": Op("tabs", "tab_id (hanzo-browser: args.tab_index)", "Target.closeTarget"),
    "select_tab": Op("tabs", "tab_id (hanzo-browser: args.tab_index): bring a tab to the front", "Target.activateTarget"),
    "browsers": Op("tabs", "connected browsers; target_browser picks one"),
    "status": Op("tabs", "the browser behind this tool", "Browser.getVersion"),
    "close": Op("tabs", "close the headless hanzo-browser session"),
    "new_context": Op("tabs", "[url] [args.device]: an isolated hanzo-browser session"),
    "connect": Op("tabs", "args.cdp_endpoint: attach hanzo-browser to a running Chrome"),
    "set_headless": Op("tabs", "[args.headless]: relaunch hanzo-browser headed or headless"),
    "get_html": Op("page", "[selector]: an element's HTML, or the page's", "hanzo.getHTML"),
    "get_bounding_box": Op("page", "selector"),
    "pdf": Op("page", "[args.path]: print the page to PDF"),
    "is_visible": Op("page", "selector"),
    "is_enabled": Op("page", "selector"),
    "is_editable": Op("page", "selector"),
    "is_checked": Op("page", "selector"),
    "highlight": Op("page", "selector: outline an element on screen"),
    "expect_visible": Op("assert", "selector"),
    "expect_hidden": Op("assert", "selector"),
    "expect_enabled": Op("assert", "selector"),
    "expect_checked": Op("assert", "selector"),
    "expect_text": Op("assert", "selector, args.expected"),
    "expect_value": Op("assert", "selector, args.expected"),
    "expect_attribute": Op("assert", "selector, args.attribute, args.expected"),
    "expect_count": Op("assert", "selector, args.index (the count)"),
    "expect_url": Op("assert", "args.expected (glob with *)"),
    "expect_title": Op("assert", "args.expected (glob with *)"),
    "cookies": Op("storage", "the page's cookies (hanzo-browser: args.cookies sets them)", "hanzo.getCookies"),
    "clear_cookies": Op("storage", "delete every cookie"),
    "storage": Op("storage", "[args.storage_type=local|session] [args.storage_data]: read or write web storage"),
    "storage_state": Op("storage", "args.auth_file: save cookies and storage there, or load them when it exists"),
    "route": Op("network", "args.pattern [args.block] [args.response] [args.status_code]: block or mock requests"),
    "unroute": Op("network", "args.pattern"),
    "wait_for_request": Op("network", "args.pattern"),
    "wait_for_response": Op("network", "args.pattern"),
    "viewport": Op("emulation", "[args.width, args.height]: read or set the viewport"),
    "emulate": Op("emulation", "args.device: mobile, tablet, laptop, iphone_14, pixel_7, ipad_pro …"),
    "geolocation": Op("emulation", "args.latitude, args.longitude"),
    "permissions": Op("emulation", "args.permission: grant it"),
    "console": Op("debug", "[args.level]: the page's console messages"),
    "errors": Op("debug", "uncaught page errors"),
    "dialog": Op("debug", "[args.accept] [args.prompt_text]: answer a pending alert/confirm/prompt"),
    "file_chooser": Op("debug", "[args.files]: answer a pending file chooser"),
    "download": Op("debug", "[selector]: the pending download, or click selector and take its download"),
    "wait_for_load": Op("debug", "[args.state=load|domcontentloaded|networkidle]"),
    "wait_for_url": Op("debug", "args.pattern"),
    "wait_for_function": Op("debug", "code: until the JavaScript returns truthy"),
    "wait_for_event": Op("debug", "args.event: request, response, download, filechooser, popup"),
    "trace_start": Op("debug", "record a CDP trace"),
    "trace_stop": Op("debug", "[args.trace_path]"),
}

CORE = tuple(name for name, op in ACTIONS.items() if op.topic == "core")
TOPICS = tuple(dict.fromkeys(op.topic for op in ACTIONS.values()))

_ENGINE = {"hanzo.navigate", "hanzo.snapshot", "hanzo.read", "hanzo.act", "hanzo.wait"}
_REF = re.compile(r"^@?e\d+$")

LOOP = """The loop: snapshot, act on refs, snapshot again when the page changes.
  browser(action="navigate", url="https://example.com")
  browser(action="snapshot", interactive=true)     - button "Sign in" [ref=e2]
  browser(action="click", selector="@e2")
  browser(action="fill", selector="@e3", text="me@example.com")
  browser(action="press", key="Enter")
  browser(action="read", filter="pricing")         the page as markdown
  browser(action="screenshot", annotate=true)      labels [N] on the image = @eN
A ref stays valid while its element is on the page, across snapshots. After a
navigation, or when an element was removed, the ref is refused: snapshot again.
A click on an element covered by a consent banner, modal or overlay is refused
and names the cover: act on the cover, then snapshot again.
selector takes a ref (@e2) or a CSS selector. Parameters outside the core
schema go in args, e.g. browser(action="select", selector="@e4", args={"value": "Weekly"})."""


def _help(topic: Optional[str] = None) -> str:
    """The progressive half of the surface: the loop, then every action past the
    core by topic; ``topic`` narrows it to one (``core`` included)."""
    if topic and topic not in TOPICS:
        return f"No topic {topic!r}. Topics: {', '.join(TOPICS)}."
    lines = [] if topic else [LOOP, ""]
    for t in [topic] if topic else TOPICS[1:]:
        lines.append(t)
        for name, op in ACTIONS.items():
            if op.topic != t:
                continue
            only = "" if op.wire or name in ("help", "browsers") else "  (hanzo-browser)"
            lines.append(f"  {name:<18}{op.usage}{only}".rstrip())
    lines.append("")
    lines.append("(hanzo-browser): headless hanzo-browser CLI/CDP only, not the connected browser.")
    lines.append(f'browser(action="help", topic="…") shows one of: {", ".join(TOPICS)}.')
    return "\n".join(lines)


@dataclass
class BrowserState:
    """Track browser state for debugging and monitoring."""

    console_messages: list[dict] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    routes: dict[str, dict] = field(default_factory=dict)
    event_handlers: dict[str, list] = field(default_factory=dict)
    tracing: bool = False
    viewport: dict[str, int] = field(default_factory=lambda: {"width": 1440, "height": 900})


class BrowserPool:
    """Singleton native ``hanzo-browser`` client pool."""

    _instance: ClassVar[Optional["BrowserPool"]] = None
    _lock: ClassVar[asyncio.Lock] = asyncio.Lock()

    def __init__(self) -> None:
        self._client: Optional[HanzoBrowserClient] = None
        self._client_lock: asyncio.Lock = asyncio.Lock()
        self._headless: bool = True
        self._cdp_endpoint: Optional[str] = None
        self._initialized: bool = False
        self._state: BrowserState = BrowserState()
        self._device: Optional[str] = None

    @classmethod
    async def get_instance(cls) -> "BrowserPool":
        async with cls._lock:
            if cls._instance is None:
                cls._instance = BrowserPool()
            return cls._instance

    @classmethod
    async def shutdown(cls) -> None:
        async with cls._lock:
            if cls._instance is not None:
                await cls._instance.close()
                cls._instance = None

    async def _close_unlocked(self) -> None:
        if self._client is not None:
            try:
                await self._client.stop()
            except Exception as e:
                logger.warning(f"Error stopping hanzo-browser: {e}")
        self._client = None
        self._initialized = False
        self._state = BrowserState()

    async def ensure_client(
        self,
        headless: bool = True,
        cdp_endpoint: Optional[str] = None,
        device: Optional[str] = None,
    ) -> HanzoBrowserClient:
        async with self._client_lock:
            if not HANZO_BROWSER_AVAILABLE and not find_hanzo_browser_bin():
                raise RuntimeError(
                    "hanzo-browser CLI not installed. Install with: bun add -g @hanzo/browser"
                )
            needs_init = (
                not self._initialized
                or self._client is None
                or self._cdp_endpoint != cdp_endpoint
                or self._device != device
                or self._headless != headless
            )
            if needs_init:
                if self._client is not None:
                    await self._close_unlocked()
                self._headless = headless
                self._cdp_endpoint = cdp_endpoint
                self._device = device
                self._state = BrowserState()
                if device and device in DEVICES:
                    self._state.viewport = dict(DEVICES[device]["viewport"])
                self._client = HanzoBrowserClient(
                    headless=headless,
                    cdp_endpoint=cdp_endpoint,
                )
                if not cdp_endpoint:
                    await self._client.start()
                self._initialized = True
            assert self._client is not None
            return self._client

    async def close(self) -> None:
        async with self._client_lock:
            await self._close_unlocked()

    @property
    def state(self) -> BrowserState:
        return self._state


DESCRIPTION = """Drive a browser: the user's own, signed in, through the Hanzo extension (native hanzo-browser CLI/CDP when none is connected).

Loop: snapshot, act on a ref, snapshot again when the page changes.
  snapshot interactive=true        - button "Sign in" [ref=e2]
  click selector="@e2"   fill selector="@e3" text="me@x.com"   press key="Enter"
  read                             the page as markdown (outline=true, filter="…")
  screenshot annotate=true         every ref boxed, label [N] = @eN
selector takes a ref (@e2) or a CSS selector. A stale ref, or a click on an
element under a banner or modal, is refused with what to do next.

action="help" lists everything else (hover, select, check, scroll, back, cookies,
network, emulation, assertions …); their parameters go in args."""


def _answer(action: str, ext: dict[str, Any]) -> Union[str, dict[str, Any]]:
    """The extension's reply as the tool's: a refusal is an error, a tree or a
    page is plain text, an engine result is its fields."""
    text = ext.get("result")
    if isinstance(text, str) and text.startswith("ERR:"):
        return {"error": text[4:], "action": action}
    if isinstance(text, str) and ACTIONS[action].wire in _ENGINE:
        data = json.loads(text)
        if action == "snapshot":
            return f"{data['title']} — {data['url']} ({data['refs']} refs)\n{data['tree']}"
        if action == "read":
            return f"{data['title']} — {data['url']}\n\n{data['markdown']}"
        return {"success": True, **data}
    return {"success": True, "source": "extension", **ext}


def _js_sel(selector: str) -> str:
    return json.dumps(selector)


async def _eval_count(client: HanzoBrowserClient, sel: str, timeout: int) -> int:
    cnt = await client.evaluate(f"document.querySelectorAll({_js_sel(sel)}).length", timeout_ms=timeout)
    return int(cnt or 0)


async def _eval_get_text(client: HanzoBrowserClient, sel: str, timeout: int) -> str:
    txt = await client.evaluate(
        f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (!e) return ''; return ['input','textarea','select'].includes(e.localName) ? e.value : e.innerText; }})()",
        timeout_ms=timeout,
    )
    return str(txt or "")


async def _eval_get_attribute(
    client: HanzoBrowserClient, sel: str, attribute: str, timeout: int
) -> Any:
    return await client.evaluate(
        f"document.querySelector({_js_sel(sel)})?.getAttribute({json.dumps(attribute)}) ?? null",
        timeout_ms=timeout,
    )


async def _eval_is_visible(client: HanzoBrowserClient, sel: str, timeout: int) -> bool:
    vis = await client.evaluate(
        f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (!e) return false; const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none' && r.width > 0 && r.height > 0; }})()",
        timeout_ms=timeout,
    )
    return bool(vis)


async def _eval_is_enabled(client: HanzoBrowserClient, sel: str, timeout: int) -> bool:
    en = await client.evaluate(
        f"!(document.querySelector({_js_sel(sel)})?.disabled ?? true)",
        timeout_ms=timeout,
    )
    return bool(en)


async def _eval_is_checked(client: HanzoBrowserClient, sel: str, timeout: int) -> bool:
    chk = await client.evaluate(
        f"Boolean(document.querySelector({_js_sel(sel)})?.checked)",
        timeout_ms=timeout,
    )
    return bool(chk)


class BrowserTool(BaseTool):
    """A browser for agents: the user's own through the Hanzo extension, or
    native ``hanzo-browser`` CLI / CDP.

    The surface is progressive. The MCP schema carries the CORE actions and
    their parameters; ``help`` serves the rest from ACTIONS, whose parameters
    travel in ``args``.
    """

    name = "browser"

    def __init__(
        self,
        headless: bool = True,
        cdp_endpoint: Optional[str] = None,
        backend: Optional[str] = None,
    ):
        self.headless = headless
        self.cdp_endpoint = cdp_endpoint or os.environ.get("BROWSER_CDP_ENDPOINT")
        self.backend = backend or get_backend()
        self.timeout = 30000

    @property
    def description(self) -> str:
        return DESCRIPTION

    async def call(self, ctx, action: str, **kwargs) -> Union[str, dict[str, Any]]:
        """Execute browser action."""
        return await self.execute(action=action, **kwargs)

    async def execute(
        self,
        action: str,
        url: Optional[str] = None,
        selector: Optional[str] = None,
        target_selector: Optional[str] = None,
        text: Optional[str] = None,
        value: Optional[str] = None,
        key: Optional[str] = None,
        code: Optional[str] = None,
        html: Optional[str] = None,
        attribute: Optional[str] = None,
        interactive: bool = False,
        compact: bool = False,
        depth: Optional[int] = None,
        urls: bool = False,
        outline: bool = False,
        filter: Optional[str] = None,
        annotate: bool = False,
        topic: Optional[str] = None,
        index: Optional[int] = None,
        files: Optional[list[str]] = None,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: Optional[str] = None,
        delta_x: Optional[int] = None,
        delta_y: Optional[int] = None,
        direction: Optional[str] = None,
        distance: Optional[int] = None,
        scale: Optional[float] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        device: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        accuracy: Optional[float] = None,
        permission: Optional[str] = None,
        pattern: Optional[str] = None,
        response: Optional[Union[dict, str]] = None,
        status_code: Optional[int] = None,
        block: bool = False,
        state: Optional[str] = None,
        event: Optional[str] = None,
        expected: Optional[str] = None,
        not_: bool = False,
        timeout: Optional[int] = None,
        full_page: bool = False,
        path: Optional[str] = None,
        max_width: int = 1280,
        quality: int = 70,
        full_res: bool = False,
        tab_index: Optional[int] = None,
        tab_id: Optional[Union[str, int]] = None,
        client_id: Optional[str] = None,
        target_browser: Optional[str] = None,
        cdp_endpoint: Optional[str] = None,
        headless: Optional[bool] = None,
        cookies: Optional[list[dict]] = None,
        storage_type: Optional[str] = None,
        storage_data: Optional[dict] = None,
        auth_file: Optional[str] = None,
        accept: bool = True,
        prompt_text: Optional[str] = None,
        frame: Optional[str] = None,
        trace_path: Optional[str] = None,
        level: Optional[str] = None,
    ) -> Union[str, dict[str, Any]]:
        """Run one action: on the connected browser through the extension when
        it serves the action, else on native headless ``hanzo-browser``.

        snapshot, read and help answer text; everything else a dict.
        """
        spec = ACTIONS.get(action)
        if spec is None:
            return {"error": f"Unknown action {action!r}. Core: {', '.join(CORE)}. action=\"help\" lists the rest."}
        if action == "help":
            return _help(topic)

        pause = timeout
        timeout = timeout or self.timeout
        sel = selector
        by_ref = bool(sel and _REF.match(sel.strip()))
        detail = {"max_width": max_width, "quality": quality, "full_res": full_res}

        # === LOCAL ACTIONS ===
        if action == "browsers":
            from hanzo_tools.browser.zapd_consumer import get_consumer

            try:
                browsers = await asyncio.to_thread(get_consumer().browsers)
            except Exception as e:
                return {"error": str(e), "transport": "native-zap"}
            return {"success": True, "transport": "native-zap", "browsers": browsers, "count": len(browsers)}

        if action == "wait" and not sel and not text and pause:
            await asyncio.sleep(pause / 1000)
            return {"success": True, "waited_ms": pause}

        # === BiDi FAST-PATH (Firefox via WebDriver BiDi) ===
        bidi_target = target_browser or (self.backend if self.backend == "firefox" else None)
        if bidi_target == "firefox" and not by_ref and not annotate:
            bidi_res = await _bidi_dispatch(
                action, url=url, selector=sel, text=text, code=code, key=key, detail=detail
            )
            if bidi_res is not None:
                return bidi_res

        # === BACKEND-AWARE ROUTING ===
        backend = self.backend
        browser_filter = (
            target_browser or (backend if backend in ("firefox", "chrome") else None)
        )
        wire = "annotate" if action == "screenshot" and annotate else action
        if action == "scroll" and delta_x is None and delta_y is None:
            delta_y = 300

        if backend not in ("hanzo-browser", "headless") and spec.wire:
            ext_result = await _extension_command(
                wire,
                browser=browser_filter,
                tab_id=tab_id,
                client_id=client_id,
                detail=detail,
                path=path,
                url=url,
                selector=sel or ("html" if action == "get_html" else None),
                text=text,
                value=value,
                code=code,
                expression=code,
                full_page=full_page,
                key=key,
                index=index,
                tab_index=tab_index,
                timeout=pause,
                state=state,
                level=level,
                attribute=attribute,
                interactive=interactive,
                compact=compact,
                depth=depth,
                urls=urls,
                outline=outline,
                filter=filter,
                delta_x=delta_x,
                delta_y=delta_y,
            )
            if "error" not in ext_result:
                return _answer(action, ext_result)

            if (
                backend in ("firefox", "chrome", "extension")
                or by_ref
                or wire == "annotate"
                or await _check_extension(browser=browser_filter)
            ):
                return {"error": ext_result["error"], "action": action, "backend": backend}

        if by_ref:
            return {
                "error": f"{sel} is a snapshot ref, and refs come from the Hanzo extension; "
                "on headless hanzo-browser pass a CSS selector or run snapshot first.",
                "action": action,
            }
        if wire == "annotate":
            return {"error": "annotate labels refs, which come from the Hanzo extension.", "action": action}

        # === FALL BACK TO HANZO-BROWSER ===
        if not HANZO_BROWSER_AVAILABLE and not find_hanzo_browser_bin():
            ext_connected = await _check_extension(browser=browser_filter)
            if ext_connected:
                msg = (
                    f"Action '{action}' runs on headless hanzo-browser, which is not installed: "
                    "bun add -g @hanzo/browser"
                )
            else:
                msg = (
                    "No browser: the Hanzo extension is not connected and hanzo-browser is not installed. "
                    "Connect the extension, or: bun add -g @hanzo/browser"
                )
            return {"error": msg, "action": action}

        pool = await BrowserPool.get_instance()

        try:
            if action == "connect":
                endpoint = cdp_endpoint or self.cdp_endpoint
                if not endpoint:
                    return {"success": False, "error": "cdp_endpoint required", "action": action}
                client = await pool.ensure_client(headless=self.headless, cdp_endpoint=endpoint)
                cur = await client.evaluate("location.href", timeout_ms=timeout)
                return {"success": True, "connected": True, "endpoint": endpoint, "url": cur or client.current_url}

            if action == "emulate":
                if not device:
                    return {"success": False, "error": f"device required. Available: {list(DEVICES.keys())}", "action": action}
                if device not in DEVICES:
                    return {"success": False, "error": f"Unknown device. Available: {list(DEVICES.keys())}", "action": action}
                return {
                    "success": False,
                    "error": "Device emulation requires CDP Emulation.setDeviceMetricsOverride via the `cdp` tool or connected Hanzo extension.",
                    "action": action,
                }

            if action == "close":
                await pool.close()
                return {"success": True, "closed": True}

            client = await pool.ensure_client(
                headless=self.headless,
                cdp_endpoint=self.cdp_endpoint,
                device=device,
            )

            # === Navigation ===
            if action == "navigate":
                if not url:
                    return {"error": "url required"}
                res = await client.navigate(url, timeout_ms=timeout)
                return {"success": True, "source": "hanzo-browser", "url": res.get("url", url), "title": res.get("title", "")}

            elif action == "set_content":
                if not html:
                    return {"error": "html required"}
                await client.evaluate(f"document.open(); document.write({json.dumps(html)}); document.close(); true", timeout_ms=timeout)
                return {"success": True, "set_content": True}

            elif action == "url":
                cur = await client.evaluate("location.href", timeout_ms=timeout)
                return {"success": True, "url": cur}

            elif action == "title":
                return {"success": True, "title": await client.evaluate("document.title", timeout_ms=timeout)}

            elif action == "reload":
                await client.evaluate("location.reload(); true", timeout_ms=timeout)
                return {"success": True, "url": client.current_url}

            elif action == "go_back":
                await client.evaluate("history.back(); true", timeout_ms=timeout)
                return {"success": True, "navigated": True}

            elif action == "go_forward":
                await client.evaluate("history.forward(); true", timeout_ms=timeout)
                return {"success": True, "navigated": True}

            # === Input ===
            elif action == "click":
                if not sel:
                    return {"error": "selector required"}
                await client.click(sel, timeout_ms=timeout)
                return {"success": True, "clicked": sel}

            elif action == "dblclick":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(
                    f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (!e) throw new Error('not found'); e.dispatchEvent(new MouseEvent('dblclick', {{bubbles: true}})); return true; }})()",
                    timeout_ms=timeout,
                )
                return {"success": True, "double_clicked": sel}

            elif action == "type":
                if text is None:
                    return {"error": "text required"}
                await client.type(text, selector=sel, timeout_ms=timeout)
                return {"success": True, "typed": len(text), "selector": sel}

            elif action == "fill":
                if not sel or text is None:
                    return {"error": "selector and text required"}
                await client.fill(sel, text, timeout_ms=timeout)
                return {"success": True, "filled": sel}

            elif action == "press":
                if not key:
                    return {"error": "key required"}
                await client.press(key, selector=sel, timeout_ms=timeout)
                return {"success": True, "pressed": key}

            # === Forms ===
            elif action == "select":
                if not sel or value is None:
                    return {"error": "selector and value required"}
                wanted = value if isinstance(value, list) else [value]
                selected = await client.evaluate(
                    f"(() => {{ const e = document.querySelector({_js_sel(sel)});"
                    " if (!e) throw new Error('Element not found');"
                    f" const wanted = {json.dumps([str(w) for w in wanted])};"
                    " const opts = Array.from(e.options || []);"
                    " const matched = [];"
                    " for (const o of opts) {"
                    "   const hit = wanted.includes(o.value) || wanted.includes((o.text || '').trim()) || wanted.includes((o.label || '').trim());"
                    "   if (e.multiple) { o.selected = hit; if (hit) matched.push(o.value); }"
                    "   else if (hit && matched.length === 0) { o.selected = true; e.value = o.value; matched.push(o.value); }"
                    " }"
                    " if (matched.length === 0) throw new Error('Option not found: ' + wanted.join(', '));"
                    " e.dispatchEvent(new Event('input', {bubbles: true}));"
                    " e.dispatchEvent(new Event('change', {bubbles: true}));"
                    " return matched; })()",
                    timeout_ms=timeout,
                )
                return {"success": True, "selected": selected}

            elif action == "check":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(
                    f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (!e) throw new Error('not found'); e.checked = true; e.dispatchEvent(new Event('change', {{bubbles: true}})); return true; }})()",
                    timeout_ms=timeout,
                )
                return {"success": True, "checked": sel}

            elif action == "uncheck":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(
                    f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (!e) throw new Error('not found'); e.checked = false; e.dispatchEvent(new Event('change', {{bubbles: true}})); return true; }})()",
                    timeout_ms=timeout,
                )
                return {"success": True, "unchecked": sel}

            elif action == "upload":
                if not sel or not files:
                    return {"error": "selector and files required"}
                return {"error": "upload requires an interactive file chooser or CDP DOM.setFileInputFiles via `cdp` tool", "action": action}

            # === Mouse / Touch ===
            elif action == "hover":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(
                    f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (!e) throw new Error('not found'); e.dispatchEvent(new MouseEvent('mouseover', {{bubbles: true}})); return true; }})()",
                    timeout_ms=timeout,
                )
                return {"success": True, "hovered": sel}

            elif action == "drag":
                if not sel or not target_selector:
                    return {"error": "selector and target_selector required"}
                await client.evaluate(
                    f"(() => {{ const a = document.querySelector({_js_sel(sel)}), b = document.querySelector({_js_sel(target_selector)}); if (!a || !b) throw new Error('not found'); a.dispatchEvent(new DragEvent('dragstart', {{bubbles: true}})); b.dispatchEvent(new DragEvent('drop', {{bubbles: true}})); return true; }})()",
                    timeout_ms=timeout,
                )
                return {"success": True, "dragged": sel, "to": target_selector}

            elif action == "mouse_move":
                if x is None or y is None:
                    return {"error": "x and y required"}
                await client.evaluate(
                    f"document.dispatchEvent(new MouseEvent('mousemove', {{clientX: {x}, clientY: {y}, bubbles: true}})); true",
                    timeout_ms=timeout,
                )
                return {"success": True, "moved_to": {"x": x, "y": y}}

            elif action == "mouse_down":
                btn_name = button or "left"
                btn_code = {"left": 0, "middle": 1, "wheel": 1, "right": 2}.get(btn_name, 0)
                mx, my = (int(x), int(y)) if (x is not None and y is not None) else (0, 0)
                target_expr = (
                    f"(document.elementFromPoint({mx}, {my}) || document)"
                    if (x is not None and y is not None)
                    else "document"
                )
                await client.evaluate(
                    f"{target_expr}.dispatchEvent(new MouseEvent('mousedown', {{bubbles: true, cancelable: true, clientX: {mx}, clientY: {my}, button: {btn_code}}})); true",
                    timeout_ms=timeout,
                )
                return {"success": True, "button_down": btn_name, **({"x": mx, "y": my} if x is not None and y is not None else {})}

            elif action == "mouse_up":
                btn_name = button or "left"
                btn_code = {"left": 0, "middle": 1, "wheel": 1, "right": 2}.get(btn_name, 0)
                mx, my = (int(x), int(y)) if (x is not None and y is not None) else (0, 0)
                target_expr = (
                    f"(document.elementFromPoint({mx}, {my}) || document)"
                    if (x is not None and y is not None)
                    else "document"
                )
                await client.evaluate(
                    f"{target_expr}.dispatchEvent(new MouseEvent('mouseup', {{bubbles: true, cancelable: true, clientX: {mx}, clientY: {my}, button: {btn_code}}})); true",
                    timeout_ms=timeout,
                )
                return {"success": True, "button_up": btn_name, **({"x": mx, "y": my} if x is not None and y is not None else {})}

            elif action == "scroll":
                dx, dy = delta_x or 0, delta_y or 0
                if sel:
                    await client.evaluate(f"document.querySelector({_js_sel(sel)})?.scrollBy({dx}, {dy}); true", timeout_ms=timeout)
                else:
                    await client.evaluate(f"window.scrollBy({dx}, {dy}); true", timeout_ms=timeout)
                return {"success": True, "scrolled": {"delta_x": dx, "delta_y": dy}}

            elif action == "scroll_into_view":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(f"document.querySelector({_js_sel(sel)})?.scrollIntoView(); true", timeout_ms=timeout)
                return {"success": True, "scrolled_to": sel}

            elif action == "tap":
                if not sel:
                    return {"error": "selector required"}
                await client.click(sel, timeout_ms=timeout)
                return {"success": True, "tapped": sel}

            elif action == "swipe":
                if not sel or not direction:
                    return {"error": "selector and direction required"}
                dist = distance or 200
                offsets = {"left": (-dist, 0), "right": (dist, 0), "up": (0, -dist), "down": (0, dist)}
                dx, dy = offsets.get(direction, (0, 0))
                await client.evaluate(f"document.querySelector({_js_sel(sel)})?.scrollBy({dx}, {dy}); true", timeout_ms=timeout)
                return {"success": True, "swiped": sel, "direction": direction}

            elif action == "pinch":
                if not sel:
                    return {"error": "selector required"}
                zoom = scale or 0.5
                delta = -100 if zoom > 1 else 100
                await client.evaluate(
                    f"document.querySelector({_js_sel(sel)})?.dispatchEvent(new WheelEvent('wheel', {{deltaY: {delta}, ctrlKey: true, bubbles: true}})); true",
                    timeout_ms=timeout,
                )
                return {"success": True, "pinched": sel, "scale": zoom}

            # === Content Extraction & State Checks ===
            elif action == "count":
                if not sel:
                    return {"error": "selector required"}
                return {"success": True, "count": await _eval_count(client, sel, timeout)}

            elif action == "get_text":
                if not sel:
                    return {"error": "selector required"}
                return {"success": True, "text": await _eval_get_text(client, sel, timeout)}

            elif action == "get_attribute":
                if not sel or not attribute:
                    return {"error": "selector and attribute required"}
                val = await _eval_get_attribute(client, sel, attribute, timeout)
                return {"success": True, "attribute": attribute, "value": val}

            elif action == "get_html":
                expr = (
                    f"document.querySelector({_js_sel(sel)})?.innerHTML ?? ''"
                    if sel
                    else "document.documentElement.outerHTML"
                )
                return {"success": True, "html": await client.evaluate(expr, timeout_ms=timeout)}

            elif action == "get_bounding_box":
                if not sel:
                    return {"error": "selector required"}
                box = await client.evaluate(
                    f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (!e) return null; const r = e.getBoundingClientRect(); return {{x: r.x, y: r.y, width: r.width, height: r.height}}; }})()",
                    timeout_ms=timeout,
                )
                return {"success": True, "bounding_box": box} if box else {"error": "Element not visible"}

            elif action == "is_visible":
                if not sel:
                    return {"error": "selector required"}
                return {"success": True, "visible": await _eval_is_visible(client, sel, timeout)}

            elif action == "is_enabled":
                if not sel:
                    return {"error": "selector required"}
                return {"success": True, "enabled": await _eval_is_enabled(client, sel, timeout)}

            elif action == "is_editable":
                if not sel:
                    return {"error": "selector required"}
                ed = await client.evaluate(
                    f"(() => {{ const e = document.querySelector({_js_sel(sel)}); return Boolean(e && !e.disabled && !e.readOnly); }})()",
                    timeout_ms=timeout,
                )
                return {"success": True, "editable": bool(ed)}

            elif action == "is_checked":
                if not sel:
                    return {"error": "selector required"}
                return {"success": True, "checked": await _eval_is_checked(client, sel, timeout)}

            # === Assertions (expect_*) ===
            elif action.startswith("expect_"):
                if action == "expect_url":
                    pat = expected or url or pattern
                    if not pat:
                        return {"error": "expected URL pattern required"}
                    cur = str(await client.evaluate("location.href", timeout_ms=timeout))
                    matched = fnmatch.fnmatch(cur, pat) if "*" in pat else cur == pat
                    passed = (not matched) if not_ else matched
                    return {"success": passed, "assertion": "url", "passed": passed, "actual": cur}

                elif action == "expect_title":
                    pat = expected or text
                    if not pat:
                        return {"error": "expected title required"}
                    cur = str(await client.evaluate("document.title", timeout_ms=timeout))
                    matched = fnmatch.fnmatch(cur, pat) if "*" in pat else cur == pat
                    passed = (not matched) if not_ else matched
                    return {"success": passed, "assertion": "title", "passed": passed, "actual": cur}

                elif not sel:
                    return {"error": "selector required for element assertions"}

                assertion_type = action.replace("expect_", "")
                if assertion_type == "visible":
                    actual = await _eval_is_visible(client, sel, timeout)
                    passed = (not actual) if not_ else actual
                elif assertion_type == "hidden":
                    actual = not await _eval_is_visible(client, sel, timeout)
                    passed = (not actual) if not_ else actual
                elif assertion_type == "enabled":
                    actual = await _eval_is_enabled(client, sel, timeout)
                    passed = (not actual) if not_ else actual
                elif assertion_type == "checked":
                    actual = await _eval_is_checked(client, sel, timeout)
                    passed = (not actual) if not_ else actual
                elif assertion_type == "text":
                    exp = expected or text
                    if not exp:
                        return {"error": "expected text required"}
                    actual = await _eval_get_text(client, sel, timeout)
                    matched = exp in actual
                    passed = (not matched) if not_ else matched
                elif assertion_type == "value":
                    exp = expected or value
                    if not exp:
                        return {"error": "expected value required"}
                    actual = str(await client.evaluate(f"document.querySelector({_js_sel(sel)})?.value ?? ''", timeout_ms=timeout))
                    matched = actual == exp
                    passed = (not matched) if not_ else matched
                elif assertion_type == "count":
                    if index is None:
                        return {"error": "index (expected count) required"}
                    actual = await _eval_count(client, sel, timeout)
                    matched = actual == index
                    passed = (not matched) if not_ else matched
                elif assertion_type == "attribute":
                    if not attribute or not expected:
                        return {"error": "attribute and expected required"}
                    actual = await _eval_get_attribute(client, sel, attribute, timeout)
                    matched = actual == expected
                    passed = (not matched) if not_ else matched
                else:
                    return {"error": f"Unknown assertion: {assertion_type}"}
                return {"success": passed, "assertion": assertion_type, "passed": passed, "selector": sel}

            # === Page Actions ===
            elif action == "screenshot":
                data = await client.screenshot(path=path, full_page=full_page, timeout_ms=timeout)
                return {**capture(data, fmt="png", path=path, **detail), "source": "hanzo-browser"}

            elif action == "pdf":
                return {"success": False, "error": "pdf printing uses CDP Page.printToPDF via the `cdp` tool", "action": action}

            elif action == "snapshot":
                res = await client.snapshot(interactive=interactive, compact=compact, selector=sel, timeout_ms=timeout)
                tree = res.get("tree") or res.get("snapshot") or res.get("text") or json.dumps(res)
                return f"{res.get('title', '')} — {res.get('url', client.current_url)} (hanzo-browser)\n{tree}"

            elif action == "read":
                res = await client.read(selector=sel, timeout_ms=timeout)
                md = res.get("markdown") or res.get("text") or json.dumps(res)
                return f"{res.get('title', '')} — {res.get('url', client.current_url)}\n\n{md}"

            elif action == "evaluate":
                if not code:
                    return {"error": "code required"}
                return {"success": True, "source": "hanzo-browser", "result": await client.evaluate(code, timeout_ms=timeout)}

            elif action == "focus":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(f"document.querySelector({_js_sel(sel)})?.focus(); true", timeout_ms=timeout)
                return {"success": True, "focused": sel}

            elif action == "blur":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(f"document.querySelector({_js_sel(sel)})?.blur(); true", timeout_ms=timeout)
                return {"success": True, "blurred": sel}

            elif action == "highlight":
                if not sel:
                    return {"error": "selector required"}
                await client.evaluate(f"(() => {{ const e = document.querySelector({_js_sel(sel)}); if (e) e.style.outline = '2px solid #f59e0b'; return Boolean(e); }})()", timeout_ms=timeout)
                return {"success": True, "highlighted": sel}

            # === Wait Primitives ===
            elif action == "wait":
                deadline = asyncio.get_running_loop().time() + timeout / 1000.0
                while asyncio.get_running_loop().time() < deadline:
                    if sel:
                        vis = await _eval_is_visible(client, sel, 5000)
                        if (state == "hidden" and not vis) or (state != "hidden" and vis):
                            return {"success": True, "met": True}
                    elif text:
                        has = bool(await client.evaluate(f"(document.body?.innerText || '').includes({json.dumps(text)})", timeout_ms=5000))
                        if (state == "hidden" and not has) or (state != "hidden" and has):
                            return {"success": True, "met": True}
                    else:
                        ready = await client.evaluate("document.readyState === 'complete'", timeout_ms=5000)
                        if ready:
                            return {"success": True, "loaded": True}
                    await asyncio.sleep(0.1)
                return {"success": False, "error": f"Timed out waiting after {timeout}ms", "action": action}

            elif action == "wait_for_load":
                desired = state or "load"
                expr = (
                    "document.readyState !== 'loading'"
                    if desired == "domcontentloaded"
                    else "document.readyState === 'complete'"
                )
                deadline = asyncio.get_running_loop().time() + timeout / 1000.0
                while asyncio.get_running_loop().time() < deadline:
                    if await client.evaluate(expr, timeout_ms=5000):
                        return {"success": True, "state": desired}
                    await asyncio.sleep(0.1)
                return {"success": False, "error": f"Timed out waiting for load state {desired!r} after {timeout}ms", "action": action}

            elif action == "wait_for_url":
                pat = pattern or url
                if not pat:
                    return {"success": False, "error": "pattern or url required", "action": action}
                deadline = asyncio.get_running_loop().time() + timeout / 1000.0
                while asyncio.get_running_loop().time() < deadline:
                    cur = str(await client.evaluate("location.href", timeout_ms=5000) or "")
                    if fnmatch.fnmatch(cur, pat) if "*" in pat else pat in cur:
                        return {"success": True, "url": cur}
                    await asyncio.sleep(0.1)
                return {"success": False, "error": f"Timed out waiting for URL {pat!r}", "action": action}

            elif action == "wait_for_function":
                if not code:
                    return {"success": False, "error": "code (JavaScript function) required", "action": action}
                deadline = asyncio.get_running_loop().time() + timeout / 1000.0
                while asyncio.get_running_loop().time() < deadline:
                    if await client.evaluate(code, timeout_ms=5000):
                        return {"success": True, "function_returned_truthy": True}
                    await asyncio.sleep(0.1)
                return {"success": False, "error": f"Timed out waiting for function after {timeout}ms", "action": action}

            elif action == "wait_for_event":
                return {"success": False, "error": f"wait_for_event({event!r}) requires CDP event subscription via the `cdp` tool", "action": action}

            elif action == "wait_for_request":
                return {"success": False, "error": f"wait_for_request({pattern!r}) requires CDP Network events via the `cdp` tool", "action": action}

            elif action == "wait_for_response":
                return {"success": False, "error": f"wait_for_response({pattern!r}) requires CDP Network events via the `cdp` tool", "action": action}

            # === Viewport / Emulation ===
            elif action == "viewport":
                if width is None or height is None:
                    dims = await client.evaluate("({width: window.innerWidth, height: window.innerHeight})", timeout_ms=timeout)
                    return {"success": True, "viewport": dims if isinstance(dims, dict) else pool.state.viewport}
                return {
                    "success": False,
                    "error": "Setting viewport size in headless hanzo-browser requires CDP Emulation.setDeviceMetricsOverride via the `cdp` tool or connected Hanzo extension.",
                    "action": action,
                }

            elif action == "geolocation":
                if latitude is None or longitude is None:
                    return {"success": False, "error": "latitude and longitude required", "action": action}
                return {
                    "success": False,
                    "error": "Action 'geolocation' requires CDP Emulation.setGeolocationOverride via the `cdp` tool or connected Hanzo extension.",
                    "action": action,
                }

            elif action == "permissions":
                if not permission:
                    return {"success": False, "error": "permission required", "action": action}
                return {
                    "success": False,
                    "error": "Action 'permissions' requires CDP Browser.grantPermissions via the `cdp` tool or connected Hanzo extension.",
                    "action": action,
                }

            # === Network ===
            elif action == "route":
                if not pattern:
                    return {"success": False, "error": "pattern required", "action": action}
                return {
                    "success": False,
                    "error": "Action 'route' requires CDP Fetch.enable interception via the `cdp` tool or connected Hanzo extension.",
                    "action": action,
                }

            elif action == "unroute":
                if not pattern:
                    return {"success": False, "error": "pattern required", "action": action}
                return {
                    "success": False,
                    "error": "Action 'unroute' requires CDP Fetch.disable interception via the `cdp` tool or connected Hanzo extension.",
                    "action": action,
                }

            # === Storage ===
            elif action == "cookies":
                if cookies:
                    for c in cookies:
                        if "name" in c and "value" in c:
                            await client.evaluate(
                                f"document.cookie = {json.dumps(str(c['name']) + '=' + str(c['value']))}; true",
                                timeout_ms=timeout,
                            )
                    return {"success": True, "set_cookies": len(cookies)}
                raw = await client.evaluate("document.cookie", timeout_ms=timeout)
                return {"success": True, "cookies": raw}

            elif action == "clear_cookies":
                await client.evaluate(
                    "document.cookie.split(';').forEach(c => { document.cookie = c.replace(/^ +/, '').replace(/=.*/, '=;expires=' + new Date(0).toUTCString() + ';path=/'); }); true",
                    timeout_ms=timeout,
                )
                return {"success": True, "cleared_cookies": True}

            elif action == "storage":
                st = storage_type or "local"
                store = "localStorage" if st == "local" else "sessionStorage"
                if storage_data:
                    for k, v in storage_data.items():
                        val = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
                        await client.evaluate(f"{store}.setItem({json.dumps(k)}, {json.dumps(val)}); true", timeout_ms=timeout)
                    return {"success": True, "set_keys": list(storage_data.keys())}
                return {"success": True, "data": await client.evaluate(f"Object.fromEntries(Object.entries({store}))", timeout_ms=timeout)}

            elif action == "storage_state":
                if not auth_file:
                    return {"success": False, "error": "auth_file required", "action": action}
                p = Path(auth_file)
                if p.exists():
                    loaded = json.loads(p.read_text(encoding="utf-8"))
                    applied_cookies = 0
                    raw_cookies = loaded.get("cookies")
                    if isinstance(raw_cookies, str) and raw_cookies.strip():
                        for pair in raw_cookies.split(";"):
                            pair = pair.strip()
                            if "=" in pair:
                                await client.evaluate(f"document.cookie = {json.dumps(pair)}; true", timeout_ms=timeout)
                                applied_cookies += 1
                    elif isinstance(raw_cookies, list):
                        for c in raw_cookies:
                            if isinstance(c, dict) and "name" in c and "value" in c:
                                await client.evaluate(
                                    f"document.cookie = {json.dumps(str(c['name']) + '=' + str(c['value']))}; true",
                                    timeout_ms=timeout,
                                )
                                applied_cookies += 1
                    applied_storage = 0
                    raw_ls = loaded.get("localStorage")
                    if isinstance(raw_ls, dict):
                        for k, v in raw_ls.items():
                            val = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
                            await client.evaluate(
                                f"localStorage.setItem({json.dumps(str(k))}, {json.dumps(val)}); true",
                                timeout_ms=timeout,
                            )
                            applied_storage += 1
                    return {
                        "success": True,
                        "loaded": auth_file,
                        "cookies_applied": applied_cookies,
                        "localStorage_applied": applied_storage,
                    }
                data = {
                    "cookies": await client.evaluate("document.cookie", timeout_ms=timeout) or "",
                    "localStorage": await client.evaluate("Object.fromEntries(Object.entries(localStorage))", timeout_ms=timeout) or {},
                }
                p.write_text(json.dumps(data, indent=2), encoding="utf-8")
                return {"success": True, "saved": auth_file}

            # === Dialog / File Chooser / Download / Console / Errors ===
            elif action == "dialog":
                return {"success": False, "error": "Action 'dialog' requires CDP Page.handleJavaScriptDialog via the `cdp` tool or connected Hanzo extension.", "action": action}

            elif action == "file_chooser":
                return {"success": False, "error": "Action 'file_chooser' requires CDP DOM.setFileInputFiles via the `cdp` tool or connected Hanzo extension.", "action": action}

            elif action == "download":
                return {"success": False, "error": "Action 'download' requires CDP Browser.setDownloadBehavior via the `cdp` tool or connected Hanzo extension.", "action": action}

            elif action == "console":
                return {"success": False, "error": "Action 'console' requires a live extension or CDP Runtime.consoleAPICalled subscription via the `cdp` tool.", "action": action}

            elif action == "errors":
                return {"success": False, "error": "Action 'errors' requires a live extension or CDP Runtime.exceptionThrown subscription via the `cdp` tool.", "action": action}

            # === Tabs / Session / Debug ===
            elif action == "new_tab":
                return {"success": False, "error": "Action 'new_tab' requires a connected Hanzo extension or CDP Target.createTarget via the `cdp` tool.", "action": action}

            elif action == "new_context":
                if device:
                    return {
                        "success": False,
                        "error": "Device emulation on new_context requires CDP Emulation.setDeviceMetricsOverride via the `cdp` tool or connected Hanzo extension.",
                        "action": action,
                    }
                await pool.close()
                client = await pool.ensure_client(headless=self.headless, cdp_endpoint=self.cdp_endpoint)
                if url:
                    await client.navigate(url, timeout_ms=timeout)
                return {"success": True, "context": "new", "isolated": True, "url": client.current_url}

            elif action == "close_tab":
                return {"success": False, "error": "Action 'close_tab' requires a connected Hanzo extension or CDP Target.closeTarget via the `cdp` tool.", "action": action}

            elif action == "select_tab":
                if tab_index is None:
                    return {"success": False, "error": "args.tab_index required", "action": action}
                return {"success": False, "error": "Action 'select_tab' requires a connected Hanzo extension or CDP Target.activateTarget via the `cdp` tool.", "action": action}

            elif action == "tabs":
                return {"success": True, "source": "hanzo-browser", **(await client.tabs(timeout_ms=timeout))}

            elif action == "set_headless":
                new_headless = headless if headless is not None else not pool._headless
                old_mode = "headless" if pool._headless else "headed"
                await pool.close()
                self.headless = new_headless
                await pool.ensure_client(headless=new_headless, cdp_endpoint=self.cdp_endpoint)
                return {"success": True, "previous_mode": old_mode, "current_mode": "headless" if new_headless else "headed"}

            elif action == "status":
                st = await client.status()
                return {"success": True, "source": "hanzo-browser", "initialized": pool._initialized, "headless": pool._headless, "device": pool._device, **st}

            elif action == "trace_start":
                return {"success": False, "error": "Action 'trace_start' requires CDP Tracing.start via the `cdp` tool or connected Hanzo extension.", "action": action}

            elif action == "trace_stop":
                return {"success": False, "error": "Action 'trace_stop' requires CDP Tracing.end via the `cdp` tool or connected Hanzo extension.", "action": action}

            else:
                return {"error": f"Unknown action: {action}"}

        except Exception as e:
            logger.exception(f"Browser action failed: {action}")
            return {"error": str(e), "action": action}

    def register(self, mcp_server: FastMCP) -> None:
        """Register the browser tool: the core parameters typed, the rest in ``args``."""
        tool_instance = self

        @mcp_server.tool(name=self.name, description=self.description)
        async def browser(
            action: Annotated[str, Field(description=f"{', '.join(CORE)}; help lists the rest")],
            selector: Annotated[Optional[str], Field(description="Element: a snapshot ref (@e2) or a CSS selector")] = None,
            url: Annotated[Optional[str], Field(description="navigate: the URL")] = None,
            text: Annotated[Optional[str], Field(description="fill/type: the text; wait: text to appear")] = None,
            key: Annotated[Optional[str], Field(description="press: Enter, Tab, Escape, ArrowDown, Control+a")] = None,
            code: Annotated[Optional[str], Field(description="evaluate: JavaScript")] = None,
            interactive: Annotated[bool, Field(description="snapshot: interactive elements only, flat")] = False,
            compact: Annotated[bool, Field(description="snapshot: drop empty structure")] = False,
            depth: Annotated[Optional[int], Field(description="snapshot: tree depth limit")] = None,
            outline: Annotated[bool, Field(description="read: headings only")] = False,
            filter: Annotated[Optional[str], Field(description="read: only sections that mention this")] = None,
            annotate: Annotated[bool, Field(description="screenshot: box every ref, label [N] = @eN")] = False,
            timeout: Annotated[Optional[int], Field(description="wait: milliseconds")] = None,
            tab_id: Annotated[Optional[str], Field(description="Tab from tabs; default the active tab")] = None,
            target_browser: Annotated[Optional[str], Field(description="chrome | firefox, when several are connected")] = None,
            topic: Annotated[Optional[str], Field(description="help: one topic")] = None,
            args: Annotated[Optional[dict], Field(description="Parameters of non-core actions, as help names them")] = None,
        ) -> Any:
            extra = dict(args or {})
            unknown = sorted(set(extra) - _ARGS)
            if unknown:
                return _result_to_mcp({"error": f"Unknown args {unknown}. Typed parameters go outside args; action=\"help\" names each action's args."})
            result = await tool_instance.execute(
                action=action, selector=selector, url=url, text=text, key=key, code=code,
                interactive=interactive, compact=compact, depth=depth, outline=outline, filter=filter,
                annotate=annotate, timeout=timeout, tab_id=tab_id, target_browser=target_browser, topic=topic,
                **extra,
            )
            return result if isinstance(result, str) else _result_to_mcp(result)


_ARGS = frozenset(inspect.signature(BrowserTool.execute).parameters) - {
    "self", "action", "selector", "url", "text", "key", "code", "interactive", "compact", "depth",
    "outline", "filter", "annotate", "timeout", "tab_id", "target_browser", "topic",
}


def create_browser_tool(
    headless: bool = True,
    cdp_endpoint: Optional[str] = None,
    backend: Optional[str] = None,
) -> BrowserTool:
    """Create a browser tool instance."""
    return BrowserTool(headless=headless, cdp_endpoint=cdp_endpoint, backend=backend)


async def launch_browser_server(port: int = 9222, headless: bool = False) -> str:
    """Launch a persistent native ``hanzo-browser`` server for cross-MCP sharing."""
    endpoint = f"http://127.0.0.1:{port}"
    client = HanzoBrowserClient(headless=headless, cdp_endpoint=endpoint)
    await client.start()
    logger.info(f"Browser server launched via hanzo-browser at {endpoint}")
    return endpoint


browser_tool = BrowserTool()
