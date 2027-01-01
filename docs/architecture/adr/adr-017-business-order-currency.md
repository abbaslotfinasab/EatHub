# ADR-017 — Business Default Currency and Immutable Order Currency

**Status:** Accepted
**Date:** 2026-12-29
**Decision owners:** EatHub product and architecture
**Scope:** Business configuration, order creation, payment recording, and legacy-order compatibility

## Context

Order monetary values are currently stored as decimal amounts without an authoritative ISO currency code on either Business or Order. A payment receipt cannot safely assert an amount in a currency inferred from a locale, country, address, or client request. Existing businesses also need a safe migration path that does not silently reinterpret historical amounts.

## Decision

1. Every Business has an explicit default currency represented by a validated ISO 4217 currency code.
2. Currency selection is required during creation of every new Business.
3. Existing Businesses without a configured currency remain unconfigured until an authorized business operator explicitly selects one. No currency is inferred or silently assigned.
4. A Business without a configured currency cannot create new orders. The application must return a clear, actionable validation error.
5. At order creation, the current Business default currency is copied to the Order as an immutable currency snapshot. The snapshot is authoritative for all later order totals, receipts, refunds where supported, exports, and financial reporting.
6. Changing a Business default currency affects only subsequently created orders. It never changes the currency snapshot of an existing order.
7. Historical orders created before this contract may retain a null/unknown currency marker. They must not be backfilled from current Business settings, locale, country, address, or payment method. Financial settlement requiring a known currency must be blocked for such orders pending an explicit, auditable reconciliation process.
8. Currency is server-resolved. Order creation and payment APIs/MCP tools must not accept a client-provided currency as authority or permit a caller to override the Business setting or order snapshot.
9. Amounts in payment receipts must use the order's currency and the exact server-calculated outstanding amount. Currency conversion is not implicit; no FX rate or conversion behavior is introduced by this ADR.
10. The currency snapshot is immutable after order creation, including through ORM updates, bulk updates, admin paths, and API/MCP mutations. Enforcement must be covered at the persistence boundary and by database-level protection where practical.

## Legacy and rollout requirements

- Add the Business default currency as nullable during the compatibility phase.
- Add the Order currency snapshot as nullable so historical rows remain explicitly unknown.
- Do not introduce a guessed default or mass backfill.
- Gate new order creation for Businesses whose default currency is null.
- Require currency selection in new Business onboarding and expose a deliberate, authorized update path for existing Businesses.
- Before making the field non-nullable in a future migration, demonstrate that every active Business has explicitly selected a supported currency and that legacy-order handling is documented.
- Ensure all order creation paths (REST, application services, MCP, and any internal adapters) take the snapshot from the persisted Business record in the same transaction as order creation.

## Payment boundary retained

This ADR does not expand payment rails. V1 in-person receipt recording remains full settlement by CASH or CARD from an authenticated restaurant operator with the required tenant membership and payment permission. Partial/split payments, online gateways, card-data collection, customer-originated payment claims, and refunds through the new receipt capability remain out of scope. CUSTOMER_ACCOUNT wallet settlement remains separate.

Generic lifecycle/status mutation must not be used to mark CASH/CARD orders paid. Payment state changes must flow through the dedicated, auditable settlement capability. The settlement record, idempotency evidence, order state transition, and immutable audit evidence must commit atomically.

## Required implementation and verification

1. Add validated ISO 4217 currency configuration to Business and onboarding/profile update contracts.
2. Add a nullable, immutable currency snapshot to Order and capture it on every order creation path.
3. Block order creation for unconfigured Businesses without affecting reads or safe historical operations.
4. Preserve null currency on legacy orders; explicitly block financial settlement where currency is unknown.
5. Close the generic CASH/CARD paid-status bypass while preserving the separate CUSTOMER_ACCOUNT wallet settlement path and legitimate non-settlement status corrections.
6. Implement the dedicated receipt record/capability with exact amount and currency, trusted actor/tenant resolution, row locking, canonical idempotency, and atomic readback.
7. Add migration, API, application, MCP, concurrency, authorization, and regression tests, including attempts to mutate an existing order's currency snapshot.
8. Rehearse the migration and rollback on non-production data before any production rollout.

## Consequences

- Businesses must explicitly configure a currency before accepting new orders.
- Existing historical orders remain readable but may be ineligible for new financial settlement until their currency is reconciled.
- Currency changes are prospective, not retroactive.
- Payment implementations gain an authoritative currency source and avoid ambiguous receipt amounts.
- No production or staging activation is authorized by this ADR.
