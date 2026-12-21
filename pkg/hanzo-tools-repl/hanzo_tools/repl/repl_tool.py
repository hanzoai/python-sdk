"""Persistent stateful workspace REPL tool (`repl`) aligned with Hanzo CLI / MCP / Gen.

Canonical multi-language REPL (`lang: "py" | "ts" | "js" | "rs" | "go" | "cpp" | "sh"`,
default `"py"`, explicitly rejecting `"p"` and unknown identifiers):
- `py`: persistent Python 3 worker with NDJSON sentinel framing, warm globals,
  stdout/stderr capture, last-expression `repr`, and structured tracebacks.
- `js` / `ts`: persistent Node.js `vm.createContext` worker keeping bindings warm across turns.
- `sh`: persistent `/bin/sh` subshell with randomized sentinel framing keeping cwd and env warm.
- `rs` / `go` / `cpp`: cached incremental scratch runners under a per-session temp directory.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
import uuid

try:
    from jupyter_client import KernelManager as JupyterKernelManager
    from jupyter_client.asynchronous import AsyncKernelClient

    JUPYTER_AVAILABLE = True
except ImportError:
    JUPYTER_AVAILABLE = False
    JupyterKernelManager = None
    AsyncKernelClient = None

try:
    from hanzo_tools.core import BaseTool
except ImportError:

    class BaseTool:  # type: ignore[no-redef]
        """Minimal fallback base when hanzo-tools-core is not installed."""

        name: str = ""
        description: str = ""

        def __init__(self) -> None:
            pass


REPL_LANGS: tuple[str, ...] = ("py", "ts", "js", "rs", "go", "cpp", "sh")
DEFAULT_LANG = "py"
DEFAULT_TIMEOUT_SECS = 30
MAX_TIMEOUT_SECS = 300
MAX_OUTPUT_BYTES = 64 * 1024
_FRAME_PREFIX = "__HANZO_REPL_FRAME_7f3a__:"
_ALLOWED_ARGS = frozenset({"code", "lang", "reset", "timeout_secs", "cwd"})

# Canonical language code -> Jupyter kernel mapping (strictly keyed by REPL_LANGS).
LANGUAGE_KERNELS: dict[str, str] = {
    "py": "python3",
    "ts": "tslab",
    "js": "tslab",
    "rs": "evcxr",
    "go": "gophernotes",
    "cpp": "xcpp17",
    "sh": "bash",
}

REPL_DESCRIPTION = (
    'Run stateful code in a persistent workspace REPL '
    '(py default; ts, js, rs, go, cpp, sh). Rejects "p" and unknown languages.'
)

REPL_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "code": {
            "type": "string",
            "description": "Source code to execute in the workspace REPL.",
        },
        "lang": {
            "type": "string",
            "enum": list(REPL_LANGS),
            "default": DEFAULT_LANG,
            "description": 'REPL language (default: "py"; "p" is explicitly rejected).',
        },
        "reset": {
            "type": "boolean",
            "default": False,
            "description": "Reset persistent session state for this language before executing.",
        },
        "timeout_secs": {
            "type": "integer",
            "minimum": 1,
            "description": "Per-call timeout in seconds (default: 30, max: 300).",
        },
        "cwd": {
            "type": "string",
            "description": "Optional working directory for execution.",
        },
    },
    "required": ["code"],
    "additionalProperties": False,
}

_PY_DRIVER = f"""
import ast, contextlib, io, json, sys, traceback

PREFIX = {_FRAME_PREFIX!r}
G = {{"__name__": "__main__"}}
sys.path.insert(0, ".")

def run_cell(code):
    out = io.StringIO()
    err = io.StringIO()
    exit_code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            tree = ast.parse(code, mode="exec")
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last = ast.Expression(tree.body.pop().value)
                if tree.body:
                    exec(compile(tree, "<repl>", "exec"), G, G)
                val = eval(compile(last, "<repl>", "eval"), G, G)
                if val is not None:
                    print(repr(val))
            else:
                exec(compile(tree, "<repl>", "exec"), G, G)
        except SystemExit as e:
            exit_code = int(e.code) if isinstance(e.code, int) else (0 if e.code is None else 1)
        except BaseException:
            exit_code = 1
            traceback.print_exc(file=err)
    return {{"exit_code": exit_code, "stdout": out.getvalue(), "stderr": err.getvalue()}}

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    req = json.loads(raw)
    res = run_cell(req.get("code", ""))
    sys.__stdout__.write(PREFIX + json.dumps(res) + "\\n")
    sys.__stdout__.flush()
