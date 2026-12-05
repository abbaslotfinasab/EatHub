# EatHub — Zero-Frontend Decommission Plan

- Baseline: `develop@e195f8c6d4ce4b9b382b1591d03d7c16e2de6ea1`
- Date: 2026-12-05
- Target: remove every dedicated customer, restaurant, and platform-admin frontend.
- Safety rule: **expand → prove parity → cut over → contract**. No UI or deployment is deleted before its required operations have a tested replacement.

## 1. Non-negotiable product rule

EatHub will not ship or maintain:
- Customer website, menu website, ordering page, or customer app.
- Restaurant dashboard, management panel, or restaurant-facing web app.
- EatHub platform-admin dashboard or Django Admin interface.

The product interface is provided by external AI applications and messaging channels. Restaurant and platform operations are exposed through secured APIs, capabilities, AI tools, messaging bots, CLI/automation, and operational runbooks.

Allowed non-product endpoints are limited to protocol/operations needs such as health/readiness, webhook endpoints, OAuth callbacks, and QR context resolution. They must not grow into a web UI.

## 2. Current frontend surfaces

### Customer-facing

- React route: `/products/:slug/menu`
- Component: `frontend/src/core/presentation/pages/menu/PublicMenuPage.tsx`
- Backend data source: read-only `GET /api/products/<slug>/menu/`
- Current behavior: display restaurant identity and menu groups/items; no verified customer checkout flow.
- QR source: generated in the restaurant MenuPage for the public menu URL.

Replacement:
- `restaurant.discover`
- `restaurant.get_public_profile`
- `menu.get_public`
- `menu.search_items`
- Optional `table.resolve_context`

These capabilities must be callable through every supported channel. The public menu REST endpoint may remain as a transport surface; it is not a customer website.

### Restaurant-facing

The React application includes registration/login, business onboarding, profile/settings, dashboard, menu management, orders, customer pages, catalog, inventory, and purchase workflows.

| Current surface | Existing backend/API foundation | Required replacement |
|---|---|---|
| Register/login/refresh/me | Accounts REST + SimpleJWT | Provider identity mapping, secure account linking, OAuth/delegated auth where required |
| Create/select business | Accounts REST + Membership/RBAC | Restaurant onboarding and membership capabilities; owner-only operations |
| Business profile/settings | Accounts REST; mixed legacy/explicit tenant routes | Restaurant profile/settings capabilities with explicit Actor/Tenant |
| Dashboard and reports | Core dashboard REST | Query/report capabilities and conversational summaries; no dashboard UI |
| Menu list/create/update/delete | Products/Sales REST and use cases | `menu.*` capabilities with owner/member scopes |
| Menu item management | Products/Sales REST and use cases | `menu_item.*` capabilities with validated catalog/recipe references |
| QR generation | Frontend creates public menu QR | Backend QR issuance/export and secure TableSession resolver; no frontend-generated authority |
| Orders list/detail/create/update/delete | Products/Sales REST and use cases | `orders.*` capabilities, Actor-specific access, idempotency |
| Order status/payment/refund/history | Existing REST/use cases | High-risk capabilities requiring explicit authorization and confirmation |
| Order actual consumption | Existing Inventory/Sales REST/use cases | Restaurant operations capability with permission checks |
| Customer/CRM | Customer endpoints and partial Customer module | Customer-owned capabilities and tenant-safe read models |
| Wallet/account/transactions | Financial endpoints; ownership/tenant migration remains | Financial-owned capabilities, separate permissions, audit and reconciliation |
| Catalog products/allergens | Catalog API/use cases | Catalog capabilities |
| Inventory | Inventory REST/use cases | Inventory capabilities |
| Purchasing | Purchase REST/use cases | Purchase capabilities |
| Uploads | Core upload endpoint | Scoped upload capability or signed upload workflow; no UI dependency |

