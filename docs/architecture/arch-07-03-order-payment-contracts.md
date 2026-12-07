# ARCH-07.03 Appendix — State Transitions, Error Contracts & Sequences

**Status:** Proposed design supplement; no implementation authorization  
**Baseline:** `develop` at `3ab59542d49e16e40a97f61cb007e406b6e08580`  
**Parent design:** `arch-07-03-order-in-person-payment-capabilities.md`

## 1. Verified gap: generic payment mutation can currently mark an order PAID

The baseline implementation has a material gap that the parent design must treat as a known current-state behavior, not merely a hypothetical bypass:

- `OrderStatusUpdateAPIView` accepts `payment_status` and `payment_method` after role + `PAYMENTS_MANAGE` checks.
- `OrderStatusUpdateSerializer` accepts every declared payment status, including `paid`.
- `OrderService.update_status` persists the supplied payment status and records a generic `PAYMENT_UPDATED` event. It does not require an in-person receipt reference, amount confirmation, dedicated payment idempotency key, or a `PAYMENT_SETTLED` receipt event.
- Existing test `test_accountant_can_update_payment_only_but_not_status_or_combined_fields` explicitly expects an ACCOUNTANT to set `payment_status=paid` through this generic endpoint and receive HTTP 200.

The current RBAC boundary is tenant-scoped and restricts the endpoint to OWNER/MANAGER/ACCOUNTANT with `PAYMENTS_MANAGE`, but authorization alone does not establish that money was received. Therefore the generic mutation is insufficient for the new pay-at-restaurant invariant.

**Implementation requirement:** preserve non-settlement legacy payment corrections only through an explicitly reviewed compatibility policy, but reject direct transitions to `PAID` through the generic status endpoint. The only new in-person settlement path must be `RecordInPersonPayment`. Update the existing test that currently expects direct `PAID` mutation; add a regression test proving it is rejected and leaves both order state and audit history unchanged. Do not silently keep the old test behavior.

This restriction is not a production change in this PR. Existing production behavior remains untouched until a separately reviewed implementation and rollout.

## 2. Order lifecycle transition matrix

The following reflects the currently inspected `OrderService.update_status` policy and is included to prevent accidental coupling to payment state. Revalidate it against the implementation merge base before coding.

| Current | Allowed next states |
|---|---|
| PENDING | PENDING, CONFIRMED, CANCELLED, FAILED |
| CONFIRMED | CONFIRMED, PREPARING, CANCELLED, FAILED |
| PREPARING | PREPARING, READY, CANCELLED, FAILED |
| READY | READY, COMPLETED, CANCELLED, FAILED |
| COMPLETED | COMPLETED only |
| CANCELLED | CANCELLED only |
| FAILED | FAILED only |

Exception: orders-only businesses may transition PREPARING → COMPLETED directly when inventory tracking is disabled. Inventory-tracked orders retain READY and actual-consumption gates.

Order status changes do not imply payment. In particular:
- COMPLETED + UNPAID is valid when restaurant policy permits it.
- READY + UNPAID is valid.
- CANCELLED/FAILED orders cannot receive a new in-person settlement.
- Payment state changes never advance order status automatically.

## 3. Payment transition matrix — proposed V1

This matrix is the new capability policy, not a description of all historical behavior.

| Current payment state | Requested operation | Result |
|---|---|---|
| UNPAID | Record full CASH/CARD receipt for exact outstanding amount in the order currency | PAID + one immutable receipt event |
| PAID | Same idempotency key + same fingerprint | Return original receipt/result |
| PAID | New key attempting another settlement | ALREADY_PAID conflict; no second event |
| UNPAID | Partial or overpayment | AMOUNT_MISMATCH; no mutation |
| PENDING (legacy) | In-person receipt | Reject until an explicit legacy reconciliation rule maps outstanding amount and payment history |
| FAILED | In-person receipt | Reject by default; require a separately defined correction/reopen workflow |
| REFUNDED | Any settlement | Reject |
| Any | CUSTOMER_ACCOUNT through in-person capability | Reject; wallet remains separate |
| Any | Generic status endpoint sets PAID | Reject after implementation; never count this as a receipt |

The capability is full-settlement-only for V1. Split/partial payments and cash/card refund recording remain out of scope. A manually received cash/card refund must not be represented as a successful EatHub refund until a separately designed audited operation exists.

## 4. Error contract

Use stable machine-readable error codes in the shared application layer. Channel adapters may translate display text, but must preserve the code and retry semantics.

