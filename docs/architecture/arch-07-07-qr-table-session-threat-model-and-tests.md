# ARCH-07.07 — QR Resolver Threat Model and Acceptance Tests

- Status: Proposed security review artifact
- Scope: stable table QR, per-scan TableSession, one-time channel handoff
- No runtime implementation or production rollout is included

## 1. Assets

- Integrity of restaurant/table association.
- Confidentiality of QR, TableSession and handoff secrets.
- Isolation between businesses and between customers at one physical table.
- Integrity of order-to-table/session attribution.
- Availability of the public resolver and channel handoff.
- Audit evidence for credential rotation, revocation and sensitive operations.

## 2. Actors and trust boundaries

| Actor | Trust level | Allowed |
|---|---|---|
| Anonymous scanner | Unauthenticated | Resolve a valid public table QR and establish its own limited table context |
| Customer in AI/Bot channel | Unverified unless separately linked | Use only the current session's allowed customer capabilities |
| Restaurant member | Authenticated, tenant-scoped | Manage tables/QRs only with explicit table-management permission |
| Channel adapter | Trusted server component after provider verification | Exchange handoff code and construct server-side tenant/session context |
| LLM/model | Untrusted input interpreter | Suggest tool calls; never choose authoritative business/table/session/actor values |
| Platform operator | Separate authority domain | Platform actions only through distinct policy and audit controls |

## 3. Threats and mitigations

| Threat | Attack path | Required mitigation |
|---|---|---|
| Token guessing/enumeration | Repeatedly probe resolver URLs | 256-bit random QR token; generic failures; rate limiting; abuse monitoring |
| QR copying | Photograph/copy a physical QR | Treat QR as public table context, not identity or payment authorization; short-lived independent sessions; sensitive actions require separate policy |
| Token leakage | Proxy, app, analytics, referrer or model logs capture URL | Redact resolver path/query; no third-party analytics on resolver; strict referrer policy; never echo QR token |
| Handoff replay | Reuse a copied handoff code | 128-bit+ random code, five-minute expiry, atomic one-time consume, parent-session validity check |
| Session theft | Obtain a TableSession credential | Keep credential server-side; model-safe output excludes it; fixed expiry; revocation; no bearer token in URLs or conversation history |
| Cross-tenant substitution | Supply another business/table ID in a tool call | Derive tenant/table only from persisted session; reject unknown input fields; same-business constraints and tests |
| Customer-to-customer access | Guest at same table guesses another order/session | Independent session/cart per scan; order ownership/session binding; table ID alone is never an authorization predicate |
| Revocation race | Use QR/session during concurrent rotation or deactivation | Transactional rotation; row locking/conditional updates; every protected request rechecks live status and expiry |
| Session fixation | Attacker supplies chosen session identifier | Server generates all session identifiers and secrets using CSPRNG; never accept client-selected IDs |
| Open redirect/deep-link abuse | Attacker controls destination passed to resolver | Fixed allow-listed channel destinations; never accept arbitrary redirect URL |
| Business deactivation bypass | Existing QR resolves after business is disabled | Check business and table active state on every resolver and protected session request |
| Audit secret exposure | Secrets copied into logs or support tooling | Allow-listed audit fields; structured redaction tests; no raw secret storage |

## 4. Security invariants

1. Possession of a table QR proves only possession of a public table entry point; it does not prove customer identity.
2. Possession of a table session grants no cross-customer order, CRM, wallet or payment access.
3. Every session resolves to exactly one active business and one active table.
4. No LLM/provider/client-supplied tenant or table value can override server-resolved context.
5. A revoked credential cannot mint new sessions; a revoked/expired session cannot invoke table-scoped capabilities.
6. A handoff code can be consumed at most once, including under concurrent requests.
7. Raw QR and session bearer secrets never appear in persistent storage, logs, traces, analytics or model-visible output. The one-time handoff code is presented only by the resolver handoff surface and must be intercepted/exchanged by trusted adapter code before LLM dispatch; it is never included in model prompts, tool outputs or conversation history.
8. Order table/session attribution is immutable once submitted.
9. All failure paths are fail-closed and do not reveal cross-tenant existence information.

## 5. Acceptance test matrix

### QR credential lifecycle
- Valid QR resolves to the expected business/table.
- Malformed, unknown, revoked and inactive-table QR fail with the same public response.
- QR token is random, non-sequential and meets entropy/length policy.
- Database stores only keyed digest and key version; raw token is not recoverable.
- Rotation invalidates old QR immediately and activates only the replacement.
- Concurrent rotations cannot leave two active credentials.
- Deactivating a table/business prevents future session creation.

### TableSession lifecycle
- Each successful scan creates an independent session.
- Session has fixed expiry and is not extended by ordinary activity.
- Expired and revoked sessions fail on the next protected request.
- TableSession cannot be used with another business/table.
- Parent QR revocation/table deactivation invalidates sessions according to the immediate-revocation rule.
- Session secret is not returned to the model or stored in plaintext; the one-time handoff code is intercepted before LLM dispatch.
- Two customers scanning the same QR cannot read or mutate each other's carts/orders.

### Handoff
- Valid code exchanges once and creates trusted adapter context.
- Expired, malformed, revoked-parent and already-consumed codes fail closed.
- Two concurrent exchanges result in exactly one success.
- Code bound to one provider/channel cannot be exchanged by a different provider when channel binding is configured.
- Arbitrary redirect destinations are rejected.
- Fallback code is short-lived, one-time and does not disclose internal IDs; the trusted channel adapter consumes it before forwarding the message to the model.

### Tenant and capability enforcement
- Caller-supplied `business_id`, `table_id`, `table_session_id` and actor fields are rejected/ignored and never override server context.
- Session from Business A cannot access Business B's menu/order/session data.
- Valid session does not grant customer identity or customer account access.
- Existing `TenantMode.TABLE_SESSION` policy is exercised only with server-verified context.
- A table-scoped write without a live session fails before handler execution.

### Privacy, observability and resilience
- Raw secrets are absent from application/proxy logs, traces, audit records and analytics.
- Resolver rate limit is enforced for invalid and valid scans.
- Resolver failures do not reveal whether a credential exists.
- Database failure does not issue a handoff code or partial session.
- Transaction rollback leaves no orphaned active session or usable handoff.
- Resolver and handoff responses include correlation IDs but no internal secrets.

## 6. Required concurrency and failure-injection tests

- Concurrent duplicate resolver request with same idempotency identity.
- Concurrent one-time handoff consume.
- Credential rotation racing with resolver.
- Table deactivation racing with session use.
- Session expiry racing with a protected write.
- Database failure after session creation but before handoff persistence.
- Audit sink failure and rate-limit backend failure must fail closed for protected operations.

## 7. Rollout gates

No production QR should be printed or activated until:
- Table inventory and migration/backfill strategy are reviewed.
- Legacy `Order.table` values are inventoried; no inferred backfill is allowed.
- Resolver, session and handoff tests pass on PostgreSQL 16.
- Secret redaction is verified at app, reverse-proxy and telemetry layers.
- QR rotation/revocation is operable through private API/CLI.
- Channel handoff is proven for each explicitly supported provider.
- Staging threat-model rehearsal and rollback are complete.
- Product owner separately approves production enablement.

## 8. Open items for implementation review

- Confirm proposed 120-minute absolute session TTL and five-minute handoff TTL.
- Confirm final table label uniqueness/renaming behavior.
- Select dedicated secret-management/key-rotation mechanism for HMAC key versions.
- Confirm whether table-management permission code already exists or must be introduced.
- Validate provider deep-link and fallback-code UX in each channel-specific compatibility card.
