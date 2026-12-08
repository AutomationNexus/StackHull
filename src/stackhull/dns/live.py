"""Live DNSSEC and DANE checks, independent of Cloudflare's own status (read-only).

A zone can read ``active`` in Cloudflare while the validation chain is broken (a DS record missing at the
registrar, or a stale one after a key roll), and a TLSA pin can look right in Cloudflare's listing while the
public resolver never serves it. This module asks a validating resolver directly:

- ``dnssec_status``: a ``DNSKEY`` query with EDNS0 DO and the AD bit requested. ``secure`` means the resolver
  validated the chain; ``unsigned`` means the zone has no DNSKEY at all; ``ds-missing`` means the zone is signed
  but the parent does not validate it; ``bogus`` means a validating resolver refuses it (SERVFAIL).
- ``tlsa_status``: a ``TLSA`` query at one owner name. The AD bit proves the records themselves validate, and
  DANE (RFC 6698) is only meaningful with it.

The client is deliberately small: one UDP query (TCP on truncation), the flags and answer RRs only. It never
writes and never reads a key; comparisons against the served certificate happen in the caller
(``certs.tlsa_keys``).
"""

from __future__ import annotations

import os
import socket
import struct
from dataclasses import dataclass
from typing import Literal

# Cloudflare's and Quad9's public validating resolvers; reachable from any host with internet, and neither
# answers with the AD bit unless the chain validated. Override with ``STACKHULL_DNS_PROBES`` (``ip,ip``).
DEFAULT_RESOLVERS = ("1.1.1.1", "9.9.9.9")
TIMEOUT = 3.0
QTYPE_DS = 43
QTYPE_DNSKEY = 48
QTYPE_TLSA = 52
CLASS_IN = 1
_RCODES = {0: "noerror", 2: "servfail", 3: "nxdomain", 5: "refused"}
_EDNS_SIZE = 4096
_FLAG_AD = 0x0020


@dataclass(frozen=True)
class Answer:
    """One answer RR: its owner, type and raw rdata (enough for DNSKEY presence and TLSA parsing)."""

    name: str
    rtype: int
    ttl: int
    rdata: bytes


@dataclass(frozen=True)
class Reply:
    """The parts of a reply this module needs; ``rcode`` is the text form."""

    rcode: str
    ad: bool
    answers: tuple[Answer, ...]


DnssecState = Literal["secure", "unsigned", "ds-missing", "bogus", "unknown"]
TlsaState = Literal["ok", "unvalidated", "absent", "bogus", "unknown"]


def resolvers() -> tuple[str, ...]:
    """Return the probe resolvers: ``STACKHULL_DNS_PROBES`` when set, else the public pair."""
    raw = os.environ.get("STACKHULL_DNS_PROBES", "")
    found = tuple(r.strip() for r in raw.split(",") if r.strip())
    return found or DEFAULT_RESOLVERS


def _encode_name(name: str) -> bytes:
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("ascii")
        if not 0 < len(raw) < 64:
            raise ValueError(f"bad DNS label in {name!r}")
        out += bytes([len(raw)]) + raw
    return out + b"\0"


def _decode_name(buf: bytes, off: int) -> tuple[str, int]:
    """Return the (uncompressed) name at ``off`` and the offset just past its in-place encoding."""
    labels: list[str] = []
    end = None
    hops = 0
    while True:
        if off >= len(buf):
            raise ValueError("truncated name")
        n = buf[off]
        if n == 0:
            off += 1
            break
        if n & 0xC0 == 0xC0:  # a compression pointer ends the name here
            if off + 1 >= len(buf) or hops > 40:
                raise ValueError("bad compression pointer")
            if end is None:
                end = off + 2
            off = ((n & 0x3F) << 8) | buf[off + 1]
            hops += 1
            continue
        if n & 0xC0:
            raise ValueError("bad label type")
        labels.append(buf[off + 1:off + 1 + n].decode("ascii", "replace"))
        off += 1 + n
    return ".".join(labels), end if end is not None else off


def _query_packet(name: str, qtype: int) -> bytes:
    header = struct.pack(">HHHHHH", _id(), 0x0100 | _FLAG_AD, 1, 0, 0, 1)  # RD + AD requested
    question = _encode_name(name) + struct.pack(">HH", qtype, CLASS_IN)
    opt = b"\0" + struct.pack(">HHIH", 41, _EDNS_SIZE, 0x00008000, 0)  # EDNS0, DO
    return header + question + opt


