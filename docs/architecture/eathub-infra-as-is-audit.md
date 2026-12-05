# EatHub Infrastructure — As-Is Audit

- Audit date: 2026-12-05
- Audited branch: `develop`
- Baseline SHA: `e195f8c6d4ce4b9b382b1591d03d7c16e2de6ea1`
- Product target: AI Ordering Infrastructure
- Non-negotiable target constraint: **Zero Frontend** — no customer, restaurant, or platform-admin frontend.

## 1. Executive summary

The current repository is a working multi-tenant restaurant ERP with a Django REST backend, a React/Vite application, and Docker/Nginx deployment. It is not yet an AI-ordering infrastructure product.

The backend already contains useful business capabilities: restaurant accounts and memberships, public menu reads, menu management, sales orders, customer/financial operations, catalog, inventory, and purchasing. Several modules use application/use-case/repository boundaries. Those capabilities are valuable assets and should be reused behind a canonical Capability Layer.

The target architecture is **not** a rewrite into microservices and is **not** a replacement React application. It is a staged conversion of the existing Django modular monolith into a transport-neutral capability provider. REST remains a stable API surface; MCP and messaging integrations become adapters over the same application use cases.

### Current state at a glance

| Area | As-Is finding | Classification |
|---|---|---|
| Backend runtime | Django + DRF modular monolith, PostgreSQL | Implemented |
| Business modules | Accounts, Products/Sales, Customer, Financial, Catalog, Inventory, Purchase, Core | Implemented, maturity varies |
| Application boundaries | Present in Purchase and parts of Catalog/Products/Accounts/Inventory | Partially implemented |
| Tenant context / RBAC | Membership, roles, permissions, business context headers | Implemented, route migration incomplete |
| Public menu | Anonymous read-only REST endpoint | Implemented |
| Customer ordering | No public customer order/checkout flow identified | Missing |
| QR | Frontend generates a QR for a public menu URL; no table context | Partial / insufficient |
| Authentication | SimpleJWT bearer tokens | Implemented for current web client |
| External AI identity / OAuth | No provider identity mapping or OAuth connector implementation found | Missing |
| Capability Registry | No canonical cross-channel registry/schema found | Missing |
| MCP runtime | No EatHub MCP server found; local PyCharm MCP config is unrelated | Missing |
| Telegram / WhatsApp | No EatHub bot/webhook adapter found | Missing |
| Gemini / ChatGPT / Claude adapters | No EatHub AI-provider adapter found | Missing |
| Restaurant operations UI | React/Vite manager application | Exists, prohibited in target |
| Customer UI | Public React menu page | Exists, prohibited in target |
| Platform admin UI | Django Admin exposed at `/api/admin/` | Exists, prohibited in target |
| Background processing | Redis/Celery runtime configured; deployment docs say no business tasks currently implemented | Infrastructure present; application use absent |
| Production/staging delivery | Docker Compose + Nginx production path; Render API + Neon + Cloudflare Pages staging path | Implemented, frontend-coupled |

## 2. Baseline and in-flight work

The audited `develop` baseline is `e195f8c6d4ce4b9b382b1591d03d7c16e2de6ea1`.

