# ARCH-07.03 — Order & In-Person Payment Capability Design

**Status:** Proposed design; implementation not authorized by this document  
**Branch:** `docs/arch-07-03-order-payment-capabilities`  
**Baseline inspected:** `develop` at `3ab59542d49e16e40a97f61cb007e406b6e08580`  
**Related architecture:** ARCH-07.02 / PR #358 (approved and merged)

## 1. Purpose and non-goals

Define reusable Application Core capabilities for QR customer ordering and recording payment received directly by a restaurant. The existing Django modular monolith and PostgreSQL remain the system of record.

V1 payment is **pay-at-restaurant**. EatHub does not collect, hold, route, or settle customer funds. Online gateways, payment-provider credentials, payment webhooks, split payments, refunds initiated by customer channels, delivery, frontend replacement, microservices extraction, and production rollout are out of scope.

This is a design deliverable only. It does not authorize schema migrations, endpoint exposure, deployment, or changes to existing production behavior.

## 2. Verified current-state findings

Inspected files on the baseline branch:

- `backend/products/models.py`: `Order` already has order status, payment status, payment method, total, customer FK, table integer, and a tenant-scoped unique idempotency key. `UNPAID` is already a supported `PaymentStatus`; the model default is `PENDING`.
- `OrderPaymentEvent` and `OrderStatusHistory` are append-only audit records. Payment events retain status/method/total before and after, metadata, optional actor, and timestamp.
- `backend/products/presentation/order_status_update_views.py`: changing payment status/method requires a role in OWNER/MANAGER/ACCOUNTANT and `PAYMENTS_MANAGE`. This is not a customer endpoint. However, the generic status-update contract accepts `payment_status` and `payment_method`; do not expose this mutation surface to customer-facing channel tools.
- `backend/products/services/order_service.py`: `pay_order` is specifically for `CUSTOMER_ACCOUNT` and reconciles customer wallet transactions. It is not a valid implementation for cash/card collected by the restaurant.
- `backend/products/serializers/order_serializer.py`: current create serializer accepts optional internal `customer_id`; current status serializer accepts payment status and method.
- `backend/products/presentation/order_create_views.py`: current create endpoint requires an authenticated actor and `ORDERS_CREATE`; it is not the public QR customer checkout capability.
- `backend/products/infrastructure/django/create_order_repository.py`: order creation is transactional, checks menu item ownership/availability, locks menu items, and supports payload-fingerprint idempotency. It does not explicitly set payment status, so the model default currently applies.
- `backend/customer/models.py`: current Customer stores `name` and `phone`; there are no separate first/last-name fields on this model.

These findings are based on the inspected `develop` files and must be revalidated against the merge base before implementation.

## 3. Product invariants

1. QR resolves server-side to an active restaurant and table/session context. A QR token is context, never proof of customer identity or authorization.
2. Customer checkout collects first name, last name, and phone number and stores a snapshot with the order. The order remains historically intelligible if a Customer profile later changes.
3. Entering a phone number is not proof of phone ownership. Do not silently treat it as verified; OTP/verification policy remains a separate decision.
4. New QR orders start with `payment_status=UNPAID`. Existing/legacy orders must not be mass-rewritten as part of this feature.
5. Order lifecycle and payment lifecycle are independent. An unpaid order may be accepted/prepared/completed according to restaurant policy; completion must not imply payment.
6. Payment received in person belongs to the restaurant. Only an authenticated, tenant-authorized restaurant actor or a separately trusted POS service identity can record it.
7. Customer-facing AI tools cannot set `PAID`, choose a payment actor, forge a receipt, or invoke a wallet settlement.
8. Channel adapters (ChatGPT/MCP, Telegram, WhatsApp, Claude, Gemini) call the same application capabilities. No adapter owns business rules or writes ORM models directly.
9. Every mutation is tenant-scoped, idempotent where retryable, and auditable.

## 4. Capability A — CreateCustomerOrder

### Intent

Create a customer order from a valid QR table session without granting the customer staff permissions or requiring an existing internal Customer ID.

### Proposed application input

```text
CreateCustomerOrderInput
- table_session_token: opaque string (never a raw business_id/table_id supplied by model)
- idempotency_key: UUID
- customer:
    first_name: string
    last_name: string
    phone: string
- items: non-empty list of { menu_item_id, quantity >= 1, notes? }
- customer_notes?: string
- quote_id: opaque server-issued identifier
- quote_version/hash: server-bound value
- explicit_consent: true
```

The exact quote/consent lifecycle must conform to ADR-009: the server resolves the QR session, menu, availability, prices, taxes/fees and total; issues an immutable quote; then accepts a submit only when the submitted quote identifier/version and explicit consent match. Never trust model-supplied prices, totals, restaurant IDs, table IDs, discounts, tax values, or availability.

