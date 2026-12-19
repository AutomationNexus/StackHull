"""The bounded wire codec of observe push ingest: snappy, protobuf and the two payloads agents push.

This module parses bytes that arrive from the internet (after the bearer token is checked, before anything is
forwarded), so it is written defensively and has no dependencies beyond the standard library:

- ``snappy_decode`` reads the snappy *block* format (what Prometheus remote write and Loki push use, not the
  framed format). It reads the declared length first and refuses it over the cap before any output exists, checks
  every literal and copy against the input and the declared length, and copies overlapping runs in linear time.
- ``snappy_encode`` writes a valid literal-only block; it never compresses, which keeps it trivially correct.
- ``iter_fields`` / ``read_varint`` are a minimal protobuf reader: varints of at most 10 bytes and 64 bits,
  bounds-checked lengths, fixed32/fixed64 skipped, groups and unknown wire types refused.
- ``rewrite_write_request`` rebuilds a Prometheus remote-write 1.0 ``WriteRequest``: it parses only the labels of
  each series, drops the client's ``agent``/``site`` labels, stamps the hub's values, sorts the set and copies
  every other series field (samples, exemplars, histograms) byte for byte. Metadata and unknown fields are dropped,
  and so is a whole series whose metric name starts with one of the caller's ``drop_prefixes`` (the families only
  the hub itself may write), unless the caller's ``keep_job`` names the one scrape job allowed to carry them: then
  a series of that ``job`` and without a ``hull_target`` label (which every other scrape of an agent sets) is kept.
- ``rewrite_loki_push`` turns a Loki push (snappy ``logproto.PushRequest`` or JSON) into Loki's JSON push payload
  with the same label stamping, parsing each protobuf stream's label selector with a small strict parser.

Every cap in ``Limits`` is enforced by refusing the request, never by truncating it. For any input the public
functions raise only ``WireError`` (malformed, HTTP 400) or its subclasses ``TooLarge`` (over a cap, HTTP 413) and
``TooSlow`` (past the decode's wall-clock budget, HTTP 503 with ``Retry-After``: a loaded hub, so the agent retries); the
``agent``/``site`` arguments come from the registry, not the request, and a bad one is a ``ValueError``. Error
messages name the rule that failed and never echo request content.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

from stackhull.observe.limits import DEADLINE_EVERY, DEFAULT_LIMITS, RATIO_FLOOR, Limits, TooLarge, TooSlow, WireError

__all__ = [
    "LOKI_JSON",
    "LOKI_PROTOBUF",
    "STAMPED_LABELS",
    "Field",
    "iter_fields",
    "loki_media_type",
    "parse_selector",
    "read_varint",
    "rewrite_loki_push",
    "rewrite_remote_write",
    "rewrite_write_request",
    "rewrite_write_request_counted",
    "snappy_decode",
    "snappy_encode",
]

STAMPED_LABELS = ("agent", "site")  # labels the hub owns: a client's values are dropped, the hub's stamped
LOKI_PROTOBUF = "application/x-protobuf"
LOKI_JSON = "application/json"

# Exceptions a parsing slip could raise on hostile input; the public functions turn them into WireError so that
# nothing but WireError/TooLarge ever reaches the HTTP layer.
_SLIPS = (IndexError, KeyError, ValueError, TypeError, OverflowError, RecursionError, AttributeError)

# The classic Prometheus label name, ASCII only. Prometheus 3 also allows UTF-8 names (quoted in selectors); this
# codec refuses them on purpose: every name it forwards is one any query, relabel rule or older reader can name.
# A name starting with ``__`` is reserved (Prometheus' internal and meta labels) and refused, except ``__name__``
# on a metric series; Loki stream labels and structured metadata may not use ``__`` names at all.
_LABEL_NAME = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*", re.ASCII)
_RESERVED_PREFIX = "__"
_METRIC_NAME_LABEL = "__name__"
_TARGET_LABEL = "hull_target"  # every scrape of an agent but its site daemon's sets it (observe.agent_config)
_SELECTOR_WS = " \t\r\n"
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"', re.DOTALL)
# Go's strconv.Quote / Unquote escapes (what Loki writes a stream's labels with): one-letter escapes, \xNN (a
# byte), \NNN (an octal byte), \uNNNN and \UNNNNNNNN (a code point). The bytes they make must be valid UTF-8.
_ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[0-7]{3}|.)", re.DOTALL)
_ESCAPES = {'"': '"', "\\": "\\", "'": "'", "n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f",
            "v": "\v"}
# JSON: a string token (unrolled, possessive: linear time) and the whole body as strings and the runs between them
_JSON_STRING = re.compile(rb'"[^"\\]*+(?:\\[\s\S][^"\\]*+)*+"')
_JSON_TOKENS = re.compile(rb'(?:"[^"\\]*+(?:\\[\s\S][^"\\]*+)*+"|[^"]++)*+')
_TS_DIGITS = re.compile(r"[0-9]{1,19}", re.ASCII)
_INT64_LIMIT = 1 << 63
_NANOS_PER_SECOND = 1_000_000_000


def _guard[T](fn: Callable[..., T], *args: Any) -> T:
    try:
        return fn(*args)
    except WireError:
        raise
    except _SLIPS as exc:
        raise WireError("malformed request body") from exc


def decode_deadline(limits: Limits = DEFAULT_LIMITS) -> float:
    """Return the ``time.monotonic`` deadline of one request's decode: every stage of it shares this one."""
    return time.monotonic() + limits.max_decode_s