| Code | HTTP mapping (REST adapter) | Meaning | Retry guidance |
|---|---:|---|---|
| INVALID_QR_SESSION | 404 | Unknown, expired, revoked or inactive QR session | Do not retry unchanged token |
| TENANT_CONTEXT_INVALID | 404 | Resolved session/order is not in the authorized tenant scope | Do not reveal cross-tenant existence |
| QUOTE_EXPIRED | 409 | Quote expired before submission | Requote and obtain consent again |
| QUOTE_MISMATCH | 409 | Submitted quote/version differs from server quote | Requote and obtain consent again |
| CONSENT_REQUIRED | 422 | Explicit quote-bound consent absent | Ask customer to confirm |
| CUSTOMER_DATA_INVALID | 422 | First/last name or phone invalid | Correct input |
| MENU_ITEM_UNAVAILABLE | 409 | Item unavailable or no longer valid for this restaurant | Refresh menu/quote |
| IDEMPOTENCY_CONFLICT | 409 | Same key reused with a different canonical request fingerprint | Create a new request only after resolving ambiguity |
| ORDER_NOT_PAYABLE | 409 | Order is cancelled, failed, refunded, or otherwise outside settlement policy | Operator review; no automatic retry |
| PAYMENT_ALREADY_PAID | 409 | Order already settled under a different receipt key | Return current receipt/status; never create another |
| PAYMENT_AMOUNT_MISMATCH | 422 | Amount differs from exact outstanding amount | Refresh amount; require operator correction |
| PAYMENT_METHOD_UNSUPPORTED | 422 | Method is not CASH or CARD | Use supported in-person method |
| PAYMENT_PERMISSION_DENIED | 403 | Actor lacks active tenant membership, allowed role or PAYMENTS_MANAGE | Do not retry without permission change |
| PAYMENT_ACTOR_UNTRUSTED | 403 | POS/service identity is missing, revoked, or not bound to this business | Re-authenticate/rotate credential |
| PAYMENT_STATE_CONFLICT | 409 | Concurrent or incompatible state transition | Read authoritative state before retry |
| PAYMENT_AUDIT_WRITE_FAILED | 500 | State and event transaction rolled back | Safe retry with same idempotency key |
| INTERNAL_ERROR | 500 | Unexpected failure | Correlation ID required; retry only under idempotency contract |

Never include phone numbers, QR secrets, raw credentials, or cross-tenant identifiers in error messages or routine logs. Every response should include a correlation ID. Validation errors must not leak whether an order exists in another tenant.

## 5. Sequence — QR customer order

```mermaid
sequenceDiagram
    actor Customer
    participant Channel as AI / Bot Channel
    participant Adapter as Thin Channel Adapter
    participant Core as Shared Application Core
    participant DB as PostgreSQL

    Customer->>Channel: Scan QR / start conversation
    Channel->>Adapter: QR token + channel context
    Adapter->>Core: ResolveTableSession(token)
    Core->>DB: Resolve opaque token, status, expiry, business/table
    DB-->>Core: Active session context
    Core-->>Adapter: Safe restaurant/table context
    Adapter-->>Customer: Menu and table context
    Customer->>Channel: Select items
    Channel->>Adapter: Cart intent
    Adapter->>Core: CreateOrderQuote(session, items)
    Core->>DB: Validate menu, availability, prices; persist immutable quote
    DB-->>Core: Quote + version/hash + expiry
    Core-->>Adapter: Itemized quote + total
    Adapter-->>Customer: Ask explicit confirmation and collect first/last/phone
    Customer->>Channel: Confirm quote + customer details
    Channel->>Adapter: Quote-bound consent + idempotency key
    Adapter->>Core: SubmitCustomerOrder(...)
    Core->>DB: Revalidate quote/session; transactionally create order UNPAID + customer snapshot
    DB-->>Core: Committed order
    Core-->>Adapter: Order reference, amount due, UNPAID
    Adapter-->>Customer: Order submitted; awaiting restaurant confirmation; pay restaurant directly
```

## 6. Sequence — in-person payment receipt

```mermaid
sequenceDiagram
    actor Staff as Restaurant Staff
    participant Operator as Secured Operator Channel / POS
    participant Adapter as Private Adapter
    participant Core as Shared Application Core
    participant DB as PostgreSQL

    Staff->>Operator: Confirm customer paid at restaurant
    Operator->>Adapter: Order reference, CASH/CARD, amount, idempotency key
    Adapter->>Core: RecordInPersonPayment(command, trusted auth context)
    Core->>Core: Resolve actor/service principal and tenant permissions
    Core->>DB: Lock order scoped to resolved business
    Core->>Core: Validate payable state, exact outstanding amount, method and key fingerprint
    Core->>DB: Atomic order PAID update + immutable receipt/audit event
    DB-->>Core: Transaction committed
    Core-->>Adapter: PAID + receipt reference
    Adapter-->>Operator: Confirm recorded receipt
```

