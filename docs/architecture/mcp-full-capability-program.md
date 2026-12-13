# EatHub MCP — Full Product Capability Program

Status: Draft implementation program
Target: Every supported EatHub business operation must be safely invokable through MCP by an authorized AI client.
Baseline: Existing Django modular monolith and PostgreSQL; preserve domain ownership and application-service boundaries.
Related work: PR #418 (MCP runtime / OAuth production composition) is a separate infrastructure prerequisite and remains Draft.

## 1. Product outcome

MCP is not a thin wrapper around a handful of endpoints. It is a transport adapter over EatHub's canonical application capabilities. An authorized AI client should be able to perform the same business operations available to a human operator or customer, subject to the same tenant, role, policy, validation, transaction, audit, and lifecycle rules.

The goal is broad functional parity, not unrestricted access. Customer, restaurant-member, business-owner, and platform-operator actors receive different capability sets. A provider-supplied business ID, user ID, table ID, or model-generated claim is never authorization.

## 2. Existing baseline discovered

The repository's 2026-12-05 as-is audit records these backend API surfaces:
- Accounts: register, login, refresh, me, change password, create/select business, business profile, inventory settings.
- Products/Sales: public menu; menu and menu-item CRUD; order create/list/detail/status/history/payment events/consumption/refund/update/delete; customer and customer-account operations.
- Catalog: product list/create/detail/update.
- Inventory: balances, items, warehouses, compound materials, issues, transfers, stocktakes, movements, reservations, opening stock, recipes and recipe inputs/outputs.
- Purchase: suppliers, requisitions, purchase orders, goods receipts, invoices, supplier payments, accounts payable and payment allocations.
- Accounts data model: Business, Membership, Role, Permission, RolePermission and Invitation.

These are existing REST/domain assets, not proof of MCP availability. The current MCP production-shaped registry has only the guest read-only menu search capability `menu.search_items@1.0.0`. Guest write capabilities are intentionally disabled. Customer public checkout is identified as missing in the as-is audit. The existing restaurant order-create endpoint is authenticated and permission-gated; it is not a public customer checkout flow.

This program extends, rather than replaces, the existing architecture decisions:
- `docs/architecture/ai-tool-capability-matrix.md` (ARCH-06) is the detailed as-is AI exposure audit and initial tool disposition.
- `docs/architecture/arch-07-03-order-in-person-payment-capabilities.md` and the customer identity/checkout ADR define important customer checkout, quote/consent, and payment boundaries.
- `docs/architecture/target-architecture.md` defines domain ownership and the modular-monolith/application-boundary rules.
- `docs/architecture/frontend-decommission-plan.md` defines the Zero-Frontend parity requirement.
- `docs/architecture/eathub-infra-as-is-audit.md` is the repository-wide baseline audit, dated 2026-12-05.

The source-level order/inventory audit has now confirmed a more precise behavior than the broad endpoint inventory:
- On order confirmation, the current `OrderInventoryService.confirm` creates immutable recipe/ingredient requirement snapshots and reserves required stock. Confirmation does **not** physically deduct stock.
- While an order is PREPARING, an operator explicitly posts actual consumption through `OrderInventoryService.record_consumption`. This creates an inventory issue movement, decrements stock, is idempotent, and updates the remaining reservation.
- The current READY transition requires explicit actual consumption and releases unused reservation remainder.
- Cancellation before consumption releases the hold without a stock movement; cancellation after partial consumption releases only the remainder and retains the already-posted movement.
- These behaviors are covered by `backend/products/test_order_inventory.py`.

Therefore the current backend already has a strong reserve/consume/release foundation, including idempotency and rollback tests, but it does **not** yet automatically post recipe-based consumption on every order without an operator consumption action. The user's requested automation is a real workflow change: preserve reservation at confirmation, then decide and implement the automatic consumption trigger (recommended: at the successful READY/fulfillment transition, using the immutable recipe snapshot), with an explicit actual-usage variance path and cancellation compensation. Do not silently deduct stock at order creation, because rejected/cancelled orders would create incorrect inventory movements.

