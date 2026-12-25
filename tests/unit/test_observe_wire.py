"""The observe ingest wire codec: bounded snappy, minimal protobuf, WriteRequest and Loki push rewriting."""

from __future__ import annotations

import json
import random
import tracemalloc

import pytest
from _wire_helpers import entry, ld, push_request, sample, stream, time_series, varint, vf, write_request

from stackhull.observe import wire
from stackhull.observe.limits import DEFAULT_LIMITS, MIB, Limits, TooLarge, WireError

HUB = {"agent": "hub-a", "site": "s1"}


# ------------------------------------------------------------------------------------------------- snappy


@pytest.mark.parametrize(
    "data",
    [b"", b"x", b"hello world" * 10, bytes(range(256)) * 300, b"z" * 70_000],
    ids=["empty", "one-byte", "short", "two-byte-length", "multi-chunk"],
)
def test_snappy_literal_round_trip(data):
    assert wire.snappy_decode(wire.snappy_encode(data)) == data


@pytest.mark.parametrize(
    ("encoded", "expected"),
    [
        # Output of the reference Go encoder (golang/snappy encodeBlock + emitCopy), traced by hand: a 1-byte
        # literal followed by a single overlapping copy2 of offset 1 (run-length).
        (bytes.fromhex("20 00 61 7a 01 00"), b"a" * 32),
        # length >= 68 is split into a 64-byte copy2 and a 35-byte copy2.
        (bytes.fromhex("64 00 61 fe 01 00 8a 01 00"), b"a" * 100),
        # 4-byte literal, then a 16-byte copy2 of offset 4 (overlapping).
        (bytes.fromhex("14 0c 61 62 63 64 3e 04 00"), b"abcd" * 5),
    ],
)
def test_snappy_reference_vectors(encoded, expected):
    assert wire.snappy_decode(encoded) == expected


def test_snappy_copy_tags_by_hand():
    # copy1 (11-bit offset): offset 4, length 4
    assert wire.snappy_decode(bytes([8, 3 << 2]) + b"abcd" + bytes([0x01, 0x04])) == b"abcdabcd"
    # copy1 with an offset over 255 (high bits in the tag): 300-byte literal, copy offset 300 length 5
    lit = bytes(range(256)) + bytes(range(44))
    data = varint(305) + bytes([61 << 2]) + (299).to_bytes(2, "little") + lit + bytes([(1 << 5) | (1 << 2) | 1, 300 & 0xFF])
    assert wire.snappy_decode(data) == lit + lit[:5]
    # copy1 overlapping: "ab" then offset 2 length 7
    assert wire.snappy_decode(bytes([9, 1 << 2]) + b"ab" + bytes([(3 << 2) | 1, 2])) == b"ababababa"
    # copy4 (32-bit offset): "xyz" then offset 3 length 6
    assert wire.snappy_decode(bytes([9, 2 << 2]) + b"xyz" + bytes([(5 << 2) | 3, 3, 0, 0, 0])) == b"xyz" * 3
    # literal lengths with 2, 3 and 4 extra bytes
    for tag, width in ((61, 2), (62, 3), (63, 4)):
        assert wire.snappy_decode(bytes([3, tag << 2]) + (2).to_bytes(width, "little") + b"abc") == b"abc"


def test_snappy_declared_length_over_cap_is_refused_before_allocating():
    with pytest.raises(TooLarge):
        wire.snappy_decode(bytes([11, 10 << 2]) + b"a" * 11, max_output=10)
    tracemalloc.start()
    try:
        with pytest.raises(TooLarge):
            wire.snappy_decode(b"\xff\xff\xff\xff\x0f" + b"\x00a")  # declares 4 GiB
        with pytest.raises(WireError):  # declares exactly the 16 MiB cap, then supplies one byte
            wire.snappy_decode(varint(DEFAULT_LIMITS.max_decompressed_bytes) + b"\x00a")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 256 * 1024


