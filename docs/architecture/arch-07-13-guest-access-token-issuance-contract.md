# ARCH-07.13 — Guest access-token issuance contract

- **Status:** Design contract; implementation and provider selection pending
- **Related:** ARCH-07.09, ARCH-07.12, RFC 9068 member-token runtime
- **Scope:** Read-only MCP guest menu access; no public route or production wiring

## Decision

Guest MCP access uses a short-lived, non-refreshable access token whose authority is bound to exactly one live `TableSession`. A new token may be issued only by consuming a fresh, one-time handoff code. Guest tokens do not create or impersonate a Django `User`, do not use DOT's user-bound refresh-token model, and do not inherit member authorization or membership claims.

The handoff exchange is a server-side trust boundary. The only source of the session binding is `table_context.services.consume_handoff_for_oauth(raw_code, client_id, redirect_uri, code_verifier)`; clients cannot submit a TableSession ID, business ID, table ID, session bearer, or QR credential as token claims.

## Provider-neutral issuance contract

The provider adapter must accept the immutable `OAuthGuestSessionBinding` returned by ARCH-07.12 and produce one signed access token. The adapter contract must guarantee:

- RFC 9068 access-token profile with `typ=at+jwt` and an approved asymmetric signing algorithm.
- Fixed, configured issuer, resource audience, and registered client identity; no values are inferred from handoff contents or caller-supplied claims.
- `principal_kind=anonymous_customer` and a canonical `table_session_id` claim copied only from the consumed binding.
- `iat` and `exp` are valid NumericDate values; `exp` MUST NOT exceed the TableSession expiry and MUST be bounded by a short configured maximum lifetime.
- A unique `jti`; no `refresh_token`, refresh grant, offline scope, member subject, business ID, table ID, or internal session bearer.
- A minimal guest scope allow-list containing only the read-only menu capability required by the MVP.
- Token issuance fails closed if the binding is expired, the issuer/audience/client/signing configuration is incomplete, or any claim cannot be constructed safely.

The provider-neutral boundary must not itself sign JWTs, fetch remote keys, perform discovery, or select a provider. Provider-specific code must implement the contract behind an explicit adapter and pass the same contract tests.

## Exchange lifecycle

1. The authorization transaction establishes its own anti-CSRF/state and client binding before accepting a handoff.
2. A server-side exchange consumes the opaque handoff exactly once through ARCH-07.12.
3. The provider adapter signs a guest access token using only the returned session ID and expiry plus trusted server configuration.
4. The response contains the access token and its bounded expiry only. It never returns the internal TableSession bearer or handoff code.
5. Every MCP request verifies the token cryptographically, then resolves the session ID against live database state and runs the existing TableSession invocation guard before tool dispatch.
6. Expiry, session revocation, QR revocation, table deactivation, business deactivation, or lookup failure denies access. Guest revocation is enforced by live TableSession state, not the member DOT token-row checker.

## Failure and replay behavior

- A handoff is single-use even if issuance subsequently fails. The client must restart from a new valid QR/handoff flow; do not make handoffs reusable to improve retry behavior.
- A failed/abandoned exchange must not leave an unbounded active session. The existing TableSession expiry remains the hard upper bound; before production, define a suitably short handoff/session TTL and test cleanup/abandonment behavior.
- Never log raw handoff codes, bearer tokens, JWTs, or signing material. Return generic exchange errors and audit outcome/correlation metadata without credentials.
- Rate-limit handoff exchange and enforce strict request-body limits, TLS, origin/CSRF/state controls appropriate to the chosen OAuth flow, and replay-safe transaction binding.

## Required tests before provider integration is accepted

- Successful exchange copies only the canonical session ID and caps `exp` at session expiry and configured maximum lifetime.
- Expired binding, malformed binding, missing config, wrong audience/client, and signing failure fail closed.
- No refresh token or member identity is emitted for any guest issuance path.
- Caller-supplied tenant/session claims are ignored or rejected; they cannot override the consumed binding.
- Handoff replay yields no second token.
- Session/QR/table/business revocation after issuance blocks the next MCP request.
- Abandoned and failed issuance leaves no access beyond the existing bounded session lifecycle.
- Adapter contract tests run without a production provider dependency; provider-specific tests separately verify real signing and revocation semantics.

## Explicit non-goals

No OAuth provider selection, public HTTP endpoint, production dependency promotion, migration, route mounting, credentials, deployment, or production traffic is authorized by this design.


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
