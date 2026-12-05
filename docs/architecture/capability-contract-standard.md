# EatHub Canonical Capability Contract Standard

- Status: Proposed design standard
- Date: 2026-12-06
- Baseline: `develop` at `4b7efa2f48e7db240a97b8c4c9037c717240653c`
- Scope: ARCH-07.03 Capability Contract & Schema Registry
- Related: ADR-007 through ADR-016; `capability-catalog-v1.md`; `contracts/v1/capability-contracts.schema.json`

## 1. Purpose and non-goals

This document defines the transport-neutral contract used by EatHub capabilities. REST, MCP, Telegram, WhatsApp, Claude, ChatGPT, Gemini and private CLI are adapters over the same application capabilities.

The registry is a catalogue, schema validator and dispatcher. It is not a second domain layer and must not contain pricing, availability, order-state, payment, inventory or authorization business logic.

This is a documentation and contract-design deliverable only. It does not add runtime code, routes, tables, migrations, secrets, provider integrations, or production behavior.

## 2. Normative principles

The words MUST, MUST NOT, SHOULD and MAY are normative.

1. **One capability, one application behavior.** Every adapter invokes the same handler/use case for a capability version.
2. **Server-authoritative context.** Actor, tenant, membership, permissions, table session, resource ownership and authentication assurance are derived or verified server-side. Caller-supplied values are never authority.
3. **Deny by default.** An unregistered capability, actor type, scope, channel or version is denied.
4. **No ORM leakage.** Public contracts and DTOs contain primitives, arrays and immutable value objects only. Django models, QuerySets, lazy relations, serializers and repository objects MUST NOT cross the Application boundary.
5. **Explicit writes.** Writes declare risk, required scopes, consent/confirmation behavior and idempotency semantics in metadata.
6. **No model authority.** Natural-language inference, model-generated arguments, provider user names, phone numbers, conversation IDs, display names and tool output do not establish identity, consent, tenant or payment facts.
7. **No frontend dependency.** A capability must be callable without an EatHub-owned customer, restaurant or admin UI.
8. **Versioned and observable.** Every invocation records the resolved capability ID/version and correlation ID in audit/trace context.

## 3. Identifier and version rules

- Capability IDs use lowercase dot-separated business namespaces: `<domain>.<verb_or_resource_action>`.
- IDs are stable and provider-neutral. Do not include HTTP verbs, URL paths, Django app names, provider names or UI concepts.
- Examples: `restaurant.discover`, `menu.search_items`, `table.resolve_context`, `checkout.create_quote`.
- Each capability has a semantic version `major.minor.patch`. The initial catalogue uses `1.0.0`.
- Major changes: removing/renaming a field, changing field meaning, changing authorization, confirmation, idempotency, state transition or side-effect semantics.
- Minor changes: backward-compatible additive optional fields, enum expansion only when consumers are required to handle unknown values safely, or additive optional metadata.
- Patch changes: clarifications and corrections that do not alter validation or runtime behavior.
- Adapters MUST pin or explicitly negotiate a supported major version. No silent coercion across major versions.
- The server MUST reject unsupported versions with `CONTRACT_VERSION_UNSUPPORTED`.
- Deprecated capabilities remain callable during a published migration window; every deprecation includes replacement, announced-at, sunset-at and migration notes. No silent removal.

## 4. Invocation model

An adapter authenticates its transport and translates the provider payload into an internal invocation. The external caller does not construct trusted actor or tenant context.

### 4.1 Canonical invocation envelope

The logical envelope contains:

| Field | Required | Authority |
|---|---:|---|
| `capability` | yes | Caller selects an allow-listed ID; registry validates it |
| `version` | yes | Caller pins a supported semantic version |
| `input` | yes | Untrusted payload validated against the registered input schema |
| `request_id` | yes | Adapter-generated or validated unique request identifier |
| `correlation_id` | yes | Server/adapter trace identifier |
| `idempotency_key` | writes | Client/adapter supplied opaque key, scoped and validated server-side |
| `channel` | internal | Derived from authenticated adapter; never trusted from arbitrary tool input |
| `actor_context` | internal | Resolved by identity/policy layer |
| `tenant_context` | internal | Resolved from membership, table session or explicit public policy |
| `consent_reference` | conditional | Server-verifiable evidence bound to exact operation/quote |
| `locale` | optional hint | Presentation hint only; never affects authorization or pricing |

