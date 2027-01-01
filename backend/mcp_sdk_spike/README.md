# ARCH-07.09 — MCP Python SDK Spike

**Status:** Isolated compatibility and trust-boundary spike only. Not a production MCP endpoint.

This directory is not imported by the production Django ASGI module, does not mount a public route, and must never be deployed as the production MCP endpoint.

## SDK candidate

The spike pins the official MCP Python SDK to mcp[cli]==2.3.0. The official SDK requires Python 3.11+; backend CI currently runs Python 3.12. The 2.x SDK supports the 2026-07-28 protocol and earlier handshake-era clients, with automatic protocol discovery/fallback.

Sources:
- SDK releases: https://github.com/modelcontextprotocol/python-sdk/releases
- SDK protocol versions: https://py.sdk.modelcontextprotocol.io/protocol-versions/
- SDK low-level Server: https://py.sdk.modelcontextprotocol.io/v2/advanced/low-level-server/
- SDK ASGI/Streamable HTTP: https://py.sdk.modelcontextprotocol.io/run/asgi/
- OpenAI MCP transport guide: https://developers.openai.com/api/docs/guides/tools-connectors-mcp
- Claude remote MCP connector requirements: https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp

## Low-level Server choice

The high-level MCPServer advertises Tools, Resources and Prompts even when Resources and Prompts are not registered. EatHub's initial contract is tools-only, so the spike uses the low-level Server with exactly on_list_tools and on_call_tool handlers.

The low-level Server advertises an input schema but does not validate incoming tool arguments against it. The adapter therefore validates against the canonical schema and then delegates to CapabilityDispatcher, which independently revalidates and remains authoritative for business policy and handler execution.

## Run

From backend/:

```bash
python -m pip install -r requirements-mcp-spike.txt
python -m unittest discover -s mcp_sdk_spike -p '*_spike_case.py' -v
```

The isolated suite covers:
- modern and legacy MCP protocol discovery;
- tool allow-listing and unknown-tool denial;
- canonical schema validation and authority-field rejection;
- loopback Streamable HTTP;
- ASGI path routing and explicit lifespan startup/shutdown;
- member OAuth context resolution;
- guest TableSession context construction and dispatcher boundary;
- token principal-mode exclusivity and OAuth scope policy;
- rejection of untrusted MCP metadata and client-selected tenant/session fields.

The HTTP harness binds only to 127.0.0.1. It does not certify ChatGPT/Claude host compatibility, TLS, public hostname reachability or production OAuth.

## ASGI composition spike

asgi_composition.py routes only the configured MCP path prefix to the SDK's Starlette app and delegates other scopes to the existing Django ASGI callable. It explicitly enters the MCP app's lifespan on startup and exits on shutdown.

The helper is not wired into EatHub/asgi.py, does not create a public route, and is not a production deployment entrypoint. Production still requires reviewed process lifecycle, graceful shutdown, observability, timeouts, concurrency limits, trusted authentication and durable operational ports.

## Dispatcher-backed capability adapter

capability_adapter.py maps an explicit publication allow-list to canonical capability definitions. It publishes only definitions marked IMPLEMENTED and delegates accepted calls to CapabilityDispatcher.

The adapter requires a TrustedMcpContextFactory. It resolves context before OAuth scope checks, schema validation and Dispatcher invocation. Tool arguments are never passed to the context factory. Authority-bearing fields (actor, user, tenant, membership, role, permissions, table/session, price, order/payment state, confirmation and request metadata) are rejected at the protocol edge.

CapabilityDispatcher remains the only execution path and independently enforces EatHub RBAC, consent, confirmation, rate limits, audit, idempotency and handler execution. It fails closed when mandatory rate-limit or audit backends are missing, and requires idempotency storage for writes/idempotent operations.

The adapter now crosses the async/sync boundary with `asgiref.sync.sync_to_async(..., thread_sensitive=True)`: trusted context resolution, schema/policy preparation and the synchronous Dispatcher invocation run on one thread-sensitive worker rather than directly on the MCP event-loop thread. This is an async-safety boundary only. It does **not** yet provide the required `transaction.atomic()` lifecycle lock/revalidation guard, and it does not make external/slow adapter or handler effects safe to execute while database locks are held.

