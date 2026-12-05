# ADR-015: Customer payment at the restaurant

- Status: Proposed — product decision confirmed; implementation details require review
- Date: 2026-12-05
- Related: ADR-007, ADR-008, ADR-009, ADR-013, ADR-014

## Context

EatHub V1 supports QR-originated customer ordering. The customer pays the restaurant in person, outside EatHub's payment rails. EatHub records and manages the order and its payment status, but does not collect, process, hold, or settle the customer's money.

## Decision

1. Customer payment is made directly to the restaurant in person (for example, at the counter or at the table, according to the restaurant's own process).
2. Online checkout, payment gateway integration, card collection, wallet funding, escrow, split settlement, and EatHub-mediated payment collection are out of V1 scope.
3. The server calculates and stores the authoritative order total in the immutable quote. The quote is an amount due to the restaurant, not a payment authorization or payment transaction.
4. The order lifecycle must distinguish order submission/acceptance and preparation states from payment status. Payment status may include UNPAID, PAID, and, if required, PAYMENT_STATUS_UNKNOWN.
5. Payment status must not be inferred from order submission, order acceptance, preparation, or fulfillment completion.
6. If the restaurant records that an in-person payment was received, that action must be performed by an authenticated restaurant actor with the required tenant-scoped permission and an audit record. The source of that assertion must be retained (actor, time, method/reference where applicable).
7. Customer-facing channels may display the restaurant's payment instructions and the current recorded payment status. They cannot mark an order paid based on customer text or model inference.
8. No payment-provider adapter, payment webhook, payment attempt, or gateway credentials are required for this V1 scope.
9. Any future online payment capability requires a new product decision and ADR covering provider onboarding, payment lifecycle, reconciliation, refunds, disputes, security, and regulatory responsibilities.

## Consequences

- Restaurant operations need a secure capability to record/reconcile in-person payment, unless an equivalent audited capability already exists and passes architecture review.
- Order and payment state must remain separate so an order can be accepted while still unpaid.
- The customer quote must clearly communicate the amount due and that payment is made directly to the restaurant.
- Reporting must not count an order as paid merely because it was submitted or accepted.
- EatHub does not become a merchant of record or payment intermediary under this decision.

## Acceptance criteria

- QR checkout never redirects the customer to an EatHub payment gateway.
- No payment-provider credentials, payment attempt, or payment webhook are required for V1.
- New orders are unpaid by default unless an authorized restaurant-side record proves payment was received.
- Only an authorized restaurant actor or trusted existing restaurant payment integration can record payment receipt.
- Payment status changes are tenant-scoped, idempotent where applicable, and auditable.
- Customer channels cannot self-assert payment completion.

## Not decided here

Whether payment is taken at the counter or table, accepted in-person methods (cash/card/POS), whether the restaurant records payment through an existing POS integration or a private EatHub capability, and any future online-payment scope are not decided here.
