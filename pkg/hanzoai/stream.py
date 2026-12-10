"""Sync and async Server-Sent Events (SSE) streaming for ``hanzoai``.

Wraps the generated ``AiApi.*_without_preload_content`` operations so callers
get typed request serialization, IAM token refresh, usage-limit errors, and
incremental SSE chunk parsing in both sync and ``asyncio`` code without extra
runtime dependencies.
"""

from __future__ import annotations

import json
import asyncio
from codecs import getincrementaldecoder
from typing import Any, Dict, List, Tuple, Optional
from dataclasses import field, dataclass
from collections.abc import Iterator, AsyncIterator

from hanzoai.wire import Reply
from hanzoai.usage import refusal
from hanzoai.cloud.api.ai_api import AiApi
from hanzoai.cloud.exceptions import ApiException
from hanzoai.cloud.models.openai_chat_completion_request import OpenaiChatCompletionRequest

__all__ = [
    "SSEEvent",
    "ChatDelta",
    "ChatCompletionChunk",
    "ToolCallAccumulator",
    "iter_sse",
    "aiter_sse",
    "stream_chat_completions",
    "astream_chat_completions",
    "stream_responses",
    "astream_responses",
]


@dataclass(frozen=True)
class SSEEvent:
    """One decoded Server-Sent Events frame."""

    event: str = "message"
    data: str = ""
    id: Optional[str] = None
    retry: Optional[int] = None

    def json(self) -> Any:
        """Decode ``data`` as JSON."""
        return json.loads(self.data)


@dataclass(frozen=True)
class ChatDelta:
    """Incremental delta emitted inside one chat completion SSE chunk."""

    role: Optional[str] = None
    content: Optional[str] = None
    reasoning_content: Optional[str] = None
    tool_calls: Tuple[Dict[str, Any], ...] = ()

    @classmethod
    def from_dict(cls, obj: Optional[Dict[str, Any]]) -> "ChatDelta":
        if not isinstance(obj, dict):
            return cls()
        raw_calls = obj.get("tool_calls")
        calls = tuple(c for c in raw_calls if isinstance(c, dict)) if isinstance(raw_calls, list) else ()
        return cls(
            role=obj.get("role") if isinstance(obj.get("role"), str) else None,
            content=obj.get("content") if isinstance(obj.get("content"), str) else None,
            reasoning_content=(
                obj.get("reasoning_content") if isinstance(obj.get("reasoning_content"), str) else None
            ),
            tool_calls=calls,
        )


@dataclass(frozen=True)
class ChatCompletionChunk:
    """One parsed ``POST /v1/chat/completions`` SSE chunk."""

    id: str = ""
    model: str = ""
    created: Optional[int] = None
    content: str = ""
    finish_reason: Optional[str] = None
    delta: Optional[ChatDelta] = None
    usage: Optional[Dict[str, Any]] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, obj: Dict[str, Any]) -> "ChatCompletionChunk":
        choices = obj.get("choices")
        delta: Optional[ChatDelta] = None
        finish_reason: Optional[str] = None
        content = ""
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            first = choices[0]
            raw_delta = first.get("delta")
            if isinstance(raw_delta, dict):
                delta = ChatDelta.from_dict(raw_delta)
                content = delta.content or ""
            fr = first.get("finish_reason")
            finish_reason = fr if isinstance(fr, str) else None
        created = obj.get("created")
        usage = obj.get("usage")
        return cls(
            id=obj.get("id") if isinstance(obj.get("id"), str) else "",
            model=obj.get("model") if isinstance(obj.get("model"), str) else "",
            created=created if isinstance(created, int) and not isinstance(created, bool) else None,
            content=content,
            finish_reason=finish_reason,
            delta=delta,
            usage=usage if isinstance(usage, dict) else None,
            raw=obj,
        )


