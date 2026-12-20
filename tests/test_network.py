import asyncio
import socket
import time

from autolink.benchmark import Probe
from autolink.config import Settings
from autolink.network import make_client


def test_slow_first_address_and_reuse(monkeypatch):
    """Only use loopback. Simulate an unresponsive first address, then check keep-alive."""

    async def run():
        attempts = []

        async def serve(reader, writer):
            try:
                for _ in range(2):
                    await reader.readuntil(b"\r\n\r\n")
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        loop = asyncio.get_running_loop()
        connect = loop.create_connection

        async def lookup(host, port, *args, **kwargs):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in ("127.0.0.2", "127.0.0.1")
            ]

        async def simulate(factory, host, port, **kwargs):
            attempts.append(host)
            if host == "127.0.0.2":
                await asyncio.sleep(6)
            return await connect(factory, host, port, **kwargs)

        with monkeypatch.context() as m:
            m.setattr(loop, "getaddrinfo", lookup)
            m.setattr(loop, "create_connection", simulate)
            async with server, make_client(Settings(network="direct"), Probe) as client:
                client.start = time.perf_counter()
                client.events = []
                for _ in range(2):
                    response = await asyncio.wait_for(
                        client.get(f"http://local.test:{port}/"), timeout=3
                    )
                    assert response.text == "ok"
                assert attempts == ["127.0.0.2", "127.0.0.1"]
                assert "connection.connect_tcp.complete" in client.events[0]
                assert "connection.connect_tcp.complete" not in client.events[1]

    asyncio.run(run())
