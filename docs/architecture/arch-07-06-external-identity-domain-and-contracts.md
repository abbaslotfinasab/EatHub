# ARCH-07.06 — External Identity Domain & Contracts

- Status: Proposed design; no runtime behavior or schema change authorized
- Date: 2026-12-06
- Baseline: `develop` after PR #362, merge commit `573311fd18c9c25aa8c4717c3c25a199100c4344`
- Related: ADR-008, ADR-014, ADR-ARCH-06B, ARCH-07.04 Capability Registry

## 1. Purpose

Define a safe, provider-neutral mapping from an external identity to an existing EatHub principal, without making a channel, phone number, display name, table QR, or OAuth client identity equivalent to a customer or restaurant actor.

This is a design contract only. Existing SimpleJWT login, account registration, Customer records, and Membership/RBAC behavior remain unchanged.

## 2. As-Is evidence

The current `develop` branch contains:

- `accounts.User`: canonical authenticated account, email, optional unique phone number, password, active flag.
- `accounts.Membership`: user-to-business relationship with role and active state; unique per user/business.
- `accounts.Role` and `Permission`: existing restaurant RBAC.
- `customer.Customer`: business-scoped CRM record; nullable `user` FK permits linking to an existing account.
- Existing login/register issue SimpleJWT access/refresh tokens. The existing refresh endpoint is SimpleJWT's TokenRefreshView.
- Existing tenant resolution validates active Membership for the requested business. `X-Business-Id` selects context; it is not authorization.
- No ExternalIdentity/provider-subject mapping, verified account-link challenge, provider token revocation model, or cross-channel linking workflow was found in the audited runtime.

The ADRs currently describe these boundaries as proposals, not implemented behavior.

## 3. Identity classes that must remain distinct

1. **EatHub principal** — internal `User` account for authenticated human access.
2. **Restaurant membership** — the authority to act for one business, resolved from current Membership + RBAC on each operation.
3. **Business customer profile** — business-scoped `Customer` record. It may optionally reference a User; it is not itself proof of account ownership.
4. **External end-user identity** — a stable subject issued by a channel/identity provider, after validating the provider's trust and subject semantics.
5. **OAuth client identity** — identifies a client application (e.g. ChatGPT integration), not the human end user.
6. **TableSession** — temporary restaurant/table context. It is not a user identity or authorization to access CRM/account data.
7. **Service identity** — non-human, narrowly scoped workload identity. It is not a human account or platform superuser.

No automatic conversion or merging is allowed between these classes.

## 4. Canonical mapping proposal

For the first implementation, ExternalIdentity should map to an existing `accounts.User` principal. Business-specific `Customer` records may then link to that User through the existing nullable `Customer.user` relationship, subject to explicit proof and tenant-scoped uniqueness rules.

Logical record:

| Field | Requirement |
|---|---|
| id | Opaque internal identifier |
| provider | Normalized provider namespace, e.g. `telegram`, `whatsapp`, or managed IdP name |
| issuer | Exact trusted issuer for OIDC/OAuth identity tokens; required where the provider defines one |
| subject | Exact stable provider subject; never display name or phone |
| user_id | FK to the canonical EatHub User |
| status | pending / verified / revoked |
| verified_at | Timestamp of proof-of-control completion |
| linked_at | Timestamp of successful link |
| revoked_at | Nullable revocation timestamp |
| created_at / updated_at | Audit timestamps |
| metadata | Minimal allow-listed non-secret provider metadata only |

Required uniqueness and integrity:

- Unique active identity on normalized `(provider, issuer, subject)`; do not lowercase or otherwise mutate opaque subject identifiers.
- Index `user_id` for account identity listing and revocation.
- A provider subject can map to at most one EatHub User.
- A single EatHub User may own multiple verified identities from different providers.
- Revoked identities remain as tombstones for audit and replay prevention; re-linking requires a fresh proof and explicit policy.
- Never store access tokens, refresh tokens, client secrets, OTP codes, raw authorization codes, or private keys in this mapping.
- No provider-controlled value can set `user_id`, tenant, role, permissions, or actor type.

The final physical model, constraints, encrypted metadata policy, and migration are a separate implementation gate. Do not add a generic polymorphic principal FK. If service identities need persistence, design a separate service-principal table and relation rather than overloading this user mapping.