### Validation and execution

1. Resolve opaque table session server-side; reject revoked, expired, inactive, or mismatched sessions.
2. Derive business and table context only from that resolution.
3. Normalize and validate phone syntax; do not claim ownership verification.
4. Validate first/last name and enforce length limits; redact PII from routine logs.
5. Resolve menu items under the session business; validate active menu, availability, quantities, and server-side prices.
6. Validate immutable quote and explicit consent; reject changed/stale quote.
7. Execute transactionally and reuse existing order item snapshots, tenant-scoped menu validation, row locking, and idempotency fingerprint pattern where appropriate.
8. Create the order with `payment_status=UNPAID` explicitly. Do not rely on the current model default (`PENDING`).
9. Store customer first/last/phone snapshot on the order. Customer profile linking/creation is optional and must not be required for checkout; if a profile is linked, enforce business ownership.
10. Return order reference, restaurant/table context safe for the customer, current order status, itemized total, amount due and currency, and plain-language instruction that payment is made directly to the restaurant. Submission must not be described as restaurant acceptance unless the restaurant's configured acceptance transition has actually occurred; otherwise return an explicit SUBMITTED/AWAITING_RESTAURANT_CONFIRMATION presentation state without inventing a new persisted order status.

### Idempotency

- Scope idempotency key by resolved business with a database-enforced unique constraint; bind the canonical fingerprint to the order/command. Keys are never reusable for a different operation. Retain key/fingerprint records for at least the full lifetime of the order and its financial/audit records; archival must not free a key for reuse. Any shorter retention requires an explicit replay-risk assessment.
- Persist a canonical payload fingerprint including quote identity/version and normalized items/customer fields.
- Same key + same fingerprint returns the original order result.
- Same key + different fingerprint returns a conflict; never create a second order.
- A replay must not bypass quote expiry/revocation or consent checks unless the request is recognized as the exact already-committed submission.

### Customer data boundary

- Recommended V1 representation: immutable order-level snapshot fields (`customer_first_name`, `customer_last_name`, `customer_phone`) are the authoritative source for the historical order receipt and customer-safe order reads. A mutable `Customer` profile may be linked separately, but must never overwrite or replace the order snapshot.
- Do not use phone as an authorization credential.
- Avoid exposing full phone numbers to unrelated restaurant staff or other customers; apply role-based masking in read capabilities.
- Retention, deletion/anonymization, data residency, and OTP trigger/provider require a separate policy decision before production.

## 5. Capability B — RecordInPersonPayment

### Intent

Record that the restaurant has received payment directly from the customer. This capability records an event; it does not move money or call a payment gateway.

### Proposed application input

```text
RecordInPersonPaymentInput
- business_id: derived from authenticated actor/service identity
- order_id: integer
- idempotency_key: UUID
- method: CASH | CARD
- amount_minor: integer amount in the order currency's minor unit; never use binary floating-point values (V1 full settlement only)
- currency: must equal the immutable currency recorded on the order; never accept caller-selected conversion or currency
- reference?: restaurant/POS receipt reference
- received_at?: server-controlled timestamp; clients cannot backdate without privileged correction flow
- source: STAFF | TRUSTED_POS
```

The caller must not provide a free-form actor identity, tenant, or currency. Actor and business are resolved by authentication and tenant policy; currency is read from the order. V1 supports cash and card recorded at the restaurant; no online payment provider method is introduced. Partial/split payments are excluded until explicitly designed. Monetary values use integer minor units at API boundaries and exact Decimal/integer arithmetic internally; comparisons must never use binary floats.

### Authorization

- Staff path: active membership in the order's business, role policy plus `PAYMENTS_MANAGE`; retain current OWNER/MANAGER/ACCOUNTANT restriction unless a separately reviewed role policy changes it.
- POS path: separate machine identity with explicit business binding, credential rotation/revocation, narrow capability scope, replay protection, and audit attribution. Do not accept a generic API key or POS-supplied business ID as authorization.
- Customer identity, channel identity, QR token, natural-language claim, or model output is never sufficient authorization.
- Tenant mismatch returns a non-enumerating not-found/forbidden response consistent with existing API policy.

### Transactional behavior

