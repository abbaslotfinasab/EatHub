"""Executable compatibility probe for low-level MCP multi-round-trip elicitation.

This proves transport support only. It deliberately does not implement or
claim EatHub authorization evidence, request-state integrity, persistence,
expiry, or one-time consumption.
"""

import asyncio
import unittest

from mcp import Client
from mcp.server import Server, ServerRequestContext
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)


TOOL = Tool(
    name="confirmation_probe",
    description="Local-only confirmation transport probe.",
    input_schema={
        "type": "object",
        "properties": {"operation": {"type": "string"}},
        "required": ["operation"],
        "additionalProperties": False,
    },
)

ASK_CONFIRMATION = ElicitRequest(
    params=ElicitRequestFormParams(
        message="Confirm this local probe operation?",
        requested_schema={
            "type": "object",
            "properties": {"confirmed": {"type": "boolean"}},
            "required": ["confirmed"],
        },
    )
)


class LowLevelInputRequiredTests(unittest.TestCase):
    def test_modern_protocol_resumes_low_level_tool_after_elicitation(self) -> None:
        async def run() -> None:
            calls = []
            callback_calls = []

            async def list_tools(
                _ctx: ServerRequestContext,
                _params: PaginatedRequestParams | None,
            ) -> ListToolsResult:
                return ListToolsResult(tools=[TOOL])

            async def call_tool(
                _ctx: ServerRequestContext,
                params: CallToolRequestParams,
            ) -> CallToolResult | InputRequiredResult:
                calls.append(
                    {
                        "arguments": dict(params.arguments or {}),
                        "request_state": params.request_state,
                        "input_responses": params.input_responses,
                    }
                )
                answer = (params.input_responses or {}).get("confirmation")
                if not isinstance(answer, ElicitResult) or answer.content is None:
                    return InputRequiredResult(
                        input_requests={"confirmation": ASK_CONFIRMATION},
                        request_state="local-probe-state-v1",
                    )

                if answer.action != "accept" or answer.content.get("confirmed") is not True:
                    return CallToolResult(
                        content=[TextContent(type="text", text="Confirmation denied.")],
                        is_error=True,
                    )

                return CallToolResult(
                    content=[TextContent(type="text", text="Confirmed.")],
                    structured_content={"confirmed": True},
                )

            async def on_elicitation(_context, params):
                callback_calls.append(params)
                return ElicitResult(
                    action="accept",
                    content={"confirmed": True},
                )

            server = Server(
                "EatHub low-level input-required probe",
                version="0.0.0-spike",
                on_list_tools=list_tools,
                on_call_tool=call_tool,
            )

            async with Client(
                server,
                mode="auto",
                elicitation_callback=on_elicitation,
            ) as client:
                self.assertEqual(client.protocol_version, "2026-07-28")
                result = await client.call_tool(
                    "confirmation_probe",
                    {"operation": "mark-order-ready"},
                )

            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content, {"confirmed": True})
            self.assertEqual(len(callback_calls), 1)
            self.assertEqual(len(calls), 2)
            self.assertIsNone(calls[0]["request_state"])
            self.assertEqual(calls[1]["request_state"], "local-probe-state-v1")
            self.assertEqual(
                calls[0]["arguments"],
                calls[1]["arguments"],
            )
            self.assertIsNone(calls[0]["input_responses"])
            self.assertIn("confirmation", calls[1]["input_responses"])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