The current frontend routes are inventoried in `frontend/src/core/presentation/routes/AppRoutes.tsx`. Keep that file as an audit source until all replacement capabilities have passed parity tests.

### Platform-admin surface

Django Admin is currently exposed at `/api/admin/`. Registered models include:
- User
- Business
- Membership
- Role
- Permission
- RolePermission
- Invitation
- Catalog Product and its allergen/dietary-tag inlines

Replacement:
- Private `platform_admin.*` capabilities and/or audited CLI commands.
- Separate platform-admin identity and scopes; never reuse restaurant membership permissions as platform-admin authority.
- Explicit confirmation for destructive, account, permission, and tenant lifecycle operations.
- Immutable audit trail for every privileged action.
- Network/access policy appropriate to the operator environment.

Django Admin must be disabled and removed from the target routing/configuration only after the operation inventory proves parity. Do not simply expose Django Admin models as generic AI tools.

## 3. Operation parity checklist

For every current UI action, record:
- Current route/component and API endpoint.
- Actor who may perform it.
- Business/tenant scope.
- Required capability name and version.
- Input/output schema and error contract.
- Whether explicit human confirmation is required.
- Audit event and idempotency behavior.
- Automated test and end-to-end channel proof.

A feature is not at parity merely because an endpoint exists. It must be callable through the target adapter with the same authorization and domain semantics.

## 4. Phased retirement

### Phase 0 — Inventory and freeze scope

- Complete the route/component/API inventory.
- Identify any frontend-only business rules, state, validation, and QR behavior.
- Inventory all frontend build/deploy/runtime references.
- Mark all frontend feature work as out of target scope; allow only security or stability fixes needed during migration.
- Do not delete code or deployments.

Exit: signed operation inventory and a dependency graph of frontend assets, domains, routes, APIs, and release processes.

### Phase 1 — Backend parity

- Make existing backend operations callable through stable Application use cases.
- Complete explicit tenant-context migration for all business-scoped routes.
- Finish Customer/Financial ownership and remove cross-module ORM leakage.
- Add missing public customer order draft/quote/consent/submit flow.
- Add TableSession and server-side QR resolution.
- Add platform-admin APIs/CLI with least privilege.
- Add contract, authorization, idempotency, and tenant-isolation tests.

Exit: every required restaurant/customer/platform-admin operation has a tested backend contract that does not depend on frontend state.

### Phase 2 — Channel parity

- Implement Remote MCP and validate ChatGPT/Claude in their exact supported environments.
- Select and validate one Gemini runtime before implementation is considered complete.
- Implement Telegram and WhatsApp webhook/Bot adapters.
- Implement conversation state, webhook validation, retry/deduplication, delivery tracking, and AI Gateway where needed.
- Run the same canonical workflow through every supported channel.

Exit: all V1 channels can complete their assigned shared workflows against the same Core; provider limitations are documented.

### Phase 3 — Operator readiness

- Provide CLI/automation for emergency and privileged operations.
- Provide runbooks for user/business access, menu availability, order recovery, refunds, and provider outages.
- Establish audit search, metrics, alerting, and backup/recovery procedures.
- Train operators to work without Django Admin or restaurant dashboard.

Exit: normal and break-glass operations work without a browser-based EatHub admin interface.

### Phase 4 — Staging cutover

- Deploy API, MCP, webhook, and worker services without requiring a frontend service.
- Update Nginx so `/` no longer proxies to a React frontend. Return an intentional non-UI response or route to API/protocol endpoints as decided.
- Validate API, MCP, webhook, health/readiness, media, OAuth callback, and QR resolver paths.
- Remove Cloudflare Pages frontend staging dependency and browser CORS/CSRF assumptions that are no longer required.
- Run full customer, restaurant, and platform-admin acceptance through target channels.
- Verify rollback to the previous staging topology.

Exit: staging proves all required workflows and operations without any EatHub frontend.

### Phase 5 — Production cutover

