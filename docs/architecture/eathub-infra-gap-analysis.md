# EatHub Infrastructure — Gap Analysis

- Audit baseline: `develop@e195f8c6d4ce4b9b382b1591d03d7c16e2de6ea1`
- Date: 2026-12-05
- Target: AI Ordering Infrastructure, V1 channels = ChatGPT, Claude, Gemini, Telegram, WhatsApp
- Product constraint: Zero Frontend

## 1. Status definitions

- **Implemented:** verified in the audited `develop` code/configuration.
- **Partially implemented:** some business or technical primitives exist, but the target contract/workflow is incomplete.
- **Documented-only:** an architecture decision or plan exists, but the full runtime behavior is not verified.
- **Missing:** no implementation was identified in the audited repository.
- **External validation:** depends on provider product surface, credentials, policy, or deployment behavior and must be proven with an end-to-end test.

A feature existing as a REST endpoint does not mean it is already a canonical Capability. A capability must have stable schema, actor, tenant policy, error contract, versioning, audit, and adapter-independent semantics.

## 2. Capability and platform gap matrix

| Capability / platform concern | As-Is | Target requirement | Gap |
|---|---|---|---|
| Modular monolith | Implemented | Keep as initial deployment topology | No rewrite required |
| PostgreSQL persistence | Implemented | Keep source of truth for menu, price, inventory, orders, identity | Reuse |
| REST API | Implemented, module-specific | Stable, versioned canonical API surface | Normalize contracts and errors |
| Application/use-case boundaries | Partial | Every adapter calls Application, never ORM | Complete and enforce by tests |
| Capability Registry | Missing | Discoverable registry with schema, version, risk, scopes, confirmation metadata | Build |
| Capability Schema Registry | Missing | Versioned JSON Schema/OpenAPI/DTO contract | Build |
| Actor context | Partial | end_customer, restaurant_member, platform_admin, system | Define and enforce centrally |
| Tenant policy | Partial | Deny-by-default tenant/business isolation for every capability | Complete legacy route migration |
| RBAC | Implemented, mixed route integration | Same permission engine across REST/MCP/Bots | Adapt to capability policy |
| Public restaurant discovery | Partial | Safe restaurant lookup/search capability | Define canonical contract |
| Public menu read | Implemented | Shared menu capability for all channels | Wrap existing use case |
| Menu management | REST implemented | Restaurant-owner/member capabilities with audit and confirmation | Map existing use cases |
| Customer identity | Partial | Provider subject mapping and explicit account linking | Build ExternalIdentity |
| OAuth / delegated authorization | Missing for external AI providers | Provider-compatible scopes, consent, revocation, rotation | Build and validate per client |
| QR menu link | Implemented in frontend only | No customer frontend; server-owned QR resolver | Replace current menu QR flow |
| Table context | Missing | Opaque, scoped, expiring, revocable TableSession | Build |
| Order creation | Authenticated restaurant API with idempotency key | Customer-facing draft/quote/consent/submit flow | Build customer workflow |
| Order Draft | Missing as customer-facing capability | Mutable draft with actor, restaurant, table, expiry | Build |
| Checkout Quote | Missing | Server-calculated immutable quote with expiry and version binding | Build |
| Customer confirmation | Missing | Explicit consent bound to exact quote/order summary | Build |
| Idempotent submit | Existing idempotency on current order-create path | Cross-channel retry/replay protection for quote-bound submit | Extend and test |
| Order status/history/refund | REST endpoints exist | Reusable capabilities with actor-specific scopes | Wrap existing use cases |
| Customer/CRM | REST endpoints and Customer app work exist; ownership ADR | Customer-owned application contract | Complete extraction/ownership |
| Financial ledger | REST endpoints and ownership ADR; legacy route ownership remains | Financial-owned operations and explicit permissions | Complete extraction and tenant migration |
| Catalog | Application APIs/use cases exist | Shared capabilities for product declarations | Wrap and normalize |
| Inventory | REST/use cases exist | Restaurant management capabilities | Wrap and normalize |
| Purchase | Application/use cases/API exist | Restaurant management capabilities | Wrap and normalize |
| Restaurant operations without UI | Partial API coverage | Every required operation accessible by API/AI/Bot/CLI | Complete parity inventory |
| Platform admin without UI | Django Admin UI exists; dedicated platform-admin capability surface not identified | Private, audited admin API and CLI/automation | Build before disabling Django Admin |
| Remote MCP | Missing | MCP adapter over canonical capabilities | Build |
| ChatGPT | Missing | Supported ChatGPT MCP connection | External validation + build |
| Claude | Missing | Supported Claude MCP connection | External validation + build |
| Gemini | Missing | Adapter for one explicitly selected Gemini runtime | Select runtime + external validation |
| Telegram | Missing | Bot API webhook adapter | Build |
| WhatsApp | Missing | WhatsApp Business Platform adapter | Build + account/policy validation |
| Conversation State Machine | Missing | Deterministic flow for sensitive operations | Build |
| AI Gateway | Missing | Provider routing for language/recommendation tasks | Build |
| Transactional Outbox | Not verified in audited evidence | Reliable event publication after order commit | Inspect existing event infrastructure; build if absent |
| Background worker | Runtime configured; no business tasks documented | Reliable webhook delivery/retries/notifications | Implement real tasks and operational tests |
| Observability | Basic deployment logs/readiness exist | Correlation ID, structured logs, metrics, SLO, audit | Extend |
| Data governance | No target-specific specification located | PII minimization, retention, deletion, provider disclosure rules | Specify |
| Zero Frontend | React/Vite + public menu + Django Admin exist | No customer, restaurant, or platform-admin UI | Controlled decommission |
| Production topology | Frontend-coupled Docker/Nginx release | API/MCP/webhook-only public app surface | Redesign after parity |
| Staging topology | Cloudflare Pages frontend + Render API | API/connector/Bot integration staging without frontend | Redesign after parity |

