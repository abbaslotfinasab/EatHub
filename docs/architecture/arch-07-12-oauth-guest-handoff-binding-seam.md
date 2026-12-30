# ARCH-07.12 — OAuth guest handoff binding seam

- **Status:** Internal service seam implemented and tested; no public endpoint or provider integration
- **Branch:** `feat/mcp-trusted-table-session-context`
- **Related:** ARCH-07.07, ARCH-07.09, ARCH-07.11, ADR-ARCH-06D

## Purpose

A provider authorization flow needs a server-derived TableSession reference to place into a signed guest access-token claim. It must not receive EatHub's QR token, raw one-time handoff after redemption, internal session bearer, tenant ID or table ID as browser/model-controlled authority.

## Implementation

`table_context.services.consume_handoff_for_oauth(raw_code, client_id, redirect_uri, code_verifier)`:
1. Reuses the existing atomic, single-use `consume_handoff_code` lifecycle and lock ordering.
2. Activates the TableSession by issuing its internal random bearer digest exactly as the existing session lifecycle requires.
3. Returns only `OAuthGuestSessionBinding(table_session_id, expires_at)`.
4. Does not expose the internal session bearer, business ID or table ID in its return DTO.

The returned canonical session ID and expiry are intended as server-side inputs to a provider adapter that creates a signed access token. EatHub must still resolve the session ID against live database state on every MCP tool call and execute the existing guest invocation guard.

A lifecycle test verifies the DTO has no bearer/business/table fields, the internal digest is stored, the handoff is single-use and the session expiry is preserved.

## Security boundary and limitations

- This is an internal Python service seam, **not an HTTP endpoint**.
- It does not authenticate a provider callback, validate OAuth state/PKCE, issue or sign JWTs, create provider anonymous sessions, or call a vendor API.
- It does not make a raw handoff code safe to expose in query strings, logs, referrers or browser analytics. The future exchange endpoint must use a narrowly scoped server-to-server/provider callback, TLS, strict body limits, CSRF/state binding as applicable, origin controls, rate limiting, audit and generic failure responses.
- The endpoint must not accept a TableSession ID supplied by a browser or model as authority. It must derive the session ID solely by consuming the one-time handoff.
- If the provider flow is abandoned after handoff consumption, the session remains bounded by its existing expiry and revocation lifecycle. The eventual POC must test abandoned/failed authorization and define cleanup/short TTL behavior before production.
- Do not return the internal session bearer to the OAuth provider. The provider receives only the minimal server-derived claim inputs needed for a signed guest access token.
- The provider's actual OAuth access-token profile, claim projection, audience, client identity, token type and revocation behavior must pass the separate provider POC. The validator's RFC 9068 profile must not be weakened without an explicit reviewed ADR.

No OAuth provider is selected. No public route, production setting, credential, deployment or merge is authorized by this slice.


## Guest PKCE binding (implementation slice)

The one-time QR handoff is bound to exactly one registered guest OAuth client,
its exact HTTPS redirect URI, and an S256 PKCE challenge before token exchange.
The authorization adapter must validate client registration and redirect URI
against trusted server-side metadata before calling
`bind_handoff_for_guest_oauth`. The token adapter supplies the same trusted
client and redirect transaction values plus the verifier to
`consume_handoff_for_oauth`. That service compares the S256 challenge and
consumes the handoff within one transaction while revalidating the
Business → Table → QR → TableSession → Handoff chain.

PKCE is mandatory; `plain` is unsupported. The handoff can be bound only once,
and a wrong verifier/client/redirect does not consume it. This slice does not
create HTTP authorization/token endpoints, a consent page, or a mounted URL
route. It remains a provider-neutral persistence and exchange boundary.
