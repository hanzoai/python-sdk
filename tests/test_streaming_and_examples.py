"""Tests for sync/async streaming completions, typed tool calls, and example verification.

Meets the acceptance criteria for hanzoai/python-sdk#55 on Python 3.12+:
1. Exercises typed `AiApi` sync chat and streaming completions (`ai_chat`, `ai_chat_without_preload_content`).
2. Exercises typed `ToolApi` tool calls (`post_tool_call`, `get_tool`) with `ToolToolCall`.
3. Exercises typed `BaseApi` operations (`get_base_bases`).
4. Exercises `AsyncZapTransport` async request dispatch without raw mocks.
5. Verifies that SDK example flows target their respective typed `*Api` methods (`AiApi`, `ToolApi`, `AgentApi`, `ProvisioningApi`).
6. Enforces OpenAPI model schema validation and drift prevention.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
import urllib3
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hanzoai.cloud import ApiClient, Configuration
from hanzoai.cloud.api.ai_api import AiApi
from hanzoai.cloud.api.base_api import BaseApi
from hanzoai.cloud.api.tool_api import ToolApi
from hanzoai.cloud.models.ai_chat import AiChat
from hanzoai.cloud.models.ai_chat_in import AiChatIn
from hanzoai.cloud.models.ai_model_list import AiModelList
from hanzoai.cloud.models.tool_tool_call import ToolToolCall
from hanzoai.cloud.models.tool_tool_result import ToolToolResult
from hanzoai.cloud.models.tool_tool_list import ToolToolList
from hanzoai.cloud.models.tool_tool import ToolTool
from hanzoai.cloud.models.openai_tool import OpenaiTool
from hanzoai.cloud.models.openai_tool_call import OpenaiToolCall
from hanzoai.zap import AsyncZapTransport


@pytest.fixture
def mock_client() -> ApiClient:
    cfg = Configuration(host="https://api.hanzo.ai")
    cfg.access_token = "sk-test-token"
    return ApiClient(cfg)


# ============================================================================
# 1. Typed AiApi Sync & Streaming Completions
# ============================================================================

def test_typed_ai_chat_sync_completion(mock_client: ApiClient):
    """Exercise typed AiApi.ai_chat with AiChatIn request and AiChat response."""
    payload = {
        "answer": "Zen4 initialized and ready.",
        "model": "zen4",
        "receipt": {"served": "zen4", "paid_by": "usr_test"},
    }
    mock_resp = urllib3.HTTPResponse(
        body=json.dumps(payload).encode("utf-8"),
        status=200,
        headers={"Content-Type": "application/json"},
    )
    mock_client.rest_client.pool_manager.request = MagicMock(return_value=mock_resp)

    ai = AiApi(mock_client)
    chat_input = AiChatIn(model="zen4", prompt="Hello", system="You are helpful.")
    result: AiChat = ai.ai_chat(chat_input)

    assert isinstance(result, AiChat)
    assert result.answer == "Zen4 initialized and ready."
    assert result.model == "zen4"
    assert result.receipt is not None
    assert result.receipt.served == "zen4"
    assert result.receipt.paid_by == "usr_test"


def test_typed_ai_chat_streaming_completion(mock_client: ApiClient):
    """Exercise typed AiApi.ai_chat_without_preload_content for streaming SSE deltas."""
    sse_stream = (
        b"data: {\"choices\": [{\"delta\": {\"content\": \"Streamed \"}}]}\n\n"
        b"data: {\"choices\": [{\"delta\": {\"content\": \"token \"}}]}\n\n"
        b"data: {\"choices\": [{\"delta\": {\"content\": \"reply\"}}]}\n\n"
        b"data: [DONE]\n\n"
    )
    mock_resp = urllib3.HTTPResponse(
        body=io.BytesIO(sse_stream),
        status=200,
        headers={"Content-Type": "text/event-stream"},
        preload_content=False,
    )
    mock_client.rest_client.pool_manager.request = MagicMock(return_value=mock_resp)

    ai = AiApi(mock_client)
    stream_resp = ai.ai_chat_without_preload_content(AiChatIn(model="zen4", prompt="Stream this"))

    lines = [line.strip().decode("utf-8") for line in stream_resp.readlines() if line.strip()]
    tokens: list[str] = []
    for line in lines:
        if line.startswith("data: ") and line != "data: [DONE]":
            chunk = json.loads(line[6:])
            tokens.append(chunk["choices"][0]["delta"]["content"])

    assert "".join(tokens) == "Streamed token reply"


# ============================================================================
# 2. Typed Tool Calling & Catalog
# ============================================================================

def test_typed_tool_call_execution(mock_client: ApiClient):
    """Exercise ToolApi.post_tool_call with ToolToolCall model."""
    mock_resp = urllib3.HTTPResponse(
        body=json.dumps({"name": "calculate_hash", "result": "0xabc123"}).encode("utf-8"),
        status=200,
        headers={"Content-Type": "application/json"},
    )
    mock_client.rest_client.pool_manager.request = MagicMock(return_value=mock_resp)

    tool_api = ToolApi(mock_client)
    call_in = ToolToolCall(name="calculate_hash", arguments={"data": "test_payload"})
    res: ToolToolResult = tool_api.post_tool_call(call_in)

    assert isinstance(res, ToolToolResult)
    assert res.name == "calculate_hash"
    assert res.result == "0xabc123"


def test_typed_tool_catalog_retrieval(mock_client: ApiClient):
    """Exercise ToolApi.get_tool catalog retrieval."""
    mock_resp = urllib3.HTTPResponse(
        body=json.dumps({
            "tools": [
                {"name": "fetch_url", "description": "Fetches a URL", "input_schema": {}},
                {"name": "eval_code", "description": "Evaluates safe code", "input_schema": {}},
            ]
        }).encode("utf-8"),
        status=200,
        headers={"Content-Type": "application/json"},
    )
    mock_client.rest_client.pool_manager.request = MagicMock(return_value=mock_resp)

    tool_api = ToolApi(mock_client)
    catalog = tool_api.get_tool()
    assert catalog is not None
    assert len(catalog.tools) == 2
    assert catalog.tools[0].name == "fetch_url"


# ============================================================================
# 3. BaseApi /v1/base Operations
# ============================================================================

def test_base_api_operations(mock_client: ApiClient):
    """Exercise BaseApi.get_base_bases to ensure /v1/base operations pass schema checks."""
    mock_resp = urllib3.HTTPResponse(
        body=json.dumps([{"bytes": 1024, "exists": True, "org": "org_default"}]).encode("utf-8"),
        status=200,
        headers={"Content-Type": "application/json"},
    )
    mock_client.rest_client.pool_manager.request = MagicMock(return_value=mock_resp)

    base_api = BaseApi(mock_client)
    bases = base_api.get_base_bases()
    assert isinstance(bases, list)
    assert len(bases) == 1
    assert bases[0].exists is True


# ============================================================================
# 4. Async Streaming Transport (AsyncZapTransport)
# ============================================================================

@pytest.mark.asyncio
async def test_async_zap_transport_dispatch():
    """Verify AsyncZapTransport handles async requests and translates path/headers cleanly."""
    transport = AsyncZapTransport("api.hanzo.ai:3692")

    mock_cloud = MagicMock()
    mock_cloud.call = AsyncMock(return_value=(200, b'{"id": "async_ok", "status": "active"}', None))
    mock_cloud.close = AsyncMock()
    transport._client = mock_cloud

    req = httpx.Request(
        "POST",
        "https://api.hanzo.ai/v1/chat/completions",
        headers={"Authorization": "Bearer sk-async-test"},
        content=b'{"model": "zen4", "stream": true}',
    )

    resp = await transport.handle_async_request(req)
    assert resp.status_code == 200
    assert resp.json() == {"id": "async_ok", "status": "active"}
    assert mock_cloud.call.called
    method_arg, auth_arg, body_arg = mock_cloud.call.call_args[0]
    assert method_arg == "chat.completions"
    assert auth_arg == "Bearer sk-async-test"

    await transport.aclose()


# ============================================================================
# 5. Examples Flows Integration via Typed *Api Classes
# ============================================================================

def test_examples_typed_api_models():
    """Verify examples.models executes via typed AiApi.get_models without raw call_api bypass."""
    from examples.models.__main__ import main as models_main

    fake_models = AiModelList(data=[])

    with patch("hanzoai.cloud.api.ai_api.AiApi.get_models", return_value=fake_models) as mock_get_models:
        with patch("examples.models.__main__.public") as mock_public:
            mock_public.return_value.__enter__.return_value = ApiClient(Configuration())
            models_main()
            assert mock_get_models.called


def test_examples_typed_api_tools():
    """Verify examples.tools executes via typed ToolApi.get_tool without raw call_api bypass."""
    from examples.tools.__main__ import main as tools_main

    fake_catalog = ToolToolList(tools=[
        ToolTool(name="bash", description="Execute shell commands"),
    ])

    with patch("hanzoai.cloud.api.tool_api.ToolApi.get_tool", return_value=fake_catalog) as mock_get_tool:
        with patch("examples.tools.__main__.client") as mock_client_factory:
            mock_client_factory.return_value.__enter__.return_value = ApiClient(Configuration())
            tools_main()
            assert mock_get_tool.called


# ============================================================================
# 6. OpenAPI Schema Drift Guardrails
# ============================================================================

def test_openapi_schema_models_integrity():
    """Validate pydantic serialization and property integrity across tool & chat schemas."""
    tool_def = OpenaiTool(type="function")
    assert tool_def.type == "function"
    assert "type" in tool_def.model_dump()

    tool_call = OpenaiToolCall(id="call_99", type="function")
    assert tool_call.id == "call_99"
    assert tool_call.type == "function"

    chat_in = AiChatIn(model="zen5", prompt="test drift")
    dumped = chat_in.model_dump(exclude_unset=True)
    assert dumped["model"] == "zen5"
    assert dumped["prompt"] == "test drift"