class ToolCallAccumulator:
    """Reassemble streamed OpenAI-compatible ``delta.tool_calls`` fragments."""

    def __init__(self) -> None:
        self._calls: Dict[int, Dict[str, Any]] = {}

    def feed(self, chunk: ChatCompletionChunk) -> None:
        if chunk.delta is None:
            return
        for tc in chunk.delta.tool_calls:
            raw_idx = tc.get("index", 0)
            idx = raw_idx if isinstance(raw_idx, int) else 0
            entry = self._calls.setdefault(
                idx,
                {"index": idx, "id": "", "type": "function", "function": {"name": "", "arguments": ""}},
            )
            if isinstance(tc.get("id"), str) and tc["id"]:
                entry["id"] = tc["id"]
            if isinstance(tc.get("type"), str) and tc["type"]:
                entry["type"] = tc["type"]
            fn = tc.get("function")
            if isinstance(fn, dict):
                if isinstance(fn.get("name"), str) and fn["name"]:
                    entry["function"]["name"] += fn["name"]
                if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                    entry["function"]["arguments"] += fn["arguments"]

    def build(self) -> List[Dict[str, Any]]:
        """Return assembled tool calls ordered by stream index."""
        return [
            {
                "index": idx,
                "id": call["id"],
                "type": call["type"],
                "function": dict(call["function"]),
            }
            for idx, call in sorted(self._calls.items())
        ]


class _SSELineParser:
    """Incremental parser converting raw byte/text chunks into :class:`SSEEvent`s."""

    def __init__(self) -> None:
        self._buffer = ""
        self._decoder = getincrementaldecoder("utf-8")(errors="replace")
        self._event: Optional[str] = None
        self._data_lines: List[str] = []
        self._last_id: Optional[str] = None
        self._retry: Optional[int] = None
        self.done = False

    def feed_bytes(self, chunk: bytes) -> List[SSEEvent]:
        if not chunk or self.done:
            return []
        return self.feed_text(self._decoder.decode(chunk))

    def feed_text(self, text: str) -> List[SSEEvent]:
        if not text or self.done:
            return []
        # Normalize CRLF / lone CR to LF so line splitting matches the WHATWG SSE spec.
        self._buffer += text.replace("\r\n", "\n").replace("\r", "\n")
        events: List[SSEEvent] = []
        while "\n" in self._buffer and not self.done:
            line, self._buffer = self._buffer.split("\n", 1)
            event = self._process_line(line)
            if event is not None:
                events.append(event)
        return events

    def finish(self) -> List[SSEEvent]:
        """Flush any trailing buffered line/frame when EOF arrives."""
        if self.done:
            return []
        events = self.feed_text(self._decoder.decode(b"", final=True))
        if self.done:
            return events
        if self._buffer:
            trailing = self._buffer
            self._buffer = ""
            event = self._process_line(trailing)
            if event is not None:
                events.append(event)
        event = self._dispatch()
        if event is not None:
            events.append(event)
        return events

    def _process_line(self, line: str) -> Optional[SSEEvent]:
        if line == "":
            return self._dispatch()
        if line.startswith(":"):
            return None
        if ":" in line:
            field_name, value = line.split(":", 1)
            if value.startswith(" "):
                value = value[1:]
        else:
            field_name, value = line, ""

        if field_name == "event":
            self._event = value
        elif field_name == "data":
            self._data_lines.append(value)
        elif field_name == "id" and "\x00" not in value:
            self._last_id = value
        elif field_name == "retry" and value.isdigit():
            self._retry = int(value)
        return None

    def _dispatch(self) -> Optional[SSEEvent]:
        if not self._data_lines and self._event is None:
            return None
        payload = "\n".join(self._data_lines)
        event_name = self._event or "message"
        self._event = None
        self._data_lines.clear()
        if payload == "[DONE]":
            self.done = True
            return None
        return SSEEvent(event=event_name, data=payload, id=self._last_id, retry=self._retry)


