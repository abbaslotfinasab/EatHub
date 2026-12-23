# ARCH-07.08 — Canonical Order Flow: As-Is Audit & Decisions

**Status:** Proposed architecture; documentation only  
**Scope:** Draft → Quote → Consent → Idempotent Submit  
**Non-goal:** No runtime changes, migrations, route exposure, frontend work, or production rollout.

## 1. Product invariants

1. EatHub is multi-channel restaurant ordering infrastructure, not a consumer marketplace or delivery network.
2. One channel-neutral Application/Capability flow serves ChatGPT, Claude, Gemini, Telegram and WhatsApp. Adapters translate protocols; they do not own order rules.
3. The server is authoritative for tenant, table session, menu validity, price, tax/discount, availability, quote expiry, order state and idempotency.
4. QR/TableSession establishes restaurant/table context, not customer identity or authority to read another customer's orders.
5. Checkout requires first name, last name and phone. These are an immutable order-time contact snapshot. An unverified phone is not an authenticated account.
6. V1 payment is in person, directly to the restaurant. A newly submitted order starts unpaid. EatHub does not collect or settle customer funds.
7. Submission is not restaurant acceptance. Customer wording reflects persisted order status.
8. No customer, restaurant or platform frontend is part of the target architecture.

## 2. Verified current implementation observations

Inspected on develop; these are current-code observations, not desired behavior.

### 2.1 Order and line persistence

- backend/products/models.py defines Order, OrderItem, Menu and MenuItem.
- Order belongs to a Business, optionally references a CRM Customer, and stores table as a nullable integer. This integer is not a validated TableSession reference and is not authorization.
- Order stores subtotal, discount, tax and total_amount as Decimal fields with two decimal places. PR #463 adds a nullable immutable ISO-4217 currency snapshot to Order; NULL means the business currency was not configured when the order was created. Legacy rows are not backfilled or assigned an inferred currency.
- OrderItem stores menu-item name, quantity, unit price, total price and optional notes. The menu-item FK may become null; name and catalog identity snapshots preserve some historical context.
- MenuItem.price is Decimal with two decimal places. The inspected products models have is_available but no first-class modifier/variant model.
- No persisted draft, immutable quote, quote version/hash, quote expiry, consent evidence, customer first/last/phone snapshot, or unique quote-to-order relation was found on the inspected models.
 
### 2.2 Existing order creation and idempotency

- CreateOrderInputSerializer accepts a required UUID idempotency_key, optional internal customer_id, optional integer table, order_type, items and notes.
- It does not collect the required checkout first name, last name and phone snapshot.
- Order has nullable idempotency_key and payload_fingerprint; a conditional database uniqueness constraint currently scopes the key to (business, idempotency_key).
- OrderService.create_order calculates a canonical fingerprint from validated data, checks for an existing order and handles an IntegrityError race by resolving the existing key/fingerprint.
- This is useful legacy protection, but does not prove quote-bound consent, bind a submission to a TableSession, prevent a second key from submitting the same quote, or preserve an idempotency record independently of the order row.
- The existing path is an order-create command, not the complete Draft → Quote → Consent workflow.

### 2.3 Lifecycle and payment

- Order.status defaults to PENDING; payment status defaults to legacy PENDING, not the desired new-order UNPAID invariant.
- Order lifecycle and payment status are separate fields, but the generic status update path has historically accepted payment-status mutations. ARCH-07.03 requires blocking generic direct-PAID mutation and using a dedicated in-person receipt capability.
- The new customer submit path must explicitly initialize payment as UNPAID; do not assume the legacy model default satisfies the product decision.
- ARCH-07.03 states submission means submitted/awaiting restaurant confirmation, not accepted. Acceptance is a separate persisted restaurant action.

### 2.4 Cross-cutting foundations

- ARCH-07.03 defines in-person payment boundaries and immutable checkout contact snapshot requirements.
- ARCH-07.03 idempotency guidance requires database uniqueness, canonical fingerprints, retained key records and transaction-safe concurrency handling.
- ARCH-07.04 provides an in-memory allow-list Capability Registry, dispatcher, context/policy gates and schema validation. Persistent idempotency, audit and rate-limit adapters are not yet provided.
- ARCH-07.05 provides public restaurant/menu read APIs. Menu availability is a read-time hint; quote creation must revalidate it.
- ARCH-07.07 defines opaque QR credentials and server-side TableSession binding. Runtime resolver/session persistence is not implemented by that documentation PR.
- ARCH-07.16 is the planned transactional outbox/event delivery work. ARCH-07.08 defines the order-created event boundary but must not claim reliable post-commit publication until the outbox exists.