The detailed inventory/purchase/order integrations must still be mapped use-case by use-case before exposure through MCP.

## 2.1 Source-backed endpoint and authorization findings

The route files inspected on the repository default branch confirm the following concrete baseline. These are REST surfaces; none of the routes below should be counted as MCP tools.

| Domain | Source route file | Confirmed surface | Initial MCP disposition |
|---|---|---|---|
| Accounts | `backend/accounts/urls.py` | `auth/register`, `auth/login`, `auth/refresh`, `auth/me`, `auth/change-password`, `auth/select-business`, `create/business`, `business/profile`, `business/inventory-settings` | Reuse underlying identity/business use cases only after MCP principal/linking design; registration/login are not equivalent to provider OAuth. |
| Membership/RBAC | `backend/accounts/models.py`, `backend/accounts/admin.py`, `backend/accounts/urls.py` | Models for Membership, Role, Permission, RolePermission, Invitation; admin registrations exist. No membership/invitation/role management route appears in `accounts/urls.py`. | Treat invite/member/role lifecycle as a missing application/API capability until a dedicated service and endpoint/use-case are verified. Do not expose Django Admin as an AI tool. |
| Menus/items | `backend/products/urls.py` and `backend/products/presentation/menu_*_views.py` | Menu and menu-item list/detail/create/update/delete routes. Create/update views call bootstrap functions and application-level validation for Catalog product and Inventory recipe references. | Existing REST/use-case foundation; MCP gap. The inspected menu mutation views show authenticated explicit-tenant context but no direct granular permission check in the view; verify shared enforcement and add explicit capability policy before MCP exposure. |
| Orders | `backend/products/urls.py`, `order_create_views.py`, `order_status_update_views.py`, `order_actual_consumption_views.py` | Operator order create/list/detail/status/history/payment events/consumption/refund/update/delete. | Existing operator workflows; MCP gap. Create checks `ORDERS_CREATE`; status changes check `ORDERS_UPDATE`, cancellation checks `ORDERS_CANCEL`, inventory fulfillment transitions check `INVENTORY_ORDER_FULFILL`; payment changes additionally require OWNER/MANAGER/ACCOUNTANT plus `PAYMENTS_MANAGE`. Actual consumption requires `ORDERS_UPDATE` and `INVENTORY_ORDER_FULFILL`. |
| Inventory | `backend/inventory/urls.py` | Items, compound materials, warehouses, issues, transfers, stocktakes, movements, reservations, opening stock, recipes, recipe inputs/outputs. | Broad REST surface; MCP gap. Audit each view/use case for exact permission, idempotency, tenant/resource checks and risk classification before exposure. |
| Purchasing | `backend/purchase/presentation/api/urls.py` | Suppliers, requisitions and decisions, purchase orders/send/cancel, goods receipts and stock-movement trace, invoices/approval/match/post/cancel, supplier payments, accounts payable and payment allocations. | Rich application/use-case foundation; MCP gap. Separate operational purchasing from payable/payment capabilities and enforce approval/finance roles. |
| Customer checkout | Existing customer-order capability matrix and checkout ADR | No verified customer-self quote/submit/track/cancel journey; operator `ORDERS_CREATE` is not customer checkout. | Product gap; dedicated customer identity, quote/consent, order ownership and safe DTOs required. |

The membership finding is intentionally narrow: model and admin registrations are proven, but a supported member invitation/role-management application workflow has not been found in the inspected route surface. A follow-up code search and source review must determine whether reusable non-HTTP services exist before deciding whether to implement new use cases.

The permission findings are not a blanket claim that every route is unprotected. They distinguish explicit checks visible in the inspected order views from menu/inventory/purchase paths whose full authorization chain still needs per-view and per-use-case verification.

## 2.2 Operation → use case/service → permission → MCP capability matrix (baseline)

This is the first source-backed matrix. "Candidate MCP capability" is a proposed stable tool name, not a claim that the tool is registered today. Existing REST views are evidence of behavior and policy; MCP must call the same application service/use case through a canonical capability handler, not make HTTP calls back into Django.

