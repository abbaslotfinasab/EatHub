# ARCH-07.14 — Guest OAuth HTTP authorization and token endpoint contract

- **Status:** Implementation contract; HTTP adapter not yet implemented or mounted
- **Related:** ARCH-07.12, ARCH-07.13, unified MCP trust-domain architecture
- **Scope:** Guest QR/TableSession read-only menu authorization only
- **Release boundary:** Isolated test URLconf only during implementation; no production URL mounting, client provisioning, secrets, Stage, or Production changes

## Decision

Implement a first-party, dependency-injected Guest OAuth Authorization Code + PKCE adapter. It must remain a distinct issuer/principal flow from Member DOT OAuth. The adapter may share the existing issuer signing and metadata primitives, but it must not pass guest grants through Django User, DOT's member refresh-token model, member consent policy, or member token revocation rows.

The browser-visible authorization code MUST be a new opaque, short-lived, single-use credential. It MUST NOT be the QR handoff code. The raw handoff code must never appear in a URL, redirect, cookie, browser history, referrer, analytics, or logs.

## Endpoint contract

### Authorization request

The authorization endpoint accepts only an OAuth Authorization Code request with:
- `response_type=code`
- a registered `client_id`
- an exact redirect URI registered for that client (string comparison; no wildcard/prefix matching)
- non-empty bounded `state`
- `code_challenge_method=S256` and a valid RFC 7636 challenge
- the exact configured resource indicator/audience
- the one approved read-only guest scope (menu browsing); no refresh/offline scope

Reject duplicate parameters, unknown parameters where ambiguity is security relevant, malformed encoding, unsupported response types, PKCE plain, unregistered clients/redirects, and resource/scope escalation. Never redirect to an unvalidated URI. OAuth errors may be redirected only after client and redirect validation; otherwise return a local generic error.

The authorization response must preserve the client's state exactly and return only the newly generated opaque authorization code. It must not include handoff/session/business/table credentials.

### Guest handoff completion

The authorization page is an EatHub-owned same-origin page. A guest completes authorization by submitting the QR handoff code in a CSRF-protected POST body, never as a query parameter. The server must bind the handoff to the already validated client, exact redirect URI, and S256 challenge using the existing TableSession lifecycle service.

The page must not accept caller-supplied TableSession, business, table, actor, role, or permission identifiers. It derives all authority from the one-time handoff and server-side client registration. Authorization transaction state must be short-lived, one-use, bound to the browser interaction, and protected against login/authorization CSRF. Do not rely on OAuth `state` alone as the server's browser CSRF defense.

### Authorization code persistence

Create a dedicated guest authorization-code record:
- cryptographic digest of a high-entropy opaque code (never plaintext);
- FK/reference to the already-bound TableHandoffCode record (never store the raw handoff);
- exact registered client ID and redirect URI;
- S256 challenge and method;
- exact resource and approved scope;
- issued/expiry/consumed timestamps;
- uniqueness and transactional one-use enforcement.

The record must have a very short expiry (maximum 5 minutes), and code redemption must lock the code row. The authorization code is separate from the handoff, and both are single-use. Expired, replayed, revoked, or mismatched codes fail closed with generic errors.

### Token request

The token endpoint accepts POST only and requires:
- `grant_type=authorization_code`
- the opaque authorization `code`
- the same registered `client_id`
- exact same `redirect_uri`
- valid RFC 7636 `code_verifier`

No client secret is issued to or required from a public ChatGPT client. Public-client identity is enforced by exact registration and PKCE. The server must verify code digest, expiry, client, redirect, resource, scope, and S256 verifier. It must atomically consume the authorization code and the referenced one-time handoff, then issue the constrained guest JWT from ARCH-07.13.

The response is `token_type=Bearer`, `access_token`, and bounded `expires_in` only. No refresh token, ID token, member subject, internal session bearer, business/table IDs, or handoff data.

### Token validation and revocation

The resulting token must retain the existing guest RFC 9068 profile, fixed issuer/resource audience/client, `principal_kind=anonymous_customer`, unique `jti`, minimal guest read-only scope, and expiry capped by both configured guest maximum and live TableSession expiry.

Every MCP request must perform cryptographic validation and live TableSession resolution/guard. TableSession, QR, table, or business revocation/deactivation must deny the next request. No member DOT token-row lookup is used for guest grants.

## HTTP and operational security

- HTTPS only; strict request-body and parameter size limits.
- Authorization endpoint may render a same-origin page; handoff submission is POST with Django CSRF protection and secure browser transaction binding.
- Token endpoint is POST-only, form-encoded, no-store/no-cache, no-referrer, nosniff, generic errors.
- Rate-limit authorization starts, handoff completion, and token exchanges by appropriate client/session/network dimensions without logging credentials.
- Never log authorization codes, raw handoffs, verifiers, access tokens, JWTs, signing keys, or cookies.
- Apply `Cache-Control: no-store` and `Pragma: no-cache` to all credential-bearing responses; `Referrer-Policy: no-referrer`.
- Use constant-time digest/challenge comparisons where applicable.
- No permissive fallback, wildcard redirect, implicit grant, refresh grant, client-credentials grant, or caller-selected claims.
- Abandoned transactions and unredeemed codes expire and are cleaned up without extending TableSession lifetime.

## Implementation sequence

1. Add durable guest authorization transaction/code models and migrations with strict constraints and cleanup-safe expiry semantics.
2. Add domain services that bind the handoff to trusted client metadata, issue a separate opaque authorization code, and atomically redeem code + handoff + PKCE.
3. Add dependency-injected Django authorize/token views with explicit client registry, resource/scope policy, CSRF, rate-limit, and signing dependencies. Do not read environment or settings at import time.
4. Compose these views through `mcp_oauth_server.route_composition.build_oauth_urlpatterns` in a dedicated isolated test URLconf only. Keep the existing production URLconf and ASGI feature gate unchanged.
5. Add end-to-end PostgreSQL tests for success, duplicate parameters, wrong client/redirect/state, CSRF, wrong verifier, expiry, replay/concurrency, signing failure, revocation, and absence of credential leakage.
6. Update the production composition gate documentation only after implementation tests pass. Production promotion remains a separate explicit decision.

## Explicit non-goals

No Member DOT changes, no production dependency promotion, no production URL mounting, no production client registration, no production secret/key provisioning, no feature-flag activation, no Stage/Production deployment, no OAuth provider fallback, and no expansion beyond read-only guest menu access.