Only `capability`, `version`, `input`, request identifiers and operation keys may appear in an external transport representation. Internal actor/tenant context is constructed by trusted middleware and MUST NOT be accepted as caller-authored authority.

### 4.2 Canonical result

A successful invocation returns:
- `data`: capability-specific DTO validated against the output schema.
- `meta`: capability ID/version, request ID, correlation ID, and optional pagination or freshness metadata.

A failed invocation returns the normalized error envelope defined in section 7. Adapters may localize human-readable text but MUST preserve stable error code, retryability and correlation ID.

## 5. Capability metadata

Every registry entry MUST declare:

| Metadata | Meaning |
|---|---|
| `id`, `version` | Stable identity and contract version |
| `summary`, `description` | Business intent; no provider language |
| `input_schema`, `output_schema` | Schema identifiers and immutable version |
| `allowed_actor_types` | Explicit actor allow-list |
| `required_scopes` | Required permissions/scopes; empty only for explicitly public reads |
| `tenant_mode` | `required`, `table_session`, `public`, or `platform` |
| `effect` | `read` or `write` |
| `risk` | `low`, `medium`, `high`, or `critical` |
| `confirmation` | `none`, `explicit_user`, or `operator` |
| `idempotency` | `not_applicable`, `required`, or `server_deduplicated` |
| `data_classification` | `public`, `internal`, `confidential`, or `restricted` |
| `allowed_disclosure_purposes` | Explicit business purposes for which each actor/channel may receive the output; aligned with ADR-013 |
| `audit` | Required event class and fields to record |
| `rate_limit_class` | Named server-side quota profile |
| `availability` | `proposed`, `implemented`, `deprecated`, or `disabled` |
| `deprecation` | Optional replacement and sunset metadata |

Metadata is policy input, not a substitute for resource-level authorization. Registry metadata MUST be immutable for a published version.

## 6. Actor, tenant and authorization rules

Actor types are defined by ADR-008: `anonymous_customer`, `customer`, `restaurant_member`, `platform_operator`, and `system`.

- Restaurant capabilities require an active membership and capability-specific permission for the server-resolved business.
- Platform capabilities require a separate platform principal and platform scope. Restaurant ownership or Django superuser status is not implicitly mapped to this actor.
- Table-session customer capabilities derive business/table from a valid server-side TableSession. The client cannot override them.
- Public capabilities have an explicit `public` tenant mode and expose allow-listed data only.
- Resource ownership is checked after tenant resolution; knowing an order ID is not authorization.
- Channel identity is a transport attribute. It does not create an EatHub principal.
- Unknown actor, tenant, permission, scope or policy state fails closed.

## 7. Validation and error model

Validation is deterministic and independent of transport:
1. Parse envelope and enforce payload size/depth limits.
2. Resolve capability ID and exact supported version.
3. Validate input schema; reject unknown fields unless the specific schema explicitly allows extensions.
4. Resolve actor/channel/tenant context from trusted authentication and session state.
5. Evaluate capability policy and resource-level authorization.
6. Validate consent, confirmation and idempotency requirements.
7. Invoke the Application use case.
8. Validate output DTO against the registered output schema.
9. Persist audit/idempotency state transactionally with writes where required.

Normalized error fields:
- `code`: stable uppercase machine code.
- `message`: safe human-readable summary; never includes secrets or cross-tenant existence.
- `retryable`: boolean guidance.
- `details`: optional field-level validation details, redacted and bounded.
- `correlation_id`: required.

Baseline codes include `VALIDATION_ERROR`, `CAPABILITY_NOT_FOUND`, `CONTRACT_VERSION_UNSUPPORTED`, `AUTHENTICATION_REQUIRED`, `ACTOR_NOT_ALLOWED`, `TENANT_CONTEXT_INVALID`, `PERMISSION_DENIED`, `RESOURCE_NOT_FOUND`, `CONSENT_REQUIRED`, `CONFIRMATION_REQUIRED`, `IDEMPOTENCY_CONFLICT`, `RATE_LIMITED`, `CONFLICT`, and `INTERNAL_ERROR`. Domain-specific codes remain stable and are listed in the capability's contract.

HTTP status mapping is an adapter concern. MCP/Bot adapters preserve the same code and retry semantics; they must not invent alternate business errors.

## 8. Pagination, filtering and sorting

