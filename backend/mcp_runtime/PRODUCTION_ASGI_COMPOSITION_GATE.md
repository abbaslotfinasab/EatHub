# Production MCP ASGI and OAuth composition gate

**Status:** partially implemented foundation; production OAuth and MCP endpoints remain unmounted. This document describes the current `develop` source after PR #508 and the dependency-injected runtime composition builder.

## Verified baseline on `develop`

- `EatHub.asgi` no longer exports Django directly. It constructs Django, loads `McpRuntimeConfig`, and passes both to `build_feature_gated_asgi`.
- `EATHUB_MCP_ENABLED` defaults to false. Disabled mode returns the original Django ASGI callable without constructing the MCP SDK app or loading OAuth signing material.
- Enabled mode fails closed unless an explicit MCP application factory is provided. No production factory is currently installed.
- `FeatureGatedMcpASGI` routes only HTTP requests on the configured MCP path (and path-segment descendants), delegates other traffic to Django, and explicitly owns the MCP child lifespan.
- `mcp_runtime.sdk_app.build_mcp_sdk_asgi_app` constructs the SDK Streamable HTTP app from an adapter. `mcp_runtime.production_composition.build_production_mcp_asgi_app` now composes it with the trusted Dispatcher adapter from explicit dependencies. This factory is not yet wired into `EatHub.asgi`; no production dependency/settings/client provisioning composition currently supplies its inputs.
- `mcp_sdk_spike.production_composition` composes fixed issuer validation, member revocation checks, principal resolution, guest TableSession resolution, and the canonical Dispatcher-backed adapter. It is dependency-injected and does not construct an SDK server or mount routes.
- `mcp_sdk_spike.asgi_composition` is a test harness; production uses the stricter `mcp_runtime.asgi` wrapper.
- `mcp_oauth_server.views` provides dependency-injected GET-only discovery and JWKS view factories. `mcp_oauth_server.route_composition.build_oauth_urlpatterns` now composes those first-party public views with explicitly injected authorization/token provider callables. It returns URL patterns only; it does not include them in any URLconf, import DOT, install dependencies, or change settings. No production OAuth routes are registered.
- `mcp_signing_keys` is installed in the main Django settings. It persists key metadata/public JWK and authenticated-encrypted private-key ciphertext in PostgreSQL. `mcp_oauth_server.persisted_keys` adapts the canonical lifecycle to the issuer's signing-key interface.
- The member OAuth issuer remains isolated in `settings_mcp_oauth_spike.py`, `urls_mcp_oauth_spike.py`, and `requirements-mcp-oauth-spike.txt`. Django OAuth Toolkit is not in the production requirements or production `INSTALLED_APPS`.
- PR #505 and PR #507 now exercise persisted PostgreSQL signing keys in OAuth token issuance and the DOT PKCE → MCP Streamable HTTP integration path. This proves the isolated test composition, not production route activation or deployment readiness.
- Exact-head OAuth Toolkit/Django compatibility CI is green for the current isolated stack; that is not equivalent to approving DOT for production installation.

## Non-negotiable deployment behavior

1. `EATHUB_MCP_ENABLED` remains false by default. Disabled startup must not load OAuth private keys, construct validators, create the MCP SDK app, or register/serve OAuth or MCP routes.
2. Malformed enabled configuration must fail startup closed. Never fall back to an unauthenticated MCP app.
3. Enabling the feature requires a complete validated configuration: exact HTTPS issuer and resource audience, registered client allow-list, provisioned root-key keyring and active persisted signing key, fixed issuer validators, Redis rate-limit backend, explicit audit/idempotency/guest-session dependencies, and an approved publication allow-list.
4. MCP HTTP traffic is routed only on the exact configured path and its path-segment descendants. Prefix collisions and non-HTTP scopes remain delegated correctly.
5. The SDK app lifespan is entered and exited exactly once with the host ASGI lifespan. Startup failure fails host startup; it must not expose a partial app.
6. Only the canonical EatHub Dispatcher-backed adapter may execute tools. The SDK layer must not contain duplicate business handlers or trust client-supplied tenant, actor, role, permission, table, or TableSession metadata.
7. No production OAuth/MCP route, feature flag, key, migration, or deployment is activated by merging implementation code. Production activation requires a separate explicit release approval.

## OAuth composition boundary

The current building blocks are not yet a production issuer:

