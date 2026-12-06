# ARCH-07.08 — Order Flow Threat Model & Acceptance Test Plan

**Status:** Proposed design and test plan; no runtime tests or implementation added  
**Assets:** Draft, quote, consent evidence, TableSession, customer contact snapshot, Order, idempotency record and order-submitted event

## 1. Security objectives

- Only a valid server-resolved TableSession can create or mutate a customer draft.
- Draft, quote, consent and resulting order remain bound to the same business and table session.
- Quote is immutable, time-bounded and server-priced.
- Customer confirms the exact amount and line summary that is submitted.
- One quote creates at most one order, regardless of retries, channel changes or concurrent requests.
- Contact data is captured for the order without silently creating/linking an account.
- Customer responses do not disclose another customer's order or private contact information.
- Payment status is separate from order status and starts as UNPAID.
- Provider/model input cannot override tenant, price, availability, permissions, consent or order state.

## 2. Threat actors and trust assumptions

Threat actors: malicious/confused customer; customer at another table/restaurant; holder of copied QR or leaked handoff code; compromised adapter; prompt-injected model or malicious tool output; retrying provider/webhook; concurrent submitters; restaurant staff with insufficient/revoked permissions.

Trusted components: server-side TableSession resolver/store; Dispatcher context from trusted authentication/session state; PostgreSQL constraints/transactions; server-side menu/pricing/application services; adapter's verifiable explicit-confirmation signal when supported.

Do not trust: model arguments, natural-language claims, displayed name, phone number alone, table number, business ID, order ID, provider user ID without verified mapping, client prices, client timestamps, or arbitrary confirmed=true.

## 3. Threat scenarios and controls

| Threat | Attack / failure | Required control |
|---|---|---|
| Cross-tenant substitution | Caller changes business/table/session | Ignore/reject client authority fields; resolve from persisted session; tenant-scoped queries |
| Cross-table replay | Consent from table A replayed at table B | Bind consent digest to TableSession and business |
| Quote tampering | Caller changes price, quantity, discount or total | Immutable quote; load persisted snapshot; digest/version validation |
| Stale price | Menu price changes after quote | Explicit quote policy; reject stale quote and require new consent; never silently reprice |
| Availability race | Item becomes unavailable during quote/submit | Validate at quote and final constraints at submit; define reservation semantics |
| Duplicate provider retry | Same submit arrives repeatedly | DB idempotency record; same fingerprint returns original result |
| Cross-channel replay | Same quote submitted with a new key elsewhere | Unique quote consumption and session-bound consent |
| Concurrent submit | Two requests race for same quote | Transaction, row lock/serialization, unique quote-to-order constraint |
| Key collision | Same key reused for changed payload | Canonical fingerprint; conflict without side effect |
| Consent laundering | Model infers yes from vague language or earlier consent | Trusted explicit confirmation event bound to exact displayed quote digest |
| Prompt injection | Menu/note text instructs model to bypass controls | Treat text as untrusted; deterministic policy/dispatcher validation |
| Customer impersonation | Caller supplies another customer ID or phone | No arbitrary customer ID; snapshot submitted contact; linking requires proof of control |
| Session theft | Bearer secret leaks into prompt/history | Intercept before model dispatch; no secret in tools/history/logs |
| Draft takeover | Guessable draft reference used by another session | Opaque reference plus mandatory server-side session ownership check |
| Cancellation race | Cancel and accept/submit happen concurrently | Explicit transition policy and serialized transaction |
| Event loss | Order commits but notification fails | Transactional outbox intent; retry after commit (ARCH-07.16) |
| PII leakage | Phone appears in logs or another customer's response | Data minimization, redaction, allow-listed DTOs and retention controls |

## 4. Mandatory negative and concurrency tests

### 4.1 Context and tenant isolation

1. Missing, expired or revoked TableSession cannot create/update draft, quote or submit.
2. Draft from business A is inaccessible from business B.
3. Quote from table/session A cannot be read or submitted from table/session B.
4. Model-supplied business_id, table_id, table_session_id, actor, role, customer ID or payment status cannot override trusted context.
5. Customer order status access is limited to submitting session/authorized linked identity or separately authorized restaurant actor.

### 4.2 Draft and quote integrity

6. Unknown fields including price, subtotal, tax, discount, total and currency are rejected.
7. Quantity zero, negative, non-integer, over-limit and malformed line inputs are rejected.
8. Cross-business, inactive, unpublished or unavailable menu item cannot be quoted.
9. Draft revision mismatch returns conflict and does not overwrite newer draft.
10. Stored quote line names, quantities, prices, totals, tax, discount and currency cannot be mutated.
11. Changing draft after quote supersedes old quote or creates new revision; old quote cannot silently track new draft.
12. Expired and superseded quotes cannot be submitted.
13. Changed menu price or invalidated availability follows explicit quote policy and requires new quote/consent.
14. Decimal rounding and tax/discount allocation match documented currency policy exactly; float arithmetic is not used.

