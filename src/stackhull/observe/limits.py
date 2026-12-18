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


class TooSlow(WireError):
    """The decode ran past its wall-clock budget (``Limits.max_decode_s``): a loaded hub, not a bad body (503).

    Not a ``TooLarge``: an agent drops a batch refused with 413 for good, while this one must be retried.
    """


ALLOY_BATCH = 2_000  # Alloy's remote-write max_samples_per_send: the most series (of one sample) one push holds
LABELS_PER_SERIES = 32  # the hub's agent/site labels included: 30 of the agent's own, as Mimir's default allows


def fields_for(series: int, labels: int, samples: int = 1) -> int:
    """Protobuf fields of ``series`` remote-write series of ``labels`` labels and ``samples`` samples each.

    A series is one field, a label three (the pair and its name and value), a sample three (the sample and its
    value and timestamp).
    """
    return series * (1 + 3 * labels + 3 * samples)


@dataclass(frozen=True, slots=True)
class Limits:
    """Per-request caps of the ingest codec. Sizes are in bytes, label sizes in UTF-8 bytes.

    The label caps apply to metric labels, Loki stream labels and Loki structured metadata alike. The label
    count is taken after the hub's ``agent``/``site`` labels are stamped.
    """

    max_compressed_bytes: int = 4 * MIB
    max_decompressed_bytes: int = 16 * MIB
    max_series: int = 20_000
    max_labels_per_series: int = LABELS_PER_SERIES
    max_label_name_bytes: int = 256
    max_label_value_bytes: int = 2 * 1024
    max_streams: int = 1_000
    max_lines: int = 50_000
    max_line_bytes: int = 256 * 1024  # Loki's own default (limits_config.max_line_size)
    # CPU caps: a small body must not buy a long parse. The decompressed size may be at most this many times the
    # compressed size (beyond RATIO_FLOOR bytes); a snappy block may hold at most this many literals and copies;
    # one request may make the protobuf reader yield at most ``max_fields`` fields in all (known or not); and one
    # remote-write series may hold at most this many samples and histograms together.
    # Sizing: Alloy's remote write sends at most 2,000 samples per push (``ALLOY_BATCH``). A series of L labels
    # costs 1 + 3L fields plus 3 per sample (``fields_for``), so ``max_fields`` is derived from the label cap:
    # 2,000 one-sample series of the full 32 labels take 2,000 x (1 + 96 + 3) = 200k fields, so every push the
    # label cap allows fits the field budget, and the budget (CPU) stays where it was. Such a push is a few
    # hundred KiB to about 1 MiB uncompressed. A snappy copy yields at most 64 bytes, so the decompressed cap
    # (16 MiB) needs at least 262,144 operations of even an ideal encoder: ``max_snappy_ops`` sits just above it,
    # and a 16 MiB push of ordinary data (shorter copies and literals) is refused (413) rather than parsed slowly.
    # ``max_decode_s`` is a wall-clock backstop for the decode loops (checked every ``DEADLINE_EVERY`` steps), one
    # deadline shared by the snappy and protobuf stages of a request; running past it is ``TooSlow`` (503, retry).
    max_decompression_ratio: int = 32
    max_snappy_ops: int = 300_000
    max_fields: int = fields_for(ALLOY_BATCH, LABELS_PER_SERIES)  # 200,000
    max_decode_s: float = 3.0
    max_samples_per_series: int = 50_000
    # Sample and histogram timestamps (remote write: milliseconds since the epoch, the hub's clock). One more than
    # ``max_future_s`` ahead refuses the whole request (400): a skewed agent clock must be fixed, not stored. One
    # older than ``max_sample_age_s`` is dropped (and a series left with none is dropped whole): Prometheus' head
    # takes samples down to about an hour behind its newest one (half its 2 h block, out-of-order window 0), so an
    # older sample would only make it refuse the whole push, and the agent drop every newer sample with it.
    max_future_s: int = 600
    max_sample_age_s: int = 3_600
    # Per-agent quotas (``observe.quota``), each a token bucket holding one minute's allowance: compressed body
    # bytes, remote-write samples and histograms, and Loki lines. Generous for a Proxmox host agent (node and PVE
    # exporters at a 15 s scrape send a few thousand samples a minute; a busy journal a few hundred lines a second):
    # a hub that hits them is being flooded. Over quota: 429 with Retry-After.
    quota_bytes_per_min: int = 64 * MIB
    quota_samples_per_min: int = 600_000
    quota_lines_per_min: int = 300_000


DEADLINE_EVERY = 4096  # the decode loops read the clock once per this many fields or snappy operations
RATIO_FLOOR = 64 * 1024  # a block this small may decompress to this many bytes whatever its own size


DEFAULT_LIMITS = Limits()
