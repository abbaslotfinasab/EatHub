# ADR-012: Zero Frontend and Private Platform Operations

- Status: Proposed
- Date: 2026-12-05
- Context: ARCH-07.01 frontend inventory and decommission plan

## Context

Current repository includes React/Vite customer and restaurant surfaces, Django Admin, frontend Docker/Nginx production routing and Cloudflare Pages staging. The target product explicitly has no customer, restaurant or platform-admin frontend.

## Decision

Final product has no EatHub-owned browser UI. Channel-native experiences are provided by ChatGPT, Claude, the selected Gemini runtime, Telegram and WhatsApp.

Replace platform-admin UI operations with:
- private platform-admin capabilities exposed only to a separately authenticated platform principal
- audited CLI workflows for break-glass and automation
- explicit confirmation for destructive, permission, tenant lifecycle and sensitive operations
- immutable audit event for every privileged action
- least-privilege scopes, network/access controls and operational runbooks

Django Admin must not remain as a hidden exception. It is disabled only after its model/action inventory has equivalent private API/CLI coverage and tested operator workflows.

Frontend decommission is staged:
1. API and capability parity.
2. Channel and operator parity.
3. Staging topology without frontend, full acceptance and rollback rehearsal.
4. Separate production readiness review and explicit authorization.
5. Production cutover, followed by repository/build/deployment cleanup.

No frontend source, container, Pages project, Nginx route, production DNS or deployment config is removed as part of this ADR.

## Consequences

- Operators need CLI/API training and runbooks.
- Private admin API must be isolated from customer and restaurant capability namespaces.
- Release, rollback, static asset and CORS/CSRF assumptions need deliberate migration.
- Frontend deletion is a final contract step, not an early cleanup task.

## Rejected alternatives

- Keep Django Admin as an exception — rejected.
- Replace React with a new EatHub admin/customer UI — rejected.
- Delete frontend before capability parity — rejected.

No production or source deletion is authorized by this ADR alone.