def _id() -> int:
    return int.from_bytes(os.urandom(2), "big")


def _parse(buf: bytes) -> Reply:
    if len(buf) < 12:
        raise ValueError("short DNS reply")
    _, flags, qd, an, _ns, _ar = struct.unpack(">HHHHHH", buf[:12])
    off = 12
    for _ in range(qd):
        _, off = _decode_name(buf, off)
        off += 4
    answers = []
    for _ in range(an):
        name, off = _decode_name(buf, off)
        if off + 10 > len(buf):
            raise ValueError("truncated RR")
        rtype, _cls, ttl, rdlen = struct.unpack(">HHIH", buf[off:off + 10])
        off += 10
        if off + rdlen > len(buf):
            raise ValueError("truncated rdata")
        answers.append(Answer(name.rstrip(".").lower(), rtype, ttl, buf[off:off + rdlen]))
        off += rdlen
    return Reply(_RCODES.get(flags & 0x000F, f"rcode{flags & 0x000F}"), bool(flags & _FLAG_AD), tuple(answers))


def _udp(packet: bytes, resolver: str, timeout: float) -> bytes | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            s.sendto(packet, (resolver, 53))
            return s.recv(_EDNS_SIZE)
    except OSError:
        return None


def _tcp(packet: bytes, resolver: str, timeout: float) -> bytes | None:
    try:
        with socket.create_connection((resolver, 53), timeout=timeout) as s:
            s.sendall(struct.pack(">H", len(packet)) + packet)
            head = s.recv(2)
            if len(head) < 2:
                return None
            want = struct.unpack(">H", head)[0]
            data = b""
            while len(data) < want:
                chunk = s.recv(want - len(data))
                if not chunk:
                    break
                data += chunk
            return data if len(data) == want else None
    except OSError:
        return None


def ask(name: str, qtype: int, *, timeout: float = TIMEOUT) -> Reply | None:
    """Ask each probe resolver in turn; ``None`` when none answered (offline or blocked)."""
    packet = _query_packet(name, qtype)
    for resolver in resolvers():
        raw = _udp(packet, resolver, timeout)
        if raw and len(raw) >= 4 and raw[2] & 0x02:  # TC set: the answer is too large for UDP here
            raw = _tcp(packet, resolver, timeout) or raw
        if not raw:
            continue
        try:
            return _parse(raw)
        except (ValueError, struct.error):
            continue
    return None


def dnssec_status(zone: str, *, timeout: float = TIMEOUT) -> DnssecState:
    """Validate ``zone``'s DNSSEC chain through a validating resolver (live, no Cloudflare call)."""
    reply = ask(zone, QTYPE_DNSKEY, timeout=timeout)
    if reply is None:
        return "unknown"
    if reply.rcode == "servfail":
        return "bogus"  # a validating resolver refuses an unprovable chain
    keys = [a for a in reply.answers if a.rtype == QTYPE_DNSKEY]
    if reply.rcode == "noerror" and not keys:
        return "unsigned"  # NODATA: the zone has no DNSKEY
    if reply.rcode == "noerror" and keys:
        return "secure" if reply.ad else "ds-missing"  # signed, but the parent does not validate it
    return "unknown"


def tlsa_records(name: str, *, timeout: float = TIMEOUT) -> tuple[TlsaState, tuple[tuple[int, int, int, str], ...]]:
    """Return ``(state, records)`` for the TLSA owner ``name``; a record is ``(usage, selector, matching, hex)``."""
    reply = ask(name, QTYPE_TLSA, timeout=timeout)
    if reply is None:
        return "unknown", ()
    if reply.rcode == "servfail":
        return "bogus", ()
    if reply.rcode not in ("noerror", "nxdomain"):
        return "unknown", ()
    out = []
    for a in reply.answers:
        if a.rtype != QTYPE_TLSA or len(a.rdata) < 3:
            continue
        usage, selector, matching = a.rdata[0], a.rdata[1], a.rdata[2]
        out.append((usage, selector, matching, a.rdata[3:].hex()))
    if not out:
        return "absent", ()
    return ("ok" if reply.ad else "unvalidated"), tuple(out)
