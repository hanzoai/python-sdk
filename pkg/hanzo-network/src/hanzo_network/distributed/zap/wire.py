"""Native ZAP wire framing and binary payload codec for hanzo-network.

Wire format (zero protobuf, zero gRPC, zero external dependencies):
    Frame:   [4B magic "ZAP\\x01"][4B big-endian payload_len][payload]
    Payload: [4B big-endian meta_len][UTF-8 JSON header][raw binary attachments]

Tensor payloads are carried verbatim in the raw binary attachments section and
referenced by (offset, nbytes, shape, dtype) from the JSON header, avoiding
base64 inflation and protobuf serialization overhead.
"""

from __future__ import annotations

import asyncio
import json
import platform
import struct
from typing import Any, Sequence

ZAP_MAGIC = b"ZAP\x01"
FRAME_HEADER = struct.Struct(">4sI")
META_LEN_HEADER = struct.Struct(">I")
MAX_FRAME_SIZE = 256 * 1024 * 1024  # 256 MiB

try:
    import numpy as np
except ImportError:  # pragma: no cover - numpy optional when only dict RPC is used
    np = None  # type: ignore[assignment]


def _get_array_backend():
    if platform.system().lower() == "darwin" and platform.machine().lower() == "arm64":
        try:
            import mlx.core as mx

            return mx
        except ImportError:
            pass
    return np


def encode_frame(payload: bytes) -> bytes:
    """Wrap raw payload bytes in a native ZAP\\x01 length-prefixed frame."""
    length = len(payload)
    if length > MAX_FRAME_SIZE:
        raise ValueError(f"ZAP frame exceeds max size ({length} > {MAX_FRAME_SIZE})")
    return FRAME_HEADER.pack(ZAP_MAGIC, length) + payload


def decode_frame(data: bytes) -> tuple[bytes, bytes]:
    """Decode one ZAP\\x01 frame from a bytes buffer, returning (payload, remainder)."""
    if len(data) < FRAME_HEADER.size:
        raise ValueError(
            f"Incomplete ZAP frame header: {len(data)} < {FRAME_HEADER.size}"
        )
    magic, length = FRAME_HEADER.unpack_from(data, 0)
    if magic != ZAP_MAGIC:
        raise ValueError(f"Invalid ZAP magic: {magic!r} (expected {ZAP_MAGIC!r})")
    if length > MAX_FRAME_SIZE:
        raise ValueError(f"ZAP frame exceeds max size ({length} > {MAX_FRAME_SIZE})")
    end = FRAME_HEADER.size + length
    if len(data) < end:
        raise ValueError(f"Incomplete ZAP frame payload: {len(data)} < {end}")
    return data[FRAME_HEADER.size : end], data[end:]


async def write_frame(writer: asyncio.StreamWriter, payload: bytes) -> None:
    """Write a native ZAP\\x01 length-prefixed frame to an asyncio StreamWriter."""
    writer.write(encode_frame(payload))
    await writer.drain()


async def read_frame(
    reader: asyncio.StreamReader, max_size: int = MAX_FRAME_SIZE
) -> bytes:
    """Read one native ZAP\\x01 length-prefixed frame from an asyncio StreamReader."""
    header = await reader.readexactly(FRAME_HEADER.size)
    magic, length = FRAME_HEADER.unpack(header)
    if magic != ZAP_MAGIC:
        raise ValueError(f"Invalid ZAP magic: {magic!r} (expected {ZAP_MAGIC!r})")
    if length > max_size:
        raise ValueError(f"ZAP frame exceeds max size ({length} > {max_size})")
    if length == 0:
        return b""
    return await reader.readexactly(length)


def encode_message(header: dict[str, Any], blobs: Sequence[bytes] = ()) -> bytes:
    """Encode a JSON metadata header plus optional raw binary blobs into a ZAP payload."""
    meta_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    parts: list[bytes] = [META_LEN_HEADER.pack(len(meta_bytes)), meta_bytes]
    if blobs:
        parts.extend(blobs)
    return b"".join(parts)


def decode_message(payload: bytes) -> tuple[dict[str, Any], memoryview]:
    """Decode a ZAP payload into (header_dict, binary_attachments_view)."""
    if len(payload) < META_LEN_HEADER.size:
        raise ValueError(
            f"ZAP payload too short for metadata header: {len(payload)} bytes"
        )
    (meta_len,) = META_LEN_HEADER.unpack_from(payload, 0)
    meta_end = META_LEN_HEADER.size + meta_len
    if meta_end > len(payload):
        raise ValueError(
            f"ZAP metadata length {meta_len} exceeds payload length {len(payload)}"
        )
    header = json.loads(payload[META_LEN_HEADER.size : meta_end].decode("utf-8"))
    if not isinstance(header, dict):
        raise TypeError("ZAP message header must be a JSON object")
    return header, memoryview(payload)[meta_end:]


