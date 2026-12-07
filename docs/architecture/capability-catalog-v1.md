# EatHub Capability Catalog — v1

- Status: Proposed registry allow-list; not an implementation inventory
- Contract major: `1`
- Date: 2026-12-06
- Standard: `capability-contract-standard.md`
- Schema: `contracts/v1/capability-contracts.schema.json`

## 1. Reading this catalog

Every row describes a proposed canonical capability contract. `Proposed` means the contract is designed but not necessarily implemented, routed, enabled or exposed to any provider. A capability must not be published until its handler, policy, audit, idempotency and tests meet the acceptance gates.

Actor types: `anonymous_customer`, `customer`, `restaurant_member`, `platform_operator`, `system`.

Risk: low/medium/high/critical. Confirmation: none/explicit_user/operator. Tenant mode: public/table_session/required/platform.

## 2. Data disclosure purpose

Every capability output is disclosed only for its declared purpose and the current actor/channel context, consistent with ADR-013. Initial purposes are:
- Restaurant discovery/profile: help a customer discover and select a restaurant.
- Public menu: help a customer inspect and select currently published menu items.
- Table context: establish the selected restaurant/table context for the current visit.
- Customer identity: link or verify a customer-controlled identity; never infer identity.
- Cart/checkout: prepare, quote and submit the customer's explicitly requested order.
- Order status/cancellation: let an authorized customer understand or request a permitted change to their own order.

These purposes are not blanket consent for marketing, profiling, cross-restaurant analytics, or unrelated CRM access.

## 3. Public discovery and menu

| Capability | Effect / risk | Actors | Tenant mode | Required scope | Confirmation | Idempotency | Data |
|---|---|---|---|---|---|---|---|
| `restaurant.discover` | read / low | anonymous_customer, customer | public | — | none | n/a | public |
| `restaurant.get_profile` | read / low | anonymous_customer, customer | public | — | none | n/a | public |
| `menu.get_public` | read / low | anonymous_customer, customer | public | — | none | n/a | public |
| `menu.search_items` | read / low | anonymous_customer, customer | public | — | none | n/a | public |
| `menu.get_item` | read / low | anonymous_customer, customer | public | — | none | n/a | public |

Rules:
- Restaurant discovery/profile returns only an explicit public projection.
- Public menu DTOs must exclude internal costs, recipe data, inventory balances, supplier data, staff data, customer data and unpublished menu items.
- Availability is a server-owned hint at read time; quote creation revalidates it.
- Public capabilities do not accept authoritative `business_id`; use public slug or server-resolved opaque public reference.

## 4. QR table context and customer identity

| Capability | Effect / risk | Actors | Tenant mode | Required scope | Confirmation | Idempotency | Data |
|---|---|---|---|---|---|---|---|
| `table.resolve_context` | read / medium | anonymous_customer, customer | table_session | valid QR resolver/session | none | server_deduplicated | confidential |
| `customer.resolve_identity` | read/write / high | customer | table_session or required | customer identity policy | explicit_user | required | restricted |

Rules:
- QR resolution returns safe restaurant/table display context and a short-lived session reference; it does not authenticate a customer or grant order-history access.
- `table.resolve_context` is an adapter/bootstrap capability invoked by the QR resolver before LLM dispatch; it is not exposed as a model-callable tool.
- Raw QR tokens and one-time handoff codes are intercepted and consumed by trusted adapter code before model dispatch; neither the session bearer credential nor the handoff secret enters model prompts, tool outputs or conversation history.
- QR token is opaque, high entropy, revocable and never echoed in output.
- `customer.resolve_identity` may resolve an already-linked identity or begin a proof-of-control flow. It MUST NOT merge accounts or treat entered phone number, provider username, display name or model inference as proof.
- During QR checkout, the order captures first name, last name and phone as an immutable order snapshot. The customer may remain anonymous if no verified account link exists. OTP requirements remain a separate product/security decision.

## 5. Cart and checkout

| Capability | Effect / risk | Actors | Tenant mode | Required scope | Confirmation | Idempotency | Data |
|---|---|---|---|---|---|---|---|
| `cart.create_draft` | write / medium | anonymous_customer, customer | table_session | valid table session | none | required | confidential |
| `cart.update` | write / medium | anonymous_customer, customer | table_session | draft ownership/session binding | none | required | confidential |
| `checkout.create_quote` | write / high | anonymous_customer, customer | table_session | draft ownership/session binding | none | required | confidential |
| `checkout.confirm` | write / high | anonymous_customer, customer | table_session | valid quote + session binding | explicit_user | required | restricted |

