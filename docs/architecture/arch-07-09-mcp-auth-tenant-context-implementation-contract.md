# ARCH-07.09 — MCP Authentication & Tenant Context Implementation Contract

- Status: Isolated contract spike; no OAuth server, ExternalIdentity model, migration, endpoint, or production integration
- Date: 2026-12-06
- Baseline: `develop` at `e079a6c3ace06826f0fae5be4a588aa28f248717`
- Related: ARCH-07.06 External Identity Domain & Contracts; ARCH-07.06 OAuth Provider Decision & Compatibility; ARCH-07.09 MCP Tool Mapping & Security Contract

## 1. Current implementation facts

- EatHub already has `TenantContextResolver`, backed by `DjangoMembershipReadRepository`.
- The repository checks active Membership and active Business and reads live RolePermission codes.
- `accounts.User` has an active flag; the MCP authentication boundary must reject inactive users.
- Existing SimpleJWT is the web/mobile login mechanism, not a complete OAuth authorization server for remote MCP.
- No ExternalIdentity/provider+issuer+subject persistence or trusted OAuth resource-server validator exists.
- CapabilityPolicy currently checks `definition.required_scopes` against `ActorContext.permissions`. For this contract, those values are EatHub RBAC permission codes, not OAuth scopes. OAuth scopes are a separate token-level gate and must be checked by the future MCP adapter before Dispatcher invocation. Do not silently merge the two namespaces.

## 2. Trust boundary

The future request pipeline is:

1. Validate the bearer token cryptographically and semantically: trusted algorithm/signature, exact issuer, audience/resource, expiry/not-before, token type, client and required OAuth scopes.
2. Resolve exact `(issuer, opaque subject)` through the ExternalIdentity mapping. Never use email, phone, display name, client_id or a model argument as the account key.
3. Reject revoked/unverified mappings and inactive EatHub Users.
4. Treat the selected business ID as a selector only. Resolve the current active Membership and Business from the database on every protected request.
5. Build immutable ActorContext from the canonical EatHub User ID and live RolePermission codes. Build TenantContext only from the server-side membership result.
6. Invoke the shared CapabilityDispatcher. MCP tool arguments never contain trusted actor, tenant, membership, role or permission fields.

The spike in `principal_context.py` begins at step 2: its `VerifiedExternalPrincipal` must only be constructed by a future successful token validator. It deliberately does not validate JWT/OAuth tokens itself.

## 3. Authorization semantics

- OAuth scopes answer whether the client/token may call a class of API operation.
- EatHub RBAC permissions answer whether this User may perform the operation in this restaurant now.
- Both gates must pass. The Dispatcher remains authoritative for capability availability, actor type, tenant mode, permission, consent, confirmation, rate limit, audit and idempotency.
- The client ID identifies the OAuth client application, never the human actor.
- `X-Business-Id` or an equivalent trusted request selector is not authorization. The live Membership resolver is.
- Membership and Business status are checked on every request; do not cache authorization beyond a request.
- This slice supports authenticated restaurant-member context only. Anonymous TableSession and platform-operator principals require separate, explicit resolvers.

## 4. Error behavior

- Wrong issuer/audience, unknown or revoked identity, inactive User, or invalid client principal: generic authentication/authorization failure.
- Missing business selector: context-required error.
- No active membership or inactive business: access denied without disclosing tenant membership details.
- Never return raw subject, bearer token, provider claims, stack trace, or internal identity mapping in MCP errors.
- Audit metadata may include internal User ID, tenant ID, client ID, issuer namespace, outcome and correlation ID; never token or raw subject.

## 5. Spike scope and limits

Added isolated resolver contract and fake-port tests only. No production code path imports it. No OAuth SDK, provider selection, ExternalIdentity table, linking challenge, callback URL, credential, migration, public route, deployment or production setting is introduced.

The next implementation gate is a separately reviewed ExternalIdentity persistence/linking slice and a token-validation/provider compatibility decision. Only after those exist should a real ASGI authentication adapter construct VerifiedExternalPrincipal.

## 6. Required tests before production

- Token: invalid signature/algorithm, issuer, audience, expiry, nbf, token type, missing scope, key rotation and revocation.
- Identity: unknown, unverified, revoked subject; exact issuer+subject namespace; concurrent unique-link race; no email/phone auto-link.
- User: inactive user rejected even if token remains valid.
- Tenant: missing selector, malformed selector, inactive Membership, inactive Business, cross-tenant selection, role permission change and immediate revocation.
- Spoofing: client/model-supplied user_id, business_id, role, membership, permission or actor type is ignored/rejected.
- Scope separation: OAuth scope success with RBAC failure and RBAC success with OAuth scope failure both deny.
- Leakage: tokens, raw subjects and PII absent from logs, traces and public errors.

This contract is not production authorization or a certification of ChatGPT/Claude OAuth compatibility.
