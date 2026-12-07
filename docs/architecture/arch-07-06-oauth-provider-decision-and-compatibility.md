# ARCH-07.06 — OAuth Provider Decision & Compatibility

- Status: Investigation plan; no provider selected
- Date: 2026-12-06
- Related: ADR-ARCH-06B, ADR-008, ARCH-07.09 Remote MCP Server

## 1. Decision summary

Do **not** build a custom OAuth authorization server as the default next step.

Evaluate a managed OAuth/OIDC authorization server with federation to the existing EatHub account system (hybrid model) first. This is a preferred investigation path, not a vendor selection or procurement approval.

The existing SimpleJWT access/refresh implementation is not by itself a complete OAuth 2.1 authorization server for remote MCP clients. Adding an OAuth-shaped endpoint around the existing JWT pair would be insufficient.

## 2. Keep three roles separate

- **OAuth client:** ChatGPT, Claude integration, or another client application. Its client identity does not identify the human EatHub user.
- **Authorization server / identity provider:** authenticates the human, obtains consent, issues tokens, publishes discovery/JWKS metadata, and manages refresh/revocation.
- **EatHub resource server:** validates tokens and then independently evaluates current EatHub user, tenant membership, ownership, capability scope, risk, consent, and confirmation.

An OAuth access token is not a substitute for live domain authorization.

## 3. Required resource-server validation

For every protected MCP/API request, validate:

- Signature against trusted issuer keys and supported algorithms; reject algorithm confusion and unsigned tokens.
- Exact issuer match against an allow-list.
- Audience/resource is exactly the intended EatHub resource; reject tokens for other APIs.
- Expiry and not-before with bounded clock skew.
- Required OAuth scopes and token type.
- Subject maps to one active ExternalIdentity and active EatHub User.
- Current User active state, current Membership status, business scope, and capability permission.
- Revocation/session state where supported by the selected provider.
- Correlation ID and security audit metadata.

Never accept a token because it merely decodes, because its email matches a User, or because a provider claims a display name/phone.

## 4. OAuth/OIDC compatibility gates

Before provider selection, demonstrate the exact required flows against the target platform/client surfaces:

- Authorization Code + PKCE using S256 for public clients.
- Correct authorization-server and protected-resource metadata discovery.
- Resource indicator propagation and audience binding where required by the target MCP platform.
- Exact issuer identification and mix-up defenses for authorization responses.
- Client registration mode supported by the target (pre-registered client, CIMD, or DCR); no assumption that all clients use the same registration model.
- Correct token endpoint authentication methods advertised and implemented.
- JWKS publication and key rotation.
- Short-lived access tokens, refresh rotation, revocation, logout, and recovery.
- Consent and scopes are clear and independently enforced by EatHub.
- Callback URLs are HTTPS, exact allow-listed, state/nonce validated, and protected against open redirect.
- Provider outage does not block ordinary EatHub login or restaurant operations.

ChatGPT and Claude integration surfaces are not assumed to have identical OAuth ownership or refresh behavior. Validate the exact product surface and version used for release.

## 5. Provider bake-off scorecard

The bake-off must compare at least one managed provider against the existing-account federation requirements. Score evidence, not marketing claims.

| Area | Pass condition |
|---|---|
| Existing account federation | Stable subject mapping without email/phone auto-link |
| OAuth 2.1 | PKCE S256 and correct public-client behavior |
| MCP compatibility | Metadata, resource/audience and registration requirements pass |
| Refresh lifecycle | Rotation, replay detection, revocation and logout tested |
| Key lifecycle | JWKS rotation without accepting stale/unknown keys |
| Account linking | Explicit proof-of-control and recovery supported |
| Security | Issuer/audience/scope/expiry/revocation/cross-tenant negative tests pass |
| Availability | Provider outage does not disable existing EatHub account login |
| Operations | Secret handling, audit, incident response, key rotation and support are documented |
| Data governance | DPA, subprocessors, residency, retention and deletion reviewed |
| Cost | Predictable cost at expected MAU and token volume |

Do not choose a vendor until the evidence, data-processing terms, regional availability, operational owner, and rollback plan are documented.

## 6. Custom authorization server: exceptional path only

A custom server may be reconsidered only if the managed-provider bake-off proves a blocking incompatibility or unacceptable legal/operational constraint.

It would require a dedicated security design and ownership for:

- OAuth 2.1 / OIDC protocol correctness.
- PKCE, client registration, redirect URI validation, state/nonce and issuer mix-up defense.
- Protected Resource Metadata, authorization-server metadata, JWKS and signing-key rotation.
- Resource indicators and audience enforcement.
- Consent records, scopes, token lifetime, refresh-token rotation and reuse detection.
- Revocation, logout, account recovery, abuse detection, rate limits and incident response.
- Security testing, protocol conformance and ongoing patch/operations ownership.

Existing SimpleJWT should remain isolated from MCP OAuth until a reviewed migration/federation design proves compatibility.

## 7. Rollout boundary

- First implement identity-domain mapping and linking contracts behind disabled capabilities.
- Validate provider compatibility in a non-production staging tenant with synthetic accounts.
- Do not send customer PII or production credentials to a provider during the spike.
- Do not expose write capabilities until actor mapping, tenant checks, revocation, audit, and explicit confirmation are proven.
- Keep existing web/mobile authentication available if the external provider is unavailable.
- Any selected provider, account federation, OAuth configuration, secret, callback endpoint, migration, or deployment requires a separate explicit approval.

## 8. Sources and freshness

The parent ADR-ARCH-06B contains the source links reviewed for ChatGPT MCP authentication and Anthropic MCP Connector compatibility. Those platform requirements can change; revalidate them against the exact release surface immediately before implementation. This document does not claim that every ChatGPT, Claude, Gemini, Telegram, or WhatsApp product surface supports the same flow.
