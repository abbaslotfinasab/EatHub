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


## Provider-neutral OAuth token boundary

`token_validation_contract.py` defines the contract for a future provider
adapter. It intentionally does not decode JWTs, fetch JWKS, issue tokens, or
authenticate HTTP requests. A concrete adapter must verify the cryptographic
signature, algorithm allow-list and exact issuer; require the configured
resource URL to be present in the JWT `aud` claim (which may contain multiple
audiences); validate token type, expiry/not-before/issued-at, stable client
identity, key rotation and provider revocation semantics before returning the
minimal `ValidatedAccessToken` projection. The projection carries the
canonical configured resource URL, not the untrusted raw audience claim. The
context authenticator additionally requires an explicit non-empty allow-list
of trusted OAuth client IDs before resolving an EatHub identity.

The projection redacts issuer, subject, audience, client ID and token ID from
its representation and does not retain the bearer token or raw provider
claims. It is a typed result contract, **not proof by itself** that validation
occurred; only the reviewed server-side validator may construct it.

`OAuthScopePolicy` requires an explicit, per-capability OAuth scope mapping
and fails closed when a mapping is absent. OAuth scopes remain distinct from
EatHub RBAC permission codes. A valid OAuth scope must never bypass the live
ExternalIdentity lookup, active User check, TenantContextResolver, or
CapabilityDispatcher.

Tests run as part of the isolated MCP SDK spike:

```bash
python -m unittest mcp_sdk_spike.token_validation_spike_case -v
```

No provider SDK, production dependency, token endpoint, public route, ASGI
integration, migration, secret, deployment, or write capability is added by
this contract slice. The next implementation requires a selected provider
adapter and dedicated cryptographic/negative protocol tests.


`oauth_context_authenticator.py` composes that validator port with the
existing `McpPrincipalContextResolver`: validate bearer token first, project
only issuer/subject/audience/client/scopes, then resolve the exact
ExternalIdentity mapping, active EatHub User and live Membership/RBAC through
the existing `TenantContextResolver`. The transport layer must supply the
bearer token from the Authorization header; this authenticator does not accept
tool arguments or client-supplied actor/tenant claims. OAuth scope enforcement
remains a separate per-capability gate before Dispatcher invocation.

The capability adapter now requires an explicit `OAuthScopePolicy` and a trusted context factory result carrying both the server-resolved `ExecutionContext` and validated OAuth scopes. It checks the per-capability OAuth scope before schema validation/Dispatcher invocation; the Dispatcher then independently enforces EatHub RBAC permissions from the live Membership. Missing scope policy or insufficient scope fails closed and never reaches the handler.