def _iter_raw_chunks(response: Any, chunk_size: int) -> Iterator[bytes]:
    """Yield raw byte chunks from a ``urllib3.HTTPResponse`` or file-like stream."""
    stream_fn = getattr(response, "stream", None)
    if callable(stream_fn):
        for chunk in stream_fn(chunk_size, decode_content=True):
            if chunk:
                yield chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode("utf-8")
        return

    read_fn = getattr(response, "read", None)
    if callable(read_fn):
        while True:
            try:
                chunk = read_fn(chunk_size)
            except TypeError:
                chunk = read_fn()
                if chunk:
                    yield chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode("utf-8")
                break
            if not chunk:
                break
            yield chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode("utf-8")
        return

    data = getattr(response, "data", None)
    if data:
        yield data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8")


def _close_sync(response: Any) -> None:
    close_fn = getattr(response, "close", None)
    if callable(close_fn):
        close_fn()
    release_fn = getattr(response, "release_conn", None)
    if callable(release_fn):
        release_fn()


async def _close_async(response: Any) -> None:
    aclose_fn = getattr(response, "aclose", None)
    if callable(aclose_fn):
        await aclose_fn()
        return
    _close_sync(response)


def iter_sse(response: Any, *, chunk_size: int = 1024) -> Iterator[SSEEvent]:
    """Synchronously parse an HTTP SSE response stream into :class:`SSEEvent`s."""
    parser = _SSELineParser()
    try:
        for chunk in _iter_raw_chunks(response, chunk_size):
            for event in parser.feed_bytes(chunk):
                yield event
            if parser.done:
                return
        for event in parser.finish():
            yield event
    finally:
        _close_sync(response)


async def aiter_sse(response: Any, *, chunk_size: int = 1024) -> AsyncIterator[SSEEvent]:
    """Asynchronously parse an HTTP SSE response stream into :class:`SSEEvent`s.

    Supports async byte/text streams (such as ``httpx.Response.aiter_bytes()``)
    as well as ``urllib3.HTTPResponse`` streams read off the event loop.
    """
    parser = _SSELineParser()
    try:
        aiter_bytes = getattr(response, "aiter_bytes", None)
        if callable(aiter_bytes):
            async for chunk in aiter_bytes(chunk_size):
                for event in parser.feed_bytes(chunk):
                    yield event
                if parser.done:
                    return
        elif hasattr(response, "__aiter__"):
            async for chunk in response:
                raw = chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode("utf-8")
                for event in parser.feed_bytes(raw):
                    yield event
                if parser.done:
                    return
        else:
            iterator = _iter_raw_chunks(response, chunk_size)
            sentinel = object()
            while True:
                chunk = await asyncio.to_thread(next, iterator, sentinel)
                if chunk is sentinel:
                    break
                assert isinstance(chunk, (bytes, bytearray))
                for event in parser.feed_bytes(bytes(chunk)):
                    yield event
                if parser.done:
                    return
        for event in parser.finish():
            yield event
    finally:
        await _close_async(response)


class _ErrorResponseAdapter:
    """Normalizes ``urllib3.HTTPResponse`` and ``RESTResponse`` for ``ApiException``."""

    def __init__(self, response: Any, raw: bytes) -> None:
        self.status = getattr(response, "status", None) or getattr(response, "status_code", 0)
        self.reason = getattr(response, "reason", None) or getattr(response, "reason_phrase", "")
        self.data = raw
        self._headers = _read_headers(response)

    def getheaders(self) -> Any:
        return self._headers

    def getheader(self, name: str, default: Optional[str] = None) -> Optional[str]:
        getter = getattr(self._headers, "get", None)
        if callable(getter):
            val = getter(name)
            if val is not None:
                return val
            for k, v in self._headers.items():
                if k.lower() == name.lower():
                    return v
        return default


def _read_headers(response: Any) -> Dict[str, str]:
    getheaders = getattr(response, "getheaders", None)
    if callable(getheaders):
        raw_headers = getheaders()
    else:
        raw_headers = getattr(response, "headers", {}) or {}
    return dict(raw_headers) if raw_headers else {}


