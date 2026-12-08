"""The live DNSSEC and DANE probes: wire parsing, resolver failover, and the state classification.

No test touches the network: ``_udp``/``_tcp`` are faked and every packet is built here.
"""

from __future__ import annotations

import struct

import pytest

from stackhull.dns import live

NAME = "example.com"
TLSA = "_25._tcp.mail.example.com"


def name_bytes(name: str) -> bytes:
    return live._encode_name(name)


def wire(*, rcode: int = 0, ad: bool = False, tc: bool = False, answers=(), qname: str = NAME, qtype: int = live.QTYPE_DNSKEY) -> bytes:
    flags = 0x8000 | (rcode & 0x000F) | (live._FLAG_AD if ad else 0) | (0x0200 if tc else 0)
    body = name_bytes(qname) + struct.pack(">HH", qtype, live.CLASS_IN)
    for rname, rtype, rdata in answers:
        body += (b"\xc0\x0c" if rname == "q" else name_bytes(rname))  # a pointer back to the question
        body += struct.pack(">HHIH", rtype, live.CLASS_IN, 300, len(rdata)) + rdata
    return struct.pack(">HHHHHH", 0, flags, 1, len(answers), 0, 0) + body


def fake(monkeypatch, *replies):
    """Serve ``replies`` from ``_udp`` in order; a ``None`` stands for a timeout."""
    queue = list(replies)
    monkeypatch.setattr(live, "_udp", lambda packet, resolver, timeout: queue.pop(0) if queue else None)


def test_the_query_packet_sets_rd_ad_and_the_edns_do_bit() -> None:
    packet = live._query_packet(NAME, live.QTYPE_DNSKEY)
    assert packet.endswith(struct.pack(">HHIH", 41, live._EDNS_SIZE, 0x00008000, 0))  # OPT, DO
    flags = struct.unpack(">H", packet[2:4])[0]
    assert flags & 0x0100 and flags & live._FLAG_AD  # RD + AD requested


def test_parse_reads_a_compressed_answer() -> None:
    packet = wire(ad=True, answers=[("q", live.QTYPE_DNSKEY, b"\x01\x02")])
    reply = live._parse(packet)
    assert reply.rcode == "noerror" and reply.ad
    (a,) = reply.answers
    assert (a.name, a.rtype, a.ttl, a.rdata) == (NAME, live.QTYPE_DNSKEY, 300, b"\x01\x02")


def test_a_short_or_broken_packet_is_a_parse_error() -> None:
    with pytest.raises(ValueError):
        live._parse(b"\x00" * 4)


def test_ask_fails_over_to_the_next_resolver(monkeypatch) -> None:
    fake(monkeypatch, None, wire(ad=True))
    reply = live.ask(NAME, live.QTYPE_DNSKEY)
    assert reply is not None and reply.ad


def test_ask_returns_none_when_nobody_answers(monkeypatch) -> None:
    fake(monkeypatch, None, None)
    assert live.ask(NAME, live.QTYPE_DNSKEY) is None


def test_a_truncated_udp_answer_is_retried_over_tcp(monkeypatch) -> None:
    fake(monkeypatch, wire(tc=True))
    monkeypatch.setattr(live, "_tcp", lambda packet, resolver, timeout: wire(ad=True))
    reply = live.ask(NAME, live.QTYPE_DNSKEY)
    assert reply is not None and reply.ad


def test_resolvers_env_override(monkeypatch) -> None:
    monkeypatch.setenv("STACKHULL_DNS_PROBES", "192.0.2.1, 192.0.2.2")
    assert live.resolvers() == ("192.0.2.1", "192.0.2.2")
    monkeypatch.delenv("STACKHULL_DNS_PROBES")
    assert live.resolvers() == live.DEFAULT_RESOLVERS


@pytest.mark.parametrize(("packet", "want"), [
    (wire(ad=True, answers=[("q", live.QTYPE_DNSKEY, b"\x01")]), "secure"),
    (wire(answers=[]), "unsigned"),  # NODATA: no DNSKEY at all
    (wire(answers=[("q", live.QTYPE_DNSKEY, b"\x01")]), "ds-missing"),  # signed, no AD: the DS is missing
    (wire(rcode=2), "bogus"),  # a validating resolver refuses the chain
    (wire(rcode=3), "unknown"),
])  # fmt: skip
def test_dnssec_status_classification(monkeypatch, packet, want) -> None:
    fake(monkeypatch, packet)
    assert live.dnssec_status(NAME) == want


def test_dnssec_status_is_unknown_without_an_answer(monkeypatch) -> None:
    fake(monkeypatch, None)
    assert live.dnssec_status(NAME) == "unknown"


@pytest.mark.parametrize(("packet", "want"), [
    (wire(ad=True, answers=[("q", live.QTYPE_TLSA, bytes([3, 1, 1]) + bytes.fromhex("aa" * 32))]), "ok"),
    (wire(answers=[("q", live.QTYPE_TLSA, bytes([3, 1, 1]) + bytes.fromhex("aa" * 32))]), "unvalidated"),
    (wire(answers=[]), "absent"),
    (wire(rcode=2), "bogus"),
])  # fmt: skip
def test_tlsa_records_classification(monkeypatch, packet, want) -> None:
    fake(monkeypatch, packet)
    state, records = live.tlsa_records(TLSA)
    assert state == want
    if want in ("ok", "unvalidated"):
        assert records == ((3, 1, 1, "aa" * 32),)
    else:
        assert records == ()


def test_tlsa_records_skips_other_matching_types(monkeypatch) -> None:
    packet = wire(ad=True, answers=[("q", live.QTYPE_TLSA, bytes([3, 1, 2]) + bytes.fromhex("bb" * 32)),
                                    ("q", live.QTYPE_TLSA, bytes([3, 1, 1]) + bytes.fromhex("cc" * 32))])  # fmt: skip
    fake(monkeypatch, packet)
    assert live.tlsa_records(TLSA) == ("ok", ((3, 1, 2, "bb" * 32), (3, 1, 1, "cc" * 32)))
