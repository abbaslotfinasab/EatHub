# ADR-010: Opaque QR Resolver and TableSession Lifecycle

- Status: Proposed
- Date: 2026-12-05
- Context: Current QR is a public menu URL; Order.table is a nullable integer

## Context

Current frontend QR encodes a public menu URL and does not securely establish restaurant/table context. Business has no active QR token/TableSession model; order table number is not validated against a session.

## Decision

Introduce a server-side TableSession resolver:
- QR contains a high-entropy opaque token (or opaque URL path); never embed trusted business ID/table ID/permissions as readable claims.
- Persist only a cryptographic hash or safe token reference; return minimal context on successful resolution.
- Resolve token to business, table, status, issued_at, expires_at, revoked_at and policy metadata.
- Support revoke, rotate, expiry, rate limits and audit.
- Scope all subsequent draft/quote/order operations to the resolved session.
- A session is context, not customer identity. It cannot grant access to another customer's order, CRM record, wallet or payment data.
- Historical order table attribution is immutable even if QR token is later rotated or revoked.
- Define policy for reusable table QR versus per-visit session token; avoid silently conflating permanent table identity with a customer visit.

Security:
- High entropy and non-enumerable token.
- Constant-time hash comparison where applicable.
- No token in analytics/referrer/logs; redact resolver paths and query strings.
- Rate-limit invalid resolutions and monitor scanning abuse.
- Revocation takes effect on next request; short cache TTL or revocation-aware lookup.
- QR resolver is public entry point but only returns minimal public menu/table context.

## Consequences

- Requires table inventory/identity source and lifecycle ownership.
- Requires token rotation, expiry, revocation and abuse controls.
- Must work with QR scan → supported AI/bot channel handoff; provider-specific deep-link constraints need separate proof.
- No user frontend is introduced.

## Open decision

Choose whether physical QR is stable per table and creates a short-lived TableSession on scan, or whether QR token itself represents a time-bounded visit. The safer default is stable opaque table QR resolving to a server-issued short-lived visit session, subject to product requirements.

No model migration or QR deployment is authorized by this ADR alone.
