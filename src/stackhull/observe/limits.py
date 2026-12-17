"""Caps on what one observe ingest request may carry, and the two errors the wire codec raises.

Every cap is a hard limit: a request over any of them is refused whole, never truncated, so an agent learns at
once that it is sending too much instead of losing data silently. ``WireError`` maps to HTTP 400 (malformed) and
``TooLarge`` to HTTP 413 (over a cap); the codec in ``wire`` raises nothing else, whatever bytes it is given.
"""

from __future__ import annotations

from dataclasses import dataclass

MIB = 1024 * 1024


class WireError(Exception):
    """The request body is malformed: bad snappy, bad protobuf, bad JSON, or a label that breaks the rules (400)."""


class TooLarge(WireError):
    """The request body is well-formed so far but goes over one of the caps in ``Limits`` (413)."""


@dataclass(frozen=True, slots=True)
class Limits:
    """Per-request caps of the ingest codec. Sizes are in bytes, label sizes in UTF-8 bytes.

    The label caps apply to metric labels, Loki stream labels and Loki structured metadata alike. The label
    count is taken after the hub's ``agent``/``site`` labels are stamped.
    """

    max_compressed_bytes: int = 4 * MIB
    max_decompressed_bytes: int = 16 * MIB
    max_series: int = 20_000
    max_labels_per_series: int = 64
    max_label_name_bytes: int = 256
    max_label_value_bytes: int = 2 * 1024
    max_streams: int = 1_000
    max_lines: int = 50_000
    max_line_bytes: int = 1 * MIB


DEFAULT_LIMITS = Limits()
