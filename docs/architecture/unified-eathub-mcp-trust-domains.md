# Unified EatHub MCP composition — trust-domain contract

**Status:** Proposed architecture contract. Documentation only; no runtime behavior or endpoint exposure changes.

## Goal

Expose the user-approved account, business, membership, menu, and restaurant-order workflows through one remote MCP server while preserving each capability's existing identity, tenant, disclosure, OAuth-scope, confirmation, and authorization boundaries.

A single MCP endpoint does not imply a single security context or a single capability disclosure purpose.

## Findings on develop

The current code has independent composition helpers for:
- authenticated business onboarding (`businesses.create`, disclosure purpose `business_onboarding`);
- invitations (`invitations.*`, disclosure purpose `account_access_management`);
- restaurant order management (nine capabilities, disclosure purpose `restaurant_order_management`);
- guest menu search (`menu.search_items`, actor type `ANONYMOUS_CUSTOMER`, tenant mode `TABLE_SESSION`, disclosure purpose `customer_menu_browsing`).

The generic Django adapter composition currently builds one trusted context factory with one fixed `disclosure_purpose`. The production ASGI factory accepts one registry, one OAuth scope policy, and one publication allowlist. Simply merging these registries and choosing one disclosure purpose would either reject legitimate capabilities or widen data disclosure policy. Combining guest and member tools without explicit principal-mode routing would also risk crossing the member/Membership and anonymous TableSession trust boundaries.

## Required architecture

### One transport, multiple explicit trust domains

The public MCP server may expose one tool catalog, but each tool must resolve through a capability-specific, server-owned trust-domain descriptor. No tool argument or MCP metadata may select or override this descriptor.

Each descriptor must pin:
- exact capability ID and version;
- principal mode: restaurant member or anonymous customer;
- disclosure purpose;
- tenant mode and required live context resolver;
- OAuth scope requirement;
- confirmation policy and coordinator requirements;
- publication state.

### Member account and restaurant capabilities

Member tools must resolve a verified EatHub member principal. Account-level operations such as business onboarding and invitation inbox actions may use a public/tenantless context; business-scoped tools must resolve the selected business from trusted server context and verify live membership/RBAC. The model must never supply actor, membership, role, permissions, or trusted business authority.

The initial member publication set should be composed from exact existing contracts, not reconstructed from REST serializers. Account/business and invitation disclosure purposes must remain distinct even though both use member identity.

### Anonymous guest menu capability

Guest menu search remains a separate principal mode. It must resolve a signed TableSession binding and revalidate the live session and parent business/table/QR lifecycle under the approved locking protocol. It must not resolve an EatHub user or Membership, and member tokens must not enter the guest path. Its disclosure purpose remains `customer_menu_browsing`.

### Orders and menu management

The nine existing restaurant-order tools remain grouped under `restaurant_order_management` with their existing exact versions and per-capability RBAC. Restaurant menu-management writes, when implemented, must use their own reviewed member context and explicit publication allowlist; guest menu search must never be treated as menu administration.

### Shared controls

The unified server must retain:
- exact global tool-name uniqueness and exact publication allowlist;
- per-capability OAuth scopes, independent of EatHub RBAC;
- canonical schema validation and CapabilityDispatcher as the only execution path;
- confirmation-only execution, shared/durable idempotency, rate limits and audit;
- tenant and principal isolation, committed-result readback for high-risk writes;
- fail-closed behavior when any required trust or operational dependency is unavailable.

## Implementation sequence

1. Introduce a typed capability publication descriptor and a dispatcher/context bridge that selects a preconfigured trust domain from the registered capability ID, never from caller input.
2. Keep the guest TableSession resolver and member resolver mutually exclusive and preserve the guest lifecycle lock/revalidation gate across the complete dispatch transaction.
3. Compose the member account/business/invitation/order capabilities using per-capability disclosure purposes and scopes.
4. Add guest menu search to the same MCP server catalog through the anonymous-customer trust domain without sharing member context.
5. Add contract tests for every published tool, duplicate tool IDs, unknown IDs, wrong principal mode, wrong disclosure purpose, missing OAuth scope, cross-tenant access, guest/member crossover, confirmation, idempotency and audit.
6. Only after those tests pass, wire the dependency-injected factory into the existing fail-closed ASGI feature gate. Keep the route disabled by default.
7. Complete EatHub-owned OAuth Authorization Code + PKCE, guest handoff redemption, refresh rotation, revocation/JWKS lifecycle, durable Redis/operational ports, HTTPS and ChatGPT host compatibility before any Staging exposure.

## Explicit non-goals

This change does not:
- mount or activate an HTTP endpoint;
- provision OAuth clients, grants, secrets, signing keys, or issuer configuration;
- enable Staging or Production traffic;
- weaken or merge disclosure purposes;
- allow guest writes or guest access to member tools;
- claim ChatGPT connectivity or acceptance.

Production remains unmounted until every security gate passes and separate release approval is granted.