| Operation | Existing application boundary / service | Existing permission evidence | Candidate MCP capability | Disposition |
|---|---|---|---|---|
| Register account | `RegisterUser.execute` via `accounts.composition.register_user`; registration token issuer is a separate session concern | Public registration route; no restaurant tenant yet | `accounts.register` | Reuse use case; define account actor kind and identity linking to EatHub OAuth. Never ask an AI tool to retain a raw password. |
| Login / refresh | `LoginUser`, `DjangoLoginTokenIssuer`, SimpleJWT views | Public credential endpoints | No password-login MCP tool; use OAuth Authorization Code + PKCE / account linking | Protocol/session boundary, not a generic business tool. Production OAuth remains separate PR #418. |
| Create business | `CreateBusiness.execute` via `accounts.composition.create_business`; repository creates business with initial owner context | Authenticated user; no explicit granular business-create permission shown | `business.create` | Reuse use case; require authenticated owner actor, onboarding limits and audit. |
| Select business / resolve tenant | `SelectBusiness.execute`, `TenantContextResolver.resolve` | Active membership is checked server-side; `X-Business-Id` is selector only | `business.select`, internal trusted tenant resolver | Reuse read/use case; MCP must derive allowed tenant from principal, never trust arbitrary business ID. |
| Manage members / invitations / roles | Membership/Role/Permission/RolePermission/Invitation models; no dedicated use case or URL route found in inspected Accounts surface | No dedicated permission code/route evidence found | `members.invite`, `members.change_role`, `roles.set_permissions` | Missing/verify: first implement lifecycle application use cases, invitation token flow, owner protection, immediate revocation and audit; then MCP. |
| Menu CRUD | `CreateMenu`, `UpdateMenu`, `DeleteMenu`, `CreateMenuItem`, `UpdateMenuItem`, `DeleteMenuItem` via `products.bootstrap` and Django repositories | Views use authenticated explicit tenant context; no direct menu-specific permission check visible in inspected views | `menu.create`, `menu.update`, `menu.archive`, `menu_item.create`, `menu_item.update`, `menu_item.archive` | Existing use cases; MCP gap. Verify/add shared menu-management RBAC before exposure. Preserve catalog product and recipe ownership validation. |
| Public menu discovery/read | `DiscoverPublicRestaurants`, `GetPublicRestaurantMenu`, `SearchPublicMenuItems`, `GetPublicMenuItem` | Public data and published/active filters | `restaurant.search`, `restaurant.get_public_menu`, `menu.search_items` | Existing public use cases; only guest `menu.search_items@1.0.0` is currently in the production-shaped MCP registry. Other tools need registration/policy/tests. |
| Restaurant order create | `CreateOrder.execute` via `products.bootstrap.create_order` | `ORDERS_CREATE`; explicit validated business tenant; idempotency key required | `orders.create_for_business` | Existing use case; MCP gap. Owner/member scope only; distinct from customer checkout. |
| Order status / cancel / payment | `UpdateOrderStatus.execute` via bootstrap | `ORDERS_UPDATE`; `ORDERS_CANCEL`; fulfillment additionally `INVENTORY_ORDER_FULFILL`; payment additionally OWNER/MANAGER/ACCOUNTANT and `PAYMENTS_MANAGE` | `orders.update_status`, `orders.cancel`, `orders.record_payment` | Existing use case; MCP gap. Require state-transition validation, idempotency, confirmation for cancel/payment and strict role boundary. |
| Record order actual consumption | `RecordOrderActualConsumption.execute` and `OrderInventoryService.record_consumption` | `ORDERS_UPDATE` + `INVENTORY_ORDER_FULFILL`; idempotency key | `orders.record_actual_consumption` | Existing workflow; MCP gap. Keep actual-consumption variance and immutable recipe requirement snapshot. |
| Inventory master data | Inventory master-data application services/repositories via `master_data_views.py` | `INVENTORY_VIEW`, `INVENTORY_ITEM_MANAGE`, `INVENTORY_WAREHOUSE_MANAGE` | `inventory.list_items`, `inventory.manage_items`, `inventory.manage_warehouses` | Existing surface; MCP gap. Split read vs write capabilities and tenant-scope every resource. |
| Stock issues/transfers/stocktakes/movements | `inventory.infrastructure.django.operations_service` operations facade called by `operation_views.py` | Read: `INVENTORY_VIEW`; mutations/actions: `INVENTORY_ADJUST` | `inventory.create_issue`, `inventory.post_issue`, `inventory.transfer_stock`, `inventory.approve_stocktake`, `inventory.movement_history` | Existing operation facade; MCP gap. Confirm every action's legal transition, idempotency and audit semantics. |
| Recipes and composition | `ManageRecipes` use case via `recipe_views.py` | Read: `INVENTORY_VIEW`; mutations: `INVENTORY_RECIPE_MANAGE` | `recipes.create`, `recipes.update`, `recipes.manage_lines` | Existing use case; MCP gap. Validate business ownership, units and recipe snapshots used by orders. |
| Reservations / availability | Reservation use case facade via `reservation_views.py` | Read: `INVENTORY_VIEW`; mutations: `INVENTORY_ADJUST` | `inventory.check_availability`, `inventory.reserve_stock`, `inventory.release_reservation` | Existing use case; MCP gap. Do not confuse generic reservations with order-specific reserve/consume lifecycle. |
| Supplier management | Supplier application/repository facade via `supplier.py` | `PURCHASE_VIEW`, `PURCHASE_SUPPLIER_MANAGE` | `purchasing.manage_suppliers` | Existing surface; MCP gap. |
| Purchase orders and requisitions | Purchase-order and requisition use cases/repositories via `purchase_order.py` and `requisition.py` | `PURCHASE_VIEW`, `PURCHASE_ORDER_CREATE`, `PURCHASE_ORDER_UPDATE`, `PURCHASE_ORDER_DISPATCH`, `PURCHASE_ORDER_CANCEL`; requisition-specific approval permissions to map from source | `purchasing.create_order`, `purchasing.submit_requisition`, `purchasing.approve_requisition`, `purchasing.dispatch_order` | Existing surface; MCP gap. Approval and dispatch are high-impact and require confirmation. |
| Goods receipts | `CreateGoodsReceiptUseCase` via `goods_receipt.py` and inventory posting integration | `PURCHASE_VIEW`, `PURCHASE_RECEIPT_CREATE` | `purchasing.receive_goods` | Existing surface; MCP gap. Verify partial receipt, duplicate/idempotency and stock posting atomicity. |
| Purchase invoices / supplier payments / allocations | Purchase invoice and supplier payment use cases via respective presentation views | `PURCHASE_INVOICE_CREATE/UPDATE/APPROVE/MATCH/POST/CANCEL`, `PURCHASE_PAYMENT_CREATE`, `PURCHASE_VIEW` | `purchasing.manage_invoice`, `purchasing.post_invoice`, `purchasing.record_supplier_payment` | Existing surface; MCP gap. Financial actions must be separately scoped and confirmed. |
| Customer checkout | No verified customer self-service quote/consent/submit use case found in inspected baseline | No customer checkout permission/actor flow verified | `orders.quote_for_customer`, `orders.submit_customer_order` | Product gap. Design customer identity, immutable quote, explicit confirmation, payment boundary, own-order visibility and cancellation policy first. |
| Automatic order-to-stock consumption | Existing confirm/reserve + explicit actual-consumption + release flow in `OrderInventoryService` | `INVENTORY_ORDER_FULFILL` on operator fulfillment path | Internal workflow, not a general-purpose tool; optionally `orders.fulfill_and_consume` under controlled policy | Enhancement gap. Choose automatic consumption transition and implement atomic, idempotent fulfillment from immutable recipe snapshot; retain explicit variance handling. |

