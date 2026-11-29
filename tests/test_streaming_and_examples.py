"""Verification of sync/async streaming, tool calls, ``/v1/base``, and all ``examples/`` flows.

All HTTP interactions exercise the real generated ``hanzoai.cloud`` serializers,
deserializers, ``Client`` OAuth/IAM token exchange, and ``hanzoai.stream`` SSE
parsers against either a local ``ThreadingHTTPServer`` socket or ``respx`` at the
HTTP transport layer — never patching ``*Api`` methods under test.
"""

from __future__ import annotations

import gc
import ast
import json
import pathlib
import threading
from typing import Any, Dict, List, Tuple, Callable
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from concurrent.futures import ThreadPoolExecutor

import httpx
import respx
import pytest

import hanzoai.cloud as cloud
from hanzoai import Client, ModelCapError
from hanzoai.mcp import MCPHttpClient
from hanzoai.cloud import (
    AiApi,
    BaseApi,
    ToolApi,
    AccountApi,
    OpenaiTool,
    OpenapiApi,
    OpenaiFunctionDefinition,
    OpenaiChatCompletionMessage,
    OpenaiChatCompletionRequest,
)
from hanzoai.stream import (
    SSEEvent,
    ToolCallAccumulator,
    iter_sse,
    aiter_sse,
    stream_responses,
    astream_responses,
    stream_chat_completions,
    astream_chat_completions,
)
from hanzoai.cloud.models import (
    ToolTool,
    MCPRequest,
    AiModelInfo,
    MCPResponse,
    BaseBaseView,
    ToolToolCall,
    AccountApiKey,
    AgentAgentView,
    BaseBaseHealth,
    AgentAgentRunView,
    AiModelPricingInfo,
    PostChat200Response,
    BillingCommerceBalance,
    ProvisioningProvisionedResource,
)
from hanzoai.cloud.exceptions import BadRequestException

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

HandlerFn = Callable[[str, str, Dict[str, str], Any], Tuple[int, Dict[str, str], Any]]


class _SSE:
    """Marker wrapper so the local test gateway sends chunked ``text/event-stream``."""

    def __init__(self, chunks: List[bytes]) -> None:
        self.chunks = chunks


class _LocalGateway:
    """Minimal local HTTP server supporting JSON and chunked SSE responses."""

    def __init__(self, handler: HandlerFn) -> None:
        self.handler = handler
        self.requests: List[Tuple[str, str, Dict[str, str], Any]] = []
        outer = self

        class RequestHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                ctype = (self.headers.get("Content-Type") or "").lower()
                if raw and "json" in ctype:
                    try:
                        parsed: Any = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        parsed = raw.decode("utf-8", "replace")
                elif raw:
                    parsed = raw.decode("utf-8", "replace")
                else:
                    parsed = None

                hdrs = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append((self.command, self.path, hdrs, parsed))
                status, resp_headers, body = outer.handler(self.command, self.path, hdrs, parsed)

                self.send_response(status)
                for k, v in resp_headers.items():
                    self.send_header(k, v)

                if isinstance(body, _SSE):
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    payload = b"".join(body.chunks)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    for chunk in body.chunks:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    return

                if body is None:
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                data = body if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode("utf-8")
                self.send_header("Content-Type", resp_headers.get("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle

            def log_message(self, *args: Any) -> None:
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), RequestHandler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def gateway_factory():
    servers: List[_LocalGateway] = []

    def _start(handler: HandlerFn) -> _LocalGateway:
        gw = _LocalGateway(handler)
        servers.append(gw)
        return gw

    yield _start
    for gw in servers:
        gw.close()


def _sse_frame(payload: Any) -> bytes:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return f"data: {data}\n\n".encode("utf-8")


# ---------------------------------------------------------------------------
# 1. Sync & async streaming completions via hanzoai SDK
# ---------------------------------------------------------------------------


def test_sync_streaming_chat_completions_over_http(gateway_factory) -> None:
    sse_chunks = [
        _sse_frame({"id": "chatcmpl-1", "model": "zen4", "choices": [{"index": 0, "delta": {"role": "assistant"}}]}),
        _sse_frame({"id": "chatcmpl-1", "model": "zen4", "choices": [{"index": 0, "delta": {"content": "Hello "}}]}),
        _sse_frame({"id": "chatcmpl-1", "model": "zen4", "choices": [{"index": 0, "delta": {"content": "world!"}}]}),
        _sse_frame(
            {
                "id": "chatcmpl-1",
                "model": "zen4",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            }
        ),
        _sse_frame("[DONE]"),
    ]

    def handler(method: str, path: str, headers: Dict[str, str], body: Any):
        if path == "/v1/iam/oauth/token":
            return 200, {}, {"access_token": "tok-sync", "expires_in": 600, "token_type": "Bearer"}
        if (method, path) == ("POST", "/v1/chat/completions"):
            return 200, {"x-request-id": "req-stream-sync"}, _SSE(sse_chunks)
        return 404, {}, {"error": "unexpected"}

    gw = gateway_factory(handler)
    client = Client("cli_1", "shh_1", base=gw.base_url, issuer=gw.base_url)
    req = OpenaiChatCompletionRequest(
        model="zen4",
        messages=[OpenaiChatCompletionMessage(role="user", content="hi")],
    )

    chunks = list(stream_chat_completions(AiApi(client), req, chunk_size=16))

    assert "".join(c.content for c in chunks) == "Hello world!"
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].usage == {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}

    method, path, hdrs, sent_body = gw.requests[-1]
    assert (method, path) == ("POST", "/v1/chat/completions")
    assert hdrs["authorization"] == "Bearer tok-sync"
    assert hdrs["accept"] == "text/event-stream"
    assert sent_body["stream"] is True
    assert sent_body["model"] == "zen4"