@pytest.mark.parametrize(
    "data",
    [
        b"",  # no length
        b"\x80",  # truncated length
        b"\x80\x80\x80\x80\x80\x01",  # length varint over 5 bytes
        b"\xff\xff\xff\xff\x7f",  # length over 32 bits
        bytes([2, 0]) + b"a" + bytes([0x01, 0x00]),  # copy offset 0
        bytes([5, 0]) + b"a" + bytes([0x01, 0x02]),  # offset beyond what was produced
        bytes([5, 4 << 2]) + b"ab",  # literal runs past the input
        bytes([5, 60 << 2]),  # truncated literal length
        bytes([5, 0]) + b"a" + bytes([0x01]),  # truncated copy1
        bytes([5, 0]) + b"a" + bytes([0x02, 0x01]),  # truncated copy2
        bytes([5, 0]) + b"a" + bytes([0x03, 0x01, 0, 0]),  # truncated copy4
        bytes([1, 0]) + b"a" + bytes([0]) + b"b",  # trailing element past the declared length
        bytes([3, 0]) + b"a" + bytes([(3 << 2) | 1, 1]),  # copy past the declared length
        bytes([5, 2 << 2]) + b"abc",  # output shorter than declared
    ],
)
def test_snappy_malformed(data):
    with pytest.raises(WireError):
        wire.snappy_decode(data)


# ----------------------------------------------------------------------------------------------- protobuf


def test_protobuf_fields_and_fixed_widths():
    buf = vf(1, 300) + ld(2, b"hey") + varint((3 << 3) | 1) + b"\x00" * 8 + varint((4 << 3) | 5) + b"\x00" * 4
    fields = list(wire.iter_fields(buf))
    assert [(f.number, f.wire_type) for f in fields] == [(1, 0), (2, 2), (3, 1), (4, 5)]
    assert fields[0].value == 300
    assert buf[fields[1].value_start : fields[1].end] == b"hey"
    assert fields[-1].end == len(buf)
    assert wire.read_varint(b"\xff" * 9 + b"\x01", 0, 10) == (2**64 - 1, 10)


@pytest.mark.parametrize(
    "buf",
    [
        b"\x08" + b"\x80" * 10 + b"\x00",  # varint longer than 10 bytes
        b"\x08" + b"\xff" * 9 + b"\x02",  # varint over 64 bits
        b"\x08\x80",  # truncated varint
        b"\x12\x05abc",  # length past the end
        b"\x1b",  # start group
        b"\x1c",  # end group
        b"\x0e",  # wire type 6
        b"\x0f",  # wire type 7
        b"\x02\x00",  # field number 0
        b"\x09\x00\x00",  # truncated fixed64
        b"\x0d\x00",  # truncated fixed32
    ],
)
def test_protobuf_malformed(buf):
    with pytest.raises(WireError):
        list(wire.iter_fields(buf))


# ----------------------------------------------------------------------------------------- write request


def _series(out):
    """Decode a rewritten WriteRequest into [(labels, rest_bytes)]."""
    result = []
    for field in wire.iter_fields(out):
        assert field.number == 1
        labels, rest = [], b""
        for part in wire.iter_fields(out, field.value_start, field.end):
            if part.number == 1:
                kv = {p.number: out[p.value_start : p.end].decode() for p in wire.iter_fields(out, part.value_start, part.end)}
                labels.append((kv[1], kv[2]))
            else:
                rest += out[part.start : part.end]
        result.append((labels, rest))
    return result


def test_write_request_stamps_sorts_and_keeps_samples_byte_for_byte():
    rest = sample(1.5, 1000) + sample(2.5, 2000) + ld(3, b"\x0a\x00exemplar") + ld(4, b"\x08\x01" + vf(15, 3000))
    ts = time_series([("job", "x"), ("site", "evil"), ("__name__", "up"), ("agent", "evil")], rest)
    meta = ld(1, b"\x08\x01") + ld(3, "help")
    raw = write_request([ts, time_series([("__name__", "b")])], ld(3, meta) + vf(9, 7))
    series = _series(wire.rewrite_write_request(raw, **HUB))
    assert series[0] == ([("__name__", "up"), ("agent", "hub-a"), ("job", "x"), ("site", "s1")], rest)
    assert series[1] == ([("__name__", "b"), ("agent", "hub-a"), ("site", "s1")], b"")


