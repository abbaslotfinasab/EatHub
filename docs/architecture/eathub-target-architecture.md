# EatHub Target Architecture — AI-Native Ordering Infrastructure

- Status: Proposed target; architecture documentation only
- Date: 2026-12-05
- Depends on: ARCH-07.01 merged As-Is audit
- Product constraint: Zero Frontend
- V1 channels: ChatGPT, Claude, Gemini Apps Connected Apps via remote MCP (selected direction; POC gate), Telegram, WhatsApp

## 1. Executive decision

EatHub is a multi-tenant ordering and restaurant-operations infrastructure provider. It is not a consumer marketplace, delivery network, or restaurant-facing SaaS UI. EatHub owns the shared business capabilities, security, state, and integrations; AI applications and messaging channels are the user interfaces.

Retain the existing Django modular monolith and PostgreSQL. Introduce a transport-neutral Capability/Application boundary over existing module use cases. Do not split into microservices or replace the data model as a prerequisite.

## 2. Context and actors

Actors:
- Customer: anonymous public visitor or verified customer; may order only within a validated restaurant/table session or allowed public flow.
- Restaurant operator: owner/staff whose active membership and permissions scope every operation to a business.
- Platform operator: separately authenticated privileged actor; never inherits authority from restaurant membership.
- Channel provider: transport identity (ChatGPT, Claude, Gemini runtime, Telegram, WhatsApp); not an EatHub principal by itself.
- System worker: narrowly scoped service actor for asynchronous/retryable work.

Trust boundaries:
1. External provider/client → channel adapter (untrusted payload, replay possible).
2. Adapter → identity resolver (provider identity must be verified/linked).
3. Capability boundary → policy enforcement (tenant and permission resolution is server-side).
4. Application use case → existing domain modules and persistence.
5. Outbound provider APIs → delivery receipts/retries; never authoritative for order state.

## 3. Logical architecture

```mermaid
flowchart TB
  subgraph Channels["Experience / Transport Adapters"]
    C1["ChatGPT Remote MCP"]
    C2["Claude Remote MCP"]
    C3["Gemini Apps Connected App / Remote MCP"]
    C4["Telegram Bot + Webhook"]
    C5["WhatsApp Cloud API Webhook"]
    R["REST API"]
    CLI["Private Operator CLI"]
  end
  subgraph Core["EatHub Capability Core — Django Modular Monolith"]
    REG["Capability Registry + Versioned Schemas"]
    CTX["Request Context: Actor / Tenant / Channel / Correlation"]
    POL["Authentication + Policy + Consent"]
    APP["Application Use Cases"]
    DOM["Existing Domain Modules"]
    AUD["Audit + Idempotency + Outbox"]
  end
  DB[("PostgreSQL")]
  Q["Redis / Worker Runtime"]
  EXT["Provider APIs"]
  C1 --> REG
  C2 --> REG
  C3 --> REG
  C4 --> REG
  C5 --> REG
  R --> REG
  CLI --> REG
  REG --> CTX --> POL --> APP --> DOM --> DB
  APP --> AUD --> DB
  AUD --> Q
  Q --> EXT
```

All adapters translate protocol input into a normalized request envelope and invoke the same application capability. No adapter may access ORM models or implement pricing, inventory, authorization, order state transitions, or consent semantics.

## 4. Deployment view

Initial target remains a modular monolith deployment:
- Django/DRF API and Capability runtime.
- PostgreSQL as authoritative transactional store.
- Redis/Celery only for explicitly implemented asynchronous work; queue configuration alone is not evidence of business processing.
- Remote MCP endpoint hosted as an adapter/runtime boundary; it may share the Django process initially if lifecycle and protocol constraints permit, otherwise a thin separately deployed adapter calls the private application API.
- Telegram and WhatsApp webhook endpoints with signature/secret verification and durable inbox/deduplication.
- Private CLI uses the same application capabilities and privileged policy boundary.
- No React/Vite, customer UI, restaurant dashboard, platform-admin UI, or SPA routing in the final topology.

Do not force a microservice deployment. Separate processes only where protocol, scaling, isolation, or reliability requires it, while preserving one application contract.

## 5. Canonical request envelope

Every adapter constructs a validated envelope:
- capability name and contract version
- channel identifier and verified external subject
- external conversation/update identifier
- resolved EatHub actor (or explicitly anonymous public actor)
- server-resolved tenant context, if applicable
- validated TableSession reference, if applicable
- normalized input payload
- correlation/trace ID
- idempotency key for writes
- locale hint (non-authoritative)
- consent/confirmation reference for sensitive writes

Provider-supplied business IDs, table numbers, actor roles, prices, and permissions are hints at most; they are never authorization facts.

## 6. Capability lifecycle

1. Adapter authenticates provider request and validates transport envelope.
2. Identity resolver maps verified provider subject to an EatHub identity or anonymous session.
3. Tenant resolver validates membership or TableSession and derives business scope.
4. Capability registry validates capability version and JSON schema.
5. Policy engine checks actor type, tenant, permission, resource ownership, consent and confirmation requirements.
6. Application use case executes domain rules and transaction.
7. Idempotency and audit records are committed atomically with state change where possible.
8. Result is normalized; adapter formats it for its channel.
9. Outbound notifications use an outbox and retry policy; delivery failure does not roll back an accepted order.

## 7. Ordering workflow