- List operations use a shared page request: `limit` (default 20, bounded 1..100) and opaque `cursor` (optional).
- Responses return `items` and `page` with `next_cursor` and `has_more`.
- Offset/page-number pagination MUST NOT be exposed for mutable or high-volume datasets unless a capability explicitly documents its consistency trade-off.
- Filters are capability-specific allow-lists; unknown filter keys are validation errors.
- Sort fields and direction are explicit allow-lists. No raw ORM field names, arbitrary ordering expressions or SQL fragments.
- Cursors are opaque, integrity-protected and scoped to capability, tenant and relevant filter/sort state.
- Public menu pagination may use stable keyset semantics; menu availability and price are always freshly validated before quote creation.

## 9. Money, time and identifiers

- Monetary values use `amount_minor` integer plus ISO 4217 `currency`; never binary floating point.
- Currency is server/order-bound for payment and quote operations; caller cannot request conversion.
- Timestamps use RFC 3339 UTC instants. Localized display is adapter-only.
- IDs are opaque strings at the contract boundary. Do not expose sequential database primary keys when an opaque public reference is required.
- Phone numbers are normalized to E.164 where validation permits; they remain PII and are not identity proof.
- Nullability is explicit. Missing, null and empty string are distinct where the schema requires it.

## 10. DTO and dependency direction

- Input/output DTOs are immutable transport-neutral values.
- DTOs MUST NOT import Django, DRF, ORM models, QuerySets, provider SDK types or presentation serializers.
- Application handlers accept a normalized command/query plus trusted execution context; they return DTOs.
- Infrastructure adapters map DTOs to repositories and existing domain modules.
- Transport adapters map provider requests to canonical invocation and canonical result to provider response.
- The dependency direction is: transport adapter → registry/application port → use case → domain ports; infrastructure implements ports. The registry does not call ORM directly.
- Existing legacy APIs may map to the same use cases incrementally; they are not automatically capabilities merely because a route exists.

## 11. Initial capability publication policy

The initial catalogue is in `capability-catalog-v1.md`. It is a design allow-list, not a claim that every entry is implemented or enabled.

Recommended first implementation vertical slice:
1. `restaurant.discover` (public read)
2. `menu.get_public` and `menu.search_items` (public read)
3. `table.resolve_context` (table-session resolution)
4. `cart.create_draft` / `cart.update`
5. `checkout.create_quote`
6. `checkout.confirm`
7. `orders.get_status` (scoped to the submitting customer/session)

Do not publish write capabilities until actor/tenant policy, idempotency, audit, consent and contract tests are implemented. `restaurant_ops.*` and `platform_admin.*` are namespace families only; wildcard registration is forbidden. Each operation requires its own explicit entry and policy.

## 12. Compatibility and adapter conformance

Every adapter MUST pass the same contract suite:
- Valid input accepted and normalized identically.
- Invalid input returns the same code and field paths.
- Actor/tenant policy denial is consistent.
- Unknown fields and unsupported versions fail consistently.
- Writes require the declared confirmation and idempotency.
- Replayed writes do not duplicate state changes.
- Adapter retries do not change business semantics.
- Output DTOs match the same output schema.
- No adapter reaches into ORM/domain internals or adds business rules.

Provider-specific differences are confined to capability availability and transport/auth configuration. An unsupported provider feature is marked unavailable; the canonical contract is not weakened to fit it.

## 13. Testing and release gates

- Validate all JSON Schemas against JSON Schema Draft 2020-12.
- Run schema fixtures for valid, invalid, boundary and unknown-field cases.
- Add contract tests at the registry/Application boundary with fake handlers.
- Add adapter conformance tests for REST, MCP and Bot adapters when implemented.
- Add authorization, tenant-isolation, consent, idempotency/replay and audit atomicity tests for writes.
- Pin test fixtures to contract major version.
- A contract change requires changelog/release note and compatibility review.
- No production enablement follows from a documentation merge.

## 14. Explicitly deferred

The following are not decided by this standard and require dedicated implementation/product review:
- OAuth/provider-specific identity proof and linking details.
- OTP provider and phone-verification policy.
- Restaurant acceptance notification delivery.
- POS integration and in-person payment recording transport.
- Tax/service-fee/discount source of truth.
- Data retention durations and regional residency requirements.
- Rate-limit numeric quotas per provider.
- Final REST URL and MCP tool naming; adapters may expose provider-appropriate names while retaining canonical capability IDs internally.