def test_write_request_drops_a_series_by_name_prefix_and_checks_it_first():
    keep = time_series([("__name__", "hull_build_info")], sample(1.0, 5))
    gone = time_series([("__name__", "hull_observe_agent_expected"), ("observe_agent", "x")], sample(1.0, 5))
    raw = write_request([gone, keep])
    out, samples = wire.rewrite_write_request_counted(raw, **HUB, drop_prefixes=("hull_observe_",))
    assert [dict(labels)["__name__"] for labels, _ in _series(out)] == ["hull_build_info"] and samples == 1
    assert len(_series(wire.rewrite_write_request(raw, **HUB))) == 2  # nothing dropped by default
    snappy = wire.rewrite_remote_write(wire.snappy_encode(raw), **HUB, drop_prefixes=("hull_observe_",))
    assert len(_series(wire.snappy_decode(snappy))) == 1
    with pytest.raises(WireError):  # a dropped series is still checked: no __name__ is still malformed
        wire.rewrite_write_request(write_request([time_series([("job", "x")])]), **HUB, drop_prefixes=("hull_",))
    for bad in (("",), ("a b",), (None,)):
        with pytest.raises(ValueError):
            wire.rewrite_write_request(raw, **HUB, drop_prefixes=bad)


def test_write_request_keeps_a_dropped_family_only_from_the_named_job_without_a_target():
    def series(*extra):
        return time_series(sorted([("__name__", "hull_observe_agent_expected"), *extra]), sample(1.0, 5))

    daemon = series(("job", "prometheus.scrape.daemon"))
    scraped = series(("hull_target", "lan"), ("job", "prometheus.scrape.daemon"))
    other = series(("job", "prometheus.scrape.scrape_lan"))
    raw = write_request([daemon, scraped, other, series()])
    out = wire.rewrite_write_request(raw, **HUB, drop_prefixes=("hull_observe_",), keep_job="prometheus.scrape.daemon")
    assert [dict(labels).get("job") for labels, _ in _series(out)] == ["prometheus.scrape.daemon"]
    assert len(_series(wire.rewrite_write_request(raw, **HUB, drop_prefixes=("hull_observe_",)))) == 0
    snappy = wire.rewrite_remote_write(wire.snappy_encode(raw), **HUB, drop_prefixes=("hull_observe_",),
                                       keep_job="prometheus.scrape.daemon")  # fmt: skip
    assert len(_series(wire.snappy_decode(snappy))) == 1
    for bad in ("", 5, "x" * 129):
        with pytest.raises(ValueError):
            wire.rewrite_write_request(raw, **HUB, drop_prefixes=("hull_observe_",), keep_job=bad)


def test_rewrite_remote_write_round_trip():
    raw = write_request([time_series([("__name__", "up")], sample(1.0, 5))])
    out = wire.rewrite_remote_write(wire.snappy_encode(raw), **HUB)
    assert _series(wire.snappy_decode(out)) == [([("__name__", "up"), ("agent", "hub-a"), ("site", "s1")], sample(1.0, 5))]
    assert wire.rewrite_write_request(b"", **HUB) == b""
    with pytest.raises(TooLarge):
        wire.rewrite_remote_write(b"\x00" * 11, **HUB, limits=Limits(max_compressed_bytes=10))


def test_client_agent_and_site_do_not_count_against_the_label_cap():
    limits = Limits(max_labels_per_series=3)
    ts = time_series([("__name__", "up"), ("agent", "a"), ("site", "b"), ("job", "x")][:3])
    assert wire.rewrite_write_request(write_request([ts]), **HUB, limits=limits)
    with pytest.raises(TooLarge):
        wire.rewrite_write_request(write_request([time_series([("__name__", "up"), ("job", "x")])]), **HUB, limits=limits)


