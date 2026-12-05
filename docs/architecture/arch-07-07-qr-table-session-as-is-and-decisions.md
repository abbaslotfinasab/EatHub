# ARCH-07.07 — QR/Table Context As-Is Audit and Decisions

- Status: Proposed design; no runtime behavior changed
- Baseline: `develop` at `d1aeeb4dc4702d36648e7d3192a85fd46d510c4c`
- Related: ADR-010, ADR-007, Capability Catalog v1, ARCH-07.06 identity boundary

## 1. Executive summary

The backend does not currently own a first-class restaurant table inventory, table QR credential, QR resolver, or TableSession lifecycle. The existing order field `Order.table` is a nullable integer and is not validated against a table entity or a trusted session. The existing public restaurant/menu API resolves a restaurant by public slug; it does not establish table context.

Therefore the next safe step is to define the domain and protocol contracts before adding database migrations or exposing a public resolver. Reusing `Order.table` as authorization or trusting a table number supplied by a model/channel is explicitly rejected.

## 2. As-Is evidence

| Area | Current state on baseline | Consequence |
|---|---|---|
| Restaurant | `accounts.Business` exists with public slug and active state | Can be the tenant owner for a future table inventory |
| Table inventory | No backend `Table` model or table repository found | Table identity and lifecycle need a canonical domain owner |
| Order attribution | `products.Order.table` is nullable integer | Historical field is not proof of table existence or current table authorization |
| QR persistence | Legacy `User.qr_code` and `Business.qr_code` migrations were added and later removed; latest accounts migration is `0008_remove_business_qr_code` | No active QR credential store exists |
| Public endpoints | `/api/public/restaurants/{slug}/` and menu endpoints resolve public restaurant/menu data | Public slug is not a table credential and does not authorize table operations |
| Capability context | `TenantContext` carries server-resolved `business_id` and optional `table_session_id`; TABLE_SESSION policy requires both | The capability boundary already has a place for trusted table-session context |
| QR capability | `table.resolve_context` is proposed in the catalog, not registered or exposed | Contract exists conceptually; runtime capability remains unavailable |
| Channel adapters | No ChatGPT/MCP/Bot adapter currently resolves QR into trusted server-side context | Handoff and trusted adapter binding are future work |

## 3. Domain decision proposal

### 3.1 Stable physical QR credential

A printed QR is a stable, high-entropy opaque reference for one active physical table. It is not a visit credential and does not encode readable business IDs, table IDs, permissions, customer IDs or expiry claims.

- Generate at least 256 bits of cryptographically secure random material.
- Encode using URL-safe Base64 without padding in a resolver path.
- Persist only a keyed digest (HMAC-SHA-256) and key version; never persist the raw token.
- One active QR credential per table by default. Rotation atomically revokes the old credential and activates a replacement.
- Revocation/rotation takes effect on the next resolver request; no positive cache may outlive the revocation guarantee.
- QR credentials do not expire by time in the default stable-print model; they are revoked or rotated by an authorized restaurant operation.

### 3.2 Per-scan TableSession

Every successful QR scan creates a new independent TableSession. A session is a short-lived server-side context bound to exactly one business and one table.

Proposed defaults, configurable and subject to product/security sign-off:
- Absolute session lifetime: 120 minutes from issuance.
- No sliding extension; activity does not silently extend the expiry.
- Handoff code lifetime: 5 minutes, one-time use.
- Expired or revoked sessions fail closed on every protected request.

The session is not a customer identity, login, proof of phone ownership, or permission to read another customer's orders, CRM record, wallet or payment details.

### 3.3 Shared physical table policy

Multiple customers may scan the same physical table QR. Each scan creates its own independent TableSession and its own cart/order context. Sessions share only the immutable physical table reference.

- No implicit shared cart, merged identity, or cross-customer order visibility.
- An order is attributed to the table and the session that submitted it.
- A customer may see only orders they are independently authorized to access; table membership alone does not grant access to another customer's order.
- Group ordering/joining is a separate future capability requiring an explicit invitation/consent model and its own authorization review.

This is the safe V1 default and avoids one guest controlling another guest's draft or order.

### 3.4 Customer identity remains separate

QR resolution creates anonymous table context. It does not create or link a `Customer` or `User`. At checkout, the previously approved immutable order-level first name, last name and phone snapshot is captured. Entered phone data is contact data, not verified identity. Any cross-channel account linking must follow ARCH-07.06 proof-of-control rules.

## 4. Ownership and lifecycle

| Entity | Owner | Responsibility |
|---|---|---|
| RestaurantTable | restaurant/business domain | Table label, active/inactive state, business ownership |
| TableQrCredential | table-context domain | Hashed stable QR credential, key version, rotation/revocation |
| TableSession | table-context domain | Per-scan session, table/business binding, fixed expiry/revocation |
| TableHandoffCode | table-context domain | One-time, short-lived transfer of session context to a supported channel |
| Order attribution | ordering domain | Immutable table/session attribution captured at submit |

All tenant relationships must be validated server-side and constrained so a session cannot bind a table from another business. No client-supplied `business_id`, `table_id`, `table_session_id` or permission is authoritative.

## 5. Explicit non-goals

- No customer ordering website or app.
- No restaurant/admin frontend or Django Admin workflow.
- No QR token embedded in a model prompt as trusted business/table claims.
- No customer authentication or account linking via QR.
- No shared-cart/group-order feature in V1.
- No migration, endpoint exposure, QR printing/rotation in production, or production deployment as part of this design-only PR.
- No changes to the legacy `Order.table` values without a separately reviewed backfill/reconciliation plan.

## 6. Implementation sequence after design approval

1. Add table inventory and QR credential models with tenant-safe constraints.
2. Add atomic resolver/session issuance and one-time handoff-code exchange.
3. Add authenticated restaurant operations for table provisioning, QR rotation and revocation (private API/CLI; no frontend).
4. Add trusted server-side TableSession resolver to the channel adapter bootstrap; never accept actor/tenant context from model arguments.
5. Bind draft, quote and order operations to the session and freeze order table/session attribution.
6. Add rate limits, durable audit, metrics and security tests.
7. Prove end-to-end QR-to-supported-channel flow in staging before any production QR rollout.

Each implementation stage needs its own review and deployment approval. ADR-010 remains Proposed until the product owner accepts these defaults.
