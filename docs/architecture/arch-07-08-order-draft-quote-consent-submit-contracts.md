# ARCH-07.08 — Canonical Draft, Quote, Consent & Submit Contracts

**Status:** Proposed transport-neutral contract; no runtime registration or API exposure  
**Related:** Capability Registry v1, ARCH-07.03 payment contracts, ARCH-07.04 runtime dispatcher, ARCH-07.07 TableSession contracts, ARCH-07.16 outbox

## 1. Canonical state model

Draft is mutable and session-owned. Quote is immutable and references one draft revision. Consent is immutable evidence for one quote digest/version. Submission consumes the quote once and creates one Order.

Allowed transitions:
- DRAFT → DRAFT when an authorized update increments revision.
- DRAFT → QUOTED when server-side quote creation succeeds.
- QUOTED → SUPERSEDED when a newer quote replaces it.
- QUOTED → EXPIRED when TTL elapses.
- QUOTED → SUBMITTED only when the submit transaction commits.
- Expired/superseded quotes cannot be submitted; requote and obtain new consent.

Draft/quote states are not order statuses. The canonical order lifecycle begins only after submit commits.

## 2. Trust boundaries and context

Trusted adapter/bootstrap resolves a persisted TableSession before customer-order capabilities execute. Dispatcher receives server-created ExecutionContext containing actor type and stable actor/session binding, business/tenant ID resolved from persisted session, table/session ID, channel metadata for audit, disclosure purpose, correlation ID and policy decision.

Adapter must not accept model-supplied business_id, table_id, table_session_id, actor ID, role, price, payment state or permission as authoritative context. Raw QR token, handoff code and TableSession bearer secret must not enter LLM prompts, model-callable tool arguments, tool output or conversation history.

Guest may remain anonymous. Checkout first/last name and phone are contact data, not verified EatHub identity. No automatic User/Customer account creation or linking occurs.

## 3. Proposed capability contracts

Names below remain proposed and unavailable until handler, policy, audit, idempotency and tests are implemented.

### 3.1 cart.create_draft

**Effect/risk:** write / medium  
**Actors:** anonymous_customer, customer  
**Tenant mode:** table_session  
**Idempotency:** required

Input: empty object. Retry identity is supplied by the trusted adapter as the invocation idempotency key; no client or model-supplied business, table or TableSession identifier is accepted.

Server resolves business/table/session from trusted context and creates or returns the single mutable draft owned by that session. The draft expires no later than its owning TableSession.

Output: opaque draft reference, monotonic draft revision, state DRAFT, expiry timestamp and current normalized item set. No table-session token or credential is returned.

### 3.2 cart.update

**Effect/risk:** write / medium  
**Actors:** anonymous_customer, customer  
**Tenant mode:** table_session  
**Idempotency:** required

Input: draft reference, expected revision and a complete desired item set. Each item contains the numeric public menu item ID returned by the current menu.search_items capability and a positive bounded quantity. The first implementation does not accept modifiers or preparation notes.

Validation:
- draft belongs to current session/business and remains DRAFT;
- expected revision matches current revision;
- each menu item belongs to the same business, its menu is active and the item is currently available;
- item IDs are unique and quantity is between 1 and 99;
- at most 50 distinct items are accepted;
- no client price, discount, tax, currency, stock count or total is accepted;
- unknown fields are rejected.

Output: draft reference, incremented revision, DRAFT state, expiry timestamp and normalized selected item names/quantities. It does not promise that read-time price/availability remains valid until quote.

Modifiers/variants are unsupported until their domain model and pricing policy exist. Do not accept arbitrary free-text price changes.

### 3.3 checkout.create_quote

**Effect/risk:** write / high  
**Actors:** anonymous_customer, customer  
**Tenant mode:** table_session  
**Idempotency:** required

Input: draft reference and expected draft revision.

Server behavior:
1. Lock or serialize the draft revision.
2. Verify session, business and table binding.
3. Re-read all menu items and same-business relationships.
4. Verify active/published/orderable state and current availability.
5. Recalculate unit prices, quantities, subtotal, discount, tax and total using exact arithmetic and configured business rules.
6. Resolve currency from trusted business configuration; never accept caller-selected currency.
7. Persist immutable quote snapshot, digest, version, expiry and source revision.
8. Supersede any prior active quote according to explicit policy.

Output: opaque quote reference, version and digest; itemized display snapshot; subtotal, discount, tax, total and currency; expiry; clear statement that quote does not mean restaurant acceptance.

