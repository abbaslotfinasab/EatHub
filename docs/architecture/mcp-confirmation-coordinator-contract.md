# MCP Confirmation Coordinator Contract

Status: design gate — implementation intentionally blocked until retry identity is decided.

Related work:
- [PR #433 — confirmation evidence lifecycle](https://github.com/abbaslotfinasab/EatHub/pull/433)
- [PR #434 — durable challenge service](https://github.com/abbaslotfinasab/EatHub/pull/434)
- [PR #435 — authenticated confirmation API](https://github.com/abbaslotfinasab/EatHub/pull/435)
- [PR #436 — authenticated confirmation UI](https://github.com/abbaslotfinasab/EatHub/pull/436)
- [PR #437 — atomic confirmation execution](https://github.com/abbaslotfinasab/EatHub/pull/437)
- [PR #438 — idempotent approval retry](https://github.com/abbaslotfinasab/EatHub/pull/438)

## 1. Current verified boundary

The current MCP capability adapter validates arguments and calls `CapabilityDispatcher.invoke()` directly. It has no confirmation coordinator and does not inject confirmation evidence.

The current trusted MCP context path:
- Validates the bearer token and resolves the EatHub actor and live membership/tenant.
- Generates fresh `request_id` and `correlation_id` values for each invocation.
- Does not derive a stable idempotency key.
- Deliberately ignores MCP `_meta`, transport session IDs, protocol request IDs and tool arguments as authority.

The current `ExecutionContext.idempotency_key` is optional and is not populated by the current production-shaped MCP context factory.

The order status mutation is a high-risk write with `EXPLICIT_USER` confirmation and required idempotency. It remains `Availability.PROPOSED`, so it is not published by the adapter. Keep it that way until the complete lifecycle is proven.

## 2. Required invariants

A coordinator must preserve all of these:

1. Actor and tenant are re-resolved from a freshly validated OAuth token and live EatHub membership on every MCP invocation.
2. Tool arguments never supply actor, tenant, role, permissions, OAuth scopes, idempotency authority or confirmation evidence.
3. The server constructs the operation summary from a strict capability-specific allowlist and canonical validated input. Never display arbitrary model text as the approval summary.
4. The challenge binds capability ID/version, canonical input digest, actor, business/table context, and one stable invocation idempotency key.
5. The EatHub confirmation UI requires the same authenticated actor and rechecks current tenant membership.
6. An approved challenge is not execution evidence. Only the trusted executor may consume it and construct `OperationEvidence`.
7. Challenge consumption, domain mutation, idempotency result and success audit commit atomically.
8. A committed retry returns only the exact stored result; it never re-runs the handler.
9. A failed operation rolls back domain changes and challenge consumption; failure/security audit is persisted separately.
10. No MCP `ElicitResult`, `request_state`, OAuth `client_id`, token ID, transport session ID or model-supplied value is treated as proof of human approval.
11. Table-session confirmation stays fail-closed until a separate authenticated table approval model exists.

## 3. The unresolved retry-identity problem

The MCP request path currently has no stable, authenticated invocation identifier that survives a user opening the EatHub confirmation page and then retrying the original tool call.

A new tool call receives new server-generated request/correlation IDs. OAuth client IDs and token IDs are not a documented stable user-session identifier. MCP request IDs and transport session IDs are protocol correlation data, not proof of identity or approval, and cannot be assumed stable across retries.

The challenge locator is stored only as a digest and is a lookup handle, not authorization. The current design deliberately avoids asking the model to resubmit that locator. Without another stable invocation binding, a retry cannot unambiguously distinguish:
- the original invocation whose challenge was approved;
- a duplicate retry after a lost response;
- a new, intentional request with the exact same actor, tenant, capability and payload.

Searching only by actor/tenant/capability/payload is ambiguous when identical operations are legitimately requested more than once. Reusing the latest consumed challenge can incorrectly replay an old result instead of performing a new intentional operation. Generating a fresh idempotency key on every MCP request breaks committed-result replay.

This is a correctness and safety blocker, not a missing implementation detail.

## 4. Viable correlation models

### A. Host-provided idempotency header

A host may send an opaque invocation key in a documented transport header and preserve it on retries. The value is not authorization; it is only a deduplication token, scoped server-side to actor, tenant, capability and canonical payload. EatHub must reject key reuse with a different payload.

Requirements:
- Documented host contract that the key is stable across confirmation and retry.
- Strict length/character limits and rate limits.
- Never accept it from tool arguments or MCP metadata.
- Persist a keyed digest and bind it to the challenge.
- Integration tests for retry, cross-actor collision, cross-tenant collision and payload conflict.

Current status: no such stable host contract has been verified for the target MCP clients. Do not assume ChatGPT, Claude or Gemini sends one.

### B. Explicit opaque resume handle returned by the tool

The initial tool response could include an opaque challenge locator or separate resume token, which the client resubmits after approval. The locator would remain a lookup handle only; the server must still re-authenticate actor/tenant and verify all bindings.

This is technically possible but conflicts with the current design decision not to rely on the model resubmitting a locator. It also requires every host to preserve and correctly replay the handle. Do not choose this implicitly.

### C. Execute from the authenticated EatHub approval POST

The confirmation API could become the execution continuation: persist a strictly validated operation payload (or a protected canonical representation), reconstruct trusted actor/tenant context from the authenticated JWT request, and call the same `DjangoConfirmationExecutor` from the POST. A repeated POST returns the committed result idempotently.

Advantages:
- No host-specific retry identifier.
- No locator needs to be sent back through the model.
- Browser approval and execution share one authenticated request boundary.
- HTTP retry can use the challenge row as its stable idempotency scope.

Trade-offs:
- Changes the current contract: approval POST no longer only approves; it executes.
- Requires a careful decision about storing the exact validated operation payload, data minimization/retention, and capability-specific execution context.
- Frontend must show execution result rather than merely tell the user to return to the conversation.
- The API must use the same canonical dispatcher/executor and must never implement business logic itself.

This is the most portable fallback if target MCP hosts do not expose a documented stable invocation key, but it requires an explicit architecture decision before implementation.

### D. Host-authenticated stable session or conversation identifier

Only acceptable if a host documents a server-verifiable identifier with the necessary stability and binding guarantees. A plain session ID, conversation ID, client ID or request ID is insufficient by itself.

Current status: no qualifying contract has been verified. Treat as unavailable.

## 5. Recommended implementation sequence after the decision

1. Decide A, B, C or a documented host-specific D. Keep the decision provider-neutral where possible.
2. Add the invocation binding to the canonical confirmation application service and database model. Add a uniqueness constraint matching the chosen semantics; do not rely on an unindexed best-effort query.
3. Build a coordinator outside the MCP protocol adapter. It should return either a pending-confirmation result (with an EatHub HTTPS URL) or a completed canonical result.
4. Keep the adapter thin: authenticate, resolve current actor/tenant, validate canonical arguments, call coordinator, map its result to MCP.
5. Ensure server-generated summaries are capability-specific and contain only approved fields.
6. Use `DjangoConfirmationExecutor` for the one-time atomic consume/dispatch/replay path.
7. Add PostgreSQL concurrency tests for duplicate initial calls, duplicate approval POSTs, concurrent retries, different payload/key conflicts, expiry, revoked challenges, permission revocation between approval and execution, transaction rollback and audit failure.
8. Test the exact host UX and protocol version. Treat URL-mode elicitation acceptance as consent to navigate only; never as completed approval.
9. Only after all gates pass may a high-risk capability move from `PROPOSED` to `IMPLEMENTED` and enter an explicit publication allowlist.

## 6. Explicit non-goals

- No production ASGI route mounting, deployment, migration application or feature activation.
- No automatic publication of high-risk writes.
- No trust in client-provided actor/tenant/permission/confirmation fields.
- No use of MCP `request_state` or generic elicitation acceptance as signed approval evidence.
- No weakening of the current atomic executor or idempotency policy.
