# ADR-007: Canonical Capability Registry and Versioned Contracts

- Status: Proposed
- Date: 2026-12-05
- Context: ARCH-07.01 As-Is audit; `docs/architecture/eathub-target-architecture.md`

## Context

Current REST routes expose useful module operations but do not form one canonical cross-channel contract. MCP, bots, REST and CLI must not independently implement business logic or diverge in authorization, validation, pricing or state transitions.

## Decision

Introduce a Capability Registry in the existing Django modular monolith. Each capability declares:
- stable namespaced identifier and semantic version
- purpose and actor classes allowed
- input/output schema and normalized error contract
- application handler/use case
- required tenant/resource scope and policy
- confirmation/consent requirement
- idempotency requirement and replay semantics
- audit classification and data sensitivity
- deprecation/sunset policy

The registry is metadata and dispatch, not a second business logic layer. Handler implementations call existing Application use cases and domain services. The registry must not call ORM directly.

Contract versioning:
- Additive optional fields may remain within a compatible minor revision.
- Removing/renaming fields, changing meaning, authorization semantics or state transitions requires a new major contract version.
- Every request and audit record stores the resolved capability version.
- Adapters negotiate or explicitly pin supported versions; no silent coercion across incompatible versions.

Initial canonical customer-facing capability catalogue is specified in:
- `docs/architecture/capability-catalog-v1.md`
- `docs/architecture/capability-contract-standard.md`
- `docs/architecture/contracts/v1/`

Initial canonical IDs include:
- `restaurant.discover`, `restaurant.get_profile`
- `menu.get_public`, `menu.search_items`, `menu.get_item`
- `table.resolve_context`
- `customer.resolve_identity`
- `cart.create_draft`, `cart.update`
- `checkout.create_quote`, `checkout.confirm`
- `orders.get_status`, `orders.cancel`

Legacy module families such as inventory, purchase, financial and sales remain internal domain/application boundaries until each concrete capability receives an explicit contract and policy. `restaurant_ops.*` and `platform_admin.*` are namespace families only; wildcard registration is forbidden. Platform operations use a separate platform-admin policy domain.

## Consequences

Positive:
- One policy and application path for every channel.
- Contract tests can run without provider-specific infrastructure.
- New channels are thin protocol adapters.

Costs:
- Registry metadata and contract governance become required.
- Existing APIs need gradual mapping; not every endpoint is ready to be exposed as a capability.
- Schema compatibility and deprecation need release discipline.

## Rejected alternatives

1. Duplicate business logic in each adapter — rejected due to policy drift and inconsistent state.
2. Expose all Django views as tools — rejected because route structure is not a safe business contract.
3. Rewrite as microservices — rejected as unnecessary and risky before boundaries are proven.

## Implementation constraints

- Keep current modular monolith and database.
- Start with read-only public menu and the customer-order vertical slice.
- Preserve existing order idempotency behavior.
- Add contract, authorization, tenant-isolation and replay tests before provider exposure.
- No implementation or schema migration is authorized by this ADR alone.


## Contract catalogue alignment — ARCH-07.03

The proposed v1 naming, metadata, input/output DTOs, error model, pagination rules and adapter conformance requirements are defined by the ARCH-07.03 contract documents listed above. These documents refine this ADR without authorizing runtime implementation or endpoint exposure.