## OAuth token boundary

token_validation_contract.py defines a provider-neutral contract only. It does not decode JWTs, fetch JWKS, issue tokens or authenticate HTTP requests. A concrete provider adapter must verify signature/algorithm, exact issuer, resource audience membership, access-token type, expiry/not-before/issued-at, stable client identity, key rotation and provider revocation semantics before returning ValidatedAccessToken.

ValidatedAccessToken requires an explicit principal mode:
- RESTAURANT_MEMBER: resolve exact (issuer, subject) through ExternalIdentity, active User and live Membership/RBAC.
- ANONYMOUS_CUSTOMER: require a signed TableSession binding and bypass ExternalIdentity/User/Membership entirely.

A restaurant-member token cannot carry a TableSession binding. Guest and member principals are mutually exclusive. Sensitive identifiers are redacted from repr; the raw bearer and raw provider claims are not retained. The projection is not proof by itself that validation occurred; only a reviewed server-side provider adapter may construct it.

OAuth scopes are separate from EatHub RBAC permission codes. OAuthScopePolicy requires an explicit per-capability mapping and fails closed if a mapping is missing.

## Guest TableSession context bridge — draft PR #386

The draft implements a provider-neutral guest context path:
- The pinned MCP SDK 2.3.0 ServerRequestContext exposes the underlying Streamable HTTP request. HTTP headers, MCP _meta, protocol request IDs, transport session IDs and client metadata remain client-controlled and are not identity or authority.
- McpOAuthTrustedContextFactory extracts only the Authorization bearer for cryptographic validation. X-Business-Id is a member tenant selector only; guest resolution ignores it. Request/correlation IDs are generated server-side.
- A guest access token must contain a provider-signed principal_kind=anonymous_customer and canonical positive table_session_id binding. EatHub's own OAuth token issuer/validator is not yet integrated into this spike.
- table_context.services.resolve_table_session_id resolves that signed locator against current database state. The reader requires an issued session and checks expiry/revocation plus active QR credential, table and business state. It returns only server-derived business/table/session context and never a raw credential.
- GuestTableSessionContextResolver builds ANONYMOUS_CUSTOMER + TABLE_SESSION ExecutionContext, with a session-scoped actor ID, no durable customer identity and empty RBAC permissions. OAuth scopes remain a separate gate.
- OAuthMcpContextAuthenticator routes member and guest tokens to separate resolution paths. The MCP adapter returns a stable authentication denial and does not invoke Dispatcher for invalid bearer/session binding.

The guest flow is not production-ready. The `build_guest_menu_mcp_capability_adapter` helper now registers and explicitly allow-lists only `menu.search_items@1.0.0` when a caller supplies the validator, principal resolver, OAuth scope policy and rate limiter. EatHub's own OAuth issuer and one-time handoff-to-OAuth-grant exchange still need implementation; no production MCP route is mounted.

## Hard gates before production

1. Complete EatHub-owned OAuth Authorization Code + PKCE S256 on Django OAuth Toolkit (DOT), including one-time guest handoff redemption, resource/audience binding, refresh-token rotation, revocation and JWKS rotation. DOT is the protocol foundation; EatHub owns issuer policy, clients, consent, claims, keys and lifecycle.
2. Prove ChatGPT and Claude host compatibility separately against the real provider and HTTPS endpoint.
3. Add a TableSession execution guard/locking strategy so revocation cannot race a sensitive handler after context resolution. The current active-session reader is a point-in-time read only; it does not hold locks through Dispatcher execution.
4. The adapter now moves synchronous context resolution and Dispatcher invocation off the MCP event loop using one `sync_to_async(..., thread_sensitive=True)` call. Before production, extend this boundary into the complete authenticate → transaction.atomic() → lock/revalidate → authorize → bounded dispatch unit (or use a fully async implementation); do not split a database transaction across worker threads. The current worker bridge alone does not close the lifecycle TOCTOU gate.
5. Define one lock order shared with lifecycle mutations (Business → Table → QR credential → TableSession), lock and revalidate the exact session and all parent active-state rows inside transaction.atomic(), then invoke the synchronous Dispatcher before releasing locks. Ensure every revocation/deactivation path participates in a compatible locking protocol; add PostgreSQL race tests for session revoke, QR revoke, table deactivate and business deactivate versus a sensitive dispatch.
6. Complete PostgreSQL tests for replay, cross-tenant behavior, secret redaction and revoke-vs-dispatch concurrency.
7. Compose durable audit, rate-limit and idempotency implementations and real capability handlers.
8. Review ASGI lifespan, TLS, request limits, concurrency, observability and operational failure modes.
9. Keep production route unmounted until every security gate passes and a separate release approval is given.