def _check_stream_status(response: Any) -> None:
    status = getattr(response, "status", None)
    if status is None:
        status = getattr(response, "status_code", 200)
    if 200 <= status <= 299:
        return

    read_fn = getattr(response, "read", None)
    raw = read_fn() if callable(read_fn) else getattr(response, "data", b"")
    if isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
    elif isinstance(raw, (bytes, bytearray)):
        raw_bytes = bytes(raw)
    else:
        raw_bytes = b""
    text = raw_bytes.decode("utf-8", "replace")
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = text or None

    adapter = _ErrorResponseAdapter(response, raw_bytes)
    _close_sync(response)

    stop = refusal(
        Reply(
            status=status,
            body=parsed,
            request=adapter.getheader("x-request-id", "") or "",
        )
    )
    if stop is not None:
        raise stop
    raise ApiException.from_response(http_resp=adapter, body=text, data=parsed)


def _resolve_ai_api(api: Any) -> AiApi:
    return api if isinstance(api, AiApi) else AiApi(api)


def _with_stream_true(request: OpenaiChatCompletionRequest) -> OpenaiChatCompletionRequest:
    if request.stream is True:
        return request
    return request.model_copy(update={"stream": True})


def _sse_headers(headers: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    merged = dict(headers or {})
    merged.setdefault("Accept", "text/event-stream")
    return merged


def stream_chat_completions(
    api: Any,
    request: OpenaiChatCompletionRequest,
    *,
    chunk_size: int = 1024,
    **kwargs: Any,
) -> Iterator[ChatCompletionChunk]:
    """Stream chat completion chunks synchronously via ``AiApi.post_chat_completions_without_preload_content``."""
    ai = _resolve_ai_api(api)
    req = _with_stream_true(request)
    headers = _sse_headers(kwargs.pop("_headers", None))
    response = ai.post_chat_completions_without_preload_content(req, _headers=headers, **kwargs)
    _check_stream_status(response)
    for event in iter_sse(response, chunk_size=chunk_size):
        if not event.data:
            continue
        payload = event.json()
        if isinstance(payload, dict):
            yield ChatCompletionChunk.from_dict(payload)


async def astream_chat_completions(
    api: Any,
    request: OpenaiChatCompletionRequest,
    *,
    chunk_size: int = 1024,
    **kwargs: Any,
) -> AsyncIterator[ChatCompletionChunk]:
    """Stream chat completion chunks asynchronously over ``AiApi.post_chat_completions_without_preload_content``."""
    ai = _resolve_ai_api(api)
    req = _with_stream_true(request)
    headers = _sse_headers(kwargs.pop("_headers", None))
    response = await asyncio.to_thread(
        ai.post_chat_completions_without_preload_content,
        req,
        _headers=headers,
        **kwargs,
    )
    await asyncio.to_thread(_check_stream_status, response)
    async for event in aiter_sse(response, chunk_size=chunk_size):
        if not event.data:
            continue
        payload = event.json()
        if isinstance(payload, dict):
            yield ChatCompletionChunk.from_dict(payload)


def stream_responses(
    api: Any,
    response_id: str,
    *,
    chunk_size: int = 1024,
    **kwargs: Any,
) -> Iterator[SSEEvent]:
    """Stream response SSE events synchronously via ``AiApi.get_responses_by_id_stream_without_preload_content``."""
    ai = _resolve_ai_api(api)
    headers = _sse_headers(kwargs.pop("_headers", None))
    response = ai.get_responses_by_id_stream_without_preload_content(response_id, _headers=headers, **kwargs)
    _check_stream_status(response)
    yield from iter_sse(response, chunk_size=chunk_size)


async def astream_responses(
    api: Any,
    response_id: str,
    *,
    chunk_size: int = 1024,
    **kwargs: Any,
) -> AsyncIterator[SSEEvent]:
    """Stream response SSE events asynchronously via ``AiApi.get_responses_by_id_stream_without_preload_content``."""
    ai = _resolve_ai_api(api)
    headers = _sse_headers(kwargs.pop("_headers", None))
    response = await asyncio.to_thread(
        ai.get_responses_by_id_stream_without_preload_content,
        response_id,
        _headers=headers,
        **kwargs,
    )
    await asyncio.to_thread(_check_stream_status, response)
    async for event in aiter_sse(response, chunk_size=chunk_size):
        yield event
