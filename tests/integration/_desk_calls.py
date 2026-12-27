"""Made-up RustDesk devices that show whether a call gets through a BetterDesk server.

``test_backup_restore_real.py`` runs this file in two containers, because the server looks at the address a call
comes from. Plain Python without packages; every id and key is made up.

``target <server>``
    one device that registers and stays on.
``caller <server>``
    five calls to that device from one other address; the last line it prints is ``{step: got through}`` as JSON:

    control   no device is registered at this address, so the server must refuse
    first     device A has just registered here
    new-port  A registered again from a new UDP port
    key       A has also sent its key
    shared    device B registered at the same address

The messages are RustDesk's rendezvous protocol on port 21116; the numbers are the fields of ``RendezvousMessage``.
A refusal is a ``PunchHoleResponse`` without ``socket_addr`` and ``relay_server``. The request names no UDP port, as
from a program that does not know its port outside: the server then finds the caller only by its address.
"""

from __future__ import annotations

import hashlib
import json
import socket
import sys
import time
from collections.abc import Iterator

TARGET, A, B = "900000001", "900000002", "900000003"
REGISTER_PEER, REGISTER_PEER_RESPONSE, PUNCH_HOLE_REQUEST = 6, 7, 8
PUNCH_HOLE_RESPONSE, REGISTER_PK, REGISTER_PK_RESPONSE = 11, 15, 16
Address = tuple[str, int]


# -- protobuf and RustDesk's TCP frames, as little as needed


def _varint(n: int) -> bytes:
    out = b""
    while True:
        n, low = n >> 7, n & 0x7F
        out += bytes([low | (0x80 if n else 0)])
        if not n:
            return out


def _number(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value)


def _data(field: int, value: bytes | str) -> bytes:
    raw = value.encode() if isinstance(value, str) else value
    return _varint(field << 3 | 2) + _varint(len(raw)) + raw


def _fields(buf: bytes) -> dict[int, int | bytes]:
    """Return the first value of each field of a message."""
    out: dict[int, int | bytes] = {}
    i = 0

    def next_varint() -> int:
        nonlocal i
        n = shift = 0
        while True:
            byte = buf[i]
            i, n, shift = i + 1, n | (byte & 0x7F) << shift, shift + 7
            if not byte & 0x80:
                return n

    while i < len(buf):
        tag = next_varint()
        if tag & 7 == 0:
            out.setdefault(tag >> 3, next_varint())
            continue
        size = {1: 8, 5: 4}.get(tag & 7) or next_varint()
        out.setdefault(tag >> 3, buf[i : i + size])
        i += size
    return out


def _message(buf: bytes, field: int) -> dict[int, int | bytes] | None:
    """Return the message in ``field``, or ``None`` when ``buf`` holds another one."""
    got = _fields(buf).get(field)
    return _fields(got) if isinstance(got, bytes) else None


def _frame(body: bytes) -> bytes:
    size = len(body)
    return (bytes([size << 2]) if size <= 0x3F else (size << 2 | 1).to_bytes(2, "little")) + body


def _frames(tcp: socket.socket, seconds: float) -> Iterator[bytes]:
    """Yield the messages of a TCP connection for at most ``seconds``."""
    buf, end = b"", time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        tcp.settimeout(left)
        try:
            part = tcp.recv(4096)
        except TimeoutError:
            return
        if not part:
            return
        buf += part
        while buf:
            head = (buf[0] & 3) + 1
            size = int.from_bytes(buf[:head], "little") >> 2
            if len(buf) < head + size:
                break
            yield buf[head : head + size]
            buf = buf[head + size :]


# -- the two sides


class Device:
    """One made-up device with a UDP socket."""

    def __init__(self, server: Address, device_id: str) -> None:
        self.server, self.id = server, device_id
        self.open()

    def open(self) -> None:
        """Take a new UDP port, as a PC does after sleep or behind a router that forgot the old one."""
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.settimeout(1)

    def _ask(self, message: bytes, answer: int) -> dict[int, int | bytes]:
        for _ in range(5):
            self.udp.sendto(message, self.server)
            try:
                got = _message(self.udp.recv(4096), answer)
            except (TimeoutError, ConnectionError):
                continue
            if got is not None:
                return got
        raise SystemExit(f"device {self.id} got no answer from the server")

    def register(self) -> None:
        """Tell the server where this device is."""
        self._ask(_data(REGISTER_PEER, _data(1, self.id) + _number(2, 0)), REGISTER_PEER_RESPONSE)

    def send_key(self) -> None:
        """Send the device's key."""
        uuid, key = (hashlib.sha256(f"{what} {self.id}".encode()).digest() for what in ("uuid", "key"))
        body = _data(1, self.id) + _data(2, uuid[:16]) + _data(3, key)
        result = self._ask(_data(REGISTER_PK, body), REGISTER_PK_RESPONSE).get(1, 0)
        if result:
            raise SystemExit(f"the server refused the key of device {self.id}: result {result}")


def target(server: Address) -> None:
    """Register the called device and keep it on until the container is stopped."""
    device = Device(server, TARGET)
    device.register()
    device.send_key()
    print("ready", flush=True)
    while True:
        time.sleep(5)
        device.register()


def call(server: Address) -> bool:
    """Call the target on a new TCP connection; return whether the server lets the call through."""
    with socket.create_connection(server, timeout=5) as tcp:
        tcp.sendall(_frame(_data(PUNCH_HOLE_REQUEST, _data(1, TARGET) + _number(2, 1))))
        for raw in _frames(tcp, 12):
            answer = _message(raw, PUNCH_HOLE_RESPONSE)
            if answer is None:
                continue
            if answer.get(1) or answer.get(4):
                return True
            if 3 in answer:  # the call was allowed, but the target is not there
                raise SystemExit(f"the server does not reach the target: failure {answer[3]!r}")
            return False
    raise SystemExit("the server did not answer the call")


def caller(server: Address) -> None:
    """Make the five calls and print what came of them."""
    first, second = Device(server, A), Device(server, B)
    old = first.udp  # stays open, so the next socket has another port
    got = {"control": call(server)}
    first.register()
    got["first"] = call(server)
    first.open()
    first.register()
    got["new-port"] = call(server)
    first.send_key()
    got["key"] = call(server)
    second.register()
    got["shared"] = call(server)
    old.close()
    print(json.dumps(got), flush=True)


if __name__ == "__main__":
    side, name = sys.argv[1:]
    {"target": target, "caller": caller}[side]((socket.gethostbyname(name), 21116))