Descope and WorkOS were explicitly rejected. Do not reintroduce either service or its POC assumptions. EatHub owns the OAuth issuer and identity lifecycle, using Django OAuth Toolkit as the protocol foundation.


## Guest menu adapter composition

`django_adapter_composition.py` provides `build_guest_menu_mcp_capability_adapter(...)` as an explicit local/test composition. It binds the guest menu registry to the canonical `menu.search_items` MCP tool name and version, uses the Django-backed dispatcher with the mandatory TableSession lifecycle guard, and requires caller-supplied authentication/scope/rate-limit dependencies. It is not a production endpoint and must not be wired into `EatHub.asgi` until the remaining OAuth, Redis, host-compatibility and operational release gates are reviewed.


## Configured JWKS access-token validator

`jwks_token_validator.py` adds a provider-neutral RFC 9068-style JWT access-token validator for a configured issuer, resource audience and HTTPS JWKS URL. It enforces an asymmetric algorithm allow-list, access-token `typ`, key ID, signature, exact issuer, resource audience membership, expiry/not-before/issued-at, maximum token lifetime, client identity consistency, scopes and mutually exclusive member/guest principal claims. PyJWKClient refreshes the JWKS set when a previously unseen key ID is encountered.

The cryptographic spike tests generate local RSA keys and cover valid guest claims, wrong issuer/audience, expiry/not-before, excessive lifetime, wrong token type/algorithm, invalid signatures, unknown key IDs, client identity mismatch, guest/member binding rules and key rotation. No external identity provider or network endpoint is contacted by these tests.

This validator does not issue OAuth tokens, implement Authorization Code + PKCE, client registration, consent, refresh/revocation endpoints or key lifecycle. Those are EatHub-owned responsibilities built on Django OAuth Toolkit. Production must configure the exact EatHub issuer/JWKS/resource profile and complete end-to-end lifecycle tests. Live EatHub TableSession and Membership checks remain mandatory even for a cryptographically valid JWT.


### Confirmed restaurant order update

The isolated `orders.update` MCP composition publishes only the versioned update capability. It permits `table`, `order_type`, and `notes`; financial fields, customer changes, line items, payment state, and lifecycle status remain outside this capability. Updates require the live `orders.update` permission and EatHub confirmation.


## Capability-scoped trust-domain registry

`trust_domain_registry.py` adds an immutable exact-version map keyed by the
server-resolved capability ID and version. Each descriptor binds a capability
to one disclosure purpose, an explicit principal-mode allow-list, and a tenant
mode. The Django MCP composition can accept this registry instead of a single
global disclosure purpose.

The adapter resolves the canonical published capability before asking the
trusted context factory to authenticate. The factory selects the descriptor
from the server-owned registry, routes the descriptor's disclosure purpose
through the existing OAuth authenticator, and rejects actor/tenant shapes that
do not match the descriptor. Descriptor definitions are checked against the
canonical capability contract at adapter construction. No tool argument,
MCP metadata field, or caller-selected parameter can choose a trust domain.

The existing member and guest resolver implementations remain separate. This
change does not mount or enable an ASGI route, provision OAuth clients or
secrets, or activate Staging/Production. Existing single-purpose compositions
remain supported for compatibility; unified compositions should inject the
explicit registry and must not use a permissive fallback descriptor.
