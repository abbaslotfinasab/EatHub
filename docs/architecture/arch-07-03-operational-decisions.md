# ARCH-07.03 — Recommended Operational Decisions

**Status:** Proposed recommendations for product/architecture review  
**Scope:** V1 restaurant-operated payment recording and customer identity  
**Authority:** This document proposes defaults; it does not authorize implementation or production changes.

## 1. Payment recording transport

### Recommendation: private operator capability first; POS adapters later

Implement one private application capability, `RecordInPersonPayment`, exposed initially through a secured operator API and a private operator tool/AI adapter where appropriate.

- The operator API is the stable contract and source of authorization.
- A restaurant operator or authorized staff member records the fact that the restaurant received cash/card.
- A private AI/bot channel may invoke the capability only with an authenticated staff identity, resolved tenant membership, and `PAYMENTS_MANAGE`; the model itself is never an actor or source of authority.
- A trusted POS adapter can call the same capability later using a tenant-bound service identity and signed/authenticated integration credentials.
- No separate POS business logic, no POS credentials in model context, and no customer-facing tool for recording payment.
- Do not build a staff dashboard or new frontend to support this workflow.

**Why:** This provides a single auditable settlement boundary without making V1 dependent on each restaurant's POS vendor. It also avoids allowing natural-language messages to mutate financial state directly.

## 2. Counter vs table payment

### Recommendation: support both as restaurant operations, but do not encode payment location into settlement semantics in V1

The product promise is pay directly to the restaurant, in person. Whether the customer pays at the counter or a staff member collects at the table is a restaurant workflow choice, not a different payment rail.

- Keep V1 receipt methods to `CASH` and `CARD`, recorded by authorized staff.
- Do not add a mandatory payment-location field to the financial settlement model unless an operational reporting requirement is demonstrated.
- If a restaurant needs counter/table instructions, expose them as restaurant configuration/instructions, not as separate payment states.
- Do not claim a card payment succeeded based on a customer statement; only a trusted staff/POS actor can record it.

## 3. Customer phone verification

### Recommendation: collect phone number at checkout; do not make OTP a V1 checkout prerequisite

The required checkout identity snapshot remains first name, last name, and phone number.

- Store the entered values as order-time customer details; do not treat them as verified account identity.
- Do not block a table order on OTP in V1 unless abuse evidence or a concrete notification requirement makes it necessary.
- Require stronger verification before account linking, changing a phone number on an existing customer profile, accessing order history across sessions, or other sensitive cross-session actions.
- Do not send sensitive order data to a phone number solely because it was typed at checkout.
- Rate-limit repeated order submissions and abuse independently of OTP.

**Why:** QR table context plus explicit quote consent is sufficient to create an order snapshot; OTP adds delivery cost and checkout friction without proving the person is entitled to control the table or payment. Phone ownership verification is a separate capability.

## 4. Payment methods and settlement scope

- V1: full settlement only, CASH or CARD received directly by the restaurant.
- No split payments, partial payments, online gateway, wallet settlement through this capability, refunds, chargebacks, tips, or EatHub-held funds.
- The amount recorded must exactly equal the server-calculated outstanding amount.
- Any mismatch or already-paid order requires operator review; no silent adjustment.
- Existing `CUSTOMER_ACCOUNT` wallet settlement remains a separate legacy capability and must not be conflated with restaurant cash/card receipt.

## 5. Receipt evidence and idempotency

### Recommendation: extend existing append-only payment audit only if it can represent a receipt unambiguously; otherwise add a dedicated receipt record

Before schema design, verify whether `OrderPaymentEvent` can carry all mandatory evidence without ambiguous overloaded metadata. A successful in-person receipt must preserve at minimum:

- order and tenant identity;
- amount and currency;
- method (CASH/CARD);
- trusted actor or service principal;
- receipt idempotency key and canonical request fingerprint;
- event timestamp;
- optional restaurant/POS reference;
- before/after payment state.

The order state update, idempotency record, and immutable receipt evidence must commit atomically. Duplicate replay with the same key and same fingerprint returns the original result. Same key with a different fingerprint conflicts. A second key against an already-paid order must not create another receipt.

Do not weaken or mutate historical payment events to retrofit the new contract.

## 6. PII retention and masking

- Collect only first name, last name, and phone required for the order flow.
- Mask phone numbers in routine logs, analytics, support output, and operator summaries; reveal full phone only to roles with a justified operational need.
- Never include QR secrets, full phone numbers, or customer data in error text, traces, or model prompts unless required for the immediate authorized task.
- Retention duration must be set after legal/accounting requirements for the operating jurisdiction and restaurant contract are reviewed. Do not invent a fixed retention period in this architecture document.
- Support deletion/anonymization workflows where legally permitted while preserving legally required financial/audit records.

## 7. Recommended V1 defaults summary

| Decision | Recommended default |
|---|---|
| First payment-recording transport | Private operator API / private operator tool |
| POS support | Later adapter to the same capability |
| Payment location | Counter or table, restaurant-configured workflow |
| In-person methods | CASH and CARD |
| Partial/split payment | Out of scope |
| Customer OTP at checkout | Not required by default |
| OTP for sensitive account actions | Required according to risk policy |
| Customer phone | Unverified order-time snapshot |
| Receipt audit | Immutable, atomic, idempotent |
| Retention period | Legal/accounting review required |

## 8. Review gates

These recommendations require product-owner and architecture review before implementation. If approved, implementation should proceed in a separate implementation ticket/PR with:
1. explicit decision acceptance;
2. schema and legacy-data impact assessment;
3. API contract and permission matrix;
4. threat model and abuse controls;
5. automated regression and concurrency tests;
6. staging rehearsal and rollback plan;
7. separate production authorization.

No application code, schema, API behavior, deployment, production configuration, or frontend changes are made by this proposal.
