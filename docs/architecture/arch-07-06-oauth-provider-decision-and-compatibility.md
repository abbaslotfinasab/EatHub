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


## 9. Managed-provider evidence update — WorkOS AuthKit vs Descope

Evidence reviewed: 2026-12-07. This is a technical shortlist only; neither provider is selected, approved for procurement, or authorized for production data.

### WorkOS AuthKit / Connect

Documented capabilities relevant to EatHub:

- AuthKit documents an MCP authorization-server integration with Authorization Code + PKCE S256, authorization-server metadata, CIMD, optional DCR compatibility, resource indicators, audience claims and refresh-token issuance through `offline_access`.
- Standalone Connect is explicitly designed for an application with an existing authentication stack. AuthKit redirects to one configured EatHub Login URI; EatHub authenticates the existing account and calls the completion API with the authenticated user object. This can preserve `accounts.User` without migrating passwords or making WorkOS the source of truth for EatHub membership.
- WorkOS documents token verification using its JWKS, exact issuer and audience. Resource indicators must be configured; otherwise the default environment audience may be used. The MCP server must reject wrong audience values.
- WorkOS warns that revoking an AuthKit login session does not itself revoke Connect authorizations/refresh tokens. EatHub must retain live User/Membership/RBAC checks and implement an explicit disconnect/revocation synchronization policy.
- WorkOS's published DPA currently describes cross-border transfers of EEA/UK/Swiss personal data to the United States under its transfer terms/SCC framework. Do not describe this as EU-only data residency.

Sources:
- https://workos.com/docs/authkit/mcp
- https://workos.com/docs/authkit/connect/standalone
- https://workos.com/legal/data-processing-addendum

### Descope

Documented capabilities relevant to EatHub:

- Descope documents MCP authorization with OAuth 2.1, Authorization Code + PKCE, CIMD and DCR, consent, tool scopes, Protected Resource Metadata and JWT audience validation.
- Bring Your Own Auth is explicitly intended to preserve an existing user system. Its External Authentication flow can hand off to EatHub's existing login/session, verify that session on the EatHub backend, and complete the Descope flow with a stable canonical EatHub user identifier. Descope then issues the MCP OAuth token. No email/phone-based account auto-link is permitted.
- Descope publishes a Python MCP SDK that validates signature, issuer, expiry, audience and scopes. It may be evaluated as an adapter aid, but EatHub's live membership, business selection, role permissions, consent, audit and idempotency remain authoritative.
- Descope offers an EU project region in Frankfurt. Its documentation states that region selection is available on Growth or Enterprise plans; Free Forever users are instructed to contact support for region-specific residency. The selected project region is permanent and user/tenant data cannot be moved between regions.
- A regional endpoint or EU project does not by itself prove every support, telemetry, subprocessor, backup, billing or legal data flow remains in the EU. Obtain the current DPA, subprocessors, retention and transfer documentation before approval.

Sources:
- https://docs.descope.com/mcp
- https://docs.descope.com/mcp/bring-your-own-auth
- https://docs.descope.com/mcp/sdks/python
- https://docs.descope.com/management/project-settings/multi-regional

### Current technical assessment

| Gate | WorkOS AuthKit | Descope |
|---|---|---|
| Existing EatHub login continuity | Pass by documented Standalone Connect pattern | Pass by documented Bring Your Own Auth pattern |
| MCP authorization flow | Documented | Documented |
| PKCE S256 | Documented | Documented |
| CIMD | Documented; enable explicitly | Documented |
| Resource/audience binding | Documented; configure exact resource and reject defaults/mismatches | Documented; validate exact MCP audience |
| Python server-side validation SDK | No dedicated Python MCP SDK established in this review; implement/verify standard JWT validation adapter | Dedicated Python MCP SDK documented; independently review its behavior and pin/test version |
| EU data residency | Published DPA describes US transfers; EU-only residency not established by reviewed evidence | EU Frankfurt project region documented, plan-gated; ancillary data flows still require review |
| Existing session revocation | Connect authorization revocation is separate from AuthKit login-session revocation | Must verify exact external-auth/session/consent revocation semantics in POC |
| Commercial/legal eligibility | Unverified | Unverified |
| Iran-facing availability and lawful use | Unverified; hard gate | Unverified; hard gate |