@pytest.mark.parametrize(
    ("series", "limits", "error"),
    [
        ([time_series([("__name__", "up")])] * 3, Limits(max_series=2), TooLarge),
        ([time_series([("__name__", "up"), *[(f"l{i}", "v") for i in range(63)]])], DEFAULT_LIMITS, TooLarge),
        ([time_series([("__name__", "up"), ("n" * 257, "v")])], DEFAULT_LIMITS, TooLarge),
        ([time_series([("__name__", "up"), ("job", "v" * 2049)])], DEFAULT_LIMITS, TooLarge),
        ([time_series([("__name__", "up"), ("1abc", "v")])], DEFAULT_LIMITS, WireError),
        ([time_series([("__name__", "up"), ("a-b", "v")])], DEFAULT_LIMITS, WireError),
        ([time_series([("__name__", "up"), ("", "v")])], DEFAULT_LIMITS, WireError),
        ([time_series([("job", "x")])], DEFAULT_LIMITS, WireError),
        ([time_series([("__name__", "")])], DEFAULT_LIMITS, WireError),
        ([time_series([("__name__", "up"), ("job", "a"), ("job", "b")])], DEFAULT_LIMITS, WireError),
        ([time_series([("__name__", "up"), ("job", b"\xff\xfe")])], DEFAULT_LIMITS, WireError),
        ([time_series([("__name__", "up"), ("j\u00e9", "v")])], DEFAULT_LIMITS, WireError),
    ],
)
def test_write_request_caps_and_rules(series, limits, error):
    with pytest.raises(error):
        wire.rewrite_write_request(write_request(series), **HUB, limits=limits)


def test_write_request_wrong_wire_types_and_size():
    with pytest.raises(WireError):
        wire.rewrite_write_request(vf(1, 5), **HUB)  # a TimeSeries that is a varint
    with pytest.raises(WireError):
        wire.rewrite_write_request(ld(1, vf(1, 5)), **HUB)  # a Label that is a varint
    with pytest.raises(TooLarge):
        wire.rewrite_write_request(b"\x00" * 11, **HUB, limits=Limits(max_decompressed_bytes=10))
    with pytest.raises(ValueError, match="agent"):
        wire.rewrite_write_request(b"", agent="", site="s1")


# ------------------------------------------------------------------------------------------------- loki


def _loki_pb(streams, **kwargs):
    body = wire.snappy_encode(push_request(streams))
    return wire.rewrite_loki_push(body, "application/x-protobuf", **HUB, **kwargs)


EXPECTED_STREAM = {"agent": "hub-a", "job": "x", "site": "s1"}


def test_loki_protobuf_stamps_labels_and_metadata():
    entries = [entry(1_700_000_000, 5, "hello", [("trace_id", "abc"), ("site", "evil")]), entry(0, 0, "")]
    out = _loki_pb([stream('{job="x", agent="evil", site="evil"}', entries)])
    assert out == {
        "streams": [
            {
                "stream": EXPECTED_STREAM,
                "values": [["1700000000000000005", "hello", {"trace_id": "abc"}], ["0", ""]],
            }
        ]
    }
    assert list(out["streams"][0]["stream"]) == sorted(EXPECTED_STREAM)


def test_loki_json_stamps_labels_and_metadata():
    body = json.dumps(
        {
            "streams": [
                {
                    "stream": {"job": "x", "agent": "evil"},
                    "values": [["1700000000000000005", "hello", {"trace_id": "abc", "agent": "x"}], ["1", "b"]],
                }
            ]
        }
    ).encode()
    out = wire.rewrite_loki_push(body, "application/json; charset=utf-8", **HUB)
    assert out == {
        "streams": [
            {"stream": EXPECTED_STREAM, "values": [["1700000000000000005", "hello", {"trace_id": "abc"}], ["1", "b"]]}
        ]
    }