def pack_tensor(
    tensor: Any, blobs: list[bytes], offset: int
) -> tuple[dict[str, Any], int]:
    """Append raw tensor bytes to blobs and return its descriptor and new offset."""
    if np is None:
        raise RuntimeError("numpy is required to serialize tensors")
    arr = np.ascontiguousarray(np.asarray(tensor))
    raw = arr.tobytes()
    blobs.append(raw)
    desc = {
        "shape": list(arr.shape),
        "dtype": str(arr.dtype),
        "offset": offset,
        "nbytes": len(raw),
    }
    return desc, offset + len(raw)


def unpack_tensor(desc: dict[str, Any] | None, binary: memoryview) -> Any | None:
    """Reconstruct a numpy ndarray from a tensor descriptor and binary view."""
    if not desc:
        return None
    if np is None:
        raise RuntimeError("numpy is required to deserialize tensors")
    offset = int(desc["offset"])
    nbytes = int(desc["nbytes"])
    shape = tuple(int(dim) for dim in desc["shape"])
    dtype = np.dtype(desc["dtype"])
    raw = binary[offset : offset + nbytes]
    return np.frombuffer(raw, dtype=dtype).reshape(shape).copy()


def pack_inference_state(
    inference_state: dict[str, Any] | None, blobs: list[bytes], offset: int
) -> tuple[dict[str, Any] | None, int]:
    """Serialize an inference_state dict with zero-base64 tensor attachments."""
    if inference_state is None:
        return None, offset
    mx = _get_array_backend()
    array_types = tuple(
        t for t in (getattr(mx, "array", None), getattr(np, "ndarray", None)) if isinstance(t, type)
    )
    tensor_data: dict[str, Any] = {}
    tensor_list_data: dict[str, list[dict[str, Any]]] = {}
    other_data: dict[str, Any] = {}
    for k, v in inference_state.items():
        if array_types and isinstance(v, array_types):
            desc, offset = pack_tensor(v, blobs, offset)
            tensor_data[k] = desc
        elif (
            isinstance(v, list)
            and array_types
            and len(v) > 0
            and all(isinstance(item, array_types) for item in v)
        ):
            descs = []
            for item in v:
                desc, offset = pack_tensor(item, blobs, offset)
                descs.append(desc)
            tensor_list_data[k] = descs
        else:
            other_data[k] = v
    return (
        {
            "tensor_data": tensor_data,
            "tensor_list_data": tensor_list_data,
            "other_data": other_data,
        },
        offset,
    )


def unpack_inference_state(
    desc: dict[str, Any] | None, binary: memoryview
) -> dict[str, Any] | None:
    """Deserialize an inference_state dict from ZAP header descriptor + binary view."""
    if desc is None:
        return None
    mx = _get_array_backend()
    state: dict[str, Any] = {}
    for k, t_desc in desc.get("tensor_data", {}).items():
        arr = unpack_tensor(t_desc, binary)
        state[k] = mx.array(arr) if mx is not None and hasattr(mx, "array") else arr
    for k, t_list in desc.get("tensor_list_data", {}).items():
        items = []
        for t_desc in t_list:
            arr = unpack_tensor(t_desc, binary)
            items.append(
                mx.array(arr) if mx is not None and hasattr(mx, "array") else arr
            )
        state[k] = items
    other = desc.get("other_data")
    if isinstance(other, dict):
        state.update(other)
    return state


def parse_address(address: str) -> tuple[str, Any]:
    """Parse a ZAP peer address into ('unix', path) or ('tcp', (host, port))."""
    if address.startswith("unix://"):
        return ("unix", address[len("unix://") :])
    if address.startswith("/"):
        return ("unix", address)
    if address.startswith("["):
        host_end = address.find("]")
        if host_end == -1 or host_end + 1 >= len(address) or address[host_end + 1] != ":":
            raise ValueError(f"Invalid IPv6 ZAP address: {address!r}")
        host = address[1:host_end]
        port = int(address[host_end + 2 :])
        return ("tcp", (host, port))
    host, sep, port_str = address.rpartition(":")
    if not sep or not host:
        raise ValueError(f"Invalid ZAP address (expected host:port or unix://path): {address!r}")
    return ("tcp", (host, int(port_str)))