Minimum quote snapshot:
- business ID and TableSession ID;
- draft ID and revision;
- line stable ID, menu item ID, name snapshot, quantity, unit price and line total;
- discount/tax amounts and calculation basis/version;
- subtotal, total, currency;
- menu/pricing revision or source timestamps where available;
- created/expiry timestamps;
- canonical digest and schema version.

Quote is immutable. A price, tax, discount, line or currency change creates a new quote and requires fresh consent.

### 3.4 Trusted quote-bound explicit consent

Consent is recorded only after customer is shown the exact quote summary and explicitly confirms it.

Required evidence:
- quote ID, version and digest;
- digest/version of customer-visible summary or canonical rendering contract;
- action = explicit accept;
- trusted adapter/channel and conversation/action reference;
- actor/session and business/table binding;
- server timestamp, correlation ID and consent policy/version.

Adapter distinguishes a real explicit confirmation event from LLM inference, paraphrase, prior generic instruction, silence or confirmation of a different quote. Customer may edit or decline; decline does not submit.

If channel cannot produce trustworthy explicit confirmation, that adapter cannot expose submit. Consent evidence is server-created after adapter verification; it is not a caller-controlled confirmed=true boolean.

### 3.5 checkout.submit_quote (preferred canonical meaning)

**Effect/risk:** write / high  
**Actors:** anonymous_customer, customer  
**Tenant mode:** table_session  
**Confirmation:** explicit_user  
**Idempotency:** required

Input: quote reference/version, trusted consent evidence reference, idempotency key, first name, last name, phone and optional allowed preparation note.

Never accept business/table/session/actor authority, line prices, totals, tax, discount, payment status, arbitrary customer_id/account-link claim, raw QR token or client-generated consent evidence.

Atomic server behavior:
1. Resolve persisted session and verify business/table binding.
2. Claim operation-scoped idempotency key and compare canonical request fingerprint.
3. Lock quote; verify active, unexpired, unconsumed and bound to same business, table session and draft revision.
4. Verify trusted consent matches exact quote ID/version/digest and same session/actor/business.
5. Recheck domain constraints. If quote invalid, reject and require requote; never silently alter amounts.
6. Enforce one committed order per quote using a database uniqueness constraint.
7. Create Order and OrderItems from immutable quote snapshot, not caller item prices.
8. Persist immutable first/last/phone contact snapshot on order.
9. Set payment status to UNPAID explicitly and initialize order status to the defined submitted/pending state.
10. Persist idempotency result and durable order-submitted event intent in the same transaction.
11. Commit and return canonical result.

Response: order public reference, persisted order status, payment status UNPAID, amount due/currency, safe restaurant/table context, correlation ID and customer text equivalent to: “Order submitted; awaiting restaurant confirmation. Pay the restaurant directly in person.”

Submission does not set CONFIRMED/accepted unless separate restaurant acceptance has committed.

### 3.6 Capability naming compatibility

Current catalog's checkout.confirm is ambiguous between recording consent and committing the order. Preferred semantic split:
- checkout.record_consent: trusted adapter evidence; not model-callable unless channel can attest explicit confirmation.
- checkout.submit_quote: idempotent commit.

If compatibility requires retaining checkout.confirm as canonical ID, it must mean “submit this exact quote after validating trusted consent evidence,” never “set a boolean confirmation flag.”

## 4. Idempotency and concurrency

Use two complementary protections:

1. Operation idempotency record with unique scope such as (business_id, operation_id, idempotency_key), canonical request fingerprint, result reference, state and timestamps.
2. Quote single-consumption: unique database relation from quote to order (or equivalent unique quote ID on order).

Rules:
- Same key + same fingerprint + completed request returns original result.
- Same key + different fingerprint returns IDEMPOTENCY_CONFLICT.
- Same key while first request is in progress follows deterministic in-progress/retry semantics; it must not create another order.
- Different key + already consumed quote cannot create another order. Resolve original result only under explicit safe policy; otherwise return QUOTE_ALREADY_SUBMITTED.
- Database constraints are final concurrency guard. In-memory locks and preflight reads alone are insufficient.
- Serialize quote consumption and order creation in one transaction.
- Preserve idempotency records for at least order and financial/audit lifetime. Archival must not make old keys reusable.
- Fingerprint includes operation/version, quote ID/version/digest, consent reference, session binding, normalized customer snapshot and material submit fields; excludes transport-only retry metadata.
- Never share keys between order submission, payment receipt, cancellation or unrelated operations.

