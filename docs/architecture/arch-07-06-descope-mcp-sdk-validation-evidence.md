# Descope MCP SDK — token-validation evidence (2026-12-07)

Status: documentation-only evidence update. No provider is selected and no vendor account, credentials, production dependency, route, or deployment is created.

## Official SDK behavior documented

The official Descope Python MCP SDK documents:

- `DescopeMCP(well_known_url=..., mcp_server_url=...)` configuration. The MCP server URL is used as the expected access-token audience when supplied.
- `validate_token(access_token)` validation of signature against JWKs discovered from the configured `.well-known` endpoint, expiration, issuer matching the configured Descope project, and audience matching `mcp_server_url` when configured.
- Extraction of the validated subject and scopes.
- `require_scopes()` with an MCP-spec insufficient-scope error shape.

Official docs: https://docs.descope.com/mcp/sdks/python

## EatHub integration constraints

The SDK is a useful candidate for a narrow validation adapter, but its public documentation does not establish all guarantees required by EatHub's existing provider-neutral contract:

- Do not construct the adapter without a non-empty, exact EatHub MCP resource audience. The SDK's audience check is conditional on `mcp_server_url` being supplied.
- The documented result examples do not establish a stable client identifier claim or a supported allow-list mechanism for OAuth clients.
- The documented validation checklist does not explicitly establish EatHub's required token-type policy, `nbf` handling, bounded `iat` policy, revocation/introspection semantics, or unknown-key/JWKS-rotation behavior under failure.
- The SDK's scope helper is not a replacement for EatHub's explicit capability-to-scope policy, live ExternalIdentity/User/Membership/RBAC resolution, audit, idempotency, or dispatcher checks.

These are evidence gaps, not assertions that the SDK necessarily fails those checks. Confirm them against the pinned SDK source and a synthetic token issued by the exact Descope MCP Resource configuration.

## Package maturity

PyPI currently lists `descope-mcp` version `0.1.0`, released 2026-01-29, with Development Status `3 - Alpha`. Keep it POC-only pending review of source, release cadence, dependency posture, maintenance and security response. Do not add it to production requirements.

PyPI: https://pypi.org/project/descope-mcp/

## POC acceptance plan

Use a newly created, non-production Descope project and synthetic users only. Do not share project secrets or bearer tokens in chat, GitHub issues, logs, or test snapshots.

1. Configure one Descope MCP Resource with a canonical HTTPS resource URL and an explicit scope set.
2. Obtain one synthetic access token through the documented Authorization Code + PKCE flow; inspect only a locally redacted claim projection.
3. Record the actual `iss`, `aud`, `sub`, client-identifying claim (if present), token-type indicator (if present), `exp`, `nbf`, `iat`, and scope representation. Never commit the token or unredacted claims.
4. Verify the SDK rejects wrong issuer, wrong/missing audience, invalid signature, expired token, and malformed token.
5. Establish whether allowed-client identity and token-type checks are available from stable documented claims or require a separate trusted introspection/authorization mechanism. If they cannot be proven, the adapter must fail closed and Descope cannot satisfy the current contract without a documented design change.
6. Test unknown `kid`, key rotation, stale-key cache behavior, provider outage, and revocation/session invalidation.
7. Feed only a minimal validated projection into EatHub's provider-neutral authenticator. Continue resolving ExternalIdentity and live EatHub membership/RBAC on every tool call.

## Decision

Descope remains the conditional POC lead because the official Python MCP SDK is specifically designed for MCP and documents issuer, audience, signature, expiry and scope validation. It is **not yet approved as a production validator**. A synthetic-token test is the next evidence gate; no live provider adapter should be merged before that gate and the remaining claim-policy gaps are closed.


## Additional Resource and client validation details — 2026-12-07

The current Descope Resource documentation clarifies two important details for the implementation:

- An access token's `aud` may contain multiple audiences. Accept only when the configured canonical EatHub MCP Resource URL is present in the audience claim. Do not compare the entire multi-audience claim to a single string, and do not derive the expected resource from an untrusted `Host` or `X-Forwarded-Host` header.
- Descope documents an optional authorized-client check using the `azp` claim. If EatHub chooses to restrict callers to an allow-list, require `azp` to be present, stable, and a member of the configured allow-list; missing or unknown values must fail closed. Confirm the actual claim shape on a synthetic token from the exact Resource configuration before enabling this policy.

This refines the general token-validation language: issuer must match the configured issuer exactly; the canonical EatHub resource must be included in `aud`; client restriction is an explicit configured policy using a documented and verified claim. OAuth scopes are still separately enforced by EatHub's capability policy and do not replace live EatHub RBAC.

Source: https://docs.descope.com/resources