### Recommendation for the next proof of concept

1. **Run Descope first as the conditional lead candidate**, because it documents both BYOA and an EU Frankfurt project region, plus a Python MCP SDK. This recommendation is conditional on confirming that an EU project is available to EatHub at an acceptable plan/cost and that the operator and target users are legally eligible.
2. Keep WorkOS as the parallel fallback for the same synthetic-account protocol suite. Its Standalone Connect flow is a particularly direct fit for retaining EatHub's existing login, but its currently published DPA describes US transfers; it is not the first choice if EU-only identity data residency is mandatory.
3. Do not create a paid subscription, production tenant, or vendor account on EatHub's behalf. The project owner must review vendor eligibility, contractual terms, plan requirements and payment feasibility before account setup.
4. Before any vendor-specific code is merged, run a synthetic-account POC for ChatGPT and Claude separately: CIMD discovery, PKCE S256, issuer identification, exact resource/audience, consent, refresh rotation/replay, disconnect/revocation, JWKS rotation and negative cross-tenant tests.
5. The token subject may map to the canonical EatHub User through the ExternalIdentity tuple. Business IDs, selected restaurant, role and permission claims must never be treated as authorization; resolve active Membership and current RolePermission from EatHub on every tool call.
6. No vendor custom claims, scopes or tenant selector may bypass the existing ActorContext/TenantContext resolver or CapabilityDispatcher. OAuth scopes and EatHub RBAC permissions remain separate gates.

### Decision status

**No provider selected.** Descope is the conditional POC lead; WorkOS is the fallback comparator. The decision remains blocked on account/plan availability, legal and sanctions eligibility, regional data-flow review, and successful ChatGPT/Claude end-to-end tests. No credentials, account configuration, production data, migrations, public endpoint or deployment are authorized by this evaluation.


### Descope Python SDK validation review — 2026-12-07

The official Descope Python MCP SDK documentation and implementation were reviewed before starting a provider adapter:

- The documented `descope_mcp.validate_token()` delegates to `DescopeClient.validate_session()` and returns the provider's validation result.
- The SDK documentation describes signature verification against the configured project's JWKs, expiration, issuer and optional audience validation. The audience check is skipped when no audience is configured; EatHub must therefore require a non-empty, canonical resource audience at construction and pass it on every validation.
- The SDK's `TokenValidationResult` type documents `sub`, `scope`, `aud`, `iss`, `exp` and `iat`, but does not define a stable client-identity field or an explicit token-type field. The current source delegates to the Descope Python SDK's `validate_session`; the public MCP SDK docs do not establish that it enforces EatHub's complete required `nbf`, `iat`, access-token-type and allowed-client policy.
- Descope's Resource documentation separately describes checking `azp` for allowed clients. EatHub must not assume that claim is present or validated by the SDK: the exact claim shape must be confirmed using the selected MCP Resource's issued synthetic access token and current provider documentation.
- The PyPI page currently identifies `descope-mcp` as an Alpha package and lists release `0.1.0`. Treat it as a POC dependency only until release maturity, maintenance, dependency/security posture and the complete claim-validation contract have been reviewed. Do not add it to production requirements based on the happy-path example.

Sources reviewed:
- https://docs.descope.com/mcp/sdks/python
- https://docs.descope.com/resources
- https://github.com/descope/descope-mcp/blob/main/python/src/descope_mcp/session.py
- https://pypi.org/project/descope-mcp/

**Implementation gate:** a Descope adapter may be prototyped only behind the provider-neutral `OAuthAccessTokenValidator` port, with an explicitly configured issuer, exact non-empty resource audience, and allow-listed client IDs. It must fail closed if the selected token format does not expose a stable client identity or required protocol claims. Add tests for wrong issuer/audience, missing/unknown client, wrong token type, expired/not-yet-valid/future-issued tokens, missing scope, malformed claims, and provider validation failures. The adapter must never infer client identity from untrusted request headers or tool arguments.

**Current result:** Descope remains the conditional POC lead, not a selected provider. The SDK review is insufficient to certify it as production-safe. No dependency, vendor account, credentials, configuration, migration, endpoint or deployment has been added or changed.
