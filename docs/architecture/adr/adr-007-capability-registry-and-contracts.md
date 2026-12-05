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

Initial capability families:
- `public_menu.*`
- `table_session.*`
- `customer_order.*`
- `sales.order.*`
- `menu.*`
- `customer.*`
- `inventory.*`
- `purchase.*`
- `financial.*`
- `platform.*` (separate platform-admin policy domain)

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
