# Production MCP ASGI composition gate

**Status:** implementation plan; no production route is mounted by this document.

## Verified baseline on `develop`

- `EatHub.asgi` currently exports Django's ASGI application directly.
- `mcp_sdk_spike.asgi_composition.McpDjangoASGI` already implements path dispatch and explicit MCP lifespan ownership, but it is an isolated harness and is not imported by the production ASGI entrypoint.
- `mcp_sdk_spike.server` is a local SDK probe. It is not the EatHub capability server and must not be reused as a production app.
- `mcp_runtime.trust_composition` now owns the token trust boundary and Dispatcher-backed capability adapter; `mcp_runtime.production_composition` assembles it with the MCP SDK Streamable HTTP app. Both remain unmounted.
- `build_guest_menu_production_mcp_sdk_asgi_app` now creates the canonical `menu.search_items@1.0.0` registry and uses `build_django_capability_dispatcher` so Redis rate limiting, Django audit/idempotency, atomic unit-of-work, and the guest TableSession invocation guard are wired into the exact Dispatcher passed to MCP. It requires the validated Redis URL to match Django settings and requires explicit per-capability Redis policies. This factory is still not called by `EatHub.asgi`.
- `mcp_oauth_server.views` creates dependency-injected discovery and JWKS views, but no production URL routes are registered.
- Django OAuth Toolkit is currently isolated in `settings_mcp_oauth_spike.py` and `urls_mcp_oauth_spike.py`; it is not installed in the production settings/dependency set.

## Non-negotiable deployment behavior

1. `EATHUB_MCP_ENABLED` defaults to false. Disabled startup must not load OAuth private keys, construct validators, create the MCP SDK app, or register/serve OAuth or MCP routes.
2. The production ASGI entrypoint must remain ordinary Django when the flag is absent, false, malformed, or otherwise not explicitly enabled. A malformed enabled configuration must fail startup closed; it must never fall back to an unauthenticated MCP app.
3. Enabling the feature must require a complete validated configuration: exact HTTPS issuer and resource audience, registered client allow-list, signing-key material and key ID, fixed issuer validators, Redis rate-limit backend, audit/idempotency ports, and the approved publication allow-list.
4. MCP HTTP traffic must be routed only on the exact configured path and its path-segment descendants. Prefix collisions and non-HTTP scopes must continue to be handled correctly.
5. The SDK app's lifespan must be entered and exited exactly once with the host ASGI lifespan. Startup failure must fail the host startup; it must not silently expose a partial app.
6. Only the canonical EatHub Dispatcher-backed adapter may execute tools. The SDK layer must not contain direct business handlers or trust client-supplied tenant, actor, role, permission, table, or TableSession metadata.

## OAuth composition boundary

The existing OAuth building blocks are deliberately not sufficient to enable production:

- The signing/config/metadata/JWKS primitives are implemented and tested, but the views are not routed.
- The DOT member issuer is currently an isolated spike. Production settings do not install DOT, and the spike URLconf is not used by the production application.
- The end-to-end Authorization Code + PKCE exchange, consent/authorization policy, resource-indicator binding, member-only claims, client lifecycle, refresh rotation/reuse, online access-token revocation, and JWKS key rotation must be tested together under the production composition.
- Guest/TableSession token issuance must remain a distinct issuer and principal mode. It must not pass through the member identity resolver or acquire durable customer identity.
- Descope and WorkOS are not dependencies or fallback providers. EatHub owns the OAuth server and policy.

No OAuth or MCP endpoint may be mounted until this lifecycle is integrated and its tests pass.

## Implementation sequence

### A. Runtime composition and feature gate
- [x] Add a production app factory that builds the low-level MCP SDK Server from the capability adapter.
- [x] Move the adapter, token contract, principal/authentication context, Guest TableSession resolver, trusted context factory, and trust composition into `mcp_runtime`.
- [x] Add runtime-owned trust-composition tests. Keep the old spike modules as compatibility/history references only.
- [x] Add a guest-menu-only production-shaped factory that constructs the canonical registry and durable Django Dispatcher dependencies; keep it unmounted until OAuth and host lifecycle gates pass.
- The guest-menu factory wires the existing Redis rate limiter, Django audit/idempotency adapters, atomic unit of work, and PostgreSQL TableSession guard through the canonical Django Dispatcher. It does not replace these with permissive defaults.
- Require explicit, typed token/scope/principal dependencies; do not silently create permissive token-validation or principal-resolution implementations.
- Add an ASGI wrapper that delegates to Django unless the validated runtime gate is enabled.
- Add tests for disabled mode, malformed enabled configuration, path isolation, lifespan startup/shutdown, and startup failure.

### B. First-party OAuth lifecycle
- Move the approved DOT dependency and validator integration into the production dependency/settings path only as part of this reviewed stage.
- Compose authorization-code + PKCE S256, explicit consent/client policy, exact resource audience, signed RFC 9068 member access tokens, refresh rotation/reuse protection, online revocation, and JWKS publication.
- Keep discovery/JWKS routes and OAuth authorize/token routes on the issuer origin. Do not expose a route until all URL and issuer metadata values are validated against the same HTTPS origin.
- Add full exchange tests using real DOT persistence and generated test signing keys; verify token signature, claims, refresh/reuse behavior, disabled-client revocation, and immediate access-token denial after revocation.

### C. MCP request lifecycle
- Construct the MCP SDK app from the canonical adapter and exact approved tool publication allow-list.
- Keep Guest and Member validation/routing mutually exclusive.
- For Guest dispatch, hold the established Business → Table → QR Credential → TableSession lock order and revalidate active/revoked/expiry state inside one transaction through the bounded Dispatcher call. Do not split the transaction across worker threads.
- Verify PostgreSQL revoke/deactivate-vs-dispatch races, plus rate limiting, audit, idempotency, request size/timeouts, and graceful shutdown.

### D. Release gate
- Keep the flag false in all default and test settings.
- Run the full backend suite, MCP SDK compatibility suite, security analysis, and PostgreSQL concurrency tests.
- Require a separate explicit release approval before changing any production environment flag or deploying.

## Acceptance criteria

- Default production ASGI remains Django-only and does not import/load MCP or OAuth signing secrets.
- Disabled-mode tests prove the MCP and OAuth routes are unreachable.
- Enabled-mode tests prove only the configured MCP path is routed to the canonical tool server.
- OAuth discovery, JWKS, authorize, token, refresh, and revocation behavior are tested as one first-party issuer lifecycle.
- No client-provided authority fields influence tenant, principal, permissions, or TableSession context.
- All required CI and PostgreSQL race tests pass before this branch is eligible for merge.