Only after a separate production readiness review and explicit production authorization:
- Deploy backend/adapter/worker changes.
- Switch public routing away from the frontend.
- Disable Django Admin public route.
- Retire frontend container and static assets only after release/rollback dependencies are updated.
- Verify all channels, health checks, notifications, and operator runbooks.
- Keep a reversible rollback plan until the new topology is stable.

No production DNS, Nginx, deployment, or data operation is authorized by this audit document.

### Phase 6 — Repository cleanup

After production parity and retention requirements are met:
- Remove `frontend/` application source and lockfiles.
- Remove frontend Docker build and Compose service.
- Remove frontend CI, dependency-remediation, and Pages deployment workflows.
- Remove Nginx proxy to `frontend:80`.
- Remove Vite public environment variables and frontend static-asset release assumptions.
- Update `deployment/release.sh`, rollback topology, release records, and docs to no longer require a frontend image/static bundle.
- Remove obsolete CORS origins, SPA fallbacks, browser-only CSRF assumptions, and frontend-specific deployment secrets/configuration.
- Remove Django Admin route, admin app registrations, and UI-specific dependencies after platform-admin parity.
- Update README, AGENTS, architecture docs, staging/production runbooks, and Trello scope.
- Keep only protocol/operations endpoints that are still required.

Exit: no customer, restaurant, or platform-admin frontend source, build, deployment, or route remains in the target product.

## 5. Deployment dependencies to review

| File / component | Current coupling | Required target action |
|---|---|---|
| `deployment/docker-compose.yml` | frontend service/image and Nginx dependency | Remove only after staging parity |
| `deployment/nginx/default.conf` | `/` → `frontend:80` | Replace with intentional non-UI routing |
| `deployment/release.sh` and Compose release/rollback configs | frontend image and static asset workflow | Redesign release identity and rollback without frontend |
| `deployment/STATIC_ASSETS.md` | frontend image labels and static-volume release assumptions | Rewrite for backend/API/adapter artifacts |
| `deployment/STAGING.md` | Cloudflare Pages frontend and browser CORS/CSRF | Replace with API/adapter staging topology |
| `frontend/package.json`, Vite config, lockfile | frontend build | Remove after parity |
| `.github/workflows/frontend-ci.yml` | TypeScript/build/test | Retire after source removal |
| `.github/workflows/frontend-dependency-remediation.yml` and related workflows | frontend dependency lifecycle | Retire after source removal |
| `README.md`, `deployment/AGENTS.md`, `frontend/AGENTS.md` | describe React/Vite as product | Update; remove obsolete frontend instructions |
| `backend/EatHub/urls.py`, `backend/EatHub/settings.py` | Django Admin enabled and routed | Disable after private admin API/CLI parity |

The repository currently has both a production Docker/Nginx frontend path and a staging Cloudflare Pages frontend path. Both must be included in the retirement plan.

## 6. Safety and rollback rules

- No frontend deletion before API/Capability parity.
- No Django Admin disablement before privileged-operation parity.
- No production routing or DNS changes from a documentation task.
- No destructive database or media changes.
- Preserve API paths for external clients where practical; version and deprecate deliberately.
- Keep the existing backend modular monolith; do not split services merely to remove the frontend.
- Keep health/readiness, webhook, OAuth callback, and QR resolver endpoints operational where required.
- Test rollback from the frontend-free staging topology before production cutover.
- Treat a provider outage as a channel outage, not a reason to bypass backend authorization or confirmation.

## 7. Definition of Zero Frontend

The migration is complete only when all are true:
1. No customer menu/order UI.
2. No restaurant manager/dashboard UI.
3. No platform-admin UI, including Django Admin.
4. No frontend application build, container, Pages deployment, or SPA routing.
5. All required customer and restaurant operations are available through supported AI/messaging channels and canonical APIs.
6. All platform-admin operations have a private, audited API/CLI path.
7. No business rule, permission, price, inventory, or order state depends on browser-side code.
