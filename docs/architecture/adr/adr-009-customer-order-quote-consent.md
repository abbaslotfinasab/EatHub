# ADR-009: Customer Draft, Quote, Consent and Idempotent Submit

- Status: Proposed
- Date: 2026-12-05
- Context: Existing authenticated restaurant order-create API and ARCH-07.01 audit

## Context

Current order creation is a restaurant-authorized operation with tenant membership and ORDERS_CREATE; it is not a public customer checkout. Existing idempotency support is valuable and should be reused. No customer-facing quote-bound confirmation flow was identified.

## Decision

Add a separate customer ordering use case, without weakening the existing restaurant order API.

State machine:
1. DRAFT — mutable intent scoped to customer/session, business and optional table session.
2. QUOTED — immutable server-generated quote with quote ID/version/hash, currency, line snapshots, options, quantities, discounts/fees/tax breakdown, total, availability result, menu/price version and expiry.
3. CONFIRMED — explicit customer acceptance of the exact quote. Consent record binds actor/session, quote ID/version/hash, displayed summary, channel, timestamp and evidence.
4. SUBMITTED — order created once, linked to quote and idempotency record. A submitted order is initially unpaid unless an authorized restaurant-side payment record says otherwise.
5. EXPIRED or CANCELLED — terminal states with controlled transitions.

Rules:
- Price, tax, fee, discount and availability are computed by EatHub, never by the LLM or adapter.
- Quote is immutable; any changed item, option, quantity, availability or price requires a new quote and renewed confirmation.
- Consent must be explicit, unambiguous and bound to the exact quote hash. A model inference, tool invocation, silence, or generic acknowledgement is not consent.
- Submit requires a valid, unexpired quote and matching consent.
- Use an idempotency key scoped to actor/session + business + operation. Persist request fingerprint and result; same key/same payload returns prior result; same key/different payload returns conflict.
- Use database transaction/unique constraints to prevent concurrent duplicate submit.
- Restaurant order creation remains a distinct capability and must not impersonate customer consent.
- Delivery/fulfillment is outside EatHub scope; order acceptance and restaurant preparation state are in scope only where existing domain supports them.
- Customer pays the restaurant in person. EatHub does not collect payment or redirect the customer to an online gateway in V1; payment status is tracked separately from order status according to ADR-015.

## Consequences

- Requires customer/session-scoped draft storage and quote/consent records.
- Requires concurrency, expiry, price-change, duplicate-submit and replay tests.
- No online payment provider integration is assumed for V1.
- Customer-facing channel must present the quote summary, total, and pay-at-restaurant instruction before requesting confirmation.

## Rejected alternatives

- Directly create an order from natural-language intent — rejected.
- Trust LLM-calculated totals — rejected.
- Reuse restaurant-authorized create endpoint as public checkout — rejected.
- Auto-confirm after a vague “looks good” with no quote binding — rejected.
- Redirect customer to an EatHub online payment gateway in V1 — rejected by the confirmed product scope.

No schema change or endpoint is authorized by this ADR alone.
