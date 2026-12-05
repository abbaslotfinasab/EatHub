# ADR-015: Online payment provider boundary

- Status: Proposed — online payment scope confirmed; provider and implementation require review
- Date: 2026-12-05
- Related: ADR-007, ADR-008, ADR-009, ADR-013, ADR-014

## Context

EatHub V1 includes online payment for QR-originated orders. Payment-provider details vary by market and merchant contract. Provider-specific behavior must not leak into the shared ordering capability or channel adapters.

## Decision

1. Online payment is in V1 scope.
2. Payment integration is provider-agnostic at the application boundary. A Payment Provider adapter translates a canonical EatHub payment contract to a specific gateway.
3. The server creates and persists a payment attempt tied to an immutable order quote/order reference before redirecting or handing the customer to the provider.
4. A browser redirect or client-supplied success flag is never sufficient evidence of payment.
5. Payment success is established only after server-side verification with the provider and/or a cryptographically authenticated provider webhook, according to the provider's documented protocol.
6. Callback/webhook processing is authenticated, replay-resistant, idempotent, tenant-scoped, and auditable. Duplicate, delayed, out-of-order, and contradictory events are handled explicitly.
7. Order/payment state transitions are enforced by the shared application core. Channel adapters cannot mark orders paid.
8. The payment amount and currency are derived from the server-side quote. The client, model, and provider return parameters cannot override them.
9. Secrets and sensitive payment data are not stored in logs. Card data is handled by the provider's hosted/approved flow; EatHub does not store raw card credentials.
10. A failed, expired, or abandoned payment does not produce a paid order. Retry and reconciliation policies must be explicit.

## Canonical lifecycle (conceptual)

QUOTE_CONFIRMED → PAYMENT_PENDING → PAYMENT_VERIFIED → ORDER_CONFIRMED

Failure/expiry paths remain distinct and must not be collapsed into a successful order state. Exact state names and transactional boundaries are implementation decisions.

## Consequences

- A provider-neutral Payment capability and provider adapter contract are required.
- Payment attempts, provider references, idempotency keys, verification outcomes, and audit events must be persisted.
- Webhook endpoints require signature/authentication verification, replay protection, rate limiting, and safe retry semantics.
- Reconciliation is required for uncertain outcomes and provider outages.
- A restaurant's payment configuration is tenant-scoped and must never be selected from model-generated input.
- The actual gateway is selected only after market, merchant onboarding, fees, settlement, refund, and operational requirements are checked.

## Acceptance criteria

- No client redirect alone can transition an order to paid.
- Duplicate callbacks cannot double-confirm or double-charge an order.
- Amount/currency mismatch is rejected and audited.
- Tenant isolation is enforced for payment configuration and callbacks.
- Failure, timeout, refund, and reconciliation paths are covered by tests.
- Payment provider outages do not corrupt order state.

## Not decided here

Specific gateway/vendor, supported currencies, split settlement, tips/service charges, refunds policy, chargebacks, and production credentials are not decided or authorized by this ADR.
