"""chat — sync/async streaming completions and tool calls.

    POST /v1/chat/completions   post_chat_completions

Demonstrates the typed ``OpenaiChatCompletionRequest`` surface in
``hanzoai.cloud`` together with sync and ``asyncio`` SSE streaming via
``hanzoai.stream``.

    python -m examples.chat
"""

from __future__ import annotations

import asyncio

from hanzoai.cloud import (
    AiApi,
    OpenaiTool,
    OpenaiFunctionDefinition,
    OpenaiChatCompletionMessage,
    OpenaiChatCompletionRequest,
)
from hanzoai.stream import stream_chat_completions, astream_chat_completions
from examples.client import MODEL, run, client


def build_tool_request(model: str = MODEL) -> OpenaiChatCompletionRequest:
    """Build a chat completion request declaring a typed weather tool."""
    return OpenaiChatCompletionRequest(
        model=model,
        messages=[
            OpenaiChatCompletionMessage(
                role="user",
                content="Check the current weather in San Francisco using the weather tool.",
            )
        ],
        tools=[
            OpenaiTool(
                type="function",
                function=OpenaiFunctionDefinition(
                    name="get_weather",
                    description="Get current weather for a city.",
                    parameters={
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                        "required": ["city"],
                    },
                ),
            )
        ],
        tool_choice="auto",
    )


async def stream_async(ai: AiApi, model: str = MODEL) -> str:
    """Stream one completion asynchronously and return the concatenated text."""
    req = OpenaiChatCompletionRequest(
        model=model,
        messages=[OpenaiChatCompletionMessage(role="user", content="Reply with one short greeting.")],
        stream=True,
    )
    parts: list[str] = []
    async for chunk in astream_chat_completions(ai, req):
        if chunk.content:
            parts.append(chunk.content)
    return "".join(parts)


def main() -> None:
    with client() as api:
        ai = AiApi(api)

        tool_resp = ai.post_chat_completions(build_tool_request())
        first_choice = (tool_resp.choices or [None])[0]
        tool_calls = first_choice.message.tool_calls if first_choice and first_choice.message else None
        if tool_calls:
            names = [tc.function.name for tc in tool_calls if tc.function and tc.function.name]
            print(f"tool call(s): {', '.join(names)}")
        else:
            content = first_choice.message.content if first_choice and first_choice.message else ""
            print(f"completion: {content}")

        sync_req = OpenaiChatCompletionRequest(
            model=MODEL,
            messages=[OpenaiChatCompletionMessage(role="user", content="Say hello in three words.")],
            stream=True,
        )
        sync_text = "".join(chunk.content for chunk in stream_chat_completions(ai, sync_req) if chunk.content)
        print(f"sync stream: {sync_text}")

        async_text = asyncio.run(stream_async(ai))
        print(f"async stream: {async_text}")


if __name__ == "__main__":
    run(main)