## 5. Linking contract

A linking operation must be server-owned and use a one-time challenge:

- `identity_link.start`: authenticated EatHub User requests linking a provider identity; server creates a random challenge bound to user, provider, intended action, expiry, and request context.
- `identity_link.complete`: provider callback or channel proof is validated server-side; challenge is consumed atomically; identity uniqueness is enforced in the same transaction.
- `identity_link.list`: return only the authenticated user's linked provider labels and safe status/timestamps; never return secrets or raw tokens.
- `identity_link.revoke`: authenticated user revokes one of their own mappings; re-check ownership and consume the operation idempotently.

Challenge requirements:

- At least 128 bits of cryptographic randomness.
- Store only a one-way hash of the challenge/token.
- Short expiry (design target: 10 minutes; final value configurable and reviewed).
- Single use, atomic consume, bounded attempts, rate limited.
- Bound to the initiating User, provider, exact intended action, and (where relevant) tenant/session context.
- Reject replay, expired challenges, mismatched provider/subject, already-linked subjects, and attempts by a different user.
- Do not expose whether a subject belongs to another account in public errors.
- Require explicit user confirmation before commit.
- Account recovery and high-risk relinking require stronger proof than a phone number typed into a chat.

No linking based only on equal phone number, email, display name, username, QR/table ID, or model-supplied values.

## 6. Customer and cross-channel semantics

- A guest may place an order under a TableSession without having a User account.
- Required checkout name and phone are contact snapshots, not account credentials.
- A phone number entered during checkout is unverified until a separate verification step succeeds.
- Do not create or merge a User automatically from a guest order.
- If the customer later signs in and proves ownership, an explicit workflow may link that User to the relevant business-scoped Customer record.
- A User may have distinct Customer records for multiple businesses; linking must never expose one business's CRM data to another.
- A shared phone number, family device, or group table must not merge people automatically.
- Customer order history is visible only after a policy-approved ownership proof; knowing an order number or table QR is not sufficient.

## 7. Actor and tenant resolution

ExternalIdentity resolution produces an authenticated EatHub User principal only after provider signature/issuer/audience/time/nonce validation (where applicable) and active mapping lookup.

Then:

- Customer actions require the customer policy and relevant ownership evidence.
- Restaurant actions additionally resolve an active Membership for the selected business and check the capability permission on every call.
- TableSession may establish a table-scoped anonymous actor, but never silently upgrades it to a User.
- Platform operators use a separate principal and scopes; no restaurant owner or provider user is implicitly a platform operator.
- Service identities use a separate workload authentication path and least-privilege scopes.
- Provider/client IDs and model arguments are never accepted as actor or tenant context.

## 8. Capability boundary

Candidate capability contracts (all proposed):

- `identity.link.start` — authenticated user, write, high risk, explicit user confirmation.
- `identity.link.complete` — server/provider callback only; not callable with arbitrary model-supplied subject proof.
- `identity.link.list` — authenticated user, read own mappings only.
- `identity.link.revoke` — authenticated user, write, high risk, explicit confirmation.
- `identity.resolve` — internal adapter/application operation; not a public model tool.

All calls use the shared Capability Dispatcher and Actor/Tenant/Policy context. No channel adapter gets direct ORM access or an independent linking rule.

## 9. Data protection and audit

- Store only stable provider identifiers required for mapping.
- Encrypt any provider metadata that could identify a person and is genuinely needed; prefer not storing it.
- Never log raw subject values, phone numbers, access/refresh tokens, codes, challenge values, or authorization headers.
- Audit link start, successful link, failed proof (classified), revoke, conflict, and administrative recovery with actor, provider, internal identity ID, correlation ID, timestamp, and outcome.
- Audit records must not include raw secrets or full external subject values.
- Retention, deletion, and data-subject request behavior must align with ADR-013; revocation tombstones may be retained only under a documented lawful retention basis.

## 10. Explicit non-goals

- No custom OAuth authorization server.
- No selected managed identity vendor.
- No changes to SimpleJWT login/refresh or current user registration.
- No customer auto-merge, phone-based login, OTP vendor selection, or automatic account creation.
- No service-account runtime implementation.
- No database migration, endpoint exposure, provider credentials, production rollout, or frontend.
