# EatHub Public Restaurant & Menu API v1

Status: implemented on the feature branch; not production-enabled by this document.

Base path: `/api/public`

All endpoints are read-only and public. They do not accept a caller-supplied tenant/business ID. The restaurant slug selects a public tenant record; the server enforces active-business, active-menu and available-item filters.

## Endpoints

### Discover restaurants

`GET /api/public/restaurants/?q=noodle&page=1&page_size=20`

Optional query parameters:
- `q`: case-insensitive search over public restaurant name, description and address (max 120 chars).
- `page`: 1-based page, default 1.
- `page_size`: 1–100, default 20.

Returns `count`, `page`, `page_size` and a list of public restaurant projections.

### Restaurant profile

`GET /api/public/restaurants/{slug}/`

Returns `restaurant` with only: `id`, `name`, `slug`, `description`, `logo`, `address`.

Business phone number, staff, membership, credentials, internal status and operational data are not part of this public projection.

### Restaurant menu

`GET /api/public/restaurants/{slug}/menu/`

Returns active menus and available items using the existing public-menu response shape. The legacy `/api/products/{slug}/menu/` path remains available for compatibility.

### Search menu items

`GET /api/public/restaurants/{slug}/menu/items/?q=spicy&category=Main&page=1&page_size=20`

Optional query parameters:
- `q`: case-insensitive search over item name and description (max 160 chars).
- `category`: case-insensitive exact match against the menu category (max 120 chars).
- `page`: 1-based page, default 1.
- `page_size`: 1–100, default 20.

Returns the public restaurant projection and a paginated item list. Item fields are allow-listed: `id`, `menu_id`, `menu_name`, `category`, `name`, `description`, `price`, `image_url`, `is_available`.

### Public menu item detail

`GET /api/public/restaurants/{slug}/menu/items/{item_id}/`

Returns an `item` only if its business is active, its menu belongs to that same business and is active, and the item is currently available. Items outside that public scope return 404.

## Security and data boundaries

- No public endpoint trusts a `business_id` query parameter or header.
- All public reads are anchored to an active Business and explicitly filtered by the same business on both Menu and MenuItem.
- Unpublished menus, unavailable items and inactive businesses are not discoverable through these routes.
- Response serializers are explicit allow-lists; they do not serialize Django models or ORM relations.
- Catalog product IDs, recipe IDs, recipe contents, costs, stock balances, supplier data, staff data, customer data and internal phone numbers are excluded.
- Search inputs are length-bounded, query parameters are strict, and pagination is bounded to 100 results.
- Price and availability are read-time hints. Quote creation must revalidate both against current server state.

## Current domain-model gaps

The existing domain model has menu categories and basic menu items, but does not yet provide first-class public variant/modifier models. This API therefore does not invent variant/modifier data or return fabricated options. Likewise, Business currently has no opening-hours or order-acceptance schedule model, so the API does not claim that a restaurant is open or accepting orders. These capabilities require explicit domain contracts and data ownership before publication.

## Compatibility and operational notes

- The existing public menu URL is retained.
- These endpoints are provider-neutral REST contracts; MCP, Telegram, WhatsApp and other adapters should consume the same application read use cases rather than implement their own queries.
- No frontend, database schema, migration, payment flow or production configuration is changed by this slice.
- ETag/cache policy is intentionally deferred until menu/business update invalidation semantics are defined. Clients should not treat public menu reads as immutable.