Customer ordering is a server-owned state machine:
- DRAFT: editable customer intent; not an order accepted by restaurant.
- QUOTED: server-calculated immutable quote with currency, item/option snapshot, taxes/fees if applicable, availability, expiry, and menu/price version.
- CONFIRMED: customer explicitly accepts the exact quote; consent record binds actor/session, quote ID/version/hash, timestamp and channel evidence.
- SUBMITTED: order is created exactly once using idempotency key and quote binding. The order is initially UNPAID; the customer pays the restaurant in person.
- EXPIRED / CANCELLED: terminal or controlled states with explicit transition rules.

A model's inferred intent, generated text, tool call, or ambiguous “yes” without a bound quote is not sufficient confirmation. Confirmation UX must show the exact total and order summary in the channel before commit, along with a clear instruction that payment is made directly to the restaurant.

QR-originated checkout requires the customer to explicitly provide first name, last name, and phone number before final submission. These values are validated server-side and stored as an immutable customer-contact snapshot on the submitted order; phone entry alone does not verify phone ownership. The model must not invent or infer missing identity fields. See ADR-014.

Restaurant-authorized order creation remains a separate capability from customer checkout. Existing order-create endpoint and idempotency contract should be reused/extended rather than replaced casually.

## 8. QR and table context

QR contains only a high-entropy opaque resolver token or URL path. Server stores a hash/reference and resolves it to:
- business
- table
- session status
- issued-at / expiry
- revocation state
- allowed use and optional session binding

Do not encode trusted business/table authorization as readable query parameters. QR resolver must be rate-limited, revocable, auditable, and resistant to token enumeration. Rotation/revocation must not mutate historic order table attribution.

A QR establishes a scoped table context, not a customer identity and not permission to access another customer's orders.

## 9. Capability domains

Keep current module ownership unless an ADR-approved migration proves otherwise:
- Accounts: user, business, membership, role, permission.
- Sales/Products: menu and order domain (legacy module ownership acknowledged).
- Customer: CRM identity and customer records.
- Financial: wallet/ledger and finance operations.
- Catalog: product master and dietary/allergen metadata.
- Inventory: stock, recipe and availability.
- Purchase: suppliers and procurement.
- Core: shared operational primitives only.

Capability names should reflect business intent, not Django view names. Example namespaces: public_menu.read, customer_order.create_draft, customer_order.quote, customer_order.confirm, sales.order.read, menu.item.update, inventory.stock.read, platform.business.suspend.

## 10. Security and governance baseline

- Deny by default; explicit allow-list per capability and actor class.
- Tenant context is resolved server-side and validated on every request.
- Separate platform-admin principal/scopes from restaurant staff RBAC.
- External identity linking requires proof of control and explicit user action.
- Do not use phone number, Telegram username, provider display name, model memory, or conversation ID alone as account authorization.
- PII minimization, purpose limitation, retention schedule and deletion/export workflows.
- Redact secrets, tokens, payment data and unnecessary PII from prompts, logs and traces.
- Audit actor, tenant, capability/version, resource, decision, confirmation, idempotency key hash, correlation ID and outcome.
- Validate webhook signatures/secrets, replay windows, payload size, rate limits and provider retries.
- Treat tool output and provider input as untrusted; defend against prompt injection and confused-deputy behavior.

## 11. Zero-Frontend target

No customer, restaurant, or platform-admin frontend is part of the target product. Channel-native UX belongs to ChatGPT/Claude/Gemini/Telegram/WhatsApp. Operator actions are delivered through private APIs, CLI and automation.

Django Admin must be replaced with private audited capabilities and CLI workflows before disablement. No frontend or admin surface is removed until parity, staging proof, rollback and explicit production authorization.

## 12. Migration sequence and gates

A. Contracts first: capability registry, Actor/Tenant/Policy, identity, error model, audit and idempotency.
B. Customer ordering: draft, quote, explicit consent, submit; contract and concurrency tests.
C. Table context: opaque QR resolver and TableSession lifecycle.
D. First MCP vertical slice: read menu, resolve table, draft, quote, confirm, submit; test one exact ChatGPT surface.
E. Reuse and validate Claude; prove Gemini Apps Connected Apps + remote MCP compatibility and availability before enabling it; implement Telegram and WhatsApp adapters.
F. Operator parity: private admin API/CLI, runbooks, break-glass and audit search.
G. Staging zero-frontend rehearsal: no production changes; verify all channels and rollback.
H. Production cutover only after a separate readiness review and explicit authorization.
I. Repository/frontend cleanup only after stable production parity and retention checks.

## 13. Acceptance criteria

- Same capability contract and policy tests pass regardless of channel.
- Cross-tenant access attempts fail closed.
- Replayed writes and webhooks do not duplicate orders or transitions.
- Customer submit is impossible without valid, unexpired, quote-bound consent.
- QR token cannot be used after revocation/expiry and cannot reveal arbitrary tenant data.
- Platform-admin actions require separate scope and immutable audit.
- Provider outage does not bypass backend policy or corrupt order state.
- All required operator actions work without Django Admin.
- Staging runs and rolls back without any EatHub frontend.
- No production route, data, or deployment is changed by architecture documentation.

## 14. Open decisions

- Which identity proof/linking flow is acceptable for each provider and channel?
- Are anonymous table sessions sufficient for initial order placement, and which post-order actions require verified customer identity?
- What is the authoritative source and policy for taxes, service charges, discounts, and menu availability?
- What data retention, deletion, residency and processor agreements apply per deployment region?
- Which operator actions are allowed via CLI only, and which need a private API?

Gemini Apps Connected Apps via remote MCP is the selected V1 direction, but remains conditional on a successful compatibility, authentication, account and region-availability POC (ADR-016). Do not implement or announce Gemini support before that gate passes.
