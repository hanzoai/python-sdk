import asyncio
from io import BytesIO

from hanzoai.stream import aiter_sse, iter_sse


def test_iter_sse_preserves_utf8_split_across_chunks():
    data = "data: 你好 é 🙂\n\n".encode("utf-8")
    assert [event.data for event in iter_sse(BytesIO(data), chunk_size=1)] == ["你好 é 🙂"]


def test_aiter_sse_preserves_utf8_split_across_chunks():
    class Response:
        async def aiter_bytes(self, _):
            for byte in "data: 你好 é 🙂\n\n".encode("utf-8"):
                yield bytes([byte])

    async def collect():
        return [event.data async for event in aiter_sse(Response())]

    assert asyncio.run(collect()) == ["你好 é 🙂"]