### Matrix rules
- OAuth scope and current EatHub PermissionCode must both be checked; OAuth scope alone never grants business authority.
- Every write tool gets an explicit risk/confirmation policy and idempotency behavior.
- For existing REST paths whose views contain no explicit permission check, inspect the complete shared middleware/base/composition path; if no equivalent enforcement exists, fix the canonical application boundary before MCP exposure.
- The candidate tool names above are design proposals only. The first implemented MCP capability remains the guest read-only `menu.search_items@1.0.0`.
- Membership/RBAC and customer checkout are product/application gaps, not just missing MCP wrappers.

## 3. Capability domains and acceptance scope

Status vocabulary:
- **Existing backend**: API/model/use-case evidence exists; requires contract and security audit.
- **MCP gap**: not yet registered and exposed as a production MCP capability.
- **Missing / verify**: product flow is absent or implementation behavior is not yet proven by end-to-end tests.
- No domain below is considered MCP-complete until its tools are registered, authorized, documented, and covered by integration tests.

### A. Identity, registration and session lifecycle
Required capabilities:
- Register customer account.
- Register restaurant owner account.
- Login, logout/revoke session, refresh session, inspect current identity.
- Change password, recover/reset access, update profile.
- Select an active business context from verified memberships.
- Separate customer identity from restaurant-member identity and guest/table-session identity.