Rules:
- Draft writes are session-scoped, bounded and rate-limited.
- The server calculates price, taxes/fees where configured, discounts, availability and total. LLM-generated totals are ignored.
- Quote is immutable, expiring, currency-bound and includes line snapshots, price/menu version, totals and quote hash.
- Confirmation is a distinct capability and must bind explicit customer consent to exact quote ID/version/hash and the displayed summary.
- Submission creates the order once, initially `UNPAID`; payment is made directly to the restaurant in person. EatHub does not collect money in V1.
- `checkout.confirm` must not imply restaurant acceptance. The returned state is submitted/awaiting restaurant confirmation until a persisted restaurant acceptance transition exists.

## 6. Order access and cancellation

| Capability | Effect / risk | Actors | Tenant mode | Required scope | Confirmation | Idempotency | Data |
|---|---|---|---|---|---|---|---|
| `orders.get_status` | read / medium | customer, anonymous_customer | table_session or required | ownership/session-bound order access | none | n/a | confidential |
| `orders.cancel` | write / high | customer, restaurant_member | required or table_session | order ownership OR restaurant order-management permission | explicit_user | required | confidential |

Rules:
- Order ID/reference alone is not authorization. Resolve tenant and verify submitting actor/session or restaurant membership.
- Customer cancellation is allowed only within the domain cancellation policy and permitted order states; policy must be checked server-side.
- Restaurant cancellation uses a separate actor path and required restaurant permission; do not let the customer actor impersonate restaurant staff.
- Customer-safe status output excludes staff notes, payment audit internals, customer balances, private phone details and unrelated tenant data.
- Payment state remains separate from order lifecycle. Customer text such as “I paid” never marks an order paid.

## 7. Operator and platform namespaces

The following are namespace families, not wildcard capabilities:
- `restaurant_ops.*`
- `platform_admin.*`

No wildcard entry or blanket scope is allowed. Each concrete operation must declare:
- exact actor type and tenant mode;
- required permission/scope;
- risk and confirmation level;
- resource and tenant ownership checks;
- audit fields and data classification;
- idempotency and concurrency behavior for writes;
- whether a human operator confirmation is mandatory.

Platform operations require a distinct platform principal and separate policy domain. Restaurant membership, provider identity, model context or Django superuser status must not silently grant platform authority.

## 8. Registry metadata example

The following is illustrative metadata for a public menu read; it is not evidence that a runtime registry exists.

```json
{
  "id": "menu.search_items",
  "version": "1.0.0",
  "effect": "read",
  "risk": "low",
  "allowed_actor_types": ["anonymous_customer", "customer"],
  "tenant_mode": "public",
  "required_scopes": [],
  "confirmation": "none",
  "idempotency": "not_applicable",
  "data_classification": "public",
  "allowed_disclosure_purposes": ["customer_restaurant_discovery"],
  "audit": {"event_class": "capability.read", "fields": ["capability", "version", "actor_type", "correlation_id", "outcome"]},
  "rate_limit_class": "public_read",
  "availability": "proposed"
}
```

## 9. Publication order

Recommended first vertical slice:
1. `restaurant.discover`
2. `restaurant.get_profile`
3. `menu.get_public`
4. `menu.search_items`
5. `menu.get_item`
6. `table.resolve_context`
7. `cart.create_draft`
8. `cart.update`
9. `checkout.create_quote`
10. `checkout.confirm`
11. `orders.get_status`

This order intentionally starts with public read-only capabilities, then introduces table-session writes and quote-bound checkout. `customer.resolve_identity` is published only after a proof-of-control design is implemented and tested. Operator and platform capabilities remain unpublished until the private API/CLI parity and authorization work is complete.

## 10. Mapping to adapters

REST, MCP and Bot adapters may use different wire-level names and response wrappers, but each must map to the same canonical capability ID/version and Application handler. Adapter-specific schemas may add protocol-required wrapper fields only; they may not change business inputs, policy, pricing, state transitions or error semantics.

A provider limitation changes that adapter's availability status, not the canonical business contract.
