# MCP Confirmation Coordinator Contract

Status: **Option C approved; backend execution primitives implemented; end-to-end MCP integration is not yet enabled.**

## Current implementation boundary

The current `develop` branch contains:

- Durable confirmation challenge lifecycle and authenticated confirmation API (#471, #472).
- Canonical atomic confirmation executor (#473).
- Same-actor approval retry semantics (#474).

The canonical MCP capability adapter does **not yet** have the confirmation coordinator wired into its supported runtime composition. The order-status capability and confirmation UI integration remain in the legacy stacked work (#440–#443) and must be rebuilt and verified against current `develop` before they can be considered integrated.

The order-status mutation must remain unpublished until the complete path is proven. Backend executor availability alone is not permission to expose a high-risk MCP tool.

## Approved execution model

The authenticated EatHub confirmation POST is the execution continuation. The user approves inside EatHub; the server executes through the canonical dispatcher and returns the bounded result to the browser. The user must not have to return to the original MCP conversation to trigger the mutation again.

This is an architecture decision, not a production enablement decision. It does not authorize production deployment, production migration application, route mounting, OAuth scope provisioning, or publication of high-risk MCP tools.

## Security invariants

1. On every MCP invocation, actor, active membership, tenant and OAuth scopes are resolved from a freshly validated bearer token and trusted server-side membership data.
2. On the confirmation endpoint, actor identity comes only from the authenticated EatHub JWT. Tenant membership and current permissions are re-resolved before approval, execution, or result retrieval.
3. Tool arguments, browser request bodies, MCP `_meta`, transport session IDs, protocol request IDs, OAuth client IDs and token IDs are never authority for actor, tenant, permission, idempotency or approval.
4. The challenge locator is a lookup handle, not authorization. Store only its digest.
5. The operation summary is server-authored from a capability-specific allowlist and canonical validated input. Never display arbitrary model text as approval content.
6. A challenge binds capability ID/version, canonical input digest, actor, business/table context and a server-generated idempotency key.
7. Approval alone is not execution evidence. Only the canonical executor may consume a challenge and construct trusted operation evidence.
8. Challenge consumption, domain mutation, idempotency result and success audit commit atomically.
9. A duplicate execution request may return only the exact committed result after current authorization checks; it must never invoke the handler again.
10. A failed operation rolls back domain changes and challenge consumption. Failure/security audit is persisted separately after rollback.
11. Table-session confirmation remains fail-closed until a separate authenticated table approval model exists.
12. Persist only minimal, capability-specific, schema-validated execution payloads. Do not persist arbitrary model arguments, natural-language prompts, customer data or free text. Sensitive future payload fields require authenticated encryption, key rotation and explicit retention policy.

## First supported capability contract

The first intended confirmed write is `orders.update_status@1.0.0`, limited to:

- Input: exactly `order_id` and target `status`.
- Output: exactly `id` and `status`.
- Actor: restaurant member with live business membership.
- Tenant: business resolved by the trusted context; never supplied in tool arguments.
- Authorization: canonical EatHub RBAC plus separately validated OAuth scopes.
- Confirmation: explicit human approval in EatHub.
- Idempotency: server-generated challenge-scoped key for the confirmation continuation.
- Payment state and payment method: excluded from this capability.

This capability must remain unpublished until its canonical application service, confirmation coordinator, authenticated API, frontend result flow and runtime composition have all been verified together.

## Required end-to-end flow

### Initial MCP invocation

1. Validate OAuth bearer and resolve actor, membership, business and granted scopes.
2. Validate arguments against the canonical capability schema.
3. Resolve the exact capability definition and canonicalize its input.
4. Recheck availability, RBAC, consent, schema and rate-limit policy before issuing a challenge.
5. Create one durable challenge with a random locator (store only its digest), exact capability/version/input binding, actor/business binding and a server-generated idempotency key.
6. Return a pending status and HTTPS EatHub confirmation URL. Do not execute the mutation or mint execution evidence.

### Authenticated confirmation POST

1. Require the existing EatHub JWT authentication.
2. Load the challenge by locator digest and verify the authenticated actor and current business membership.
3. Recheck current permissions and all canonical execution policy.
4. Use only the stored canonical payload and server-generated idempotency key; ignore any browser-supplied replacement payload.
5. Execute through the canonical confirmation executor and dispatcher.
6. Commit challenge consumption, business mutation, idempotency result and success audit in one transaction.
7. Return only the bounded allowlisted result. A retry returns the committed result without re-running the handler.

### Completed-result GET

A refresh-safe result endpoint must be read-only. It may return only a validated, committed result for the exact consumed challenge, actor, tenant, payload digest and challenge-derived idempotency key. It must not lock or create idempotency records, invoke the dispatcher, or execute/replay the mutation.

## Integration and release gates

1. Rebuild the legacy backend coordinator integration on current `develop`; do not retarget or merge its stale stacked history.
2. Integrate the order-status capability with `CONFIRMATION_ONLY` availability and trusted HTTP idempotency-key handling.
3. Rebuild the authenticated confirmation UI on the current backend API, preserving existing Login/Register routes and validated internal return paths.
4. Add the read-only completed-result restoration path and verify the result allowlist.
5. Run exact-head Backend CI (including PostgreSQL 16 migrations, tenant integrity audit and full Django tests), Frontend CI and CodeQL for the final integrated stack.
6. Verify concurrency, rollback, actor/tenant mismatch, membership and permission revocation, expiry, retry after lost response, result replay and malformed-result suppression.
7. Keep production ASGI/MCP route mounting, OAuth scope provisioning, production migration, deployment, monitoring, rate limits, backup/restore and staged release as separate explicit gates.

## Explicit non-goals

- No production ASGI/MCP route mounting, deployment, production migration application or feature activation.
- No automatic publication of high-risk writes.
- No table-session confirmation.
- No trust in client-supplied identity, tenant, permission, idempotency or approval fields.
- No generic persistence of arbitrary model-provided operation payloads.