Baseline: Accounts REST registration/login/refresh/profile/business setup exists. EatHub-owned MCP OAuth client and signing-key foundations are being implemented in PR #418; production route/ASGI activation and complete customer/guest/member lifecycle are not finished.
MCP status: MCP gap.
Acceptance: real OAuth/PKCE or approved account-link flow; no password collection by model tools; consent and account recovery protections; session revocation; no actor-type confusion.

### B. Business and branch lifecycle
Required capabilities:
- Create business; update business profile, contact, address, logo and settings.
- List/select businesses the authenticated owner/member can access.
- Create/update/deactivate branches and manage operating hours, service modes and business settings where supported.
- Read business operational status.

Baseline: Business creation, selection, profile and inventory settings are present in Accounts. Branch and operational lifecycle completeness needs source audit.
MCP status: MCP gap; branch scope requires verification.
Acceptance: server-derived tenant context; owner-only lifecycle transitions; business deactivation serialized against active sessions/orders/table contexts; audit every privileged change.

### C. Membership, invitations, roles and permissions
Required capabilities:
- Invite user to a business; accept/decline invitation.
- Add/remove/suspend member; list members.
- Create/update/retire custom roles.
- Assign/revoke roles and granular permissions.
- Scope member access to business/branch/warehouse where the domain supports it.
- Explain effective permissions and audit changes.

Baseline: Membership, Role, Permission, RolePermission and Invitation models exist. Route/service coverage and completeness of invitation lifecycle must be audited.
MCP status: MCP gap.
Acceptance: authorization on every invocation uses current persisted membership and permission state; no self-escalation; owner protection; revoke takes effect immediately; role changes are audited.

### D. Menus, categories and sellable items
Required capabilities:
- Create/list/read/update/archive/delete menus.
- Create/update/reorder/archive/delete categories or menu groups.
- Create/update/archive/delete menu items.
- Change price, description, media, availability, active state and sellable schedule.
- Manage variants, modifiers, add-ons, allergens and dietary labels where supported.
- Preview the customer-visible menu and validate price/availability.

Baseline: Menu and menu-item CRUD REST routes exist. Public menu read exists. Catalog owns reusable product identity; Sales owns menu-specific presentation and prices.
MCP status: Only guest menu search/read capability exists in the production-shaped registry; all management operations are MCP gaps.
Acceptance: enforce business ownership and menu-item membership; price changes are audited; deletion uses safe archive/retention semantics where historical orders reference the item; customer views never expose inactive/unavailable items as orderable.

### E. Customer ordering and restaurant order operations
Customer capabilities:
- Browse a business menu and availability.
- Build/inspect cart, obtain a price-bound quote, confirm exact order summary, submit order.
- Read own order and status history; cancel within policy; request support.
Restaurant-member capabilities:
- List/filter/read orders.
- Accept/reject, start preparation, mark ready, dispatch/hand over, complete, cancel.
- Edit permitted order details; record actual consumption; process authorized refunds and payment events.
- Read order history and operational queue.

