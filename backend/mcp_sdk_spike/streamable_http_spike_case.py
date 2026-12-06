"""Loopback-only Streamable HTTP smoke tests (no public endpoint)."""

import asyncio
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

from mcp import Client


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def reserve_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class StreamableHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = reserve_local_port()
        cls.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "mcp_sdk_spike.server:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
                "--log-level",
                "warning",
            ],
            cwd=BACKEND_ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if cls.process.poll() is not None:
                raise RuntimeError("Local MCP test server exited before becoming ready.")
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.1)
        cls.process.terminate()
        raise TimeoutError("Local MCP test server did not become ready.")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.process.terminate()
        try:
            cls.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.process.kill()
            cls.process.wait(timeout=5)

    def _exercise_http(self, mode: str) -> None:
        async def run() -> None:
            async with Client(
                f"http://127.0.0.1:{self.port}/mcp", mode=mode
            ) as client:
                expected_version = (
                    "2025-11-25" if mode == "legacy" else "2026-07-28"
                )
                self.assertEqual(client.protocol_version, expected_version)
                self.assertIsNone(client.server_capabilities.resources)
                self.assertIsNone(client.server_capabilities.prompts)

                listed = await client.list_tools()
                self.assertEqual([tool.name for tool in listed.tools], ["eathub_sdk_probe"])

                result = await client.call_tool(
                    "eathub_sdk_probe", {"text": "streamable-http-ok"}
                )
                self.assertFalse(result.is_error)
                self.assertEqual(
                    result.structured_content, {"echo": "streamable-http-ok"}
                )

        asyncio.run(run())

    def test_modern_streamable_http(self) -> None:
        self._exercise_http("auto")

    def test_legacy_streamable_http(self) -> None:
        self._exercise_http("legacy")


if __name__ == "__main__":
    unittest.main()