"""

_NODE_DRIVER = f"""
const readline = require("node:readline");
const util = require("node:util");
const vm = require("node:vm");
const moduleMod = require("node:module");

const PREFIX = {_FRAME_PREFIX!r};
const IS_TS = process.env.HANZO_REPL_IS_TS === "1";
const ctx = vm.createContext({{
  console: {{}},
  process,
  Buffer,
  URL,
  URLSearchParams,
  setTimeout,
  clearTimeout,
  require,
}});

const rl = readline.createInterface({{ input: process.stdin, crlfDelay: Infinity }});
rl.on("line", (line) => {{
  const trimmed = line.trim();
  if (!trimmed) return;
  let out = "";
  let err = "";
  let exit_code = 0;
  ctx.console = {{
    log: (...a) => {{ out += util.format(...a) + "\\n"; }},
    info: (...a) => {{ out += util.format(...a) + "\\n"; }},
    warn: (...a) => {{ err += util.format(...a) + "\\n"; }},
    error: (...a) => {{ err += util.format(...a) + "\\n"; }},
  }};
  try {{
    const req = JSON.parse(trimmed);
    let src = String(req.code || "");
    if (IS_TS && typeof moduleMod.stripTypeScriptTypes === "function") {{
      src = moduleMod.stripTypeScriptTypes(src, {{ mode: "strip" }});
    }}
    const val = vm.runInContext(src, ctx, {{ filename: IS_TS ? "<repl.ts>" : "<repl.js>" }});
    if (val !== undefined) {{
      out += util.inspect(val, {{ depth: 4, colors: false }}) + "\\n";
    }}
  }} catch (e) {{
    exit_code = 1;
    err += (e && e.stack ? e.stack : String(e)) + "\\n";
  }}
  process.stdout.write(PREFIX + JSON.stringify({{ exit_code, stdout: out, stderr: err }}) + "\\n");
}});
"""


def parse_repl_lang(raw: Any = None) -> str:
    """Parse an optional `lang` parameter; defaults to `"py"` when omitted.

    Explicitly rejects `"p"`, empty string, legacy aliases, and any unknown identifier.
    """
    if raw is None:
        return DEFAULT_LANG
    if not isinstance(raw, str):
        raise ValueError(f"invalid repl lang '{raw}' (expected one of: {', '.join(REPL_LANGS)})")
    cleaned = raw.strip()
    if cleaned in REPL_LANGS:
        return cleaned
    raise ValueError(f"invalid repl lang '{cleaned}' (expected one of: {', '.join(REPL_LANGS)})")


def _is_secret_env_key(key: str) -> bool:
    u = key.upper()
    return (
        u.endswith("_API_KEY")
        or u.endswith("_TOKEN")
        or u.endswith("_SECRET")
        or u.endswith("_PASSWORD")
        or u.startswith("AWS_")
        or u
        in {
            "HANZO_API_KEY",
            "HANZO_USER_KEY",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "GITHUB_TOKEN",
            "GH_TOKEN",
        }
    )


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not _is_secret_env_key(k)}
    if extra:
        env.update(extra)
    return env


def _clamp_output(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= MAX_OUTPUT_BYTES:
        return text
    return raw[:MAX_OUTPUT_BYTES].decode("utf-8", errors="ignore") + "\n... [output truncated]"


@dataclass
class ExecutionResult:
    """Result of code execution."""

    success: bool
    output: str
    error: str | None = None
    execution_count: int = 0
    data: dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0


@dataclass
class KernelSession:
    """Represents an active Jupyter kernel session."""

    id: str
    language: str
    kernel_name: str
    manager: Any
    client: Any
    created_at: datetime = field(default_factory=datetime.now)
    execution_count: int = 0
    history: list[tuple[str, ExecutionResult]] = field(default_factory=list)


class KernelManager:
    """Manages Jupyter kernel sessions keyed by canonical REPL language codes (`py` default)."""

    _instance: KernelManager | None = None

    def __init__(self) -> None:
        self.sessions: dict[str, KernelSession] = {}
        self.default_session: str | None = None
        self._lock = asyncio.Lock()

    @classmethod
    def get_instance(cls) -> KernelManager:
        """Get singleton instance."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    async def start_kernel(
        self,
        lang: str = DEFAULT_LANG,
        session_id: str | None = None,
    ) -> KernelSession:
        """Start a new kernel session for a canonical `REPL_LANGS` code."""
        canonical = parse_repl_lang(lang)
        if not JUPYTER_AVAILABLE:
            raise RuntimeError(
                "jupyter-client not installed. Install with: pip install hanzo-tools-repl[full]"
            )

        kernel_name = LANGUAGE_KERNELS[canonical]
        session_id = session_id or f"{canonical}_{uuid.uuid4().hex[:8]}"

        async with self._lock:
            if session_id in self.sessions:
                return self.sessions[session_id]

            km = JupyterKernelManager(kernel_name=kernel_name)
            km.start_kernel()
            client = km.client()
            client.start_channels()
            await asyncio.sleep(0.5)

            session = KernelSession(
                id=session_id,
                language=canonical,
                kernel_name=kernel_name,
                manager=km,
                client=client,
            )
            self.sessions[session_id] = session
            if self.default_session is None:
                self.default_session = session_id
            return session

    async def execute(
        self,
        code: str,
        session_id: str | None = None,
        timeout: float = float(DEFAULT_TIMEOUT_SECS),
    ) -> ExecutionResult:
        """Execute code in a Jupyter kernel session."""
        session_id = session_id or self.default_session
        if not session_id or session_id not in self.sessions:
            session = await self.start_kernel(DEFAULT_LANG)
            session_id = session.id

        session = self.sessions[session_id]
        start_time = datetime.now()
        try:
            session.client.execute(code)
            output_parts: list[str] = []
            error_output: str | None = None
            data: dict[str, Any] = {}

            while True:
                try:
                    msg = await asyncio.wait_for(
                        asyncio.to_thread(session.client.get_iopub_msg, timeout=timeout),
                        timeout=timeout,
                    )
                except asyncio.TimeoutError:
                    break

                msg_type = msg.get("msg_type", "")
                content = msg.get("content", {})
                if msg_type == "stream":
                    output_parts.append(content.get("text", ""))
                elif msg_type == "execute_result":
                    data = content.get("data", {})
                    if "text/plain" in data:
                        output_parts.append(data["text/plain"])
                elif msg_type == "display_data":
                    data.update(content.get("data", {}))
                    if "text/plain" in data:
                        output_parts.append(data["text/plain"])
                elif msg_type == "error":
                    error_output = "\n".join(content.get("traceback", []))
                elif msg_type == "status" and content.get("execution_state") == "idle":
                    break

            duration = (datetime.now() - start_time).total_seconds() * 1000
            session.execution_count += 1
            result = ExecutionResult(
                success=error_output is None,
                output="".join(output_parts),
                error=error_output,
                execution_count=session.execution_count,
                data=data,
                duration_ms=duration,
            )
            session.history.append((code, result))
            return result
        except Exception as e:
            return ExecutionResult(success=False, output="", error=str(e))

    async def stop_kernel(self, session_id: str | None = None) -> bool:
        """Stop a kernel session."""
        session_id = session_id or self.default_session
        if not session_id or session_id not in self.sessions:
            return False

        async with self._lock:
            session = self.sessions.pop(session_id)
            session.client.stop_channels()
            session.manager.shutdown_kernel()
            if self.default_session == session_id:
                self.default_session = next(iter(self.sessions), None)
            return True

    async def stop_all(self) -> int:
        """Stop all kernel sessions."""
        count = len(self.sessions)
        for session_id in list(self.sessions.keys()):
            await self.stop_kernel(session_id)
        return count

    def list_sessions(self) -> list[dict[str, Any]]:
        """List all active sessions."""
        return [
            {
                "id": s.id,
                "lang": s.language,
                "kernel": s.kernel_name,
                "created": s.created_at.isoformat(),
                "executions": s.execution_count,
                "is_default": s.id == self.default_session,
            }
            for s in self.sessions.values()
        ]

    @staticmethod
    def list_available_kernels() -> list[dict[str, str]]:
        """List available Jupyter kernels."""
        if not JUPYTER_AVAILABLE:
            return []
        try:
            from jupyter_client.kernelspec import find_kernel_specs

            return [{"name": name, "path": path} for name, path in find_kernel_specs().items()]
        except Exception:
            return []