## 3. What can be reused

### Reuse directly, behind a canonical capability

- Restaurant/business and membership data.
- Existing menu read and menu write use cases.
- Existing order lifecycle use cases: create, update, status, delete, refund, history, payment events, and actual consumption.
- Catalog product use cases.
- Inventory and Purchase use cases.
- Customer and Financial application work as ownership is completed.
- Existing tenant-context resolver and permission codes.
- PostgreSQL transaction and idempotency patterns.

### Reuse only after boundary cleanup

- Legacy `products` routes that still aggregate Sales, Customer, and Financial namespaces.
- Business-profile and Financial routes still using legacy tenant-context behavior.
- Cross-module serializer/repository coupling.
- Any operation whose only supported invocation path is a React component or Django Admin screen.

### Do not reuse as the new product interface

- React routes, components, forms, dashboard, cart, and customer menu UI.
- Django Admin as an operator experience.
- Frontend-generated QR as table authorization.
- Frontend state as an authoritative order or customer session.
- Provider-specific business rules inside adapters.

## 4. Critical gaps to close before V1 channel rollout

### P0 — Core safety and contracts

1. Audit every business-scoped route and complete explicit tenant enforcement.
2. Define Actor, Tenant, Permission, Consent, Correlation ID, and idempotency semantics.
3. Define canonical Capability contracts and versioning.
4. Define customer identity linking and external provider subject mapping.
5. Define secure TableSession and QR resolution.
6. Define Order Draft → Quote → explicit confirmation → idempotent submit.
7. Keep price, stock, availability, discounts, permissions, and order commit authoritative in the backend.

### P1 — Adapter and messaging runtime