Baseline: Restaurant-authorized order create/list/detail/status/history/payment/consumption/refund/update/delete routes exist. Public customer checkout/quote/consent/submit is missing in the as-is audit. Existing customer create endpoint must not be mistaken for an authenticated customer checkout.
MCP status: MCP gap; public checkout is a product gap.
Acceptance: immutable order-line/price/tax snapshots; idempotency; explicit customer confirmation of final quote; legal status transitions; tenant/customer ownership checks; payment/refund scopes separated from ordinary order operations.

### F. Ingredients, compound materials and recipes
Required capabilities:
- CRUD ingredients/raw materials and units.
- CRUD compound/semi-finished materials and their composition.
- CRUD recipes, inputs, outputs, yield, waste and preparation instructions.
- Attach recipes to menu items/products.
- Version recipes and inspect effective recipe/cost impact.
- Validate unit conversions, circular composition, yield and ingredient availability.

Baseline: Inventory API routes exist for items, compound materials, recipes, recipe inputs and outputs. Catalog and Inventory ownership boundaries must be preserved.
MCP status: MCP gap; full service-level coverage and versioning behavior require audit.
Acceptance: no cross-business references; strict unit normalization; no silent mutation of historical consumption basis; validate recipe graph and prevent cycles; audit changes that affect costing/stock.

### G. Warehouses, stock ledger and inventory operations
Required capabilities:
- List/create/update warehouses and stock items.
- Read balances and movement history.
- Record opening stock, receipts, issues, transfers, stocktakes and adjustments.
- Record waste, expiry, damage, returns quarantine and write-offs where supported.
- Reserve/release stock and check availability.
- Trace each balance change to an immutable source movement.

Baseline: Inventory REST endpoints exist for balances, items, warehouses, issues, transfers, stocktakes, movements, reservations and opening stock.
MCP status: MCP gap.
Acceptance: append-only stock ledger; atomic balance updates; idempotent commands; lock/serialize competing operations; no direct balance overwrite except controlled stocktake adjustment; enforce warehouse and tenant boundaries.

### H. Purchasing and suppliers
Required capabilities:
- CRUD suppliers.
- Create/edit/submit/cancel purchase requisitions and purchase orders.
- Record partial/full goods receipts and discrepancies.
- Manage supplier invoices, supplier payments, accounts payable and allocations.
- Link every accepted receipt line to inventory movements.
- Return goods and reconcile supplier credit where supported.

Baseline: Purchase REST endpoints and GoodsReceipt-to-Inventory linkage exist. The repository includes database integrity migrations and a trace audit command for goods receipt inventory links.
MCP status: MCP gap.
Acceptance: approval/status transitions; duplicate receipt protection; atomic receipt-to-stock posting; invoice/payment authorization; supplier and business isolation; traceable source references.

### I. Automatic stock consumption from orders
Required capabilities:
- Calculate ingredient/material demand from confirmed order lines and the effective recipe version.
- Reserve stock at the agreed order lifecycle point.
- Deduct/consume stock exactly once at the configured fulfillment point.
- Release reservations on cancellation/rejection/expiry.
- Handle partial fulfillment, substitutions, actual-consumption variance, returns and refunds according to explicit policy.
- Expose an explanation of stock movements caused by an order.

Baseline: Existing order/inventory reservation integration and order actual-consumption endpoints/tests are present. This does not yet prove the requested end-to-end automatic deduction semantics for every order status and cancellation/refund path.
MCP status: MCP gap; automatic consumption is **verify/missing until proven**.
Acceptance: one atomic, idempotent order-to-inventory workflow; stable recipe snapshot; no double deduction under retries/concurrency; explicit reserve-vs-consume lifecycle; compensation on cancellation; PostgreSQL concurrency tests; reconciliation job for orphaned reservations/movements.