class _PersistentWorker:
    def __init__(self, lang: str, cwd: str) -> None:
        self.lang = lang
        self.cwd = cwd
        self.proc: asyncio.subprocess.Process | None = None

    async def ensure_started(self) -> asyncio.subprocess.Process:
        if self.proc is not None and self.proc.returncode is None:
            return self.proc
        if self.lang == "py":
            cmd = [sys.executable, "-u", "-c", _PY_DRIVER]
            env = _clean_env()
        elif self.lang in ("js", "ts"):
            cmd = ["node", "-e", _NODE_DRIVER]
            env = _clean_env({"HANZO_REPL_IS_TS": "1" if self.lang == "ts" else "0"})
        elif self.lang == "sh":
            cmd = ["/bin/sh"]
            env = _clean_env()
        else:
            raise ValueError(f"unsupported persistent worker lang: {self.lang}")

        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT if self.lang == "sh" else asyncio.subprocess.PIPE,
            cwd=self.cwd,
            env=env,
        )
        return self.proc

    async def kill(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass

    async def run(self, code: str, timeout_secs: int) -> tuple[int, str, str, bool]:
        proc = await self.ensure_started()
        assert proc.stdin is not None and proc.stdout is not None

        if self.lang == "sh":
            sentinel = f"__HANZO_SH_{secrets.token_hex(8)}__"
            payload = f"{code}\n__hz_rc=$?\nprintf '\\n{sentinel}:%d\\n' \"$__hz_rc\"\n"
            proc.stdin.write(payload.encode("utf-8"))
            await proc.stdin.drain()
            lines: list[str] = []
            try:
                while True:
                    raw = await asyncio.wait_for(proc.stdout.readline(), timeout=float(timeout_secs))
                    if not raw:
                        await self.kill()
                        raise RuntimeError("sh repl worker exited unexpectedly")
                    line = raw.decode("utf-8", errors="replace")
                    stripped = line.rstrip("\r\n")
                    if stripped.startswith(f"{sentinel}:"):
                        rc = int(stripped.split(":", 1)[1])
                        out = "".join(lines)
                        if out.endswith("\n"):
                            out = out[:-1]
                        return rc, _clamp_output(out), "", False
                    lines.append(line)
            except asyncio.TimeoutError:
                await self.kill()
                return 124, "", f"repl timed out after {timeout_secs}s", True

        req = json.dumps({"code": code}) + "\n"
        proc.stdin.write(req.encode("utf-8"))
        await proc.stdin.drain()
        try:
            while True:
                raw = await asyncio.wait_for(proc.stdout.readline(), timeout=float(timeout_secs))
                if not raw:
                    await self.kill()
                    raise RuntimeError(f"{self.lang} repl worker exited unexpectedly")
                text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if text.startswith(_FRAME_PREFIX):
                    frame = json.loads(text[len(_FRAME_PREFIX) :])
                    return (
                        int(frame.get("exit_code", 0)),
                        _clamp_output(str(frame.get("stdout", ""))),
                        _clamp_output(str(frame.get("stderr", ""))),
                        False,
                    )
        except asyncio.TimeoutError:
            await self.kill()
            return 124, "", f"repl timed out after {timeout_secs}s", True


class ReplTool(BaseTool):
    """Persistent stateful workspace REPL tool (`py` default; `ts|js|rs|go|cpp|sh`)."""

    name = "repl"

    @property
    def description(self) -> str:
        return REPL_DESCRIPTION

    @classmethod
    def schema(cls) -> dict[str, Any]:
        """Return canonical MCP tool definition aligned with hanzoai/mcp & hanzoai/gen."""
        return {
            "name": cls.name,
            "description": REPL_DESCRIPTION,
            "inputSchema": REPL_INPUT_SCHEMA,
        }

    def __init__(self) -> None:
        super().__init__()
        self.manager = KernelManager.get_instance()
        self._workers: dict[str, _PersistentWorker] = {}
        self._scratch_dir: Path | None = None

    def _scratch(self) -> Path:
        if self._scratch_dir is None or not self._scratch_dir.exists():
            self._scratch_dir = Path(tempfile.mkdtemp(prefix=f"hanzo-repl-{os.getpid()}-"))
        return self._scratch_dir

    async def _run_compiled(self, lang: str, code: str, cwd: str, timeout_secs: int) -> tuple[int, str, str, bool]:
        digest = hashlib.sha256(f"{lang}:{code}".encode("utf-8")).hexdigest()[:16]
        work = self._scratch() / f"{lang}-{digest}"
        work.mkdir(parents=True, exist_ok=True)
        env = _clean_env()

        if lang == "rs":
            src = work / "main.rs"
            binary = work / "main"
            wrapped = code if "fn main" in code else f"fn main() {{\n{code}\n}}\n"
            src.write_text(wrapped, encoding="utf-8")
            if not binary.exists():
                comp = await self._exec_oneshot(["rustc", str(src), "-o", str(binary)], cwd, env, timeout_secs)
                if comp[0] != 0 or comp[3]:
                    return comp
            return await self._exec_oneshot([str(binary)], cwd, env, timeout_secs)

        if lang == "go":
            src = work / "main.go"
            wrapped = code if "package main" in code else f"package main\nimport \"fmt\"\nvar _ = fmt.Println\nfunc main() {{\n{code}\n}}\n"
            src.write_text(wrapped, encoding="utf-8")
            return await self._exec_oneshot(["go", "run", str(src)], cwd, env, timeout_secs)

        if lang == "cpp":
            src = work / "main.cpp"
            binary = work / "main"
            wrapped = code if "int main" in code else f"#include <iostream>\nint main() {{\n{code}\nreturn 0;\n}}\n"
            src.write_text(wrapped, encoding="utf-8")
            if not binary.exists():
                comp = await self._exec_oneshot(
                    ["c++", "-std=c++17", str(src), "-o", str(binary)], cwd, env, timeout_secs
                )
                if comp[0] != 0 or comp[3]:
                    return comp
            return await self._exec_oneshot([str(binary)], cwd, env, timeout_secs)

        raise ValueError(f"unsupported compiled lang: {lang}")

    @staticmethod
    async def _exec_oneshot(
        cmd: list[str], cwd: str, env: dict[str, str], timeout_secs: int
    ) -> tuple[int, str, str, bool]:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=env,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=float(timeout_secs))
            return (
                int(proc.returncode or 0),
                _clamp_output(out_b.decode("utf-8", errors="replace")),
                _clamp_output(err_b.decode("utf-8", errors="replace")),
                False,
            )
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            return 124, "", f"repl timed out after {timeout_secs}s", True

    async def reset(self, lang: str | None = None) -> None:
        """Reset persistent session state for one language (or all when `lang` is None)."""
        if lang is None:
            for key in list(self._workers.keys()):
                worker = self._workers.pop(key)
                await worker.kill()
            return
        canonical = parse_repl_lang(lang)
        worker = self._workers.pop(canonical, None)
        if worker is not None:
            await worker.kill()

    async def aclose(self) -> None:
        """Terminate all persistent REPL workers and clean scratch artifacts."""
        await self.reset(None)
        if self._scratch_dir is not None and self._scratch_dir.exists():
            shutil.rmtree(self._scratch_dir, ignore_errors=True)
            self._scratch_dir = None

    @staticmethod
    def _fail(lang: str, code: str, message: str) -> dict[str, Any]:
        return {
            "ok": False,
            "data": None,
            "error": {"code": code, "message": message},
            "meta": {"tool": "repl", "lang": lang},
        }

    async def call(
        self,
        ctx: Any = None,
        *,
        code: Any = None,
        lang: Any = None,
        reset: bool = False,
        timeout_secs: Any = DEFAULT_TIMEOUT_SECS,
        cwd: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Execute code in the persistent workspace REPL."""
        unknown = sorted(set(kwargs.keys()) - _ALLOWED_ARGS)
        if unknown:
            return self._fail("parse", "INVALID_ARGS", f"unknown repl parameter(s): {', '.join(unknown)}")

        if not isinstance(code, str):
            return self._fail("parse", "INVALID_ARGS", "code (string) is required")

        try:
            canonical_lang = parse_repl_lang(lang)
        except ValueError as exc:
            return self._fail(str(lang if lang is not None else DEFAULT_LANG), "INVALID_ARGS", str(exc))

        if isinstance(timeout_secs, bool) or not isinstance(timeout_secs, int) or timeout_secs < 1:
            return self._fail(canonical_lang, "INVALID_ARGS", "timeout_secs must be an integer >= 1")
        bounded_timeout = min(timeout_secs, MAX_TIMEOUT_SECS)

        work_dir = cwd.strip() if isinstance(cwd, str) and cwd.strip() else os.getcwd()
        if not os.path.isdir(work_dir):
            return self._fail(
                canonical_lang, "INVALID_ARGS", f"cwd does not exist or is not a directory: {work_dir}"
            )

        do_reset = bool(reset)
        if do_reset:
            await self.reset(canonical_lang)

        started = time.monotonic()
        try:
            if canonical_lang in ("py", "js", "ts", "sh"):
                worker = self._workers.get(canonical_lang)
                if worker is None or worker.cwd != work_dir:
                    if worker is not None:
                        await worker.kill()
                    worker = _PersistentWorker(canonical_lang, work_dir)
                    self._workers[canonical_lang] = worker
                exit_code, stdout, stderr, timed_out = await worker.run(code, bounded_timeout)
            else:
                exit_code, stdout, stderr, timed_out = await self._run_compiled(
                    canonical_lang, code, work_dir, bounded_timeout
                )
        except Exception as exc:
            return self._fail(canonical_lang, "REPL_ERROR", str(exc))

        duration_ms = round((time.monotonic() - started) * 1000.0, 2)
        return {
            "ok": True,
            "data": {
                "lang": canonical_lang,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "duration_ms": duration_ms,
                "stdout": stdout,
                "stderr": stderr,
                "reset": do_reset,
            },
            "error": None,
            "meta": {"tool": "repl", "lang": canonical_lang},
        }

    def register(self, mcp_server: Any) -> None:
        """Register the canonical `repl` tool with a FastMCP server."""
        from mcp.server.fastmcp.tools.base import Tool as FastMCPTool
        from mcp.server.fastmcp.utilities.func_metadata import ArgModelBase, FuncMetadata
        from pydantic import ConfigDict

        class _ReplArgs(ArgModelBase):
            model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)
            code: str
            lang: str = DEFAULT_LANG
            reset: bool = False
            timeout_secs: int = DEFAULT_TIMEOUT_SECS
            cwd: str | None = None

        tool_ref = self

        async def _handler(
            ctx: Any,
            code: str,
            lang: str = DEFAULT_LANG,
            reset: bool = False,
            timeout_secs: int = DEFAULT_TIMEOUT_SECS,
            cwd: str | None = None,
        ) -> str:
            result = await tool_ref.call(
                ctx,
                code=code,
                lang=lang,
                reset=reset,
                timeout_secs=timeout_secs,
                cwd=cwd,
            )
            return json.dumps(result)

        tool = FastMCPTool(
            fn=_handler,
            name=self.name,
            description=self.description,
            parameters=REPL_INPUT_SCHEMA,
            fn_metadata=FuncMetadata(arg_model=_ReplArgs),
            is_async=True,
            context_kwarg="ctx",
        )
        mcp_server._tool_manager._tools[self.name] = tool
