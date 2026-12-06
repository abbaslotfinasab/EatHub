# ARCH-07.09 — MCP Python SDK Spike

This directory is an isolated compatibility harness. It is **not** imported by
Django, does not register EatHub capabilities, and must never be deployed as
the production MCP endpoint.

## Candidate

Pin the official MCP Python SDK to `mcp[cli]==2.3.0` for this spike only.
The official SDK requires Python 3.11+; EatHub's backend CI currently runs
Python 3.12. The 2.x SDK supports both the 2026-07-28 protocol and earlier
handshake-era clients, with automatic protocol discovery/fallback.

Sources:

- SDK releases: https://github.com/modelcontextprotocol/python-sdk/releases
- SDK protocol versions: https://py.sdk.modelcontextprotocol.io/protocol-versions/
- SDK low-level Server: https://py.sdk.modelcontextprotocol.io/v2/advanced/low-level-server/
- SDK ASGI/Streamable HTTP: https://py.sdk.modelcontextprotocol.io/run/asgi/
- OpenAI MCP transport guide: https://developers.openai.com/api/docs/guides/tools-connectors-mcp
- Claude remote MCP connector requirements: https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp

## Why the low-level Server

The SDK's high-level `MCPServer` advertises Tools, Resources and Prompts
capabilities even when no Resources or Prompts are registered. EatHub's
ARCH-07.09 contract deliberately starts with tools only, so the spike uses
the low-level `Server` with exactly `on_list_tools` and `on_call_tool`
handlers. Its capabilities follow the handlers and therefore omit Resources
and Prompts.

Important trade-off: low-level `Server` advertises an input schema but does
not validate incoming tool arguments against it. The spike fixture therefore
performs narrow local validation. Production must use the canonical schemas
and the existing Capability Dispatcher as the validation/policy authority;
the MCP adapter must not create a second business-validation layer.

## Run

From `backend/`:

```bash
python -m pip install -r requirements-mcp-spike.txt
python -m unittest discover -s mcp_sdk_spike -p '*_spike_case.py' -v
```

The tests cover:

- modern protocol discovery (`2026-07-28`) and legacy handshake
  (`2025-11-25`);
- exact tool discovery and tool invocation;
- rejection of unknown tools and authority-shaped extra arguments;
- absence of Resources and Prompts capabilities;
- a real Streamable HTTP exchange over loopback only.

The HTTP harness binds only to `127.0.0.1`; the SDK's localhost DNS-rebinding
protections remain enabled. It does not test OAuth, TLS, a public hostname,
Django ASGI mounting, ChatGPT account-level connector setup, or Anthropic
cloud reachability.

## Integration risks still open

1. Do not mount the SDK's Starlette sub-app blindly inside Django. The SDK
   requires its session-manager lifespan to be entered; Starlette does not
   automatically run a mounted child application's lifespan. The final
   integration needs an explicit ASGI lifespan composition or a separately
   hosted MCP ASGI process.
2. ChatGPT and Claude compatibility must be validated against the actual
   intended product surfaces and OAuth flow. A loopback SDK test is not a
   host compatibility certification.
3. Claude's cloud-hosted custom connectors require the MCP server to be
   reachable from Anthropic's cloud over standard HTTPS port 443. This is a
   later staging test, not part of this local spike.
4. OAuth resource validation, trusted Actor/Tenant/TableSession resolution,
   durable audit/rate-limit/idempotency, real capability handlers and the
   explicit publication allow-list remain hard gates.

## Decision status

`mcp==2.3.0` is the selected **spike candidate**, not yet an approved
production dependency. Promote it only after the isolated CI job passes and
the ASGI lifecycle/client compatibility questions above are resolved.
