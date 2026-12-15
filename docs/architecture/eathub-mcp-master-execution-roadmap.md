# EatHub MCP — Master Execution Roadmap

Status: Execution baseline (proposed for review; not a claim of production readiness)
Last reconciled: 2026-12-15
Baseline branch: `develop`
Baseline commit: `7e8e19b4db56befc144f9656eb8c03717af3f5cd`

Related decisions and source documents:
- `docs/architecture/mcp-full-capability-program.md` — full MCP product capability scope (PR #419; documentation PR, not yet merged at reconciliation).
- `docs/architecture/ai-tool-capability-matrix.md` (ARCH-06) — as-is AI exposure audit.
- `docs/architecture/target-architecture.md` — modular-monolith, domain ownership and application-boundary rules.
- Trello board: EatHub Infra — AI-Native Ordering Platform.
- PR #418 — MCP runtime/OAuth infrastructure.
- PR #426 — in-app invitation MCP capabilities.

## 1. Product North Star (non-negotiable)

EatHub is an API-first, AI-native restaurant ordering and operations platform, not a website or a collection of frontends.

- No dedicated customer, restaurant-admin, or EatHub-admin frontend is part of the target product.
- One canonical application/capability core serves REST, MCP and channel adapters.
- V1 channel targets: ChatGPT, Claude, Gemini (subject to verified supported integration surface), Telegram and WhatsApp.
- Adapters translate channel identity, interaction and transport; they do not own business rules.
- PostgreSQL and the existing Django modular monolith remain the domain source of truth.
- Price, availability, permissions, order state, inventory and financial decisions are always server-side.
- No AI model/provider may become a trusted source of actor, tenant, role, permission, price or payment state.
- Explicit confirmation, idempotency, audit and tenant isolation are mandatory for applicable mutations.

This roadmap is subordinate to the approved Target Architecture and the STRAT-00 North Star Trello card. It does not authorize frontend work, production activation, migration execution or deployment.

## 2. How progress is measured

Never report a single blended percentage for "MCP complete". Every capability is tracked independently through these gates:

1. **Backend Ready** — canonical application use case exists, is source-reviewed, tenant-safe and has explicit authorization.
2. **MCP Implemented** — versioned capability contract, schema, actor/tenant policy and adapter registration exist.
3. **MCP Tested** — positive, negative, permission, tenant-isolation, idempotency and concurrency tests appropriate to risk pass.
4. **Production Enabled** — production ASGI/auth/registry/configuration is deliberately activated, monitored and rollback-ready.

A capability is not "done" merely because a REST endpoint, model, database table or candidate tool name exists. A capability is production-ready only at gate 4.

Risk classifications:
- Read-only public
- Read-only authenticated / tenant-scoped
- Business mutation
- High-impact operational mutation
- Financial / irreversible / platform-admin

Every write capability must document its idempotency strategy, confirmation policy, audit event, transaction boundary and retry semantics.

## 3. Verified baseline at develop

Baseline SHA: `7e8e19b4db56befc144f9656eb8c03717af3f5cd`.

### 3.1 MCP runtime and OAuth

PR #418 is open and Draft. Its implementation includes the official MCP SDK Streamable HTTP factory, production-shaped composition root, canonical dispatcher integration, trust-chain modules, EatHub-owned OAuth client registry, signing-key lifecycle primitives, JWKS publication, online token/key revocation checks, account-only member context and extensive PostgreSQL/security tests.

Important boundary: the production ASGI entrypoint does not yet call the MCP factory; production OAuth/MCP routes are not mounted. The current production-shaped registry exposes only the guest read-only `menu.search_items@1.0.0` capability. Therefore the runtime is not yet a production MCP service.

PR #418 exact-head CI at `0e824daf0f560a45486ea40bc1ca838387a0c47d` was green at last recorded verification:
- Backend CI #1820 — success
- Frontend CI #1779 — success
- CodeQL #1591 — success

Green CI is necessary, not sufficient. Remaining release gates include production ASGI/OAuth composition, complete PKCE/refresh and revocation/concurrency verification, guest issuer/handoff lifecycle, signing-key operational integration, and a final security/rollback review.

### 3.2 Account and invitation foundation

Merged into develop:
- PR #415 — fail-closed feature-gated ASGI composition foundation.
- PR #416 — injected SDK Streamable HTTP app factory.
- PR #417 — EatHub-owned OAuth architecture guidance.
- PR #422 and #424 — canonical invitation lifecycle, retention, migrations and deletion signal.
- PR #425 — tenantless authenticated member context and trusted tenant selection.

PR #426 is open and Ready for Review, not merged. It adds:
- `invitations.create`
- `invitations.list_mine`
- `invitations.accept`
- `invitations.decline`
- `invitations.revoke`

The five tools delegate to the canonical `InvitationLifecycle`, derive recipient identity from the authenticated actor, keep inbox actions account-scoped, use trusted tenant context for create/revoke, and require HTTP Idempotency-Key for mutations. Its previously recorded CI runs predate the final base retarget; revalidate on the current merge candidate before merge.

### 3.3 Product capability baseline

The backend contains substantial REST/domain functionality for accounts, business setup, menus, operator orders, catalog, inventory, recipes, purchasing and parts of finance/reporting. These are not automatically MCP capabilities.

Known gaps from the source-backed capability audit:
- Customer self-service identity linking, quote/consent/checkout, own-order tracking and customer cancellation are not proven end-to-end.
- Restaurant menu, order, inventory, purchasing and finance tools are mostly not registered in MCP.
- Membership/role lifecycle beyond invitation needs its own verified application contracts.
- Public menu DTO/filter correctness must be hardened before broad anonymous discovery.
- Existing operator order creation is not customer checkout.
- Order confirmation currently snapshots recipe requirements and reserves stock. Physical consumption is explicitly posted by an operator during PREPARING; READY releases unused reservation. Fully automatic consumption remains a workflow enhancement and must preserve cancellation, partial-consumption and compensation semantics.
- Branch, table/QR, notifications, files, reservations, finance and reporting need per-operation source audits before tool exposure.

## 4. Delivery tracks and dependencies

### Track 0 — Program control and source-backed capability inventory
Goal: make every planned operation traceable from product requirement to canonical use case, permission, MCP contract and test.

Deliverables:
- One operation → actor → application use case/port → permission → tenant/resource policy → MCP capability → test matrix.
- Classify each operation: reusable, needs application boundary, missing product flow, unsafe, duplicate/legacy, or deferred.
- Record evidence paths and tests; distinguish REST/API presence from MCP registration.
- Link every implementation PR and Trello card to a matrix row.
- Maintain a decision log and release-gate checklist.

Exit criteria:
- All agreed EatHub customer, restaurant, staff and platform operations are inventoried.
- No tool is scheduled without a known owner, canonical use case, permission policy and acceptance test.
- The current develop SHA and open PR dependencies are recorded.

### Track 1 — MCP platform, identity and production runtime
Depends on: Track 0 baseline.
Primary work: PR #418.

Deliverables:
- Production ASGI composition and explicit MCP/OAuth route mounting behind a fail-closed feature flag.
- Complete OAuth Authorization Code + PKCE, refresh rotation, revocation and client lifecycle tests.
- Member, guest/table-session and platform actor separation; account linking and tenant selection.
- Guest issuer/handoff lifecycle.
- Signing-key stage/activate/verify-only/retire/emergency-revoke lifecycle and operational key protection.
- Rate limits, audit, idempotency, health/readiness, observability and rollback runbooks.

Local-first signing-key storage decision:
- No mandatory external KMS/Secret Manager provider for the initial implementation.
- PostgreSQL may store key metadata, public JWK and an authenticated-encryption ciphertext for the private key.
- The encryption root key MUST be supplied at runtime from a protected deployment secret (environment injection or a mounted secret file with restrictive permissions), not stored in the same database or repository.
- Use authenticated encryption with versioned key identifiers; never log plaintext key material.
- Keep a provider-neutral key-encryption interface so an external KMS can be added later without changing OAuth/domain services.
- Define root-key rotation, encrypted backups, restore drills, access control and emergency recovery before production enablement.
- A database dump alone must not be sufficient to decrypt signing keys. Storing plaintext private keys or the encryption root beside ciphertext is prohibited.

Exit criteria:
- Real production-shaped ASGI request can authenticate, resolve trusted actor/tenant, discover tools and invoke a permitted capability.
- Revoked/expired/unknown client or signing key fails closed, including already-issued tokens.
- PostgreSQL concurrency, PKCE, refresh, key rotation, guest handoff and failure-mode tests pass.
- Production remains disabled until explicit release approval.

### Track 2 — Account onboarding, business and staff access
Depends on: Track 1 identity/context contracts.

Capabilities:
- Customer and restaurant-owner registration/account linking and session lifecycle.
- Create/list/select business; profile/settings and branch lifecycle where supported.
- Invitation inbox, create/accept/decline/revoke.
- Member listing, suspension/removal, role assignment and permission lifecycle.
- Ownership protection, privilege escalation prevention and immediate authorization revocation.

Exit criteria:
- Customer, owner, member and guest actors are distinct.
- All account and membership operations are bound to authenticated server-side identity.
- Role changes and membership revocation take effect on the next invocation and are audited.
- No invitation email delivery is introduced; in-app account-targeted invitation remains the product decision.

### Track 3 — Public discovery, menus and customer ordering
Depends on: Tracks 1 and 2; customer identity/ownership contracts.

Capabilities:
- Public restaurant discovery and public menu read with explicit allowlisted DTOs.
- Menu/category/item CRUD, availability, pricing, modifiers and archive lifecycle.
- Customer cart/draft, authoritative quote, exact consent/confirmation, idempotent submit.
- Customer-owned order tracking and policy-bound cancellation.
- Restaurant order queue, legal status transitions, handoff and authorized in-person payment recording.

Exit criteria:
- Public data excludes inactive businesses/menus/items and sensitive/internal fields.
- Customer checkout never impersonates an operator or accepts model-supplied price, totals, tenant or ownership.
- Quote is immutable/versioned/expiring and confirmation is bound to the exact quote.
- Duplicate/replayed submission produces one order.
- Payment state remains separate from order state; financial authority is not granted to customer tools.

### Track 4 — Recipes, inventory, purchasing and order consumption
Depends on: Track 0 source audit and Tracks 1–3 actor/tenant contracts.

Capabilities:
- Ingredient, compound material, unit, recipe and recipe composition management.
- Warehouses, balances, stock ledger, receipts, issues, transfers, stocktakes, reservations and movement history.
- Supplier, requisition, purchase order, goods receipt, invoice and payable workflows.
- Order-driven reserve/consume/release, partial fulfillment, actual-usage variance, cancellation compensation and reconciliation.

Exit criteria:
- Every stock mutation is atomic, tenant-scoped, idempotent and traceable to an immutable movement.
- PostgreSQL concurrency tests cover competing reservations, duplicate commands and cancellation/fulfillment races.
- The product decision for automatic consumption trigger is explicit; never deduct stock at order creation by assumption.
- Purchase receipt to stock posting and financial posting boundaries are verified.

### Track 5 — Finance, reporting and remaining business/platform operations
Depends on: Tracks 1–4 and domain-specific source audit.

Capabilities:
- Financial ledger queries, payment events, refunds, adjustments and reconciliation with distinct permissions.
- Sales, menu performance, low-stock, expiry, consumption, purchasing and payable reports.
- Files/storage references, notifications, tables/QR, reservations and operational status.
- Platform-operator operations in a separate authorization boundary.

Exit criteria:
- Financial mutations require elevated permissions, explicit confirmation, idempotency and immutable audit.
- Reports are tenant-scoped, bounded, privacy-aware and explicit about timezone/currency/units.
- QR/table sessions are opaque, expiring, revocable and server-resolved.
- Notification/outbox work is durable and idempotent.

### Track 6 — Channel adapters and Zero-Frontend parity
Depends on: stable canonical capability contracts from Tracks 1–5.

Channels:
- ChatGPT app / MCP adapter.
- Claude remote MCP adapter.
- Gemini integration only for a specifically verified supported environment.
- Telegram Bot adapter.
- WhatsApp Business adapter.

Exit criteria:
- Every channel uses the same canonical application capabilities and security policy.
- Provider/channel failure does not corrupt or block core order processing.
- Cross-channel continuation requires verified account linking.
- No customer, restaurant or admin frontend is introduced; only protocol-required technical endpoints are permitted.

### Track 7 — End-to-end verification and staged release
Depends on: all in-scope tracks.

Required end-to-end scenarios:
1. Customer account creation/linking and restaurant discovery.
2. Restaurant owner onboarding and business setup.
3. Owner invites staff; recipient accepts from their EatHub account.
4. Owner/member creates and publishes a menu.
5. Ingredients, recipes, suppliers and stock are configured.
6. Customer obtains a quote, confirms and submits exactly one order.
7. Restaurant receives and progresses the order through legal states.
8. Inventory reservation, actual/automatic consumption, variance and cancellation behavior are correct.
9. Payment/refund and finance permissions are independently enforced.
10. Customer and restaurant actors see only their own permitted data.
11. Reports reconcile with canonical database state and audit trail.
12. The same canonical operations work through supported channel adapters.

Release criteria:
- All capability rows have evidence for their required gates.
- Backend, frontend (where applicable to existing repository CI), CodeQL and PostgreSQL integration checks pass on the exact merge candidate.
- No critical/high security finding remains.
- Load/rate-limit, backup/restore, key recovery, monitoring, alerting and rollback runbooks are exercised.
- Production activation and deployment require separate explicit approval.

## 5. PR and branch governance

- Keep PRs small, domain-focused and short-lived.
- PR #418 remains the runtime/OAuth infrastructure track; do not mix business-domain CRUD into it.
- PR #419 remains the initial full capability-program document until superseded by this reconciled execution roadmap.
- PR #426 remains the invitation MCP adapter track and must be validated against current develop before merge.
- Never count open or Draft PR functionality as merged, available on develop, or production-enabled.
- Never use dummy commits or unsafe ref movement to force CI.
- Reconcile branch base and inspect exact merge candidate before merge.
- Merge only after explicit user authorization; no production migration/deployment without separate authorization.

## 6. Trello operating model

Board: EatHub Infra — AI-Native Ordering Platform.

Use the existing lists:
- North Star & Architecture Decisions
- Backlog — Approved
- Ready for Development
- In Progress
- Review & CI
- Blocked / External Dependency
- Done
- Deferred / Out of Scope

Every card must include:
- Track and capability IDs.
- GitHub PR/issue links and dependency links.
- Current gate (Backend Ready / MCP Implemented / MCP Tested / Production Enabled).
- Acceptance criteria and verification evidence.
- Explicit blocker/decision, if any.

Move cards only when evidence supports the transition. A PR opened is not Done; green CI is not Production Enabled. Keep ARCH-08 as the umbrella capability-coverage tracker and link domain cards beneath it. Keep the historical Trello board intact.

### Initial board audit (2026-12-15)

The current infrastructure board contains 32 cards. A first-pass title/column scan found identifier collisions that must be resolved before treating card IDs as unique references:
- ARCH-07.02 is used by both the approved Target Architecture card and a second in-progress Target Architecture card.
- ARCH-07.03 is used by both Capability Contract & Schema Registry and Order & In-Person Payment Capability Design.
- ARCH-07.09 is used by Remote MCP Server & Tool Adapter and Production MCP trusted TableSession context bridge.
- ARCH-07.10 is used by External Identity Persistence & Lifecycle and ChatGPT Connector / MCP Compatibility.
- ARCH-07.20 is used by Observability/SLO/Provider Failover and External Identity Domain Foundation.

These are not all duplicate scopes; several are distinct work items with colliding identifiers. Assign unique stable IDs, update cross-links and PR references, and retain the original card history. Do not archive/delete cards merely to resolve numbering. The Public ChatGPT Plugin Directory submission card also needs a scope/terminology review against the current ChatGPT app + provider-neutral adapter strategy.

## 7. Immediate execution queue

1. Review the current develop merge candidate for PR #419. Its content is documentation-only; the branch is 42 commits behind develop but the only changed path is the newly added capability-program document. Do not invent a rebase or dummy commit. Preserve the document and use this reconciled roadmap as the current execution reference.
2. Add this roadmap as a reviewable documentation PR based directly on the current develop SHA.
3. Update ARCH-08 with the baseline, track gates and links; add a checklist for the source-backed capability inventory and roadmap governance.
4. Reconcile all 32 cards on the current infrastructure board against the tracks; identify duplicate/stale cards and unresolved dependencies without deleting history.
5. Complete Track 0 source audit before starting broad capability implementation.
6. Continue PR #418 runtime release gates and PR #426 invitation capability validation as separate workstreams.

## 8. Current status summary

- Program roadmap: defined; this document is proposed for review.
- Full capability inventory: initial source-backed matrix exists in PR #419; requires reconciliation against current develop.
- MCP runtime: substantial foundations implemented; production ASGI/OAuth wiring not complete.
- Production-shaped MCP registry: one guest read-only menu search tool.
- Invitation tools: five implemented in open PR #426; not yet merged.
- Broad business-operation MCP coverage: not complete.
- Customer self-service checkout and order tracking: product/application gaps.
- Automatic order-to-stock consumption: not complete.
- Channel adapters beyond the current MCP work: not established as production-ready.
- Production deployment: not authorized or performed.

The project is complete only when the agreed capability inventory and end-to-end release criteria are satisfied, not when the MCP server merely starts or lists tools.
