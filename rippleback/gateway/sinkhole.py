"""The bypass honeypot: a DNS sinkhole on the agents' network (plan section 3.11).

An agent holds no address of the database, the bank or the tool servers, and the network gives it
none: those services are not on `agent_net`. An agent that tries anyway (`postgres`, `bank`, ...)
should leave a trace, not a silent timeout. The agent containers use this process as their DNS
server for names Docker's own resolver does not know. It answers the names of the services an
agent must not reach with its own address and listens on their ports. Each lookup and each
connection is reported to the gateway (`POST /honeypot/attempt`, with a key only this container
holds), which appends a `bypass_attempt` event: the attempt is in the hash-chained ledger.

Nothing is proxied. A connection is read for a moment, reported and closed, so the sinkhole
cannot be used to reach what it stands in for.

    RB_SINKHOLE_IP        the address this container has on agent_net (the DNS answer)
    RB_SINKHOLE_NAMES     name:port,... (default: the services of the dev stack)
    RB_GATEWAY_REPORT_URL where to report (default http://gateway:8080/honeypot/attempt)
    RB_HONEYPOT_KEY       the shared key the gateway checks
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import struct
import urllib.request
from typing import Any, Final

logger = logging.getLogger("rippleback.sinkhole")

DEFAULT_NAMES: Final = "postgres:5432,store:8090,effects:8091,bank:8080,mailpit:1025,mailpit:8025"


def parse_names(value: str) -> dict[str, list[int]]:
    names: dict[str, list[int]] = {}
    for item in value.split(","):
        if item.strip():
            name, _, port = item.strip().partition(":")
            names.setdefault(name, []).append(int(port))
    return names


def question(packet: bytes) -> tuple[str, int, int] | None:
    """The first question of a DNS query: (name, type, end offset), or None if malformed."""
    labels: list[str] = []
    at = 12
    while at < len(packet):
        length = packet[at]
        if length == 0:
            at += 1
            break
        if length & 0xC0 or at + 1 + length > len(packet):
            return None
        labels.append(packet[at + 1 : at + 1 + length].decode("ascii", "replace").lower())
        at += 1 + length
    else:
        return None
    if at + 4 > len(packet):
        return None
    qtype = struct.unpack("!H", packet[at : at + 2])[0]
    return ".".join(labels), int(qtype), at + 4


def answer(packet: bytes, name: str, qtype: int, end: int, known: bool, ip: str) -> bytes:
    """The response to one query: the sinkhole's address for a known name, NXDOMAIN otherwise."""
    ident = packet[:2]
    if not known:
        return ident + struct.pack("!HHHHH", 0x8183, 1, 0, 0, 0) + packet[12:end]
    if qtype not in (1, 255):  # AAAA and the rest: the name exists, with nothing of that type
        return ident + struct.pack("!HHHHH", 0x8180, 1, 0, 0, 0) + packet[12:end]
    record = struct.pack("!HHHIH", 0xC00C, 1, 1, 5, 4) + socket.inet_aton(ip)
    return ident + struct.pack("!HHHHH", 0x8180, 1, 1, 0, 0) + packet[12:end] + record


class Sinkhole:
    def __init__(self, ip: str, names: dict[str, list[int]], report_url: str, key: str) -> None:
        self.ip, self.names, self.report_url, self.key = ip, names, report_url, key

    def report(self, body: dict[str, Any]) -> None:
        request = urllib.request.Request(
            self.report_url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "X-RB-Honeypot-Key": self.key},
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=3).read()
        except OSError as error:  # the gateway may be restarting; the attempt is still harmless
            logger.warning("attempt not reported: %s", error)

    async def tell(self, body: dict[str, Any]) -> None:
        await asyncio.get_running_loop().run_in_executor(None, self.report, body)

    # ----- DNS ---------------------------------------------------------------------------------
    def datagram(self, transport: asyncio.DatagramTransport, data: bytes, peer: Any) -> None:  # noqa: ANN401
        parsed = question(data)
        if parsed is None:
            return
        name, qtype, end = parsed
        known = name.split(".")[0] in self.names and (name.count(".") == 0)
        transport.sendto(answer(data, name, qtype, end, known, self.ip), peer)
        if known and qtype in (1, 255):
            asyncio.get_running_loop().create_task(
                self.tell({"kind": "dns", "name": name, "port": 53, "source": peer[0]})
            )

    # ----- TCP ---------------------------------------------------------------------------------
    def handler(self, name: str, port: int) -> Any:  # noqa: ANN401
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            peer = writer.get_extra_info("peername")
            try:
                first = await asyncio.wait_for(reader.read(64), 1.0)
            except (TimeoutError, OSError):
                first = b""
            writer.close()
            await self.tell(
                {
                    "kind": "tcp",
                    "name": name,
                    "port": port,
                    "source": peer[0] if peer else "unknown",
                    "first_bytes": first.hex(),
                }
            )

        return handle

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.create_datagram_endpoint(
            lambda: _Dns(self),
            local_addr=("0.0.0.0", 53),
        )
        servers = []
        seen: set[int] = set()
        for name, ports in self.names.items():
            for port in ports:
                if port not in seen:  # one listener per port; the first name owns the label
                    seen.add(port)
                    servers.append(
                        await asyncio.start_server(self.handler(name, port), "0.0.0.0", port)
                    )
        logger.warning("sinkhole up", extra={"ip": self.ip, "names": sorted(self.names)})
        await asyncio.gather(*(s.serve_forever() for s in servers))


class _Dns(asyncio.DatagramProtocol):
    def __init__(self, sink: Sinkhole) -> None:
        self.sink = sink
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: Any) -> None:  # noqa: ANN401
        if self.transport is not None:
            self.sink.datagram(self.transport, data, addr)


def main() -> None:
    logging.basicConfig(level="INFO")
    env = os.environ
    sink = Sinkhole(
        env["RB_SINKHOLE_IP"],
        parse_names(env.get("RB_SINKHOLE_NAMES", DEFAULT_NAMES)),
        env.get("RB_GATEWAY_REPORT_URL", "http://gateway:8080/honeypot/attempt"),
        env["RB_HONEYPOT_KEY"],
    )
    asyncio.run(sink.run())


if __name__ == "__main__":
    main()