async def test_async_streaming_chat_completions_with_tool_call_deltas(gateway_factory) -> None:
    sse_chunks = [
        _sse_frame(
            {
                "id": "chatcmpl-tc",
                "model": "zen4",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_abc",
                                    "type": "function",
                                    "function": {"name": "get_wea", "arguments": '{"city":'},
                                }
                            ],
                        },
                    }
                ],
            }
        ),
        _sse_frame(
            {
                "id": "chatcmpl-tc",
                "model": "zen4",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {"name": "ther", "arguments": ' "SF"}'},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
            }
        ),
        _sse_frame("[DONE]"),
    ]

    def handler(method: str, path: str, headers: Dict[str, str], body: Any):
        if path == "/v1/iam/oauth/token":
            return 200, {}, {"access_token": "tok-async", "expires_in": 600, "token_type": "Bearer"}
        if (method, path) == ("POST", "/v1/chat/completions"):
            return 200, {}, _SSE(sse_chunks)
        return 404, {}, {"error": "unexpected"}

    gw = gateway_factory(handler)
    client = Client("cli_1", "shh_1", base=gw.base_url, issuer=gw.base_url)
    req = OpenaiChatCompletionRequest(
        model="zen4",
        messages=[OpenaiChatCompletionMessage(role="user", content="Weather in SF?")],
        tools=[
            OpenaiTool(
                type="function",
                function=OpenaiFunctionDefinition(
                    name="get_weather",
                    description="Get current weather.",
                    parameters={"type": "object", "properties": {"city": {"type": "string"}}},
                ),
            )
        ],
    )

    acc = ToolCallAccumulator()
    finish_reasons: List[str] = []
    async for chunk in astream_chat_completions(AiApi(client), req, chunk_size=12):
        acc.feed(chunk)
        if chunk.finish_reason:
            finish_reasons.append(chunk.finish_reason)

    assert finish_reasons == ["tool_calls"]
    built = acc.build()
    assert built == [
        {
            "index": 0,
            "id": "call_abc",
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{"city": "SF"}'},
        }
    ]


