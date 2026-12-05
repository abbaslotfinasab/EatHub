# ADR-008: Actor, Tenant, Policy and External Identity

- Status: Proposed
- Date: 2026-12-05
- Context: ARCH-07.01 audit; current SimpleJWT, Membership/RBAC and `X-Business-Id` behavior

## Context

EatHub currently uses SimpleJWT and business membership. `X-Business-Id` selects a requested tenant but is not authorization. External provider identities and linking flows were not found in the audited runtime. Provider names, phone numbers and chat IDs cannot be trusted as EatHub identities.

## Decision

Normalize every request into an Actor Context:
- `actor_type`: anonymous_customer, customer, restaurant_member, platform_operator, system
- `actor_id`: internal EatHub principal ID where linked
- `channel`: rest, chatgpt, claude, gemini, telegram, whatsapp, cli, worker
- `external_identity_id`: verified provider identity link, if any
- `tenant_id`: server-resolved business scope, nullable only for explicitly public/platform operations
- `membership_id` and effective permissions for restaurant actors
- `correlation_id`, authentication assurance and request timestamp

ExternalIdentity is a mapping of (provider, provider_subject) to an internal principal, with verification status, linked_at, revoked_at and audit metadata. Store only provider subject identifiers required for reliable mapping. Linking requires a proof-of-control challenge and explicit confirmation; usernames/display names/phone number alone are insufficient.

Tenant resolution:
- Restaurant member: resolve selected business then validate active membership and capability permission on every operation.
- Customer table session: resolve business/table from server-side TableSession; never trust tenant/table from model text.
- Anonymous public read: allow only explicitly public capabilities such as menu read.
- Platform operator: use a distinct platform principal, separate scopes and policy path.
- Worker: use a narrowly scoped service identity, not a human token.

Policy:
- Deny by default.
- Evaluate actor class, capability, tenant, resource ownership, membership state, consent, confirmation and risk.
- No wildcard channel access or implicit cross-tenant fallback.
- Authorization decision is server-side and auditable.

## Consequences

- Existing Membership/RBAC remains the source of restaurant authority during migration.
- Existing tenant-context routes must be completed incrementally; legacy exceptions are not copied into new adapters.
- Identity linking and recovery flows are prerequisites for cross-channel account continuity.
- Anonymous table sessions can support narrowly scoped ordering but do not imply identity or access to personal CRM/financial data.
- Platform admin is never represented as a restaurant owner or superuser tool exposed to normal channels.

## Rejected alternatives

- Trust `X-Business-Id` or model-generated business IDs — rejected.
- Treat Telegram/WhatsApp phone/chat ID as customer identity without verification — rejected.
- Reuse Django superuser or restaurant owner role as platform admin — rejected.

No database migration or auth behavior change is authorized by this ADR alone.
