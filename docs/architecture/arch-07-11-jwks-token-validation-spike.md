# ARCH-07.11 — MCP JWT/JWKS access-token validation spike

- **Status:** Implemented as an isolated provider-neutral validation adapter; not production OAuth integration
- **Related:** ADR-ARCH-06B, ADR-ARCH-06D, ARCH-07.07, ARCH-07.09
- **Branch:** `feat/mcp-trusted-table-session-context`

## 1. Scope

The MCP trust-boundary spike previously defined only an `OAuthAccessTokenValidator` protocol and a minimal `ValidatedAccessToken` projection. This slice adds a concrete cryptographic implementation for standards-profile JWT access tokens while keeping provider selection and production route mounting out of scope.

Implementation:
- `backend/mcp_sdk_spike/jwks_token_validator.py`
- `backend/mcp_sdk_spike/jwks_token_validator_spike_case.py`

## 2. Validation performed

The adapter is configured with one exact issuer, one EatHub MCP resource audience and one HTTPS JWKS URL. It:
1. Rejects oversized/missing bearer strings and mismatched expected issuer/resource configuration.
2. Requires an asymmetric algorithm from an explicit allow-list; rejects `none`, HMAC and algorithm substitution.
3. Requires RFC 9068 access-token `typ` (`at+jwt` or `application/at+jwt`) and a bounded non-empty `kid`.
4. Resolves the signing key only from the configured JWKS client; unknown key IDs trigger the JWKS client's refresh behavior.
5. Verifies signature, exact issuer, resource audience, `exp`, `nbf` when present, and `iat`, with bounded clock skew.
6. Requires `sub`, `client_id`, `scope` and `principal_kind`; if `azp` is also present it must exactly equal `client_id`.
7. Rejects duplicate/empty scope entries, excessive token lifetime, member tokens carrying a TableSession claim, and guest tokens without a string TableSession claim.
8. Emits only the existing minimal `ValidatedAccessToken` projection; raw bearer and decoded claims are never returned or logged.

The configured maximum access-token lifetime is capped at one hour and defaults to fifteen minutes. The default signing algorithms are RS256 and ES256. JWKS cache lifetime and network timeout are bounded.

## 3. Tests

The isolated MCP SDK suite generates local RSA key pairs and verifies:
- valid guest access-token projection and redaction;
- exact issuer and resource-audience enforcement;
- expired and not-yet-valid tokens;
- maximum lifetime enforcement;
- token type and algorithm rejection;
- signature mismatch and unknown key ID;
- client ID / authorized-party mismatch;
- guest/member TableSession binding exclusivity;
- key-ID rotation using a second trusted signing key;
- unsafe validator configuration rejection.

These are local cryptographic tests with an injected JWKS key resolver. They do not contact a real provider JWKS endpoint and do not prove a provider's real key-rotation, caching, outage or revocation semantics.

## 4. Explicit non-goals and remaining gates

This validator does not:
- issue access tokens or redeem authorization codes;
- implement OAuth 2.1 Authorization Code + PKCE, CIMD or DCR;
- implement a provider's authorization UI, consent, refresh-token rotation or logout;
- validate opaque/reference tokens through introspection;
- implement provider-specific custom-claim mapping;
- guarantee immediate provider-token revocation.

No provider is selected by ADR-ARCH-06D. Descope remains a conditional POC lead and WorkOS a fallback comparator; neither is approved. The configured validator is a reusable building block only. Provider adoption requires a synthetic-account POC against the exact provider, real JWKS endpoint, exact issuer/audience/client claims, guest claim issuance after one-time handoff redemption, key rotation, refresh/revocation behavior, ChatGPT/Claude compatibility and the legal/reachability gates in ADR-ARCH-06D.

A cryptographically valid token is not sufficient authorization. Each invocation must continue to resolve the signed TableSession binding against current database state and re-check live Business/Table/QR/Session status under the guest dispatch guard. Restaurant-member tokens must continue to resolve current EatHub User, Membership and RBAC state.

Do not add provider credentials, OAuth routes, public ASGI endpoints, production settings or deployment changes as part of this spike. Production route remains unmounted pending provider selection, end-to-end tests and explicit release approval.
