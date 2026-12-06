"""Local-only MCP protocol fixture. This is not an EatHub production server."""

from mcp.server import Server, ServerRequestContext
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)

PROBE_TOOL = Tool(
    name="eathub_sdk_probe",
    description="Local SDK compatibility probe; it does not access EatHub data.",
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 128}},
        "required": ["text"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {"echo": {"type": "string"}},
        "required": ["echo"],
        "additionalProperties": False,
    },
)


async def list_tools(
    _ctx: ServerRequestContext, _params: PaginatedRequestParams | None
) -> ListToolsResult:
    return ListToolsResult(tools=[PROBE_TOOL])


async def call_tool(
    _ctx: ServerRequestContext, params: CallToolRequestParams
) -> CallToolResult:
    # Low-level Server intentionally does not validate tool arguments against
    # input_schema. Production validation must remain in EatHub's Dispatcher.
    if params.name != PROBE_TOOL.name:
        return CallToolResult(
            content=[TextContent(type="text", text="Unknown tool.")],
            is_error=True,
        )

    arguments = params.arguments or {}
    text = arguments.get("text")
    if (
        set(arguments) != {"text"}
        or not isinstance(text, str)
        or not text
        or len(text) > 128
    ):
        return CallToolResult(
            content=[TextContent(type="text", text="Invalid probe arguments.")],
            is_error=True,
        )

    return CallToolResult(
        content=[TextContent(type="text", text="Probe completed.")],
        structured_content={"echo": text},
    )


# Low-level Server is deliberate: MCPServer advertises Resources and Prompts
# even when none are registered. EatHub's initial contract exposes tools only.
server = Server(
    "EatHub MCP SDK Spike",
    version="0.0.0-spike",
    on_list_tools=list_tools,
    on_call_tool=call_tool,
)

# Local-only HTTP app. The SDK's default localhost Host/Origin protections
# remain enabled; do not set production transport_security here.
app = server.streamable_http_app(streamable_http_path="/mcp")