async def test_aiter_sse_parses_native_async_httpx_stream() -> None:
    raw_sse = (
        b": keep-alive comment\n"
        b"event: delta\n"
        b"id: evt_42\n"
        b"retry: 1500\n"
        b"data: {\"part\": 1}\n"
        b"data: continuation\n\n"
        b"data: {\"part\": 2}\r\n\r\n"
        b"data: [DONE]\n\n"
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.post("https://api.hanzo.test/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=raw_sse,
            )
        )
        async with httpx.AsyncClient() as http:
            async with http.stream("POST", "https://api.hanzo.test/v1/chat/completions") as resp:
                events = [ev async for ev in aiter_sse(resp, chunk_size=7)]

    assert events == [
        SSEEvent(event="delta", data='{"part": 1}\ncontinuation', id="evt_42", retry=1500),
        SSEEvent(event="message", data='{"part": 2}', id="evt_42", retry=1500),
    ]


def test_streaming_remints_on_401_and_raises_typed_errors(gateway_factory) -> None:
    mint_count = 0
    chat_attempts = 0

    def handler(method: str, path: str, headers: Dict[str, str], body: Any):
        nonlocal mint_count, chat_attempts
        if path == "/v1/iam/oauth/token":
            mint_count += 1
            return 200, {}, {"access_token": f"tok-{mint_count}", "expires_in": 600}
        if (method, path) == ("POST", "/v1/chat/completions"):
            chat_attempts += 1
            if chat_attempts == 1:
                return 401, {}, {"error": "expired"}
            if headers.get("authorization") == "Bearer tok-2" and body.get("model") == "zen4":
                return 200, {}, _SSE([
                    _sse_frame({"id": "c2", "model": "zen4", "choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}),
                    _sse_frame("[DONE]"),
                ])
            if body.get("model") == "bad-cap":
                return 402, {"x-request-id": "req-cap"}, {
                    "error": {
                        "message": "Model cap reached.",
                        "type": "billing_error",
                        "code": "model_cap",
                        "model": "bad-cap",
                        "fallback": "enso",
                    }
                }
            return 400, {}, {"error": {"message": "bad request"}}
        return 404, {}, {}

    gw = gateway_factory(handler)
    client = Client("cli_1", "shh_1", base=gw.base_url, issuer=gw.base_url)
    ai = AiApi(client)

    ok_chunks = list(
        stream_chat_completions(
            ai,
            OpenaiChatCompletionRequest(
                model="zen4",
                messages=[OpenaiChatCompletionMessage(role="user", content="hi")],
            ),
        )
    )
    assert "".join(c.content for c in ok_chunks) == "ok"
    assert mint_count == 2

    with pytest.raises(ModelCapError) as cap_err:
        list(
            stream_chat_completions(
                ai,
                OpenaiChatCompletionRequest(
                    model="bad-cap",
                    messages=[OpenaiChatCompletionMessage(role="user", content="hi")],
                ),
            )
        )
    assert cap_err.value.fallback == "enso"

    with pytest.raises(BadRequestException):
        list(
            stream_chat_completions(
                ai,
                OpenaiChatCompletionRequest(
                    model="invalid",
                    messages=[OpenaiChatCompletionMessage(role="user", content="hi")],
                ),
            )
        )


async def test_responses_sse_sync_and_async(gateway_factory) -> None:
    sse_chunks = [
        b'event: response.output_text.delta\ndata: {"delta": "Hi"}\n\n',
        b'event: response.completed\ndata: {"status": "completed"}\n\n',
        b"data: [DONE]\n\n",
    ]

    def handler(method: str, path: str, headers: Dict[str, str], body: Any):
        if path == "/v1/iam/oauth/token":
            return 200, {}, {"access_token": "tok-resp", "expires_in": 600}
        if (method, path) == ("GET", "/v1/responses/resp_123/stream"):
            return 200, {}, _SSE(sse_chunks)
        return 404, {}, {}

    gw = gateway_factory(handler)
    ai = AiApi(Client("cli_1", "shh_1", base=gw.base_url, issuer=gw.base_url))

    sync_events = list(stream_responses(ai, "resp_123"))
    async_events = [ev async for ev in astream_responses(ai, "resp_123")]
    assert [e.event for e in sync_events] == ["response.output_text.delta", "response.completed"]
    assert async_events == sync_events


def test_iter_sse_closes_underlying_response() -> None:
    class DummyStream:
        def __init__(self) -> None:
            self.closed = False
            self.released = False

        def stream(self, amt: int, decode_content: bool = True):
            yield b'data: {"ok": true}\n\n'
            yield b"data: [DONE]\n\n"

        def close(self) -> None:
            self.closed = True

        def release_conn(self) -> None:
            self.released = True

    dummy = DummyStream()
    events = list(iter_sse(dummy))
    assert len(events) == 1 and events[0].json() == {"ok": True}
    assert dummy.closed and dummy.released


# ---------------------------------------------------------------------------
# 2. Tool calls, MCP, IAM, and /v1/base over real HTTP transport
# ---------------------------------------------------------------------------


def test_chat_tool_calls_tool_dispatch_and_mcp_over_http(gateway_factory) -> None:
    def handler(method: str, path: str, headers: Dict[str, str], body: Any):
        if path == "/v1/iam/oauth/token":
            return 200, {}, {"access_token": "tok-tools", "expires_in": 600}
        if (method, path) == ("POST", "/v1/chat/completions"):
            return 200, {}, {
                "id": "chatcmpl-tool",
                "model": "zen4",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "index": 0,
                                    "type": "function",
                                    "function": {"name": "search_docs", "arguments": '{"q":"sdk"}'},
                                }
                            ],
                        },
                    }
                ],
            }
        if (method, path) == ("GET", "/v1/tool"):
            return 200, {}, {
                "tools": [
                    {
                        "name": "search_docs",
                        "description": "Search Hanzo docs",
                        "activated": True,
                        "dispatchable": True,
                        "source": "mcp",
                    }
                ]
            }
        if (method, path) == ("POST", "/v1/tool/call"):
            return 200, {}, {"name": body["name"], "result": {"hits": 3}}
        if (method, path) == ("POST", "/v1/mcp"):
            return 200, {}, {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {"tools": [{"name": "search_docs", "description": "Search Hanzo docs"}]},
            }
        return 404, {}, {}

    gw = gateway_factory(handler)
    client = Client("cli_1", "shh_1", base=gw.base_url, issuer=gw.base_url)

    chat_resp = AiApi(client).post_chat_completions(
        OpenaiChatCompletionRequest(
            model="zen4",
            messages=[OpenaiChatCompletionMessage(role="user", content="Find SDK docs")],
            tools=[
                OpenaiTool(
                    type="function",
                    function=OpenaiFunctionDefinition(
                        name="search_docs",
                        description="Search Hanzo docs",
                        parameters={"type": "object", "properties": {"q": {"type": "string"}}},
                    ),
                )
            ],
        )
    )
    assert isinstance(chat_resp, PostChat200Response)
    tc = chat_resp.choices[0].message.tool_calls[0]
    assert tc.id == "call_1" and tc.function.name == "search_docs"

    catalog = ToolApi(client).get_tool()
    assert catalog.tools[0].name == "search_docs" and catalog.tools[0].activated is True

    call_res = ToolApi(client).post_tool_call(
        ToolToolCall(name=tc.function.name, arguments=json.loads(tc.function.arguments))
    )
    assert call_res.name == "search_docs" and call_res.result == {"hits": 3}

    mcp_resp = OpenapiApi(client).post_mcp(MCPRequest(jsonrpc="2.0", id=1, method="tools/list", params={}))
    assert isinstance(mcp_resp, MCPResponse)
    assert mcp_resp.result["tools"][0]["name"] == "search_docs"