The customer channel has no call path to this capability. A text message such as “I paid” is not evidence and must never mutate payment state.

## 7. Concrete regression-test map

Test modules below are existing repository locations where relevant; new capability-specific modules may be added when implementation begins.

| Concern | Existing / proposed test location |
|---|---|
| Generic status endpoint RBAC, tenant scoping, and direct-PAID rejection | `backend/products/tests.py` |
| Payment event immutability and atomic rollback | `backend/products/test_order_payment_audit.py` |
| Order status history and allowed transitions | `backend/products/test_order_status_history.py` |
| Inventory-dependent order transitions and completion | `backend/products/test_order_inventory.py` |
| New QR session, quote, consent, customer snapshot and idempotent submit | Proposed `backend/products/application/tests/test_create_customer_order.py` |
| New payment receipt capability, role/POS authorization, concurrency, amount and idempotency | Proposed `backend/products/application/tests/test_record_in_person_payment.py` |
| Adapter contract and customer-channel prohibition | Proposed channel adapter contract tests |

Mandatory regression for generic payment mutation:
1. OWNER/MANAGER/ACCOUNTANT may not set `PAID` through generic `OrderStatusUpdateAPIView`.
2. The rejected request leaves payment status, payment method and event count unchanged.
3. Existing non-settlement correction behavior is explicitly enumerated and tested; no ambiguous catch-all payment mutation remains.
4. Only the dedicated receipt capability can create the new in-person `PAID` transition.

## 8. Implementation gates / unresolved product choices

Before coding, resolve or explicitly defer:
- Payment receipt recording transport: existing POS integration vs private operator API vs secured operator AI channel.
- Whether CARD means a restaurant-operated terminal and whether other local in-person methods are needed.
- QR table-session lifetime, visit rotation and revocation policy.
- OTP trigger/provider and whether checkout phone verification is mandatory.
- Customer PII retention/anonymization and staff phone masking.
- Whether existing `OrderPaymentEvent` plus a new idempotency record is sufficient, or a dedicated receipt table is needed.
- Whether legacy PENDING/FAILED orders need a controlled manual reconciliation route.

No schema, code, endpoint, deployment, frontend, or production behavior is changed by this appendix.


## 9. Architecture review clarifications — monetary, identity, replay and acceptance

### Monetary contract

RecordInPersonPayment must include amount_minor (integer in the order currency's minor unit) and bind to the immutable order currency. The caller cannot select a different currency or request conversion. Internally use exact Decimal/integer arithmetic only; binary floating-point comparisons are prohibited. The amount must equal the exact outstanding amount in the order currency.

### Customer identity snapshot

The order-level immutable customer_first_name, customer_last_name and customer_phone snapshot is authoritative for the historical receipt and customer-safe order reads. Linking a mutable Customer profile is optional and separate. Profile updates must never rewrite the order snapshot.

### Idempotency lifecycle and concurrency

- Enforce uniqueness at the database level for (business, operation, idempotency_key) or an equivalently unambiguous scope.
- Bind every key to a canonical request fingerprint and operation type; a key cannot be reused across order submission and payment receipt.
- Keep key/fingerprint records for at least the full lifetime of the order and its financial/audit records. Archival must not free a key for reuse.
- Serialize payment settlement with a tenant-scoped order row lock and transactional unique-key claim. Concurrent duplicate requests must yield exactly one committed receipt; retries with the same fingerprint return that result.
- Same key with a different fingerprint returns IDEMPOTENCY_CONFLICT; different key against an already-paid order returns PAYMENT_ALREADY_PAID without another event.

### Legacy payment reconciliation gate

Before enabling receipt recording for legacy orders, generate a read-only report of PENDING/FAILED orders and their payment-event history. Define a documented, operator-reviewed reconciliation procedure. Unresolved legacy orders remain ineligible by default. Never infer paid/unpaid from free-text notes and never mass-rewrite legacy payment states.

### Order submission versus restaurant acceptance

Order submission does not mean restaurant acceptance. Channel responses must reflect the persisted order status. Until the restaurant's configured acceptance transition is committed, customer-facing text must say “submitted / awaiting restaurant confirmation,” not “accepted” or “confirmed.”

These are design constraints only. Implementation still requires a separate reviewed PR, migration/data-impact assessment, staging rehearsal, and explicit production authorization.
