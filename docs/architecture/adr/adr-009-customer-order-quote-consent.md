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

## Confirmed V1 tax and menu-price policy

- Menu item prices are **tax-exclusive**: the stored/displayed menu price is the base price before tax.
- EatHub calculates tax server-side while creating the immutable Quote and adds it to the applicable taxable base. Tax is not embedded in the menu price.
- The customer-visible quote must itemize the base amount, tax amount and final payable total; the exact quote shown is what the customer must explicitly accept.
- Tax classification is per menu item. A restaurant configures tax rates/policies for its supported item tax categories; order-type-specific treatment may apply only where the restaurant has explicitly configured it.
- A missing tax category or missing applicable tax policy is not equivalent to a zero rate. Quote creation must fail closed rather than silently omit tax.
- An explicit zero-rate/exempt category is valid only when deliberately configured by the restaurant.
- Tax is calculated by EatHub using exact decimal/minor-unit arithmetic. The LLM, adapter and client cannot supply or override tax rates, tax amounts or totals.
- **Tax rounding granularity is confirmed:** aggregate the taxable base for each distinct applicable tax treatment (tax category plus any explicitly configured order-type override/rate), calculate tax once for that aggregate, and round once at the category/treatment total. Do not round tax separately per menu item and then sum those rounded values.
- The jurisdictionally applicable rounding mode and precision must still be explicitly configured/validated; this decision does not silently select HALF_UP, HALF_EVEN or another mode. Discount allocation is confirmed: item-specific discounts stay on their own lines; order-level promotions are allocated proportionally across pre-discount line amounts for explicitly eligible items. Residual minor units use a deterministic largest-remainder method with a stable tie-break. Eligibility must be explicit in server-owned promotion rules. Tax is then calculated on post-discount taxable bases, grouped and rounded once per distinct treatment. Jurisdictional rounding mode/precision remains open and must not be guessed.
- This records the product policy only. It does not authorize runtime exposure, migration, production activation or deployment.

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


Detailed restaurant tax-policy scope, immutable versioning, category/treatment resolution, jurisdictional rounding configuration and Quote snapshot requirements are defined in ADR-016.