async def test_mcp_http_client_paginated_tools_and_call() -> None:
    with respx.mock(assert_all_called=True) as mock:
        calls: List[Dict[str, Any]] = []

        def rpc(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            calls.append(body)
            method = body["method"]
            if method == "initialize":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {"serverInfo": {"name": "hanzo-mcp"}, "capabilities": {"tools": {}}},
                    },
                )
            if method == "tools/list":
                cursor = (body.get("params") or {}).get("cursor")
                if cursor is None:
                    return httpx.Response(
                        200,
                        json={
                            "jsonrpc": "2.0",
                            "id": body["id"],
                            "result": {"tools": [{"name": "fs.read"}], "nextCursor": "p2"},
                        },
                    )
                return httpx.Response(
                    200,
                    json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [{"name": "search"}]}},
                )
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"text": "done"}]}},
            )

        mock.post("https://api.hanzo.test/v1/mcp").mock(side_effect=rpc)
        async with MCPHttpClient("https://api.hanzo.test/v1/mcp", headers={"Authorization": "Bearer tok"}) as mcp:
            tools = await mcp.list_tools()
            res = await mcp.call_tool("search", {"q": "base"})

    assert [t["name"] for t in tools] == ["fs.read", "search"]
    assert res == {"content": [{"text": "done"}]}
    assert [c["method"] for c in calls] == ["initialize", "tools/list", "tools/list", "tools/call"]