## 3. Gaps and implementation risks

| Area | As-Is gap | Required target |
|---|---|---|
| Draft | No dedicated draft aggregate or ownership contract verified | Session-scoped, mutable only before quote |
| Quote | No immutable quote record/version/expiry verified | Persisted immutable price and item snapshot |
| Consent | No quote-bound consent evidence verified | Trusted evidence bound to exact quote hash/version |
| Customer contact | No order-level first/last/phone snapshot on inspected model | Immutable order-time snapshot |
| Table context | Nullable integer Order.table | Server-resolved TableSession reference and business/table binding |
| Currency | No Order currency field found | Explicit currency contract and exact arithmetic |
| Modifiers | No first-class modifier/variant model found | Do not accept unsupported modifiers |
| Idempotency | Existing per-business order key only | Operation-scoped key + fingerprint + quote single-consumption |
| Events | Outbox work is a later card | Transactional event record; delivery via ARCH-07.16 |
| Acceptance | Legacy default PENDING | Customer copy reflects actual persisted status; no implied acceptance |

## 4. Target decisions

### D-01 — One canonical flow
Application owns CreateDraft, UpdateDraft, CreateQuote, trusted quote-consent recording and SubmitQuotedOrder. Adapters invoke the same use cases; no parallel provider-specific order path.

### D-02 — Server-resolved context
Business, table and session identity come from trusted server-side TableSession state. The model may select menu items and quantities, but cannot supply authoritative business ID, table ID, price, availability, role or session owner.

### D-03 — Quote as commercial commitment
A quote is an immutable server-generated snapshot of line identity, names, quantities, unit prices, discounts, tax, totals, currency, relevant menu/pricing version and expiry. It is not a mutable cart.

### D-04 — Explicit consent is quote-bound
Consent refers to one exact quote identifier, version and digest, and the exact customer-visible summary. Any material change invalidates prior consent and requires a new quote and confirmation.

### D-05 — Submission is one-time per quote
A quote can produce at most one committed order, even if a provider retries with a new request key or the customer repeats the command from another channel. Idempotency handles equivalent retries; a database uniqueness relation from quote to order prevents duplicates.

### D-06 — No model-authoritative money or inventory
The server re-reads current menu items, verifies same-business ownership and availability, validates quantities and computes amounts. Client/model prices, subtotal, tax, discount, total or currency are rejected or ignored.

### D-07 — Preserve the modular monolith
Reuse Django/PostgreSQL and current Order/OrderItem lifecycle where appropriate. Do not introduce microservices or a second order ledger. New persistence requires separate migration design and review.

### D-08 — No unsupported modifiers
Until a first-class modifier/variant domain model and pricing rules exist, quote contract must not accept invented modifier IDs or free-form price adjustments.

### D-09 — Payment and acceptance stay separate
A submitted order is initially UNPAID. Restaurant acceptance and in-person payment receipt are separate actions and separate state dimensions.

### D-10 — Events are transactionally recorded
Order commit and durable order-submitted event intent share one database transaction when implemented. ARCH-07.16 owns outbox dispatch, retries and notification delivery. No pre-commit best-effort webhook.

## 5. Open decisions — do not silently guess

