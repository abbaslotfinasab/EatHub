# ARCH-07.06 — Identity Linking Threat Model & Test Plan

- Status: Proposed security plan
- Date: 2026-12-06
- Related: ARCH-07.06 External Identity Domain & Contracts, OAuth Provider Decision, ADR-013, ADR-014

## 1. Assets

- EatHub User account and authentication credentials.
- External provider/issuer/subject mappings.
- Business-scoped Customer records and customer order history.
- Restaurant Membership, roles, permissions, and tenant data.
- OAuth authorization codes, access/refresh tokens, PKCE verifier, state/nonce and callback data.
- Identity-link challenge and recovery process.
- Audit events and security metadata.

## 2. Trust boundaries

1. External identity provider to EatHub resource server.
2. AI platform/client to remote MCP server.
3. Channel adapter to shared Capability Dispatcher.
4. Customer identity to business-scoped Customer profile.
5. Anonymous TableSession to authenticated User.
6. Restaurant actor to selected business membership.
7. Platform operator/service identity to tenant-scoped business operations.

Data crossing a boundary is untrusted until validated by the server.

## 3. Threats and required controls

| Threat | Example | Required control |
|---|---|---|
| Account takeover by auto-link | Attacker registers matching phone/email and claims an existing profile | Never auto-link by phone/email/name; proof-of-control challenge |
| Subject collision | Two providers issue same textual subject | Namespace by exact provider + issuer + subject |
| Link replay | Reuse a completed challenge or callback | Hash challenge, short expiry, one-time atomic consume |
| Cross-account linking | Challenge started by User A completed by User B | Bind challenge to initiating user and exact provider/action |
| Tenant confusion | Link from one restaurant exposes another restaurant's customer record | User mapping separate from Customer; tenant-scoped Customer access every request |
| OAuth mix-up | Authorization response from wrong issuer | Exact issuer validation, state/nonce, PKCE S256, redirect allow-list |
| Token substitution | Token intended for another API used at EatHub | Signature, issuer, audience/resource, expiry and scope validation |
| Refresh replay | Old refresh token reused after rotation | Provider reuse detection or server-side token-family revocation |
| Provider/client impersonation | Client ID or model argument treated as user | OAuth client identity separate from end-user principal |
| Table-to-user escalation | QR/table context used to read customer history | TableSession is anonymous context only; explicit account auth and ownership proof |
| Revoked membership | User token remains valid after staff access removed | Live Membership/RBAC lookup for every restaurant capability |
| Secret leakage | Authorization header/token appears in logs | Redaction at gateway, adapter, tracing, error reporting and audit |
| Enumeration | Error reveals subject already linked to another account | Generic public errors; internal classified audit |
| Race condition | Two users link the same provider subject concurrently | Database uniqueness + transaction; one winner only |
| Recovery abuse | Support relinks identity without sufficient proof | Step-up verification, dual control for privileged recovery, immutable audit |

## 4. Required negative and concurrency tests

### Provider token validation
- Wrong signature, unknown key, unsupported algorithm, wrong issuer, wrong audience, expired token, future not-before, missing scope, revoked token.
- Key rotation: new valid key accepted after metadata refresh; unknown/stale key never silently trusted.
- OAuth callback with mismatched state, nonce, issuer, redirect URI, or PKCE verifier is rejected.
- Authorization code is single-use; token endpoint errors do not leak credentials.

### Identity link lifecycle
- Challenge expires and cannot be consumed.
- Challenge is single-use under concurrent completion.
- A challenge created by User A cannot be completed by User B.
- Provider/issuer/subject mismatch is rejected.
- Same external subject cannot be linked to two Users, including concurrent requests.
- Same User may link distinct providers without duplicate mapping.
- Revoked mapping cannot authenticate; relinking requires a fresh challenge.
- Revocation is idempotent and audit is emitted exactly once per effective state transition.
- Public errors do not reveal another account's linked identities.

### Customer and tenant isolation
- Equal phone/email/display name never merges two Users or Customer records.
- TableSession does not authenticate a User or expose customer history.
- Customer A cannot read Customer B's profile/order history across tenants.
- A linked User's Customer record in Business A does not grant access to Business B.
- Inactive User, inactive Membership, revoked ExternalIdentity and disabled capability are denied immediately.
- Restaurant capability is denied after membership revocation even if access token has not expired.

### Secret and audit handling
- Access token, refresh token, authorization code, OTP, link challenge, PKCE verifier, client secret, phone and raw provider subject are absent from logs/traces/error responses.
- Audit contains internal IDs, provider namespace, outcome, actor, correlation and timestamps without secret material.
- Rate limits cover challenge creation, completion, failed proof and recovery attempts.

## 5. Operational controls

- Separate staging and production provider applications, callback URLs, keys, and secrets.
- Store client secrets in a managed secret store; never in source control or ordinary database fields.
- Rotate secrets and signing keys with a documented overlap and rollback window.
- Alert on repeated link failures, subject conflicts, refresh reuse, invalid issuer/audience spikes, and unusual revocation activity.
- Provide an emergency kill switch for external identity authentication without disabling existing EatHub account login.
- Document support and account recovery runbooks before production enablement.

## 6. Acceptance gate

No implementation may be considered production-ready until:

1. All critical negative tests above pass.
2. Database uniqueness and transaction race tests pass on PostgreSQL.
3. Tenant isolation is proven for customer and restaurant actors.
4. Revocation takes effect on the next protected request.
5. Secret redaction is verified in captured logs/traces.
6. Provider outage and rollback rehearsal pass in staging.
7. Security review approves the selected provider and account-linking recovery process.

This plan authorizes no runtime code, database migration, OAuth provider configuration, production secret, callback route, or deployment.