def test_loki_media_types():
    assert wire.loki_media_type("Application/X-Protobuf") == wire.LOKI_PROTOBUF
    assert wire.loki_media_type("application/json;charset=utf-8") == wire.LOKI_JSON
    for bad in (None, "", "text/plain", "application/jsonx"):
        assert wire.loki_media_type(bad) is None
    with pytest.raises(WireError):
        wire.rewrite_loki_push(b"{}", "text/plain", **HUB)
    with pytest.raises(TooLarge):
        wire.rewrite_loki_push(b"{}" * 6, "application/json", **HUB, limits=Limits(max_compressed_bytes=10))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{}", {}),
        ('{a="b"}', {"a": "b"}),
        (' { a = "b" ,\tc="d" } ', {"a": "b", "c": "d"}),
        (r'{a="x\"y\\z\n\t\r"}', {"a": 'x"y\\z\n\t\r'}),
        ('{a="}", b="{,=\\"", c=""}', {"a": "}", "b": '{,="', "c": ""}),
        ('{a="\u00e9\u4e2d"}', {"a": "\u00e9\u4e2d"}),
    ],
)
def test_selector_parses(text, expected):
    assert wire.parse_selector(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "a",
        '{a="b"',
        "{a=b}",
        "{a='b'}",
        '{a="b}',
        '{a="b",}',
        '{a="b"} x',
        '{a="b"}}',
        '{a=~"b"}',
        '{a!="b"}',
        '{1a="b"}',
        '{"a"="b"}',
        '{a="b" c="d"}',
        '{a="b", a="c"}',
            r'{a="\q"}',  # \x41 is a valid Go escape now; \q is not
        '{a="b\\"}',
        '{,a="b"}',
        '{a="b"}{c="d"}',
    ],
)
def test_selector_rejects(text):
    with pytest.raises(WireError):
        wire.parse_selector(text)


def test_selector_caps():
    with pytest.raises(TooLarge):
        wire.parse_selector('{a="' + "v" * 2049 + '"}')
    with pytest.raises(TooLarge):
        wire.parse_selector("{" + ",".join(f'l{i}="v"' for i in range(70)) + "}")
    with pytest.raises(TooLarge):
        wire.parse_selector("{" + " " * 400_000 + "}")


@pytest.mark.parametrize(
    ("streams", "limits", "error"),
    [
        ([stream('{a="b"}', [])] * 3, Limits(max_streams=2), TooLarge),
        ([stream('{a="b"}', [entry(1, 0, "x")] * 2)] * 2, Limits(max_lines=3), TooLarge),
        ([stream('{a="b"}', [entry(1, 0, "x" * 11)])], Limits(max_line_bytes=10), TooLarge),
        ([stream('{a="b"}', [entry(1, 0, "x", [("m" * 257, "v")])])], DEFAULT_LIMITS, TooLarge),
        ([stream('{a="b"}', [entry(1, 0, b"\xc3\x28")])], DEFAULT_LIMITS, WireError),
        ([stream(b'{a="\xff"}', [entry(1, 0, "x")])], DEFAULT_LIMITS, WireError),
        ([stream('{a="b"}', [entry(-1, 0, "x")])], DEFAULT_LIMITS, WireError),
        ([stream('{a="b"}', [entry(1, 1_000_000_000, "x")])], DEFAULT_LIMITS, WireError),
        ([stream('{a="b"}', [entry(1, -1, "x")])], DEFAULT_LIMITS, WireError),
        ([stream('{a="b"}', [entry(2**62, 0, "x")])], DEFAULT_LIMITS, WireError),
        ([stream("a=b", [])], DEFAULT_LIMITS, WireError),
        ([ld(2, entry(1, 0, "x"))], DEFAULT_LIMITS, WireError),  # a stream with no labels
        ([vf(1, 1)], DEFAULT_LIMITS, WireError),  # stream labels that are a varint
    ],
)
def test_loki_protobuf_caps_and_rules(streams, limits, error):
    with pytest.raises(error):
        _loki_pb(streams, limits=limits)


def _json(doc):
    return doc if isinstance(doc, bytes) else json.dumps(doc).encode()