### J. Catalog, pricing, finance and payments
Required capabilities:
- Manage catalog products/SKUs and product metadata.
- Read cost, margin and price calculations where authorized.
- Manage customer balances/ledger only through Financial use cases.
- Record payment events, refunds, adjustments and settlement operations with distinct permissions.
- Read sales, revenue, expense, payable and reconciliation reports.

Baseline: Catalog, Customer and Financial API surfaces exist in part. Exact finance/payment use cases and report coverage require detailed audit.
MCP status: MCP gap.
Acceptance: ledger invariants; no arbitrary balance mutation; payment-provider idempotency; refunds require explicit elevated permission and confirmation; reports are tenant-scoped and redact personal/financial data.

### K. Reporting, dashboard and operational intelligence
Required capabilities:
- Sales/order summaries and trends.
- Inventory valuation, low-stock, expiry and consumption reports.
- Purchase/supplier and payable reports.
- Menu performance, product profitability and waste reports.
- Staff/branch performance reports subject to privacy policy.

Baseline: dashboard and some read models exist; coverage and data governance need audit.
MCP status: MCP gap.
Acceptance: bounded queries, pagination/time windows, aggregation authorization, no cross-tenant leakage, clear timezone/currency/units, privacy-aware DTOs.

### L. Files, notifications, tables, QR, reservations and other platform operations
Required capabilities:
- Upload/manage business media and document references.
- Send/inspect operational notifications where supported.
- Manage tables, table QR credentials and guest sessions.
- Manage reservations and table availability.
- Expose platform health/readiness only to appropriate operator actors.
- Add future EatHub modules through the same capability contract.

Baseline: Upload/dashboard APIs and inventory reservations exist. The old QR is only a public menu-link QR; secure table-specific QR/session lifecycle was identified as missing in the as-is audit. Notifications and full reservation workflows require verification.
MCP status: MCP gap; secure table/guest lifecycle is an active infrastructure dependency.
Acceptance: opaque revocable QR credentials; server-resolved table/business context; expiring guest sessions; no trusting client-supplied table IDs; notification consent/rate limits; platform-admin operations isolated from business/customer tools.

## 4. Capability contract and tool design

Every MCP tool must declare:
- stable capability ID and version;
- actor kinds allowed: customer, guest/table session, business member, owner, platform operator;
- required OAuth scopes and current EatHub permission codes;
- tenant/branch/warehouse resolution policy (server-derived);
- input/output JSON Schema and bounded payload/query sizes;
- read/write classification, idempotency requirements and concurrency behavior;
- confirmation requirement and risk classification;
- audit event and data-classification/redaction rules;
- application use case/port invoked and integration test.

MCP handlers must call the canonical Capability Dispatcher and application use cases. They must not call Django views over HTTP, duplicate business logic, or access ORM models directly. REST and MCP adapters should converge on the same application service.

Tool naming should be task-oriented and domain-scoped, for example:
- `accounts.register_customer`, `accounts.register_business_owner`, `business.create`, `business.select`
- `members.invite`, `members.assign_role`, `roles.update_permissions`
- `menu.create`, `menu.update_item`, `menu.set_item_availability`
- `orders.quote`, `orders.submit_customer_order`, `orders.update_status`, `orders.refund`
- `inventory.record_receipt`, `inventory.issue_stock`, `inventory.transfer_stock`
- `recipes.create`, `recipes.update_composition`
- `purchasing.create_order`, `purchasing.receive_goods`
- `reports.sales_summary`, `reports.low_stock`

These names are illustrative contracts, not claims that the tools currently exist.

## 5. Security and operational invariants

