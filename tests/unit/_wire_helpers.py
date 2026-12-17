"""Test-only protobuf writer for the observe wire codec: builds WriteRequest and logproto.PushRequest bytes."""

from __future__ import annotations

import struct


def varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def int64(value: int) -> int:
    """Two's-complement view of a signed int64, as protobuf puts it on the wire."""
    return value & 0xFFFFFFFFFFFFFFFF


def _b(text: str | bytes) -> bytes:
    return text if isinstance(text, bytes) else text.encode("utf-8")


def ld(number: int, payload: str | bytes) -> bytes:
    data = _b(payload)
    return varint((number << 3) | 2) + varint(len(data)) + data


def vf(number: int, value: int) -> bytes:
    return varint(number << 3) + varint(value)


def pair(name: str | bytes, value: str | bytes) -> bytes:
    """A Label / LabelPairAdapter message body."""
    return ld(1, name) + ld(2, value)


def sample(value: float, ts_ms: int) -> bytes:
    """A Sample message as field 2 of a TimeSeries."""
    return ld(2, varint((1 << 3) | 1) + struct.pack("<d", value) + vf(2, ts_ms))


def time_series(labels: list[tuple[str | bytes, str | bytes]], rest: bytes = b"") -> bytes:
    return b"".join(ld(1, pair(n, v)) for n, v in labels) + rest


def write_request(series: list[bytes], tail: bytes = b"") -> bytes:
    return b"".join(ld(1, s) for s in series) + tail


def entry(seconds: int, nanos: int, line: str | bytes, metadata: list[tuple[str, str]] = ()) -> bytes:
    stamp = vf(1, int64(seconds)) + vf(2, int64(nanos))
    return ld(1, stamp) + ld(2, line) + b"".join(ld(3, pair(n, v)) for n, v in metadata)


def stream(selector: str | bytes, entries: list[bytes]) -> bytes:
    return ld(1, selector) + b"".join(ld(2, e) for e in entries)


def push_request(streams: list[bytes]) -> bytes:
    return b"".join(ld(1, s) for s in streams)