At audit time, PR [#356 — ARCH-05.52](https://github.com/abbaslotfinasab/EatHub/pull/356) is open and targets `develop`:
- Head: `0cc2558d5731efbc6ca977700611608eaa9b3d09`
- 22 commits ahead, 0 behind the audited base
- Backend PostgreSQL 16 CI: success
- CodeQL Python and JavaScript: success
- Frontend CI: success
- No submitted reviews or review threads were returned by GitHub at audit time

PR #356 is not part of the audited `develop` baseline and must not be described as merged. It changes Order List/Detail read paths and also updates dashboard recent-order pagination. Keep it on its existing review/merge path; do not start a competing change in the same scope.

## 3. Repository and backend architecture

### Runtime and installed applications

Evidence:
- `README.md`
- `backend/EatHub/settings.py`
- `backend/AGENTS.md`
- `backend/EatHub/urls.py`

Installed Django applications include:
- `accounts`
- `products` (legacy Sales/Menu/Order ownership remains here)
- `customer`
- `financial`
- `catalog`
- `inventory`
- `purchase`
- `core`

The project is a modular monolith backed by PostgreSQL. Django REST Framework is the API framework. Redis and Celery are configured in the production Compose topology. `deployment/STATIC_ASSETS.md` explicitly says application business tasks are not currently implemented.

The repository-wide README still describes EatHub as a Django REST API plus React/TypeScript web client. Its architecture description says Purchase uses domain/application/infrastructure/presentation layers while other apps may follow their existing Django conventions. The backend AGENTS file states the intended Clean Architecture layers and prohibits Django imports in Domain.

Conclusion: retain the modular monolith and existing PostgreSQL data model. Architecture maturity is mixed; do not assume every app has a complete, uniform Application boundary.

### Existing application-level work

The repository contains examples of useful boundaries and DTOs:
- Purchase has application use cases, DTOs, repositories, and API presentation.
- Catalog has application use cases and infrastructure adapters.
- Accounts has application/composition functions and tenant context resolution.
- Inventory has application-oriented recipe, operation, and reservation APIs.
- Products/Sales has several order/menu use cases and incremental read/write boundaries.

Existing architecture decisions:
- `docs/architecture/adr-customer-financial-ownership.md`
- `docs/architecture/adr-recipe-allergen-contract.md`
- `docs/architecture/business-api-migration-audit.md`

The Customer/Financial ADR assigns CRM identity to Customer, wallet/ledger to Financial, and orders to Sales. It also documents data-retention, cascade-delete, uniqueness, and ownership risks. Do not casually move Django models between apps or rewrite migrations while introducing the capability layer.

The Recipe/Allergen ADR establishes Inventory and Catalog ownership and application-contract communication. Preserve these module boundaries when creating public AI tools.

No separate ARCH-06 Capability Matrix, OAuth compatibility specification, Customer Identity/Checkout design, Data Governance specification, or POC runbook was located in the inspected `docs/architecture` artifacts or repository searches. Treat those as unverified/missing documentation until an authoritative artifact is located.

## 4. Existing API capabilities

Root API registration is in `backend/EatHub/urls.py`.

| API namespace | Existing surface | Current role |
|---|---|---|
| `/api/accounts/` | register, login, refresh, me, change password, create business, select business, business profile, inventory settings | Identity and restaurant setup |
| `/api/products/` | public menu; menu CRUD; menu-item CRUD; order create/list/detail/status/history/payment events/consumption/refund/update/delete; customer CRUD; customer account/credit/debit/adjust/transactions | Legacy Sales plus Customer/Financial route ownership |
| `/api/catalog/` | product list/create/detail/update | Catalog |
| `/api/inventory/` | balances, items, warehouses, compound materials, issues, transfers, stocktakes, movements, reservations, opening stock, recipes and recipe inputs/outputs | Inventory |
| `/api/purchase/` | suppliers, requisitions, purchase orders, goods receipts, invoices, supplier payments, accounts payable, payment allocations | Purchase |
| `/api/core/` | upload and dashboard | Shared operations |
| `/api/ready/` | unauthenticated release readiness | Operational health/readiness |
| `/api/admin/` | Django Admin | Platform administration UI; prohibited in target |

These are useful REST operations, but they are not yet a canonical Capability Registry. API routes, serializer schemas, permissions, and use cases are currently defined in module-specific patterns. Each public capability needs a stable contract and an explicit Actor/tenant/policy envelope before being exposed to external AI or bots.

### Public menu and ordering

Evidence:
- `backend/products/presentation/public_menu_read_views.py`
- `backend/products/serializers/menu_serializer.py`
- `backend/products/presentation/order_create_views.py`
- `backend/products/serializers/order_serializer.py`
- `backend/products/bootstrap.py`

The public restaurant menu endpoint is `GET /api/products/<slug>/menu/`, uses `AllowAny`, and returns restaurant details and menu groups/items. It is a read-only public capability.

The current order-create endpoint is authenticated, requires an explicit validated business context, and checks `ORDERS_CREATE`. The current input requires an idempotency key and menu items. This is a restaurant-authorized order operation, not a public customer checkout flow.

No public customer draft/quote/confirmation/submit flow was identified. In particular, there is no canonical expiring quote bound to a menu/price version and no customer consent record bound to the exact order summary.

## 5. Tenant identity and authorization

Evidence:
- `backend/accounts/views.py`
- `backend/accounts/tenant_context.py` and related application/composition code
- `docs/architecture/business-api-migration-audit.md`
- `docs/architecture/adr-customer-financial-ownership.md`

Current authentication is SimpleJWT with bearer access/refresh tokens. The repository does not show an external identity mapping for ChatGPT, Claude, Gemini, Telegram, or WhatsApp, nor an OAuth authorization server/client flow for those channels.

Tenant context is selected using `X-Business-Id`; the server validates active membership and business access. The header is a selector, not authorization. The existing migration audit records a mixed route state:
- Many Inventory, Sales, Customer, and dashboard routes use explicit tenant context.
- Business profile and some Financial endpoints retain legacy tenant behavior.
- Customer/Financial route ownership and extraction remain follow-up work.
- Public menu is intentionally unauthenticated/read-only.

The target must preserve server-side membership checks and move all channel adapters through the same Actor + Tenant + Policy enforcement path. Never trust a provider-supplied business ID, table ID, phone number, or model-generated claim as authorization.

## 6. QR and table context

Evidence:
- `frontend/src/core/presentation/pages/menu/MenuPage.tsx`
- `frontend/src/core/presentation/routes/AppRoutes.tsx`
- `backend/accounts/models.py`
- account migrations `0002`, `0003`, `0004`, and `0008`
- `backend/products/serializers/order_serializer.py`

The current manager UI generates a QR image client-side for the public menu URL:
`<BASE_URL>/products/<business-slug>/menu`.

The historical User/Business QR image fields were removed by migrations. The current Business model has no active QR token or table-session field. The inspected Order API accepts a nullable integer `table`; it does not resolve that integer from a signed/opaque QR token or a server-validated TableSession.

Therefore the existing QR behavior is a menu-link QR, not the target restaurant/table context mechanism. There is no verified table-specific QR resolver, expiry/revocation lifecycle, or secure table session.

## 7. Frontend inventory and operational dependencies

Evidence:
- `frontend/src/core/presentation/routes/AppRoutes.tsx`
- `frontend/src/core/presentation/pages/menu/MenuPage.tsx`
- `frontend/src/core/presentation/pages/menu/PublicMenuPage.tsx`
- `frontend/src/core/presentation/pages/ManagerDashboard.tsx`
- `frontend/src/core/presentation/pages/order/OrdersPage.tsx`
- `README.md`
- `deployment/docker-compose.yml`
- `deployment/nginx/default.conf`
- `deployment/STAGING.md`
- `deployment/STATIC_ASSETS.md`

The React/Vite application currently provides:
- Public customer menu at `/products/:slug/menu`.
- Registration, login, business creation, profile/settings.
- Restaurant dashboard and reporting.
- Menu and menu-item management, including QR generation for the public menu.
- Order listing, creation, editing, status/payment/refund operations.
- Customer/CRM pages.
- Catalog/product pages.
- Inventory items, balances, recipes, materials, and operations.
- Purchasing workflows: requisitions, suppliers, invoices, purchase orders, receiving, accounts payable, and supplier payments.

The public menu page inspected is read-only. A `CartBar` component exists but contains placeholder values and a non-wired checkout button; no integrated public customer checkout was identified.

### Deployment coupling

Production Compose includes a dedicated frontend image/service. Nginx proxies `/` to `frontend:80` and `/api/` to Django. The production release workflow builds and validates backend and frontend images and a static volume.

Staging uses Cloudflare Pages for the frontend and Render for the API, with browser CORS/CSRF configuration and SPA route fallback.

This means frontend removal is not a single React directory deletion. It requires a staged change to:
- Nginx root routing and the frontend service/image.
- Docker Compose service dependencies and release/rollback scripts.
- Static asset collection and release manifest assumptions.
- Cloudflare Pages project/build configuration and staging instructions.
- Frontend CI and dependency remediation workflows.
- README, AGENTS, deployment, and operator documentation.
- Domain and URL behavior for the public menu and root path.

Do not change production routing or delete frontend deployments during this audit.

## 8. Platform admin surface

Evidence:
- `backend/EatHub/urls.py`
- `backend/accounts/admin.py`
- `backend/catalog/admin.py`
- `backend/products/admin.py`
- `backend/inventory/admin.py`
- `backend/purchase/admin.py`

Django Admin is enabled in `INSTALLED_APPS` and exposed at `/api/admin/`. Registered platform/admin models include User, Business, Membership, Role, Permission, RolePermission, Invitation, and Catalog Product with allergen/dietary-tag inlines. The inspected Products, Inventory, and Purchase admin modules are empty placeholders.

This is an actual admin UI and violates the Zero-Frontend target. It must not be silently retained as an exception. Before disabling it, inventory its real operator use and provide equivalent private platform-admin API capabilities and/or audited CLI workflows. Never expose superuser operations as ordinary customer or restaurant AI tools.

## 9. External AI and messaging integration status

Repository searches and inspected runtime configuration did not locate EatHub implementations for:
- ChatGPT connector / Remote MCP server
- Claude MCP integration
- Gemini adapter
- Telegram bot or webhook
- WhatsApp Business webhook
- AI Gateway or provider routing
- provider external identity mapping
- cross-channel conversation/session linking

A local PyCharm MCP configuration under `.codex/config.toml` is developer tooling and is not an EatHub production MCP server.

Treat every external channel as not implemented until a runnable integration and end-to-end test exist. Do not infer provider compatibility from generic MCP or function-calling support.

## 10. Audit conclusions

1. Preserve the Django modular monolith and PostgreSQL; introduce a canonical Capability Layer above existing module use cases.
2. Keep REST as a stable API surface. MCP, Telegram, WhatsApp, and any Gemini-specific adapter must call the same application capabilities.
3. Public menu read is reusable; public customer ordering is missing.
4. Existing restaurant order creation already has an idempotency-key contract, but customer quote/consent/submit is missing.
5. Existing QR is a public menu URL QR only; secure table context is missing.
6. Tenant isolation and RBAC exist but are not yet uniformly migrated across every route.
7. Customer/Financial ownership has an ADR and partial implementation; complete the extraction without destructive model moves.
8. The React/Vite app, public menu page, and Django Admin are all frontend surfaces that must be decommissioned only after operational parity.
9. Production and staging deployments are tightly coupled to the frontend and need their own controlled migration plan.
10. No AI or messaging channel is currently proven operational in the repository.

## 11. Evidence index

- `README.md`
- `backend/AGENTS.md`
- `backend/EatHub/settings.py`
- `backend/EatHub/urls.py`
- `backend/accounts/views.py`
- `backend/accounts/models.py`
- `backend/accounts/admin.py`
- `backend/catalog/admin.py`
- `backend/products/urls.py`
- `backend/products/presentation/public_menu_read_views.py`
- `backend/products/presentation/order_create_views.py`
- `backend/products/serializers/menu_serializer.py`
- `backend/products/serializers/order_serializer.py`
- `backend/inventory/urls.py`
- `backend/purchase/presentation/api/urls.py`
- `frontend/src/core/presentation/routes/AppRoutes.tsx`
- `frontend/src/core/presentation/pages/menu/MenuPage.tsx`
- `frontend/src/core/presentation/pages/menu/PublicMenuPage.tsx`
- `deployment/docker-compose.yml`
- `deployment/nginx/default.conf`
- `deployment/STAGING.md`
- `deployment/STATIC_ASSETS.md`
- `docs/architecture/business-api-migration-audit.md`
- `docs/architecture/adr-customer-financial-ownership.md`
- `docs/architecture/adr-recipe-allergen-contract.md`