def test_base_api_typed_operations(gateway_factory) -> None:
    def handler(method: str, path: str, headers: Dict[str, str], body: Any):
        if path == "/v1/iam/oauth/token":
            return 200, {}, {"access_token": "tok-base", "expires_in": 600}
        if (method, path) == ("GET", "/v1/base/health"):
            return 200, {}, {"service": "base", "status": "ok"}
        if (method, path) == ("GET", "/v1/base/bases"):
            return 200, {}, [{"org": "acme", "exists": True, "bytes": 4096}]
        if (method, path) == ("GET", "/v1/base/bases/acme"):
            return 200, {}, {"org": "acme", "exists": True, "bytes": 4096}
        return 404, {}, {}

    gw = gateway_factory(handler)
    pub = cloud.ApiClient(cloud.Configuration(host=gw.base_url))
    health = BaseApi(pub).get_base_health()
    assert isinstance(health, BaseBaseHealth) and (health.service, health.status) == ("base", "ok")
    assert "authorization" not in gw.requests[-1][2]

    auth = BaseApi(Client("cli_1", "shh_1", base=gw.base_url, issuer=gw.base_url))
    bases = auth.get_base_bases()
    assert len(bases) == 1 and isinstance(bases[0], BaseBaseView)
    assert (bases[0].org, bases[0].exists, bases[0].bytes) == ("acme", True, 4096)

    detail = auth.get_base_bases_by_org("acme")
    assert detail.org == "acme" and detail.bytes == 4096


# ---------------------------------------------------------------------------
# 3. Runtime verification of EVERY examples/ flow + CI API-drift detection
# ---------------------------------------------------------------------------