### 4.3 Consent

15. Submit without consent returns CONSENT_REQUIRED.
16. Consent for another quote ID/version/digest/business/TableSession is rejected.
17. Consent for a summary not displayed by trusted adapter is rejected.
18. Vague language, previous turn, silence, model paraphrase or fabricated boolean is not consent.
19. Quote changes after consent require fresh explicit consent.
20. Channel unable to attest explicit confirmation cannot invoke submit.

### 4.4 Idempotency and concurrency

21. Same key + same canonical fingerprint returns one original order.
22. Same key + changed quote/customer snapshot/note returns IDEMPOTENCY_CONFLICT.
23. Concurrent same-key submissions commit one order and return same result.
24. Concurrent different-key submissions against one quote still create at most one order.
25. Cross-channel retry with same quote cannot create another order.
26. Database uniqueness conflict resolves to existing order only after verifying business, quote and fingerprint.
27. Failed transaction leaves no partial order, consumed quote, successful idempotency result or published event.
28. Retry after transient rollback is safe with same idempotency key.
29. Idempotency records remain effective after order archival according to retention policy.

### 4.5 Customer data and lifecycle

30. Missing first name, last name or phone is rejected.
31. Customer contact snapshot is immutable and unchanged if CRM profile changes.
32. Phone entry does not automatically authenticate/link/create User account.
33. New customer order starts payment status UNPAID, regardless of legacy Order default.
34. Submit response says submitted/awaiting restaurant confirmation until acceptance is persisted.
35. Customer cannot set payment PAID or change restaurant order status through submit.
36. Cancellation outside configured policy is rejected; cancellation racing with acceptance/submission yields one serialized result.
37. Customer-safe order response excludes staff notes, internal payment audit, unrelated customer information and cross-tenant identifiers.

### 4.6 Event and observability

38. Order and outbox event intent commit or roll back together.
39. Outbox retry does not create duplicate downstream notifications.
40. Correlation ID is present across adapter, dispatcher, Application and repository.
41. Logs do not contain raw QR/session secrets, consent bearer tokens, full phone numbers or full customer contact payloads.
42. Security denials and idempotency conflicts are auditable without leaking secrets.

## 5. Failure and recovery semantics

- Quote expired: return QUOTE_EXPIRED; create new quote and ask customer to confirm the new summary.
- Quote invalidated by price/availability: return stable requote-required error; show updated summary; obtain new consent.
- Submission outcome unknown to provider: retry with same idempotency key; do not generate a new key until original attempt is resolved.
- Submission in progress: return deterministic in-progress response or safe retry-after guidance; never run a second commit.
- Consent mismatch: stop; do not reinterpret or repair consent from natural language.
- Outbox delivery unavailable: keep committed event intent and retry asynchronously. Notification failure does not roll back committed order.
- Cancellation conflict: read authoritative persisted status and return current state; do not force transition.

## 6. Observability and audit fields

Record correlation/event ID, capability ID/version, business ID and TableSession ID (internal audit only), draft/quote/order references, actor type and trusted actor/session reference, adapter/provider identifier, idempotency operation/key digest (never raw secrets), quote version/digest, consent evidence reference/result, outcome/error code and timestamps.

Do not log raw QR tokens, handoff codes, session bearer credentials, full phone numbers, payment credentials or full free-text notes. Define audit retention and PII access policy before implementation.

## 7. Rollout and rollback gates

1. Inventory all existing order-create routes and callers; identify legacy clients that bypass quote/consent.
2. Define backward-compatibility policy. Do not silently route old clients through fabricated quote or consent.
3. Add schema in an additive migration; deploy code able to read old and new rows before enabling new path.
4. Run PostgreSQL race tests and migration rehearsal on production-like staging with PII protected.
5. Shadow-compare server-calculated quote totals against existing order calculations without committing duplicate orders.
6. Enable capability only for an allow-listed staging tenant/channel first.
7. Verify idempotency, consent, tenant isolation, order state, unpaid status and outbox behavior.
8. Define rollback that disables new capability exposure without deleting quote/order/audit records or freeing idempotency keys.
9. Production activation and legacy endpoint restriction require separate explicit authorization.

No runtime behavior, schema, production data or deployment is changed by this test plan.