1. Resolve actor and business from trusted auth context.
2. Load order using `select_for_update()` scoped by both business and order ID.
3. Reject cancelled/failed/refunded orders and invalid payment states according to explicit transition policy.
4. Require currency to equal the order currency and amount_minor to equal the server-calculated outstanding amount in that currency. Use integer minor units or exact Decimal arithmetic; reject currency mismatch, partial payment, and overpayment.
5. Restrict method to `CASH` or `CARD`; reject `CUSTOMER_ACCOUNT` here.
6. Claim idempotency key under a unique business-scoped constraint and bind it to a canonical request fingerprint.
7. Atomically update payment state to `PAID` and append an immutable `OrderPaymentEvent` with before/after status, method, amount_minor, currency, reference, source, resolved actor and idempotency correlation.
8. Ensure event and state update commit or roll back together.
9. Return the resulting payment state and receipt/audit reference. Do not report payment success until the transaction commits.

Same key + same fingerprint returns the original result. Same key + different fingerprint is a conflict. Different keys attempting to settle an already-paid order must not create duplicate settlement events; return a stable already-paid result or conflict according to the final API contract.

### Separation from wallet and legacy mutation

- Do not call `OrderService.pay_order`: it is explicitly coupled to `CUSTOMER_ACCOUNT` and wallet reconciliation.
- Do not reuse the customer-facing order submit command to mark payment.
- Do not expose generic `UpdateOrderStatus(payment_status=paid)` to AI customer tools.
- Preserve the existing generic staff endpoint for backward compatibility only after reviewing whether its direct `PAID` transition can bypass the dedicated receipt event/validation. The implementation plan must either route eligible in-person transitions through the new capability or reject those transitions from the generic endpoint. No silent bypass.
- Existing wallet settlement and refund paths remain separate and must retain their current semantics.

## 6. State model

### Order status

Keep existing order lifecycle states and transition policy. Payment state must not drive order status automatically.

### Payment status

| State | Meaning | V1 QR order |
|---|---|---|
| `UNPAID` | Amount is due to restaurant | Initial state |
| `PAID` | Authorized restaurant actor recorded full in-person receipt | Settled |
| `PENDING` | Legacy/default or unresolved historical state | Do not use for new QR orders |
| `FAILED` | Historical/other payment attempt failure | Not used for in-person cash/card |
| `REFUNDED` | Existing refund lifecycle | Separate audited operation |

The model currently defaults to `PENDING`; new QR order creation must set `UNPAID` explicitly. Do not change the global model default until legacy data and every existing order-creation path have been inventoried.

## 7. Suggested API/tool contracts (names are illustrative)

These are capability contracts, not authorization to create public routes:

- `resolve_qr_context(token)` — safe restaurant/table context and session validity.
- `get_customer_menu(table_session)` — active menu, availability and server-calculated prices.
- `create_order_quote(table_session, items)` — immutable quote.
- `submit_customer_order(quote_id, consent, customer_snapshot, idempotency_key)` — returns order receipt; creates `UNPAID`.
- `record_in_person_payment(order_id, method, amount, reference, idempotency_key)` — private operator/POS capability only.
- `get_order_status(order_reference, scoped_context)` — expose only customer-safe order status and amount due; never expose staff-only payment controls.

All channel adapters translate provider payloads to these contracts and map application errors to channel-safe responses. They do not call Django models or generic mutation endpoints.

## 8. Proposed domain data changes (not implemented)

Potential additive fields/tables to assess during implementation:

- Order customer snapshot: `customer_first_name`, `customer_last_name`, `customer_phone` (or a dedicated immutable order-customer snapshot value object/table).
- Payment receipt/idempotency record with unique `(business, idempotency_key)`, canonical fingerprint, order snapshot, method, amount, reference, actor/service identity, source and timestamp.
- Extend payment audit metadata with stable receipt ID and correlation ID; avoid duplicating sensitive customer PII in payment events.
- If existing `OrderPaymentEvent` metadata can safely hold the required non-PII receipt metadata, prefer reuse over a redundant event table. A dedicated receipt entity is justified only if it supplies stronger uniqueness, queryability, or POS reconciliation.

Decision gate: inspect current migrations, database constraints, event-writing call sites, and legacy rows before choosing fields/table. Any schema change needs a separate reviewed migration plan and approval.

## 9. Required test matrix

### CreateCustomerOrder
- Valid active QR session creates order for resolved business/table.
- Invalid, expired, revoked, or cross-business session is rejected.
- Client cannot override business/table, menu price, tax, discount, or total.
- Customer first/last/phone are stored as order snapshot.
- Existing Customer profile is not required.
- Invalid phone/name and empty items are rejected.
- Inactive/unavailable/cross-tenant menu item is rejected.
- Quote changed/expired or missing explicit consent is rejected.
- Same idempotency key and same payload returns original order.
- Same key with changed items/customer/quote returns conflict.
- New QR order is explicitly `UNPAID`.
- Customer tool cannot set payment method/status or invoke staff capability.