def test_all_examples_runtime_flows_against_local_server(gateway_factory, monkeypatch, capsys) -> None:
    kv_deleted: List[str] = []
    agent_created: List[str] = []
    agent_deleted: List[str] = []

    def handler(method: str, path: str, headers: Dict[str, str], body: Any):
        if path == "/v1/iam/oauth/token":
            return 200, {}, {"access_token": "tok-ex", "expires_in": 600, "token_type": "Bearer"}
        if (method, path) == ("GET", "/v1/models"):
            return 200, {}, {
                "object": "list",
                "data": [
                    {
                        "id": "zen4",
                        "owned_by": "hanzo",
                        "pricing": {"input_per_million": 1.5, "output_per_million": 6.0},
                    }
                ],
            }
        if (method, path) == ("GET", "/v1/account/keys"):
            return 200, {}, {
                "keys": [{"id": "key_1", "prefix": "sk-hanzo", "type": "secret", "created": "2026-11-28T00:00:00Z"}]
            }
        if (method, path) == ("GET", "/v1/billing/balance"):
            return 200, {}, {
                "account": "org_acme",
                "balance": 1000,
                "available": 950,
                "holds": 50,
                "cash": 500,
                "credit": 450,
                "prepaid": 500,
            }
        if (method, path) == ("GET", "/v1/billing/usage"):
            return 200, {}, {"user": "org_acme", "count": 0, "usage": []}
        if (method, path) == ("POST", "/v1/provisioning/kv"):
            return 201, {}, {"id": "rs_1", "name": body["name"], "kind": "kv", "status": "ready"}
        if method == "GET" and path.startswith("/v1/provisioning/kv/"):
            name = path.rsplit("/", 1)[-1]
            return 200, {}, {
                "id": "rs_1",
                "name": name,
                "kind": "kv",
                "status": "ready",
                "host": "kv.internal",
                "port": 6379,
            }
        if method == "DELETE" and path.startswith("/v1/provisioning/kv/"):
            kv_deleted.append(path.rsplit("/", 1)[-1])
            return 204, {}, None
        if (method, path) == ("POST", "/v1/agent"):
            agent_created.append(body["name"])
            return 201, {}, {"id": "agent_1", "name": body["name"], "model": body["model"]}
        if method == "POST" and path.startswith("/v1/agent/") and path.endswith("/run"):
            return 200, {}, {"status": "ok"}
        if (method, path) == ("GET", "/v1/agent/runs"):
            return 200, {}, {
                "runs": [
                    {
                        "id": "run_1",
                        "agent": agent_created[-1] if agent_created else "example-greeter",
                        "model": "zen4",
                        "status": "ok",
                    }
                ]
            }
        if method == "DELETE" and path.startswith("/v1/agent/"):
            agent_deleted.append(path.rsplit("/", 1)[-1])
            return 204, {}, None
        if (method, path) == ("GET", "/v1/tool"):
            return 200, {}, {"tools": [{"name": "fs.read", "description": "Read a file"}]}
        if (method, path) == ("POST", "/v1/chat/completions"):
            if isinstance(body, dict) and body.get("stream"):
                return 200, {}, _SSE([
                    _sse_frame({"id": "c1", "model": "zen4", "choices": [{"delta": {"content": "Hi there"}}]}),
                    _sse_frame({"id": "c1", "model": "zen4", "choices": [{"delta": {}, "finish_reason": "stop"}]}),
                    _sse_frame("[DONE]"),
                ])
            return 200, {}, {
                "id": "c0",
                "model": "zen4",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "index": 0,
                                    "type": "function",
                                    "function": {"name": "get_weather", "arguments": '{"city":"SF"}'},
                                }
                            ],
                        },
                    }
                ],
            }
        if (method, path) == ("GET", "/v1/base/health"):
            return 200, {}, {"service": "base", "status": "ok"}
        if (method, path) == ("GET", "/v1/base/bases"):
            return 200, {}, [{"org": "acme", "exists": True, "bytes": 2048}]
        if (method, path) == ("GET", "/v1/base/bases/acme"):
            return 200, {}, {"org": "acme", "exists": True, "bytes": 2048}
        if (method, path) == ("GET", "/v1/allowance"):
            return 200, {"x-request-id": "req_a"}, {"plan": "pro", "limit": 20, "used": 1, "window": "day"}
        if (method, path) == ("GET", "/v1/entitlement"):
            return 200, {"x-request-id": "req_e"}, {"tier": "pro", "apps": {"console": True}}
        if (method, path) == ("POST", "/v1/authz/check"):
            return 200, {"x-request-id": "req_p"}, {"allow": True, "subject": "org_acme/u1", "verb": "write", "path": "org_acme/graph"}
        if (method, path) == ("POST", "/v1/search"):
            return 200, {"x-request-id": "req_s"}, {"status": "ok", "mode": "hybrid", "took_ms": 12, "hits": [], "backends": []}
        if method == "PUT" and path.startswith("/v1/framework/kb.page/"):
            return 200, {"x-request-id": "req_k"}, {"name": "six-example", "title": body["title"], "body": body["body"]}
        if (method, path) == ("POST", "/v1/graph"):
            return 200, {"x-request-id": "req_g"}, {"recorded": 1, "duplicate": 0, "refused": 0, "reasons": []}
        if (method, path) == ("POST", "/v1/graph/resolve"):
            return 200, {"x-request-id": "req_r"}, {"entity": body["entity"], "relation": body["relation"], "known": True, "winner": {"value": "six", "source": "examples/six"}}
        if method == "GET" and path.startswith("/v1/audit"):
            return 200, {"x-request-id": "req_au"}, {
                "total": 1,
                "data": [{"seq": 1, "requestId": "req_s", "action": "search", "resource": "search", "method": "POST", "path": "/v1/search", "result": "ok", "time": "2026-11-28T00:00:00Z"}],
            }
        return 404, {}, {"error": f"unhandled {method} {path}"}

    gw = gateway_factory(handler)
    monkeypatch.setenv("HANZO_BASE_URL", gw.base_url)
    monkeypatch.setenv("HANZO_ISSUER_URL", gw.base_url)
    monkeypatch.setenv("HANZO_CLIENT_ID", "cli_ex")
    monkeypatch.setenv("HANZO_CLIENT_SECRET", "shh_ex")
    monkeypatch.setenv("HANZO_MODEL", "zen4")

    import examples.client as ex_client
    monkeypatch.setattr(ex_client, "BASE_URL", gw.base_url)

    import examples.six.__main__ as ex_six
    import examples.base.__main__ as ex_base
    import examples.chat.__main__ as ex_chat
    import examples.agent.__main__ as ex_agent
    import examples.hello.__main__ as ex_hello
    import examples.money.__main__ as ex_money
    import examples.store.__main__ as ex_store
    import examples.tools.__main__ as ex_tools
    import examples.models.__main__ as ex_models

    monkeypatch.setattr(ex_models, "BASE_URL", gw.base_url)
    monkeypatch.setattr(ex_hello, "BASE_URL", gw.base_url)
    monkeypatch.setattr(ex_base, "BASE_URL", gw.base_url)

    ex_models.main()
    ex_hello.main()
    ex_money.main()
    ex_store.main()
    ex_agent.main()
    ex_tools.main()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(ex_chat.main).result()
    ex_base.main()
    ex_six.main()
    gc.collect()

    out = capsys.readouterr().out
    assert "serves 1 models" in out and "$1.5/Mtok in" in out
    assert "sk-hanzo" in out
    assert "org_acme" in out
    assert len(kv_deleted) == 1
    assert len(agent_deleted) == 1
    assert "fs.read" in out
    assert "tool call(s): get_weather" in out
    assert "sync stream: Hi there" in out
    assert "async stream: Hi there" in out
    assert "base health: base = ok" in out and "detail acme: exists=True" in out
    assert "recorded 1" in out