@pytest.mark.parametrize(
    ("doc", "limits", "error"),
    [
        ({"streams": [{"stream": {"a": "b"}, "values": []}] * 3}, Limits(max_streams=2), TooLarge),
        ({"streams": [{"stream": {"a": "b"}, "values": [["1", "x"]] * 2}] * 2}, Limits(max_lines=3), TooLarge),
        ({"streams": [{"stream": {"a": "b"}, "values": [["1", "x" * 11]]}]}, Limits(max_line_bytes=10), TooLarge),
        ({"streams": [{"stream": {"a": "v" * 2049}, "values": []}]}, DEFAULT_LIMITS, TooLarge),
        ({"streams": [{"stream": {"a-b": "v"}, "values": []}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": 1}, "values": []}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": "b"}, "values": [["-1", "x"]]}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": "b"}, "values": [[1, "x"]]}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": "b"}, "values": [["9223372036854775808", "x"]]}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": "b"}, "values": [["1"]]}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": "b"}, "values": [["1", "x", []]]}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": "b"}, "values": [["1", 5]]}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"stream": {"a": "b"}}]}, DEFAULT_LIMITS, WireError),
        ({"streams": [{"values": []}]}, DEFAULT_LIMITS, WireError),
        ({"streams": {}}, DEFAULT_LIMITS, WireError),
        ([], DEFAULT_LIMITS, WireError),
        (b'{"streams": [{"stream": {"a": "b"}, "values": [["1", "\\ud800"]]}]}', DEFAULT_LIMITS, WireError),
        (b'{"streams": [], "streams": []}', DEFAULT_LIMITS, WireError),
        (b'{"streams": [NaN]}', DEFAULT_LIMITS, WireError),
        (b'{"streams": [', DEFAULT_LIMITS, WireError),
        (b"\xff\xfe", DEFAULT_LIMITS, WireError),
    ],
)
def test_loki_json_caps_and_rules(doc, limits, error):
    with pytest.raises(error):
        wire.rewrite_loki_push(_json(doc), "application/json", **HUB, limits=limits)


def test_loki_json_hostile_nesting_and_numbers():
    for body in (b"[" * 100_000 + b"]" * 100_000, b'{"streams": [' + b"1" * 5000 + b"]}"):
        with pytest.raises(WireError):
            wire.rewrite_loki_push(body, "application/json", **HUB)


# --------------------------------------------------------------------------------------- fuzz / property


def _mutate(rng, data):
    buf = bytearray(data)
    for _ in range(rng.randint(1, 4)):
        op = rng.randrange(5)
        if op == 0 and buf:
            buf[rng.randrange(len(buf))] ^= 1 << rng.randrange(8)
        elif op == 1 and buf:
            buf[rng.randrange(len(buf))] = rng.randrange(256)
        elif op == 2:
            buf.insert(rng.randrange(len(buf) + 1), rng.randrange(256))
        elif op == 3 and buf:
            del buf[rng.randrange(len(buf)) :]
        elif op == 4 and buf:
            i = rng.randrange(len(buf))
            buf[i:i] = buf[i : i + rng.randint(1, 8)]
    return bytes(buf)


def _seeds():
    ts = time_series([("__name__", "up"), ("agent", "x"), ("job", "j")], sample(1.0, 7) + ld(3, b"\x0a\x00"))
    rw = write_request([ts, ts], ld(3, b"\x08\x01"))
    pr = push_request([stream('{job="x", agent="y"}', [entry(5, 6, "line", [("k", "v")]), entry(1, 0, "b")])])
    js = _json({"streams": [{"stream": {"job": "x"}, "values": [["1", "a", {"k": "v"}], ["2", "b"]]}]})
    snappy_rle = bytes.fromhex("64 00 61 fe 01 00 8a 01 00")
    return rw, pr, js, snappy_rle