## 5. Money, precision and currency

- Business currency is configured independently per restaurant; an unset value is not inferred. Order.currency_code is a nullable immutable ISO-4217 snapshot captured at order creation. Existing legacy NULL values remain unknown. Current Decimal amount fields use two decimal places, so quote/order creation must reject configured currencies with zero or three minor units until precision is upgraded.
- Use Decimal or integer minor units with documented currency exponent. Binary floating point is prohibited.
- Do not infer currency from locale, phone country code, provider region or model output.
- Server computes every amount; clients only display.
- Tax rounding granularity is confirmed: aggregate taxable bases by distinct applicable tax treatment (tax category plus any explicitly configured order-type override/rate), calculate tax once per aggregate, then round once at that aggregate total. Do not round per menu item before summing.
- The jurisdictionally applicable rounding mode and precision are not selected by the granularity decision; they must be explicit, versioned restaurant tax-policy configuration and validated before quote calculation. Discount allocation is confirmed: item-specific discounts remain on their own lines; order-level promotions are allocated proportionally across pre-discount line amounts for explicitly eligible items. Residual minor units use deterministic largest remainder with a stable tie-break. Promotion eligibility must be explicit; tax-exempt status alone does not determine eligibility. Tax inclusivity is resolved for V1: menu prices are tax-exclusive.
- Quote freezes currency and arithmetic policy version.

## 6. Stable error contract

| Code | REST mapping | Meaning | Client action |
|---|---:|---|---|
| DRAFT_NOT_FOUND | 404 | Unknown/outside session | Start a new draft |
| DRAFT_REVISION_CONFLICT | 409 | Draft changed | Refresh draft |
| MENU_ITEM_UNAVAILABLE | 409 | Item no longer orderable | Edit and requote |
| QUOTE_EXPIRED | 409 | Quote TTL elapsed | New quote and consent |
| QUOTE_SUPERSEDED | 409 | Newer quote replaced it | Show current quote |
| QUOTE_MISMATCH | 409 | Quote/session/business/revision mismatch | Do not retry unchanged |
| QUOTE_ALREADY_SUBMITTED | 409 | Quote consumed | Resolve original order |
| CONSENT_REQUIRED | 422 | No trusted consent | Ask customer to confirm |
| CONSENT_MISMATCH | 409 | Consent differs from quote/session | Obtain fresh consent |
| CUSTOMER_DATA_INVALID | 422 | Contact snapshot invalid | Correct details |
| IDEMPOTENCY_CONFLICT | 409 | Key reused with different fingerprint | Resolve original attempt |
| SUBMISSION_IN_PROGRESS | 409/202 | Same key processing | Retry same key later |
| TENANT_CONTEXT_INVALID | 404 | Invalid/cross-tenant session | Re-resolve QR context |
| ORDER_POLICY_CONFLICT | 409 | Domain state no longer permits operation | Refresh / operator help |

Errors must not disclose cross-tenant existence, phone numbers, QR secrets, consent secrets or internal pricing metadata. Include correlation ID.

## 7. Event boundary

Submit transaction records an order.submitted event intent with schema version and stable event ID. ARCH-07.16 owns transactional outbox dispatcher, retries and notification delivery. No adapter sends untracked notifications before commit.

## 8. Implementation acceptance tests

See arch-07-08-order-flow-threat-model-and-test-plan.md. These contracts are proposed only; no runtime capability is registered or exposed by this document.

## 9. Confirmed V1 tax and menu-price contract

- MenuItem.price is the tax-exclusive base price. Tax is not embedded in the stored menu price.
- checkout.create_quote computes tax on the applicable base and adds it to the quote total using server-owned, versioned restaurant policy.
- Quote output must clearly separate pre-tax subtotal, discount allocation (when configured), tax by applicable category, and final payable total. The exact displayed quote is bound to consent.
- Each menu item has a server-owned tax category. The restaurant configures the rate/policy for each category. An order-type-specific override is permitted only when explicitly configured for that restaurant and order type.
- Missing category or missing applicable rate/policy is a configuration error and blocks quote creation; it must never silently become 0%. An explicitly configured exempt/zero-rate category is distinct from missing configuration.
- No tax rate, tax amount, category, discount allocation or total is accepted from the model/client as authoritative.
- Rounding mode and precision are explicit, versioned fields of the applicable restaurant tax policy, scoped to jurisdiction/treatment. Missing or unsupported configuration blocks quote creation; no universal default is assumed. Discount allocation is confirmed below.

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