def test_examples_api_methods_and_model_fields_match_openapi_projection() -> None:
    """Fail fast in CI if any ``examples/`` flow references a drifted *Api method or model field."""
    flows = ("models", "hello", "money", "store", "agent", "tools", "chat", "base")
    for flow in flows:
        path = REPO_ROOT / "examples" / flow / "__main__.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bound: Dict[str, str] = {}
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id.endswith("Api")
            ):
                bound.update({t.id: node.value.func.id for t in node.targets if isinstance(t, ast.Name)})
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            val = node.value
            cls_name = (
                bound.get(val.id)
                if isinstance(val, ast.Name)
                else (
                    val.func.id
                    if isinstance(val, ast.Call) and isinstance(val.func, ast.Name) and val.func.id.endswith("Api")
                    else None
                )
            )
            if cls_name:
                assert hasattr(getattr(cloud, cls_name), node.attr), f"examples.{flow}: {cls_name}.{node.attr} missing"

    # Pin the concrete model fields accessed across examples/ and streaming/tool flows.
    expected_fields = {
        AiModelInfo: {"id", "owned_by", "pricing"},
        AiModelPricingInfo: {"input_per_million", "output_per_million"},
        AccountApiKey: {"prefix", "type", "created"},
        BillingCommerceBalance: {"account", "available", "balance"},
        ProvisioningProvisionedResource: {"name", "kind", "status", "host", "port"},
        AgentAgentView: {"id", "name", "model"},
        AgentAgentRunView: {"agent"},
        ToolTool: {"name", "description", "activated"},
        BaseBaseHealth: {"service", "status"},
        BaseBaseView: {"org", "exists", "bytes"},
        OpenaiChatCompletionRequest: {"model", "messages", "stream", "tools", "tool_choice"},
        PostChat200Response: {"choices", "id", "model", "usage"},
        MCPRequest: {"jsonrpc", "id", "method", "params"},
        MCPResponse: {"jsonrpc", "id", "result", "error"},
    }
    for model_cls, required in expected_fields.items():
        missing = required - set(model_cls.model_fields)
        assert not missing, f"{model_cls.__name__} missing expected fields: {sorted(missing)}"
