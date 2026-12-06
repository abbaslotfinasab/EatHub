"""Protocol-level tests against the pinned official MCP Python SDK."""

import asyncio
import unittest

from mcp import Client

from mcp_sdk_spike.server import server


class MCPProtocolTests(unittest.TestCase):
    def _exercise(self, mode: str) -> None:
        async def run() -> None:
            async with Client(server, mode=mode) as client:
                expected_version = (
                    "2025-11-25" if mode == "legacy" else "2026-07-28"
                )
                self.assertEqual(client.protocol_version, expected_version)
                self.assertIsNone(client.server_capabilities.resources)
                self.assertIsNone(client.server_capabilities.prompts)

                listed = await client.list_tools()
                self.assertEqual([tool.name for tool in listed.tools], ["eathub_sdk_probe"])

                result = await client.call_tool(
                    "eathub_sdk_probe", {"text": "protocol-ok"}
                )
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content, {"echo": "protocol-ok"})

                invalid = await client.call_tool(
                    "eathub_sdk_probe", {"text": "x", "business_id": "forged"}
                )
                self.assertTrue(invalid.is_error)

                unknown = await client.call_tool("not_published", {})
                self.assertTrue(unknown.is_error)

        asyncio.run(run())

    def test_modern_protocol(self) -> None:
        self._exercise("auto")

    def test_legacy_protocol(self) -> None:
        self._exercise("legacy")


if __name__ == "__main__":
    unittest.main()