1. Remote MCP adapter.
2. ChatGPT and Claude compatibility proof.
3. One selected Gemini runtime and its adapter.
4. Telegram webhook/Bot API adapter.
5. WhatsApp Business webhook/Cloud API adapter.
6. Deterministic conversation state machine.
7. Webhook deduplication, signature validation, retry, delivery state, and rate limits.

### P2 — Operations and retirement

1. Restaurant operation parity through API/AI/Bot/CLI.
2. Private platform-admin API and audited CLI.
3. Event/outbox and background worker reliability.
4. Provider-independent observability and incident runbooks.
5. Staged removal of all frontends and their deployment pipelines.

## 5. Security gaps and required controls

| Threat / concern | Existing foundation | Required target control |
|---|---|---|
| Cross-tenant access | Tenant context and membership checks exist | Every capability must receive validated tenant context; deny by default |
| Provider identity spoofing | No external identity map identified | Verify provider subject; link to EatHub user only through proof of ownership |
| QR replay or forgery | Menu URL QR only | Opaque token, hash at rest, expiry, revocation, rate limits |
| AI prompt/tool injection | No AI runtime found | Capability allowlist, schema validation, actor scopes, tool output minimization |
| Duplicate order submission | Current order-create idempotency key | Quote-bound, cross-channel idempotency and replay tests |
| Price/availability manipulation | Existing backend business rules | Server-only quote calculation and final validation |
| Unconfirmed order | No customer quote/consent flow | Explicit customer confirmation bound to immutable quote |
| Webhook spoofing | No webhook adapter found | Provider signature/secret validation, replay protection, dedupe |
| Secret leakage | Environment-based configuration conventions | Secret manager/secure environment, rotation, no provider secrets in prompts/logs |
| Excessive platform admin privilege | Django Admin/superuser exists | Separate platform_admin actor, least privilege, step-up/confirmation, immutable audit |
| PII exposure to providers | No target data governance doc located | Minimize fields, define retention and disclosure policy, redact logs |
| Abuse/cost | No shared capability throttling found | Per-user/provider/tenant quotas and budgets |

## 6. V1 definition

V1 means all five channel families are in the delivery scope:
- ChatGPT
- Claude
- Gemini
- Telegram
- WhatsApp

V1 does not mean pretending that every provider has identical UI or protocol behavior. The canonical capabilities remain the same; each adapter must pass a compatibility test in its explicitly selected runtime.

Minimum shared customer workflow:
1. Discover restaurant.
2. Read public menu and availability.
3. Resolve a valid Table Context when dining at a table.
4. Create/update an order draft.
5. Obtain a server-calculated quote.
6. Present the exact quote to the customer.
7. Receive explicit confirmation.
8. Submit idempotently.
9. Read order status and receive notifications.

Minimum restaurant operation workflow must be defined by the operation inventory and cover the required menu, availability, order, inventory, purchase, customer, and financial tasks without a frontend.

Platform administration must remain a separate privileged surface; ordinary restaurant/customer AI tools must never receive platform-admin authority.

## 7. Migration ordering

1. Finish and review in-flight ARCH-05 work without competing edits.
2. Complete the As-Is route/operation audit and the target ADRs.
3. Establish Capability contracts, Registry, Actor, Tenant, and Policy.
4. Wrap existing public menu and restaurant operations.
5. Add external identity and TableSession.
6. Add customer order draft/quote/consent/submit.
7. Add MCP and provider adapters.
8. Add Telegram/WhatsApp runtimes and deterministic conversation state.
9. Establish operation parity and platform-admin API/CLI.
10. Decommission frontends and their deployment dependencies only after parity and staging proof.

## 8. Explicit non-goals

- No microservices rewrite at the start.
- No React, Vue, mobile, or server-rendered replacement UI.
- No customer website, restaurant dashboard, or platform-admin dashboard.
- No direct ORM access from MCP/Bot/AI adapters.
- No LLM-authoritative price, stock, permissions, or order submission.
- No production frontend deletion or routing cutover as part of this gap analysis.
