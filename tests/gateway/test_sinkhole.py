"""The bypass honeypot: DNS answers, TCP attempts, and what the gateway logs (R2b item 5)."""

from __future__ import annotations

import asyncio
import socket
import struct
from typing import Any

import anyio
from gateway_support import http_rig

from rippleback.gateway.sinkhole import Sinkhole, answer, parse_names, question


def query(name: str, qtype: int = 1) -> bytes:
    labels = b"".join(bytes([len(part)]) + part.encode() for part in name.split("."))
    return (
        struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
        + labels
        + b"\x00"
        + struct.pack("!HH", qtype, 1)
    )


def test_a_name_an_agent_must_not_reach_resolves_to_the_sinkhole() -> None:
    packet = query("postgres")
    parsed = question(packet)
    assert parsed is not None
    name, qtype, end = parsed
    assert (name, qtype) == ("postgres", 1)
    reply = answer(packet, name, qtype, end, True, "10.0.0.9")
    assert reply[:2] == packet[:2] and reply[3] & 0x0F == 0  # NOERROR
    assert struct.unpack("!H", reply[6:8])[0] == 1  # one answer
    assert reply.endswith(socket.inet_aton("10.0.0.9"))


def test_other_names_are_not_answered_and_other_types_have_no_data() -> None:
    packet = query("pypi.org")
    name, qtype, end = question(packet) or ("", 0, 0)
    assert answer(packet, name, qtype, end, False, "10.0.0.9")[3] & 0x0F == 3  # NXDOMAIN
    packet = query("postgres", qtype=28)  # AAAA
    name, qtype, end = question(packet) or ("", 0, 0)
    reply = answer(packet, name, qtype, end, True, "10.0.0.9")
    assert reply[3] & 0x0F == 0 and struct.unpack("!H", reply[6:8])[0] == 0
    assert question(b"\x00" * 5) is None


def test_the_names_and_ports_come_from_the_settings() -> None:
    assert parse_names("postgres:5432,mailpit:1025,mailpit:8025") == {
        "postgres": [5432],
        "mailpit": [1025, 8025],
    }


def test_a_connection_to_a_sinkholed_port_is_reported_and_closed() -> None:
    reports: list[dict[str, Any]] = []

    class Recording(Sinkhole):
        def report(self, body: dict[str, Any]) -> None:
            reports.append(body)

    async def run() -> None:
        sink = Recording("10.0.0.9", {"postgres": [0]}, "http://unused", "key")
        server = await asyncio.start_server(sink.handler("postgres", 5432), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"\x00\x00\x00\x08\x04\xd2\x16\x2f")  # a Postgres SSLRequest
        await writer.drain()
        assert await reader.read() == b""  # nothing is proxied: the sinkhole just closes
        writer.close()
        await asyncio.sleep(0.2)
        server.close()

    asyncio.run(run())
    [seen] = reports
    assert seen["kind"] == "tcp" and seen["name"] == "postgres" and seen["port"] == 5432
    assert seen["first_bytes"].startswith("00000008")


def test_the_gateway_logs_an_attempt_only_for_the_sinkhole_key() -> None:
    async def run() -> None:
        async with http_rig() as r:
            r.gateway.agent_api.honeypot_key = "secret-key"
            body = {"kind": "tcp", "name": "bank", "port": 8080, "source": "10.0.0.6"}
            async with r.agent_client() as http:
                refused = await http.post("/honeypot/attempt", json=body)
                wrong = await http.post(
                    "/honeypot/attempt", json=body, headers={"X-RB-Honeypot-Key": "guess"}
                )
                assert refused.status_code == 404 and wrong.status_code == 404
                assert r.of_kind("bypass_attempt") == []
                ok = await http.post(
                    "/honeypot/attempt", json=body, headers={"X-RB-Honeypot-Key": "secret-key"}
                )
            assert ok.status_code == 202
            [event] = r.of_kind("bypass_attempt")
            assert event["payload"]["source"] == "10.0.0.6"
            assert event["payload"]["target"] == "bank:8080"
            assert event["payload"]["protocol"] == "tcp"
            assert "proxied nothing" in event["payload"]["detail"]

    anyio.run(run)