### RecordInPersonPayment
- Authorized owner/manager/accountant can record cash/card receipt for own business.
- Missing `PAYMENTS_MANAGE`, inactive membership, or wrong tenant is rejected.
- Customer/channel identity cannot invoke the capability.
- QR token alone cannot authorize payment mutation.
- Wallet method is rejected; wallet settlement tests remain unchanged.
- Wrong amount, overpayment, partial payment, cancelled/refunded order are rejected.
- Same idempotency key and payload is stable; changed payload conflicts.
- Concurrent duplicate attempts produce exactly one receipt/payment-settled event.
- Order state and immutable audit event are atomic.
- Actor/source/reference and correlation metadata are recorded without leaking customer PII.
- Generic status endpoint cannot bypass the receipt/audit capability.
- Completion of an unpaid order does not mark it paid.

## 10. Rollout and compatibility sequence

1. Revalidate the merged ARCH-07.02 baseline and its ADR constraints.
2. Inventory every order creation and payment mutation call site, legacy row distribution, and existing event metadata consumers.
3. Add application DTOs/use cases/ports and unit tests without exposing channel tools.
4. Add additive schema migration only after data/backfill/rollback review and separate approval.
5. Add private staff/POS capability and permission tests; preserve existing wallet and refund behavior.
6. Add customer QR quote/consent/submit path behind a disabled feature flag; verify tenant/session boundaries.
7. Run staging rehearsals for duplicate webhooks/retries, concurrent payment, stale QR sessions, rollback and data restoration.
8. Enable one restaurant cohort only after explicit production approval; monitor audit completeness, duplicate rates and authorization denials.
9. No frontend decommission until channel/operator parity and rollback requirements in ARCH-07.02 are met.

## 11. Open decisions

These are intentionally not silently decided by this design:

1. Payment receipt recording UX/transport: existing POS integration, private operator API, or secured operator AI channel. All must call the same private capability.
2. Payment receipt method details: whether card means restaurant POS terminal and whether additional local methods need representation.
3. Whether a physical table QR resolves to a long-lived table identity plus short-lived visit session, and exact session expiry/revocation policy.
4. OTP policy: whether phone verification is required at checkout, only for account linking, or only for sensitive post-order actions; provider and cost.
5. PII retention/anonymization and staff phone masking policy.
6. Whether a dedicated payment receipt table is warranted or the existing immutable payment event plus idempotency record is sufficient.
7. Whether partial/split payment is ever required; excluded from V1 pending explicit decision.
8. Whether staff roles beyond OWNER/MANAGER/ACCOUNTANT should receive `PAYMENTS_MANAGE`.

## 12. Acceptance gate

ARCH-07.03 design is ready for implementation planning only when:

- The two capabilities have stable DTOs, error contracts, tenant/auth boundaries, idempotency semantics and audit semantics.
- Generic status mutation cannot bypass the payment receipt invariant.
- QR customer snapshot and quote/consent contract align with ADR-009/010/014.
- Legacy `PENDING` data/default behavior is understood and migration is additive/backward-compatible.
- Open decisions affecting implementation are explicitly resolved or recorded as deferred.
- Tests listed above are mapped to concrete test modules.

**No production code, migration, route exposure, frontend removal, gateway integration, or deployment is included in this design PR.**


## 13. Architecture review clarifications (implementation gates)

The following clarifications were added after the architecture review. They strengthen the implementation contract without authorizing code or schema changes in this design PR.

- **Money representation:** payment receipt commands bind to the order's immutable currency and use integer minor units at transport boundaries with exact Decimal/integer arithmetic internally. Binary floating-point comparison is prohibited.
- **Customer snapshot authority:** immutable order-level first-name, last-name and phone snapshot fields are the authoritative source for historical receipts and customer-safe order reads. A mutable Customer profile is optional and cannot overwrite the order snapshot.
- **Idempotency lifecycle:** business-scoped uniqueness is database-enforced. A key/fingerprint remains reserved for at least the lifetime of its order and financial/audit records; archival does not make it reusable. Concurrent claims serialize through the unique constraint/transaction and order row lock. Same key/same fingerprint returns the committed result; same key/different fingerprint conflicts.
- **Legacy reconciliation:** before enabling in-person receipts for existing orders, produce a read-only inventory of PENDING/FAILED and historical payment events, define an operator-reviewed reconciliation procedure, and keep unresolved legacy orders ineligible by default. No mass rewrite or automatic inference of outstanding balance.
- **Acceptance semantics:** order submission is not restaurant acceptance. Customer-facing wording reflects the actual persisted order state and says “awaiting restaurant confirmation” until the restaurant's configured acceptance transition occurs.