def _check_stamp(agent: str, site: str) -> tuple[tuple[str, str], ...]:
    pairs = (("agent", agent), ("site", site))
    for name, value in pairs:
        if not isinstance(value, str) or not value or not value.isprintable():
            raise ValueError(f"the hub's {name} label must be a non-empty printable string")
    return pairs


# --------------------------------------------------------------------------------------------------- snappy


def snappy_decode(
    data: bytes | bytearray | memoryview,
    *,
    max_output: int = DEFAULT_LIMITS.max_decompressed_bytes,
    max_ratio: int = DEFAULT_LIMITS.max_decompression_ratio,
    max_ops: int = DEFAULT_LIMITS.max_snappy_ops,
    max_s: float = DEFAULT_LIMITS.max_decode_s,
    deadline: float | None = None,
) -> bytes:
    """Decode one snappy block, refusing a declared length over ``max_output`` before producing any output.

    ``deadline`` (``time.monotonic``, from ``decode_deadline``) replaces ``max_s`` from now, so a later stage of
    the same request shares one budget.

    Raises
    ------
    TooLarge
        The declared uncompressed length is over ``max_output``, or over ``max_ratio`` times the block's own size
        (when it is over ``RATIO_FLOOR``), or the block holds more than ``max_ops`` literals and copies.
    TooSlow
        The decode ran past its deadline.
    WireError
        A truncated or over-long length, a literal or copy that runs past the input or the declared length, a copy
        offset of 0 or beyond what was produced so far, trailing bytes, or output shorter than declared.
    """
    return _guard(_snappy_decode, bytes(data), max_output, max_ratio, max_ops, max_s, deadline)