- The first-party signing, strict JWT claim validation, public JWKS projection, metadata builders, and dependency-injected discovery/JWKS views exist.
- The isolated DOT member issuer implements authorization-code/PKCE token signing, resource-indicator binding, approved member scopes, refresh rotation/reuse protection, and same-database online revocation checks.
- Production settings do not install DOT, production URLs do not mount OAuth endpoints, and no production issuer composition binds DOT to the persisted signing-key adapter.
- The isolated issuer's client allow-list and scope policy are intentionally empty by default. No production OAuth client provisioning workflow or consent policy is approved here.
- The provider-neutral URL composer requires HTTPS endpoint URLs to match their exact registered route paths, rejects duplicate/ambiguous paths, and delegates only authorization/token views to injected callables. Discovery/JWKS remain first-party and JWKS is supplied through an explicit public-key provider. This is a composition primitive, not a production route activation or a DOT approval.
- The member issuer is distinct from guest/TableSession identity. Guest token issuance remains a separate issuer and must not acquire durable customer identity.
- Root keyring environment names were previously absent on staging. Do not stage/activate keys or issue real tokens until the runtime root keyring is provisioned and approved.
- DOT compatibility passing in an isolated CI job does not itself authorize promoting the dependency into production.

Descope and WorkOS are not dependencies or fallback providers. EatHub owns OAuth issuer policy and signing.

## Implementation sequence

### A. Runtime composition

- Wire `mcp_runtime.production_composition.build_production_mcp_asgi_app` into the existing ASGI Feature Gate only after first-party member and guest issuers, production dependencies, client policies, Redis quotas, and every durable runtime port are provisioned and tested; do not rewrite the ASGI feature gate.
- Require explicit, typed dependencies. Do not silently create permissive audit, rate-limit, idempotency, token-validation, principal-resolution, or guest-session implementations.
- Add tests proving disabled mode imports/constructs no OAuth/MCP runtime, enabled mode requires all dependencies, exact path isolation, lifespan startup/shutdown, and startup failure.
- Keep the publication allow-list limited to capabilities that have passed their own Backend Ready → MCP Implemented → MCP Tested gates.

### B. First-party member OAuth productionization

- Decide and document the production DOT dependency approval after the compatibility and security review; then add it to production dependencies/settings only in a dedicated PR.
- Bind DOT's authorization-code + PKCE S256 flow to explicit consent/client policy, exact resource audience, persisted signing keys, RFC 9068 member access tokens, refresh rotation/reuse protection, and online revocation.
- Use `mcp_oauth_server.route_composition.build_oauth_urlpatterns` as the provider-neutral route boundary. Inject authorization/token callables only from a separately approved provider adapter; keep discovery/JWKS first-party, same-origin HTTPS, and backed by the persisted public-only JWKS projection. The returned patterns must only be included in the production URLconf after the separate dependency/security/release approvals.
- Add end-to-end production-settings tests using generated test keys and disposable PostgreSQL state: authorization, token issuance, claims/signature, refresh rotation/reuse, disabled-client revocation, and immediate access-token denial after revocation.
- Add an explicit server-side client provisioning and consent workflow. No client may be implicitly enabled or granted scopes.

### C. MCP request lifecycle

- Construct the SDK app from the canonical adapter and exact approved tool publication allow-list.
- Keep Guest and Member validation/routing mutually exclusive.
- For Guest dispatch, preserve the established Business → Table → QR Credential → TableSession lock order and revalidate active/revoked/expiry state inside one transaction through the bounded Dispatcher call. Do not split the transaction across worker threads.
- Verify PostgreSQL revoke/deactivate-vs-dispatch races, plus rate limiting, audit, idempotency, request size/timeouts, and graceful shutdown.

### D. Key operations and release gate

- Provision root key material only through protected runtime secret injection or a mounted secret file; never put it in PostgreSQL, repository, logs, or backups beside the database.
- Exercise root-key rotation, retained-key verification, independent version-matched DB/root-key backup restore, and emergency recovery before Production.
- Keep the feature flag false in all default and test settings.
- Run full backend, MCP SDK compatibility, security analysis, and PostgreSQL concurrency suites on the exact candidate SHA.
- Require a separate explicit release approval before changing any production environment flag, provisioning production OAuth clients/keys, running production migrations, or deploying.

## Acceptance criteria

- Default production ASGI remains Django-only and does not import/load MCP or OAuth signing secrets.
- Disabled-mode tests prove MCP and OAuth routes are unreachable.
- Enabled-mode tests prove only the configured MCP path is routed to the canonical tool server.
- OAuth discovery, JWKS, authorize, token, refresh, and revocation behavior are tested together under the production settings and real PostgreSQL persistence.
- No client-provided authority fields influence tenant, principal, permissions, or TableSession context.
- Root-key backup/restore and rotation recovery are demonstrated before Production.
- All required CI and PostgreSQL race tests pass before the branch is eligible for merge.
