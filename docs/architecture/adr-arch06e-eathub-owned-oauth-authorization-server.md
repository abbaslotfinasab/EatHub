# ADR-ARCH-06E — EatHub-owned OAuth authorization server

- **Status:** Accepted architecture; implementation remains staged behind reviewable PRs
- **Date:** 2026-12-12
- **Supersedes:** ADR-ARCH-06D provider bake-off plan
- **Related:** ARCH-07.09 trusted TableSession context bridge; ARCH-07.11 JWKS token validation; ARCH-07.12 OAuth guest handoff binding seam; MCP MVP issue #400

## Context

EatHub needs an OAuth authorization server for remote MCP clients while retaining control of account identity, tenant authorization, guest lifecycle, token issuance and revocation. The project already has an established account and membership model, plus isolated Django OAuth Toolkit (DOT) compatibility and RFC 9068 member-token proof work. The MCP read-only runtime foundation is merged, but production OAuth endpoints and MCP ingress remain unmounted.

## Decision

EatHub will build and operate its own first-party OAuth authorization server inside the existing Django application, using **Django OAuth Toolkit (DOT)** as the OAuth protocol foundation.

There is no external identity-provider dependency in the approved architecture. Descope and WorkOS POCs are cancelled; Auth0, ZITADEL and Keycloak are not fallback candidates for this workstream. Any future proposal to introduce an external provider requires a new, explicit architecture decision.

EatHub owns the issuer identity, OAuth client policy, consent/authorization UX, signing-key lifecycle, metadata/JWKS publication, resource/audience policy, token validation integration, refresh rotation, revocation semantics, monitoring and incident response. DOT is a library in this design, not a hosted identity service or a substitute for EatHub's authorization rules.

## Identity and authorization boundaries

### Members

- The existing EatHub `accounts.User` remains the canonical member principal.
- Active `Membership`, role and domain permissions remain authoritative and are resolved from EatHub's database.
- Member OAuth uses Authorization Code + PKCE S256 for public MCP clients.
- Member access tokens use the approved RFC 9068 JWT profile, with exact issuer, resource audience, client binding, bounded lifetime, scopes and unique `jti`.
- DOT's persisted token record is the authoritative online activity/revocation source for member tokens. Cryptographic JWT validation alone is insufficient for immediate revocation.
- Removing a membership, disabling a user or revoking the OAuth token must block subsequent tool invocations even if a previously issued JWT has not expired.

### Guests / TableSession

- A table guest is a temporary `TABLE_SESSION` principal, not a durable EatHub customer account and not a synthetic Django `User`.
- Guest authorization begins with the existing one-time server-side handoff. The handoff is consumed atomically and yields only server-derived TableSession identity and expiry.
- The guest token issuer must be an EatHub-owned, separately constrained flow that binds the signed token to the canonical TableSession. It must not depend on creating a persistent user record merely to satisfy DOT's standard user-centric grant model.
- The resource server resolves the TableSession against live database state on every invocation and executes the mandatory Business → Table → QR credential → TableSession lifecycle guard.
- Guest tokens carry no member RBAC permissions. The initial guest capability remains read-only menu search.
- Session expiry, QR revocation, Table deactivation, Business deactivation and TableSession revocation must prevent new guest invocations. The lifecycle lock must remain held through the bounded DB-only handler.
- Never expose QR, handoff or internal TableSession bearer secrets to the model, tool arguments, logs or audit payloads.

## Protocol and security requirements

1. Authorization Code + PKCE S256; reject public-client flows without PKCE.
2. Exact redirect URI matching, single-use authorization codes, state binding and strict client registration policy.
3. Publish correct OAuth Authorization Server Metadata and MCP Protected Resource Metadata for the actual resource URL.
4. Bind every access token to the exact EatHub MCP resource audience; reject wrong issuer, audience, client, token type, scope and time claims.
5. Use asymmetric signing keys, a published JWKS endpoint, key IDs and a documented overlap/rotation procedure. Private keys remain in the approved secret manager and never enter Git.
6. Require RFC 9068 access-token semantics for member JWTs, including `typ=at+jwt`, issuer, audience, subject, client binding, bounded `iat/exp`, scope and unique `jti`.
7. Keep member token online revocation checks mandatory. Fail closed if the authoritative token activity check is unavailable.
8. Keep guest token validation and guest lifecycle resolution separate from member DOT token activity checks; no issuer fallback or implicit trust.
9. Treat OAuth scopes as coarse consent grants, never as replacements for live EatHub membership, ownership or domain permission checks.
10. No production route, public endpoint, migration, secret, ingress change or deployment is authorized by this ADR alone.

## Delivery sequence

1. **Member OAuth server:** finish the isolated DOT 3.4.2 Authorization Code + PKCE issuer, client/redirect policy, consent checks, metadata/JWKS and real token lifecycle tests.
2. **Member revocation:** retain the same-database DOT token activity check and prove immediate denial after revocation, account disablement and membership changes.
3. **Guest issuer:** specify and implement the non-durable guest authorization-code/handoff flow without synthetic users; prove replay protection, one-time handoff consumption, expiry and lifecycle revocation.
4. **MCP composition:** wire the internally issued member and guest issuers into the fixed local issuer router and strict validator; preserve the current explicit tool allow-list.
5. **Operations:** add secret-manager-backed signing keys, key rotation, Redis rate limiting, bounded request/concurrency/time limits, safe audit/metrics and readiness checks.
6. **Client compatibility:** test the exact OAuth discovery, consent, PKCE, refresh and reconnect flow against eligible ChatGPT and Claude remote MCP clients using synthetic accounts.
7. **Release:** reviewed PR to develop, exact-head CI and security review. Production ingress, credentials, migrations and deployment require separate explicit approval.

## Current implementation facts and gaps

Already present in the merged source baseline:
- Isolated DOT 3.4.2 compatibility and member RFC 9068 issuance proof.
- Real Authorization Code + PKCE and same-database DOT access-token activity/revocation proof in isolated tests.
- Provider-neutral strict JWT/JWKS validator and fixed multi-issuer routing contracts.
- Guest one-time handoff consumption seam returning only server-derived TableSession ID and expiry.
- Guest TableSession resolution and transactional lifecycle invocation guard.
- Read-only `menu.search_items@1.0.0` capability and fail-closed MCP composition foundation.

Still not approved or complete:
- Production OAuth URL/configuration and public authorization-server metadata/JWKS endpoints.
- Production signing-key provisioning and rotation.
- Complete first-party guest OAuth token issuance/authorization-code exchange without a synthetic User.
- Production ASGI MCP mount, ingress and operational limits.
- End-to-end ChatGPT/Claude client compatibility and final security review.

## Consequences

- EatHub avoids vendor lock-in and keeps identity, authorization and guest lifecycle under its own control.
- EatHub also owns the full security and operational burden: protocol correctness, signing keys, revocation, upgrades, availability, monitoring and incident response.
- The implementation must remain modular and fail closed. No shortcut may weaken the existing member/guest separation or TableSession lifecycle guard.