def _snappy_decode(
    src: bytes,
    max_output: int,
    max_ratio: int = DEFAULT_LIMITS.max_decompression_ratio,
    max_ops: int = DEFAULT_LIMITS.max_snappy_ops,
    max_s: float = DEFAULT_LIMITS.max_decode_s,
    deadline: float | None = None,
) -> bytes:
    if deadline is None:
        deadline = time.monotonic() + max_s
    n = len(src)
    declared = 0
    pos = 0
    shift = 0
    while True:  # uvarint of a uint32: at most 5 bytes
        if pos >= n:
            raise WireError("snappy: truncated length")
        if pos >= 5:
            raise WireError("snappy: length varint is too long")
        byte = src[pos]
        pos += 1
        declared |= (byte & 0x7F) << shift
        if byte < 0x80:
            break
        shift += 7
    if declared > 0xFFFFFFFF:
        raise WireError("snappy: length does not fit 32 bits")
    if declared > max_output:
        raise TooLarge("snappy: declared length is over the cap")
    if declared > max(RATIO_FLOOR, max_ratio * n):
        raise TooLarge("snappy: declared length is over the decompression ratio cap")
    out = bytearray()
    ops = 0
    while pos < n:
        ops += 1
        if ops > max_ops:
            raise TooLarge("snappy: too many literals and copies")
        if ops % DEADLINE_EVERY == 0 and time.monotonic() > deadline:
            raise TooSlow("snappy: the decode took too long")
        tag = src[pos]
        pos += 1
        kind = tag & 3
        if kind == 0:  # literal
            length = tag >> 2
            if length >= 60:
                extra = length - 59
                if extra > n - pos:
                    raise WireError("snappy: truncated literal length")
                length = int.from_bytes(src[pos : pos + extra], "little")
                pos += extra
            length += 1
            if length > n - pos:
                raise WireError("snappy: literal runs past the input")
            if length > declared - len(out):
                raise WireError("snappy: output longer than declared")
            out += src[pos : pos + length]
            pos += length
            continue
        if kind == 1:  # copy, 11-bit offset
            if pos >= n:
                raise WireError("snappy: truncated copy")
            length = 4 + ((tag >> 2) & 7)
            offset = ((tag >> 5) << 8) | src[pos]
            pos += 1
        else:  # copy, 16-bit (kind 2) or 32-bit (kind 3) offset
            width = 2 if kind == 2 else 4
            if width > n - pos:
                raise WireError("snappy: truncated copy")
            length = (tag >> 2) + 1
            offset = int.from_bytes(src[pos : pos + width], "little")
            pos += width
        produced = len(out)
        if offset == 0 or offset > produced:
            raise WireError("snappy: copy offset out of range")
        if length > declared - produced:
            raise WireError("snappy: output longer than declared")
        start = produced - offset
        if offset >= length:
            out += out[start : start + length]
        else:  # the copy overlaps its own output: repeat the last `offset` bytes
            pattern = bytes(out[start:])
            out += (pattern * (length // offset + 1))[:length]
    if len(out) != declared:
        raise WireError("snappy: output shorter than declared")
    return bytes(out)


def snappy_encode(data: bytes | bytearray | memoryview) -> bytes:
    """Encode ``data`` as a valid snappy block made only of literals (no compression), at most 64 KiB each."""
    src = bytes(data)
    out = bytearray(_varint(len(src)))
    for start in range(0, len(src), 65536):
        chunk = src[start : start + 65536]
        size = len(chunk) - 1
        if size < 60:
            out.append(size << 2)
        elif size < 256:
            out += bytes((60 << 2, size))
        else:
            out.append(61 << 2)
            out += size.to_bytes(2, "little")
        out += chunk
    return bytes(out)


# ------------------------------------------------------------------------------------------------- protobuf

WIRE_VARINT = 0
WIRE_FIXED64 = 1
WIRE_LEN = 2
WIRE_FIXED32 = 5
_MAX_FIELD_NUMBER = (1 << 29) - 1


class Field(NamedTuple):
    """One protobuf field: ``buf[start:end]`` is the whole field, ``buf[value_start:end]`` its payload.

    ``value`` is the decoded integer of a varint field and the payload length of a length-delimited one.
    """

    number: int
    wire_type: int
    start: int
    value_start: int
    end: int
    value: int


def read_varint(buf: bytes, pos: int, end: int) -> tuple[int, int]:
    """Read a base-128 varint at ``buf[pos:end]``; return ``(value, next_pos)``.

    Raises ``WireError`` when it is truncated, longer than 10 bytes or does not fit 64 bits.
    """
    result = 0
    for index in range(10):
        if pos >= end:
            raise WireError("protobuf: truncated varint")
        byte = buf[pos]
        pos += 1
        if index == 9 and byte > 1:
            raise WireError("protobuf: varint does not fit 64 bits")
        result |= (byte & 0x7F) << (7 * index)
        if byte < 0x80:
            return result, pos
    raise WireError("protobuf: varint is longer than 10 bytes")


class Budget:
    """How many more protobuf fields one request may make ``iter_fields`` yield (``Limits.max_fields``)."""

    __slots__ = ("deadline", "left")

    def __init__(self, fields: int, max_s: float | None = None, deadline: float | None = None) -> None:
        self.left = fields
        if deadline is None and max_s is not None:  # a wall-clock backstop as well (``deadline`` wins: shared)
            deadline = time.monotonic() + max_s
        self.deadline = deadline


def iter_fields(buf: bytes, start: int = 0, end: int | None = None, budget: Budget | None = None) -> Iterator[Field]:
    """Yield the fields of the message in ``buf[start:end]`` in wire order, checking every length against ``end``.

    Raises ``WireError`` for a truncated field, a field number of 0 or over 2**29-1, a group (wire types 3 and
    4) or an unknown wire type (6, 7), and ``TooLarge`` once ``budget`` (shared by every call of one request)
    runs out: every field counts, known or not, so repeated or unknown fields cannot buy a long parse. Past the
    budget's deadline it raises ``TooSlow``.
    """
    if end is None:
        end = len(buf)
    if not 0 <= start <= end <= len(buf):
        raise WireError("protobuf: message bounds out of range")
    pos = start
    while pos < end:
        if budget is not None:
            budget.left -= 1
            if budget.left < 0:
                raise TooLarge("protobuf: too many fields")
            if budget.deadline is not None and budget.left % DEADLINE_EVERY == 0 and time.monotonic() > budget.deadline:
                raise TooSlow("protobuf: the decode took too long")
        field_start = pos
        key, pos = read_varint(buf, pos, end)
        number, wire_type = key >> 3, key & 7
        if number == 0 or number > _MAX_FIELD_NUMBER:
            raise WireError("protobuf: invalid field number")
        if wire_type == WIRE_VARINT:
            value, next_pos = read_varint(buf, pos, end)
            yield Field(number, wire_type, field_start, pos, next_pos, value)
        elif wire_type == WIRE_LEN:
            length, value_start = read_varint(buf, pos, end)
            if length > end - value_start:
                raise WireError("protobuf: length runs past the message")
            next_pos = value_start + length
            yield Field(number, wire_type, field_start, value_start, next_pos, length)
        elif wire_type in (WIRE_FIXED64, WIRE_FIXED32):
            width = 8 if wire_type == WIRE_FIXED64 else 4
            if width > end - pos:
                raise WireError("protobuf: truncated fixed-width field")
            next_pos = pos + width
            yield Field(number, wire_type, field_start, pos, next_pos, 0)
        elif wire_type in (3, 4):
            raise WireError("protobuf: groups are not supported")
        else:
            raise WireError("protobuf: unknown wire type")
        pos = next_pos


def _varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _len_field(number: int, payload: bytes) -> bytes:
    return _varint((number << 3) | WIRE_LEN) + _varint(len(payload)) + payload


def _expect(field: Field, wire_type: int, what: str) -> None:
    if field.wire_type != wire_type:
        raise WireError(f"protobuf: {what} has the wrong wire type")


# --------------------------------------------------------------------------------------------------- labels


def _utf8(raw: bytes, what: str) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise WireError(f"{what} is not valid UTF-8") from None


def _utf8_size(text: str, what: str) -> int:
    try:
        return len(text.encode("utf-8"))
    except UnicodeEncodeError:  # a lone surrogate from a JSON \ud800 escape
        raise WireError(f"{what} is not valid UTF-8") from None


def _check_name(name: str, size: int, limits: Limits) -> None:
    if size > limits.max_label_name_bytes:
        raise TooLarge("label name is over the cap")
    if not _LABEL_NAME.fullmatch(name):
        raise WireError("label name is not a valid Prometheus label name")


def _check_value(size: int, limits: Limits) -> None:
    if size > limits.max_label_value_bytes:
        raise TooLarge("label value is over the cap")


def _check_text_label(name: Any, value: Any, limits: Limits) -> tuple[str, str]:
    """Check a Loki label or structured metadata pair given as text (JSON, a selector): no ``__`` names."""
    if not isinstance(name, str) or not isinstance(value, str):
        raise WireError("label names and values must be strings")
    _check_name(name, _utf8_size(name, "label name"), limits)
    _refuse_reserved(name, metric=False)
    _check_value(_utf8_size(value, "label value"), limits)
    return name, value


def _refuse_reserved(name: str, *, metric: bool) -> None:
    """Refuse a ``__``-prefixed label name; a metric series keeps ``__name__``."""
    if name.startswith(_RESERVED_PREFIX) and not (metric and name == _METRIC_NAME_LABEL):
        raise WireError("label name is reserved (starts with __)")


def _read_label_pair(buf: bytes, start: int, end: int, limits: Limits, budget: Budget | None = None,
                     *, metric: bool = False) -> tuple[str, str]:  # fmt: skip
    """Parse a ``Label`` / ``LabelPairAdapter`` message (1 name, 2 value); size caps are checked before decoding."""
    name_span = value_span = (start, start)
    for field in iter_fields(buf, start, end, budget):
        if field.number in (1, 2):
            _expect(field, WIRE_LEN, "label")
            if field.number == 1:
                if field.value > limits.max_label_name_bytes:
                    raise TooLarge("label name is over the cap")
                name_span = (field.value_start, field.end)
            else:
                _check_value(field.value, limits)
                value_span = (field.value_start, field.end)
    name = _utf8(buf[name_span[0] : name_span[1]], "label name")
    _check_name(name, name_span[1] - name_span[0], limits)
    _refuse_reserved(name, metric=metric)
    return name, _utf8(buf[value_span[0] : value_span[1]], "label value")


def _add_label(labels: dict[str, str], name: str, value: str, limits: Limits) -> None:
    if name in labels:
        raise WireError("duplicate label name")
    labels[name] = value
    # The client's agent/site are dropped later, so allow two over the cap while reading; checked exactly after.
    if len(labels) > limits.max_labels_per_series + len(STAMPED_LABELS):
        raise TooLarge("too many labels")


def _stamped(labels: dict[str, str], stamp: tuple[tuple[str, str], ...], limits: Limits) -> dict[str, str]:
    merged = {name: value for name, value in labels.items() if name not in STAMPED_LABELS}
    merged.update(stamp)
    if len(merged) > limits.max_labels_per_series:
        raise TooLarge("too many labels")
    return {name: merged[name] for name in sorted(merged)}


# ---------------------------------------------------------------------------------------- remote write 1.0


def rewrite_write_request(
    raw: bytes | bytearray | memoryview, *, agent: str, site: str, limits: Limits = DEFAULT_LIMITS,
    drop_prefixes: tuple[str, ...] = (), keep_job: str | None = None,
) -> bytes:
    """Rebuild a decompressed remote-write 1.0 ``WriteRequest`` with the hub's ``agent``/``site`` labels.

    Kept: every ``TimeSeries`` (field 1), its labels rebuilt (client ``agent``/``site`` dropped, the hub's
    stamped, sorted by name) and every other series field copied byte for byte after them. Dropped: metadata
    (field 3), unknown top-level fields, and every series whose ``__name__`` starts with one of ``drop_prefixes``
    (still parsed and checked against every cap), except one whose ``job`` is ``keep_job`` and that has no
    ``hull_target`` label. Returns protobuf bytes; the caller snappy-encodes them.

    Raises
    ------
    TooLarge
        Over the decompressed size, the series count, the labels per series or a label name/value size cap.
    WireError
        Bad protobuf, a duplicate or invalid label name, a non-UTF-8 value, or a series without ``__name__``.
    """
    return rewrite_write_request_counted(raw, agent=agent, site=site, limits=limits, drop_prefixes=drop_prefixes,
                                         keep_job=keep_job)[0]  # fmt: skip


def rewrite_write_request_counted(
    raw: bytes | bytearray | memoryview, *, agent: str, site: str, limits: Limits = DEFAULT_LIMITS,
    deadline: float | None = None, drop_prefixes: tuple[str, ...] = (), keep_job: str | None = None,
) -> tuple[bytes, int]:
    """``rewrite_write_request``, and the number of samples and histograms it kept (counted in the same pass).

    ``deadline``: the request's shared decode deadline (``decode_deadline``); default ``max_decode_s`` from now.
    """
    stamp = _check_stamp(agent, site)
    return _guard(_rewrite_write_request, bytes(raw), stamp, limits, deadline, _check_prefixes(drop_prefixes),
                  _check_job(keep_job))  # fmt: skip


def _check_job(job: str | None) -> str | None:
    """Return ``job`` (None, or a non-empty label value of at most 128 characters); anything else is a ``ValueError``."""
    if job is not None and not (isinstance(job, str) and 0 < len(job) <= 128):
        raise ValueError("not a scrape job")
    return job


def _check_prefixes(prefixes: tuple[str, ...]) -> tuple[str, ...]:
    """Return ``prefixes`` as a tuple of non-empty metric-name prefixes; anything else is a ``ValueError``."""
    out = tuple(prefixes)
    if not all(isinstance(p, str) and p and _LABEL_NAME.fullmatch(p) for p in out):
        raise ValueError("not a metric name prefix")
    return out


def _now_ms() -> int:
    """Return the hub's clock in remote-write units (milliseconds since the epoch)."""
    return time.time_ns() // 1_000_000


_SAMPLE_TS = {2: 2, 4: 15}  # TimeSeries field (sample, histogram) -> its timestamp field (int64 ms)


def _timestamp(buf: bytes, field: Field, budget: Budget) -> int:
    """Return the int64 timestamp of a sample or histogram (the last one wins, as in protobuf; 0 when absent)."""
    _expect(field, WIRE_LEN, "sample" if field.number == 2 else "histogram")
    ts = 0
    for inner in iter_fields(buf, field.value_start, field.end, budget):
        if inner.number == _SAMPLE_TS[field.number]:
            _expect(inner, WIRE_VARINT, "timestamp")
            ts = inner.value - (1 << 64) if inner.value >= 1 << 63 else inner.value
    return ts


def _rewrite_write_request(buf: bytes, stamp: tuple[tuple[str, str], ...], limits: Limits,
                           deadline: float | None = None, drop: tuple[str, ...] = (),
                           keep_job: str | None = None) -> tuple[bytes, int]:  # fmt: skip
    if len(buf) > limits.max_decompressed_bytes:
        raise TooLarge("write request is over the decompressed cap")
    budget = Budget(limits.max_fields, limits.max_decode_s, deadline)
    now = _now_ms()
    window = (now - limits.max_sample_age_s * 1000, now + limits.max_future_s * 1000)
    out = bytearray()
    series = samples = 0
    for field in iter_fields(buf, budget=budget):
        if field.number != 1:
            continue  # metadata (3) and anything unknown are dropped (each still counted against the budget)
        _expect(field, WIRE_LEN, "time series")
        series += 1
        if series > limits.max_series:
            raise TooLarge("too many series")
        body, kept = _rewrite_series(buf, field.value_start, field.end, stamp, limits, budget, window, drop, keep_job)
        if body is None:  # every sample of it was too old, or its name is one the caller drops
            continue
        out += _len_field(1, body)
        samples += kept
    return bytes(out), samples


def _rewrite_series(buf: bytes, start: int, end: int, stamp: tuple[tuple[str, str], ...], limits: Limits,
                    budget: Budget, window: tuple[int, int],
                    drop: tuple[str, ...] = (), keep_job: str | None = None) -> tuple[bytes | None, int]:  # fmt: skip
    """Rewrite one series; ``(None, 0)`` when every sample was too old or its name starts with one of ``drop``.

    ``window`` bounds the sample timestamps; ``drop`` is checked after the whole series, so every cap still applies.
    A ``drop`` series is kept only when ``keep_job`` is its ``job`` and it has no ``hull_target`` label.
    """
    labels: dict[str, str] = {}
    rest = bytearray()
    samples = kept = 0
    for field in iter_fields(buf, start, end, budget):
        if field.number == 1:
            _expect(field, WIRE_LEN, "label")
            name, value = _read_label_pair(buf, field.value_start, field.end, limits, budget, metric=True)
            _add_label(labels, name, value, limits)
            continue
        if field.number in (2, 4):  # a sample or a histogram
            samples += 1
            if samples > limits.max_samples_per_series:
                raise TooLarge("too many samples in one series")
            ts = _timestamp(buf, field, budget)
            if ts > window[1]:
                raise WireError(f"a sample timestamp is more than {limits.max_future_s} s ahead of the hub's clock")
            if ts < window[0]:
                continue  # too old for Prometheus' head: dropped here rather than failing the whole push
            kept += 1
        # samples (2), exemplars (3), histograms (4) and anything else: byte for byte
        rest += buf[field.start : field.end]
    final = _stamped(labels, stamp, limits)
    if not final.get("__name__"):
        raise WireError("series has no __name__ label")
    if drop and final["__name__"].startswith(drop) and not _kept_job(final, keep_job):
        return None, 0
    out = bytearray()
    for name, value in final.items():
        out += _len_field(1, _len_field(1, name.encode("utf-8")) + _len_field(2, value.encode("utf-8")))
    if samples and not kept:
        return None, 0
    out += rest
    return bytes(out), kept


def _kept_job(labels: dict[str, str], keep_job: str | None) -> bool:
    """Say whether a ``drop`` series is the one ``keep_job`` scrape's own (that job, no ``hull_target``)."""
    return keep_job is not None and labels.get("job") == keep_job and _TARGET_LABEL not in labels


def rewrite_remote_write(
    body: bytes | bytearray | memoryview, *, agent: str, site: str, limits: Limits = DEFAULT_LIMITS,
    drop_prefixes: tuple[str, ...] = (), keep_job: str | None = None,
) -> bytes:
    """Run a whole remote-write body through the codec: size cap, snappy decode, rewrite, snappy encode.

    Raises what ``snappy_decode`` and ``rewrite_write_request`` raise, and ``TooLarge`` for a body over the
    compressed cap.
    """
    stamp = _check_stamp(agent, site)
    drop = _check_prefixes(drop_prefixes)
    job = _check_job(keep_job)
    data = bytes(body)
    if len(data) > limits.max_compressed_bytes:
        raise TooLarge("request body is over the compressed cap")
    deadline = decode_deadline(limits)  # one budget for both stages
    raw = _guard(_snappy_decode, data, limits.max_decompressed_bytes, limits.max_decompression_ratio,
                 limits.max_snappy_ops, limits.max_decode_s, deadline)  # fmt: skip
    return snappy_encode(_guard(_rewrite_write_request, raw, stamp, limits, deadline, drop, job)[0])


# ------------------------------------------------------------------------------------------------ loki push


def loki_media_type(content_type: str | None) -> str | None:
    """Return ``LOKI_PROTOBUF`` or ``LOKI_JSON`` for a ``Content-Type`` header, None for anything else (415)."""
    if not content_type or not isinstance(content_type, str):
        return None
    media = content_type.split(";", 1)[0].strip().lower()
    return media if media in (LOKI_PROTOBUF, LOKI_JSON) else None


def rewrite_loki_push(
    body: bytes | bytearray | memoryview,
    content_type: str | None,
    *,
    agent: str,
    site: str,
    limits: Limits = DEFAULT_LIMITS,
) -> dict[str, Any]:
    """Turn a Loki push body into Loki's JSON push payload with the hub's ``agent``/``site`` stream labels.

    ``content_type`` is ``application/x-protobuf`` (snappy ``logproto.PushRequest``) or ``application/json``;
    the caller checks the ``Content-Encoding`` first. The result is ``{"streams": [{"stream": {labels},
    "values": [[ts_ns, line] or [ts_ns, line, {structured metadata}]]}]}``, each timestamp a decimal string
    of nanoseconds. Client ``agent``/``site`` are dropped from stream labels and structured metadata alike.

    Raises
    ------
    TooLarge
        Over the compressed or decompressed size, the stream or line count, the line size or a label cap.
    WireError
        Another content type, bad snappy/protobuf/JSON, a malformed label selector, a duplicate or invalid label
        name, non-UTF-8 text, or a timestamp that is negative or does not fit int64 nanoseconds.
    """
    stamp = _check_stamp(agent, site)
    data = bytes(body)
    media = loki_media_type(content_type)
    if media is None:
        raise WireError("unsupported content type")
    if len(data) > limits.max_compressed_bytes:
        raise TooLarge("request body is over the compressed cap")
    if media == LOKI_PROTOBUF:
        return _guard(_loki_from_protobuf, data, stamp, limits)
    return _guard(_loki_from_json, data, stamp, limits)


def _loki_from_protobuf(data: bytes, stamp: tuple[tuple[str, str], ...], limits: Limits) -> dict[str, Any]:
    deadline = decode_deadline(limits)  # one budget for the snappy and the protobuf stage
    raw = _snappy_decode(data, limits.max_decompressed_bytes, limits.max_decompression_ratio, limits.max_snappy_ops,
                         limits.max_decode_s, deadline)  # fmt: skip
    budget = Budget(limits.max_fields, deadline=deadline)
    streams: list[dict[str, Any]] = []
    lines = 0
    for field in iter_fields(raw, budget=budget):
        if field.number != 1:
            continue
        _expect(field, WIRE_LEN, "stream")
        if len(streams) >= limits.max_streams:
            raise TooLarge("too many streams")
        selector: str | None = None
        values: list[list[Any]] = []
        for part in iter_fields(raw, field.value_start, field.end, budget):
            if part.number == 1:
                _expect(part, WIRE_LEN, "stream labels")
                if part.value > _selector_cap(limits):
                    raise TooLarge("stream labels are over the cap")
                selector = _utf8(raw[part.value_start : part.end], "stream labels")
            elif part.number == 2:
                _expect(part, WIRE_LEN, "entry")
                lines += 1
                if lines > limits.max_lines:
                    raise TooLarge("too many lines")
                values.append(_protobuf_entry(raw, part.value_start, part.end, limits, budget))
        if selector is None:
            raise WireError("stream has no labels")
        streams.append({"stream": _stamped(_parse_selector(selector, limits), stamp, limits), "values": values})
    return {"streams": streams}


def _protobuf_entry(raw: bytes, start: int, end: int, limits: Limits, budget: Budget) -> list[Any]:
    ts_ns = 0
    line = ""
    metadata: dict[str, str] = {}
    for field in iter_fields(raw, start, end, budget):
        if field.number == 1:
            _expect(field, WIRE_LEN, "timestamp")
            ts_ns = _protobuf_timestamp(raw, field.value_start, field.end, budget)
        elif field.number == 2:
            _expect(field, WIRE_LEN, "line")
            if field.value > limits.max_line_bytes:
                raise TooLarge("line is over the cap")
            line = _utf8(raw[field.value_start : field.end], "line")
        elif field.number == 3:
            _expect(field, WIRE_LEN, "structured metadata")
            name, value = _read_label_pair(raw, field.value_start, field.end, limits, budget)
            _add_label(metadata, name, value, limits)
    return _entry(ts_ns, line, metadata, limits)


def _protobuf_timestamp(raw: bytes, start: int, end: int, budget: Budget | None = None) -> int:
    seconds = nanos = 0
    for field in iter_fields(raw, start, end, budget):
        if field.number in (1, 2):
            _expect(field, WIRE_VARINT, "timestamp")
            if field.number == 1:
                seconds = field.value
            else:
                nanos = field.value
    if seconds >= _INT64_LIMIT or nanos >= _NANOS_PER_SECOND:  # a negative int64/int32 arrives as a huge varint
        raise WireError("timestamp is out of range")
    ts_ns = seconds * _NANOS_PER_SECOND + nanos
    if ts_ns >= _INT64_LIMIT:
        raise WireError("timestamp is out of range")
    return ts_ns


def _entry(ts_ns: int, line: str, metadata: dict[str, str], limits: Limits) -> list[Any]:
    kept = {name: value for name, value in metadata.items() if name not in STAMPED_LABELS}
    if len(kept) > limits.max_labels_per_series:
        raise TooLarge("too many structured metadata labels")
    entry: list[Any] = [str(ts_ns), line]
    if kept:
        entry.append(kept)
    return entry


def _reject_constant(name: str) -> Any:
    raise WireError("JSON: NaN and Infinity are not allowed")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise WireError("JSON: duplicate key")
        obj[key] = value
    return obj


def _json_containers(limits: Limits) -> int:
    # the root and its streams list; each stream's object, labels and values list; each value's list and metadata
    # object: the most objects and arrays a push within the caps can hold
    return 2 + 3 * limits.max_streams + 2 * limits.max_lines


def _check_json_shape(data: bytes, limits: Limits) -> None:
    """Refuse, before parsing, a body with more objects and arrays than a push within the caps can hold.

    Brackets inside strings (a log line that is JSON itself) do not count: the strings are cut out first. Both
    regular expressions are possessive, so this takes linear time; a string that never ends is malformed.
    """
    whole = _JSON_TOKENS.match(data)
    if whole is None or whole.end() != len(data):
        raise WireError("JSON: not a valid document")
    bare = _JSON_STRING.sub(b"", data)
    if bare.count(b"{") + bare.count(b"[") > _json_containers(limits):
        raise TooLarge("JSON: more objects and arrays than the caps allow")


def _loki_from_json(data: bytes, stamp: tuple[tuple[str, str], ...], limits: Limits) -> dict[str, Any]:
    if len(data) > limits.max_decompressed_bytes:
        raise TooLarge("request body is over the decompressed cap")
    _check_json_shape(data, limits)
    try:
        doc = json.loads(
            _utf8(data, "request body"), parse_constant=_reject_constant, object_pairs_hook=_unique_object
        )
    except json.JSONDecodeError:
        raise WireError("JSON: not a valid document") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("streams"), list):
        raise WireError("JSON: expected an object with a streams list")
    if len(doc["streams"]) > limits.max_streams:
        raise TooLarge("too many streams")
    streams: list[dict[str, Any]] = []
    lines = 0
    for item in doc["streams"]:
        if not isinstance(item, dict) or not isinstance(item.get("stream"), dict):
            raise WireError("JSON: each stream needs a stream object")
        values_in = item.get("values")
        if not isinstance(values_in, list):
            raise WireError("JSON: each stream needs a values list")
        labels: dict[str, str] = {}
        for name, value in item["stream"].items():
            _add_label(labels, *_check_text_label(name, value, limits), limits)
        lines += len(values_in)
        if lines > limits.max_lines:
            raise TooLarge("too many lines")
        values = [_json_entry(value, limits) for value in values_in]
        streams.append({"stream": _stamped(labels, stamp, limits), "values": values})
    return {"streams": streams}


def _json_entry(value: Any, limits: Limits) -> list[Any]:
    if not isinstance(value, list) or len(value) not in (2, 3):
        raise WireError("JSON: each value must be [timestamp, line] or [timestamp, line, metadata]")
    ts, line = value[0], value[1]
    if not isinstance(ts, str) or not _TS_DIGITS.fullmatch(ts) or int(ts) >= _INT64_LIMIT:
        raise WireError("JSON: timestamp must be a decimal string of int64 nanoseconds")
    if not isinstance(line, str):
        raise WireError("JSON: line must be a string")
    if _utf8_size(line, "line") > limits.max_line_bytes:
        raise TooLarge("line is over the cap")
    metadata: dict[str, str] = {}
    if len(value) == 3:
        if not isinstance(value[2], dict):
            raise WireError("JSON: structured metadata must be an object")
        for name, meta in value[2].items():
            _add_label(metadata, *_check_text_label(name, meta, limits), limits)
    return _entry(int(ts), line, metadata, limits)


# ------------------------------------------------------------------------------------------ label selector


def _selector_cap(limits: Limits) -> int:
    # Every label written out with its value fully escaped, plus quoting and separators; generous on purpose.
    per_label = limits.max_label_name_bytes + 2 * limits.max_label_value_bytes + 16
    return (limits.max_labels_per_series + len(STAMPED_LABELS)) * per_label + 64


def _skip_ws(text: str, pos: int) -> int:
    while pos < len(text) and text[pos] in _SELECTOR_WS:
        pos += 1
    return pos


def _escape_bytes(code: str) -> bytes:
    """Return the bytes one Go escape (without its backslash) stands for."""
    if len(code) == 1:
        replacement = _ESCAPES.get(code)
        if replacement is None:
            raise WireError("label selector: unsupported escape")
        return replacement.encode("ascii")
    if code[0] == "x":
        return bytes((int(code[1:], 16),))
    if code[0] in "uU":
        point = int(code[1:], 16)
        if point > 0x10FFFF or 0xD800 <= point <= 0xDFFF:
            raise WireError("label selector: escape is not a valid code point")
        return chr(point).encode("utf-8")
    value = int(code, 8)  # \NNN
    if value > 0xFF:
        raise WireError("label selector: octal escape is over 255")
    return bytes((value,))


def _unquote(body: str) -> str:
    """Decode the inside of a Go-quoted string; the bytes the escapes make must be valid UTF-8."""
    if "\\" not in body:
        return body
    out = bytearray()
    pos = 0
    for match in _ESCAPE.finditer(body):
        out += body[pos : match.start()].encode("utf-8")
        out += _escape_bytes(match.group(1))
        pos = match.end()
    out += body[pos:].encode("utf-8")
    return _utf8(bytes(out), "label value")


def parse_selector(text: str, limits: Limits = DEFAULT_LIMITS) -> dict[str, str]:
    r"""Parse a Loki stream label set like ``{a="b", c="d"}`` into a dict, strictly.

    Accepted: ``{`` then zero or more ``name="value"`` pairs separated by ``,``, then ``}``, with optional
    whitespace between tokens. Values are double-quoted with Go's escapes (``strconv.Quote``): ``\"``, ``\\``,
    ``\'``, ``\a \b \f \n \r \t \v``, ``\xNN``, ``\NNN`` (octal), ``\uNNNN`` and ``\UNNNNNNNN``; the decoded value must
    be valid UTF-8. Names starting with ``__`` are refused. Anything else (other matchers, a trailing comma, unquoted values, text after ``}``) is a
    ``WireError``; label caps raise ``TooLarge``.
    """
    return _guard(_parse_selector, text, limits)


def _parse_selector(text: str, limits: Limits) -> dict[str, str]:
    if not isinstance(text, str):
        raise WireError("label selector must be text")
    if len(text) > _selector_cap(limits):
        raise TooLarge("stream labels are over the cap")
    labels: dict[str, str] = {}
    pos = _skip_ws(text, 0)
    if not text.startswith("{", pos):
        raise WireError("label selector must start with {")
    pos = _skip_ws(text, pos + 1)
    if text.startswith("}", pos):
        pos += 1
    else:
        while True:
            name_match = _LABEL_NAME.match(text, pos)
            if name_match is None:
                raise WireError("label selector: expected a label name")
            name = name_match.group(0)
            pos = _skip_ws(text, name_match.end())
            if not text.startswith("=", pos) or text.startswith("=~", pos):
                raise WireError("label selector: expected =")
            pos = _skip_ws(text, pos + 1)
            value_match = _QUOTED.match(text, pos)
            if value_match is None:
                raise WireError("label selector: expected a quoted value")
            value = _unquote(value_match.group(1))
            _check_text_label(name, value, limits)
            _add_label(labels, name, value, limits)
            pos = _skip_ws(text, value_match.end())
            if text.startswith(",", pos):
                pos = _skip_ws(text, pos + 1)
                continue
            if text.startswith("}", pos):
                pos += 1
                break
            raise WireError("label selector: expected , or }")
    if _skip_ws(text, pos) != len(text):
        raise WireError("label selector: text after }")
    return labels