1. OAuth scope is not a substitute for EatHub RBAC. Check both on every call.
2. Resolve business/branch/warehouse/customer/table context from authenticated server-side state and validated resource ownership.
3. Separate customer, guest, member, owner and platform-operator principals.
4. Use least privilege and separate read/write/financial/admin permissions.
5. Require explicit confirmation for order submission, price changes, destructive edits, purchasing approvals, stock adjustments, refunds, member/role changes and other high-impact operations.
6. Apply idempotency to all externally retryable mutations.
7. Use database transactions and row-level locking for inventory, order state, client lifecycle and other concurrency-sensitive transitions.
8. Keep immutable audit trails for actor, tenant, capability, target, before/after summary, request ID and result; never log secrets or raw bearer tokens.
9. Return minimal DTOs; never expose internal ORM objects, secrets, unrelated customer data or cross-tenant identifiers.
10. Deletion of referenced business records should use archival/retention or explicit dependency handling, not destructive cascades that corrupt historical orders/ledger/stock.
11. Every capability must have positive, negative, tenant-isolation, permission, idempotency and concurrency tests appropriate to its risk.
12. No production activation, credential provisioning or deployment occurs as part of this planning document.

## 6. Delivery sequence

### Track 0 — Baseline and capability inventory
- Reconcile current `develop` source, open PRs and the as-is audit.
- Inventory every model, application use case, API route, permission code, serializer/DTO and test per domain.
- Produce a capability matrix with exact source paths and classify each operation: reusable, needs application boundary, missing, unsafe, or duplicate/legacy.
- Identify all frontend-dependent business behavior before Zero-Frontend parity work.

### Track 1 — MCP platform and identity foundation
- Finish PR #418 release gates: registry-backed OAuth, key rotation/revocation propagation, guest handoff, production composition review and PostgreSQL races.
- Complete customer/member/owner identity lifecycle and account linking.
- Implement canonical actor + tenant + policy resolution for every capability.
- Implement capability registration conventions, schema/version governance and audit/approval envelopes.

### Track 2 — Restaurant setup and staff access
- Business/branch CRUD and lifecycle.
- Membership invitations, roles, permissions and revocation.
- Owner/member onboarding and safe account linking.

### Track 3 — Menu and customer ordering
- Full menu/category/item/modifier operations.
- Public customer quote/consent/checkout/order status.
- Restaurant order queue and status lifecycle.
- Payment/refund boundaries.

### Track 4 — Inventory, recipes and purchasing
- Ingredient/compound/recipe lifecycle.
- Warehouse and stock ledger operations.
- Supplier, purchase order and goods receipt workflows.
- Prove order-to-stock reserve/consume/release/compensation semantics with PostgreSQL concurrency tests.

### Track 5 — Finance, reports and remaining operations
- Catalog and pricing.
- Financial/payments/reconciliation.
- Dashboards and operational reports.
- Tables, QR, reservations, notifications and files.
- Platform operator capabilities in a separate trust boundary.

### Track 6 — End-to-end parity and release
- Run scenario suites through MCP only: new owner onboarding, create restaurant, invite staff, build menu, purchase/receive ingredients, define recipe, publish menu, customer order, kitchen status progression, automatic stock consumption, cancellation/refund and audit review.
- Verify every scenario against canonical database state and corresponding REST/application behavior.
- Complete security review, load/rate-limit review, observability, runbooks, secret manager/KMS integration and staged rollout.
- Only then mark the MCP product capability-complete.

## 7. Definition of done

EatHub MCP is not complete because the server starts or a tool list is visible. It is complete only when:
- every supported business operation in the agreed product scope has a registered MCP capability;
- each capability uses the canonical application use case and has explicit actor/tenant/permission policy;
- customer and restaurant-owner onboarding works end-to-end;
- menu, orders, inventory, recipes, purchasing, staff access, finance and reports have functional parity for their supported workflows;
- automatic order-to-stock behavior is transactionally correct and proven under retry/concurrency;
- all mutation paths have idempotency, audit and confirmation/risk policy;
- integration tests exercise real PostgreSQL and all relevant identity/role classes;
- no capability is exposed merely because an underlying REST endpoint exists;
- production OAuth/ASGI/secret management and operational controls are reviewed and deliberately activated.

## 8. Immediate next action

Complete Track 0 as a source-backed audit on the current `develop` head. Do not start broad CRUD MCP tool implementation until the operation-to-use-case-to-permission matrix is verified. Keep PR #418 focused on runtime/OAuth infrastructure; deliver business-domain capability work in separate, reviewable PRs.