def test_fuzz_only_wire_errors_escape_and_output_stays_bounded():
    rng = random.Random(20261217)
    rw, pr, js, snappy_rle = _seeds()
    small = Limits(max_decompressed_bytes=4096, max_series=4, max_labels_per_series=6, max_lines=8)
    outcomes = {"ok": 0, "error": 0}

    def attempt(fn, *args, **kwargs):
        try:
            result = fn(*args, **kwargs)
        except WireError:
            outcomes["error"] += 1
            return None
        outcomes["ok"] += 1
        return result

    for i in range(1500):
        limits = small if i % 2 else DEFAULT_LIMITS
        cap = limits.max_decompressed_bytes
        noise = bytes(rng.randrange(256) for _ in range(rng.randrange(64)))
        for candidate in (noise, _mutate(rng, snappy_rle), _mutate(rng, wire.snappy_encode(rw))):
            out = attempt(wire.snappy_decode, candidate, max_output=cap)
            assert out is None or len(out) <= cap
        attempt(lambda b: list(wire.iter_fields(b)), _mutate(rng, rw))
        for candidate in (noise, _mutate(rng, rw)):
            attempt(wire.rewrite_write_request, candidate, **HUB, limits=limits)
        attempt(wire.rewrite_remote_write, _mutate(rng, wire.snappy_encode(rw)), **HUB, limits=limits)
        for candidate in (noise, wire.snappy_encode(_mutate(rng, pr)), _mutate(rng, wire.snappy_encode(pr))):
            attempt(wire.rewrite_loki_push, candidate, "application/x-protobuf", **HUB, limits=limits)
        for candidate in (noise, _mutate(rng, js)):
            attempt(wire.rewrite_loki_push, candidate, "application/json", **HUB, limits=limits)
        attempt(wire.parse_selector, _mutate(rng, b'{job="x", a="b\\"c"}').decode("latin-1"), limits)
    assert outcomes["ok"] > 500 and outcomes["error"] > 500  # the mutations reach both outcomes


def test_large_valid_payloads_stay_linear():
    slow_host = Limits(max_decode_s=60)  # the 3 s of production is too tight on a busy test host
    big_rle = varint(MIB) + b"\x00a" + bytes.fromhex("fe 01 00") * ((MIB - 1) // 64)
    big_rle += bytes([((MIB - 1) % 64 - 1) << 2 | 2, 1, 0])
    assert wire.snappy_decode(big_rle, max_s=slow_host.max_decode_s) == b"a" * MIB
    series = [time_series([("__name__", f"m{i % 50}"), ("job", "j"), ("i", str(i))], sample(1.0, i)) for i in range(5000)]
    assert len(_series(wire.rewrite_write_request(write_request(series), **HUB, limits=slow_host))) == 5000


def test_sample_timestamps_are_bounded_by_the_hub_clock(monkeypatch):
    """Alloy sends milliseconds: recent ones pass, one over 10 minutes ahead is refused, an hour-old one dropped."""
    import time

    now = time.time_ns() // 1_000_000
    monkeypatch.setattr(wire, "_now_ms", lambda: now)
    hist = lambda ts: ld(4, b"\x08\x01" + vf(15, ts))  # noqa: E731
    fresh = sample(1.0, now - 30_000) + sample(2.0, now + 5_000) + hist(now - 60_000)
    out, kept = wire.rewrite_write_request_counted(write_request([time_series([("__name__", "up")], fresh)]), **HUB)
    assert kept == 3 and _series(out)[0][1] == fresh
    for ahead in (sample(1.0, now + 601_000), hist(now + 3_600_000)):
        with pytest.raises(WireError, match="ahead of the hub's clock"):
            wire.rewrite_write_request(write_request([time_series([("__name__", "up")], ahead)]), **HUB)
    old = sample(1.0, now - 3_601_000)
    mixed = time_series([("__name__", "up")], old + sample(2.0, now))
    gone = time_series([("__name__", "gone")], old + hist(now - 7_200_000))
    out, kept = wire.rewrite_write_request_counted(write_request([mixed, gone]), **HUB)
    assert kept == 1 and [(labels[0][1], rest) for labels, rest in _series(out)] == [("up", sample(2.0, now))]
    negative = sample(1.0, (1 << 64) - 1)  # int64 -1: a negative int64 is far in the past, never a huge future value
    assert wire.rewrite_write_request(write_request([time_series([("__name__", "x")], negative)]), **HUB) == b""
    custom = Limits(max_sample_age_s=7_200)
    assert wire.rewrite_write_request_counted(write_request([gone]), **HUB, limits=custom)[1] == 2  # a wider window keeps both
