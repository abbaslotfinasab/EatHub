# ADR-014: Customer identity data for QR checkout

- Status: Proposed — product decision confirmed; implementation details require review
- Date: 2026-12-05
- Related: ADR-008, ADR-009, ADR-010, ADR-013

## Context

A guest scans a restaurant/table QR code and places an order through a supported AI channel. EatHub needs reliable contact details attached to the order without treating a QR code or an AI-provider identity as proof of the customer's identity.

## Decision

1. QR-originated customer checkout requires the customer to provide first name, last name, and phone number before final order submission.
2. The values are collected through the active channel's supported interaction flow and submitted to the server as explicit customer-provided data.
3. The server validates and normalizes the values, applies restaurant/tenant scope from the resolved table session, and stores all three values as an immutable customer-contact snapshot on the submitted order. An implementation may additionally link or create a CRM Customer record, but that link must not replace the order snapshot or change historical order contact details.
4. A phone number entered by the customer is contact information, not proof of control of that number. OTP verification is a separate policy and may be required for sensitive post-order actions, account linking, or risk-based cases.
5. The AI model must not invent, infer, or silently fill customer identity fields. Missing or invalid fields must be requested from the customer.
6. Customer data is minimized, access-controlled, redacted from routine logs, and handled under the retention policy defined by ADR-013.

## Consequences

- The quote/consent/submit flow must bind the customer details to the order being submitted.
- Channel adapters must support collecting the required fields or hand off to a supported secure collection flow; they must not implement independent validation rules.
- Idempotent retries must not create duplicate customers or orders, and must not overwrite an existing order's customer snapshot without an explicit business rule.
- The system must distinguish unverified phone numbers from verified phone numbers.
- Existing authenticated ERP customer flows remain compatible until parity and migration are separately approved.

## Acceptance criteria

- Server-side validation enforces first name, last name, and phone number for QR-originated checkout.
- The submitted order retains an immutable snapshot of all three customer-provided fields, independent of later CRM profile edits.
- Tenant and table-session context are resolved independently of customer-supplied values.
- AI-generated values cannot satisfy required identity fields without explicit customer confirmation.
- Logs, traces, and audit events do not expose raw phone numbers unnecessarily.
- Tests cover missing/invalid data, duplicate submission, unverified phone numbers, order snapshot immutability, and cross-tenant/table-session attempts.

## Not decided here

OTP vendor, exact verification triggers, legal retention periods, customer account creation/linking, and production rollout are not authorized by this ADR.