1. Quote lifetime: select a bounded configurable TTL after product/restaurant workflow review. No arbitrary duration is approved here.
2. Draft lifetime: define expiry/cleanup and whether one TableSession may have multiple active drafts.
3. Tax policy details: V1 menu prices are tax-exclusive. Tax is added separately at quote time. Tax classification is per menu item, with restaurant-configured rates. The applicable tax policy must explicitly define jurisdiction, rounding mode and precision; missing or unsupported configuration blocks quote creation. Tax is aggregated and rounded once per distinct treatment. Discount allocation is confirmed: item-specific discounts stay on their own lines; order-level promotions are proportionally allocated across explicitly eligible items using pre-discount line amounts and deterministic largest-remainder residual allocation.es and optional order-type-specific treatment only where explicitly configured. Missing policy is not zero tax; quote creation fails closed. **Confirmed rounding granularity:** aggregate taxable bases by distinct applicable tax treatment (category plus any configured order-type override/rate), calculate once per aggregate and round once per aggregate; do not round per item. The jurisdictional rounding mode/precision and discount allocation is confirmed: item-specific discounts remain on their own lines; order-level promotions are allocated proportionally across pre-discount line amounts for explicitly eligible items, with residual minor units assigned by deterministic largest remainder and a stable tie-break. Eligibility must be explicit in server-owned promotion rules. Jurisdictional rounding mode/precision remains open.
4. Phone verification: immutable contact snapshot is required; whether OTP is mandatory is separate. Entered phone is not proof of account ownership.
5. Cross-channel handoff: only through trusted ARCH-07.07 mechanism; account linking remains governed by ARCH-07.06.
6. Cancellation: define customer cancellation cutoffs and restaurant override permissions against current lifecycle and inventory reservation behavior.
7. Consent UX: each provider must supply explicit user confirmation. Model summary of intent is not consent evidence.

Currency decision: currency is configured independently per Business, with no global default or locale/phone/IP inference. An empty Business.currency_code is explicitly unconfigured and quote creation must fail closed. Order.currency_code snapshots the configured currency at order creation and is immutable; legacy NULL values remain unknown. The current two-decimal order/menu amount fields support only currencies whose ISO-4217 minor-unit exponent is 2. Zero- and three-minor-unit currencies must remain unavailable for order creation until the full money precision path is upgraded.

## 6. Non-goals and rollout gates

This design does not implement models, migrations, endpoints, registry activation, provider adapters, frontend, online payment, POS integration, production configuration or deployment.

Implementation requires a separately reviewed PR with backward-compatible schema/data-impact assessment, legacy caller inventory, PostgreSQL concurrency tests, quote tamper/expiry/price-change tests, tenant/table/customer isolation tests, staging migration/rollback rehearsal, outbox integration plan and explicit production authorization.

## Confirmed V1 discount allocation policy (2026-12-23)

- An item-specific discount is applied only to its own line.
- An order-level promotion is allocated proportionally across the pre-discount line amounts of items explicitly eligible under that promotion's server-owned eligibility rules.
- Allocations are represented in the configured currency's minor units. Any residual minor units are assigned using a deterministic largest-remainder method with a stable, documented tie-break order, so allocations sum exactly to the promotion amount.
- Items excluded by promotion rules do not participate. Tax-exempt status does not itself imply promotion eligibility or ineligibility; the promotion must state its eligible item/category scope explicitly.
- Taxable bases are calculated after discount allocation, then aggregated by each distinct applicable tax treatment. Tax is calculated and rounded once per treatment aggregate, as already confirmed.
- The server owns promotion rules, eligible lines, allocation, tax bases and totals. Client/model/adapter-supplied discount amounts or allocations are never authoritative.
- This decision defines allocation mechanics only. It does not create a promotion engine, invent eligibility rules, choose a rounding mode, or authorize runtime/migration/production activation.

## Confirmed V1 tax rounding policy configuration boundary (2026-12-23)

- The rounding mode and precision are not global EatHub constants. They are explicit, versioned fields of the applicable restaurant tax policy, scoped to the relevant tax jurisdiction/treatment.
- The policy must define the rounding mode and precision required by the applicable jurisdiction and treatment. EatHub must validate that the configuration is complete and supported before quote calculation.
- If jurisdiction, rounding mode or precision is missing, ambiguous or unsupported, quote creation fails closed. The system must not silently default to HALF_UP, HALF_EVEN, currency minor units, or a provider/runtime default.
- The already-approved calculation sequence remains: apply discounts; group post-discount taxable bases by distinct tax treatment; calculate tax on each aggregate; apply that treatment's configured rounding mode/precision once to the aggregate result.
- The immutable Quote records the exact tax-policy version and rounding configuration used, so consent and later audit can reproduce the amount.
- This establishes the configuration boundary, not a universal rounding mode or a jurisdictional legal determination. Each restaurant's applicable policy must be explicitly configured and reviewed before quote capability release.
