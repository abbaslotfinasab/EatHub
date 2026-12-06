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
- a real Streamable HTTP exchange over loopback only;
- ASGI path routing, exact-prefix matching, explicit MCP lifespan startup
  and shutdown, and fail-closed startup behavior.

The HTTP harness binds only to `127.0.0.1`; the SDK's localhost DNS-rebinding
protections remain enabled. It does not test OAuth, TLS, a public hostname,
ChatGPT account-level connector setup, or Anthropic cloud reachability.

## ASGI composition spike (ARCH-07.09)

`asgi_composition.py` is a dependency-light composition harness. It routes
only the configured MCP path prefix to the SDK's Starlette app and delegates
all other scopes to the existing Django ASGI callable. It explicitly enters
the MCP app's Starlette lifespan context on root ASGI startup and exits it on
shutdown; a plain mounted child app is not assumed to receive lifespan events.

The MCP app must be constructed with the same configured path (for example,
`streamable_http_path="/mcp/v1"`) passed to `McpDjangoASGI`. The helper is
not wired into `EatHub/asgi.py`, does not create a public route, and is not
a production-ready deployment entrypoint. A production integration still
needs review of server process lifecycle, graceful shutdown, observability,
timeouts, concurrency limits, trusted auth/context and durable operational
ports.

## Integration risks still open

1. Do not import or mount this harness from the production Django ASGI module.
   It is a contract spike only; the deployment/lifespan model requires a
   separate reviewed decision.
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


## Dispatcher-backed capability adapter spike

`capability_adapter.py` is an isolated adapter composition that maps an
explicit publication allow-list to registered canonical capability
definitions. It publishes only definitions marked `IMPLEMENTED`, carries the
canonical input/output schemas and descriptive MCP annotations, and invokes
`CapabilityDispatcher` exactly once for each accepted call.

The adapter receives a `TrustedMcpContextFactory` as a dependency. The factory
must derive `ExecutionContext` from authenticated server-side transport state;
tool arguments are never passed to it. Authority-bearing fields (actor, user,
tenant, membership, role, permissions, table/session, price, order/payment
state, confirmation and request metadata) are rejected at the protocol edge.
The adapter validates the canonical input schema at the protocol boundary;
the Dispatcher revalidates it and remains authoritative for policy, rate
limits, audit, idempotency and handler execution.

The spike tests cover discovery allow-listing, exclusion of `PROPOSED`
capabilities, canonical Dispatcher delegation, authority-field rejection and
unknown-tool denial.

This is not a production integration: no real capability is allow-listed,
there is no OAuth validator/context factory, no durable production port
composition, and no route is mounted in `EatHub/asgi.py`. Do not deploy or
publish this adapter until trusted authentication, durable ports, a reviewed
capability allow-list and host-level security tests are complete.


## Local public-read MCP server (development only)

```bash
cd backend
python -m pip install -r requirements-mcp-spike.txt
python -m mcp_sdk_spike.public_read_server
```

The server binds to `127.0.0.1:8001` and exposes Streamable HTTP at
`http://127.0.0.1:8001/mcp`. It registers five real, read-only application
capabilities:

- `restaurant.discover`
- `restaurant.get_profile`
- `menu.get_public`
- `menu.search_items`
- `menu.get_item`

The handlers compose the existing public-menu application use cases and
`DjangoMenuReadRepository`. Outputs are explicit public projections; internal restaurant and menu IDs,
product/recipe identifiers, timestamps and other non-public fields are
excluded. Menu-item `id` is intentionally exposed as a public lookup identifier
for `menu.get_item`; it is not an authorization credential and must never be
treated as secret. All calls pass through the existing
`CapabilityDispatcher`, schema validation and policy checks.

This harness intentionally uses anonymous public context plus process-local
rate-limit and audit adapters. Those adapters are only suitable for a local
single-process smoke test. This server is not production-ready, is not wired
into `EatHub/asgi.py`, has no OAuth or durable audit/rate-limit backend, and
must not be exposed through a public tunnel or deployed. It does not expose
cart, checkout, customer identity or order-write tools.

### Inspect locally

In a second terminal, from `backend/`, run:

```bash
npx @modelcontextprotocol/inspector
```

Choose Streamable HTTP and enter `http://127.0.0.1:8001/mcp`. The Inspector
can list and invoke the five public-read tools against your local development
database.

Run the contract tests with:

```bash
python -m unittest mcp_sdk_spike.public_read_contract_case -v
```

A local loopback URL is not reachable by ChatGPT's cloud. Manual ChatGPT
connection requires a publicly reachable HTTPS MCP endpoint and the required
authentication/connector configuration. Do not solve that by exposing this
development harness; the production OAuth and operational boundary is a
separate implementation phase.
