# MCP Confirmation Coordinator Contract

Status: **Option C approved** — authenticated EatHub confirmation POST is the execution continuation.

Related work:
- [PR #433 — confirmation evidence lifecycle](https://github.com/abbaslotfinasab/EatHub/pull/433)
- [PR #434 — durable challenge service](https://github.com/abbaslotfinasab/EatHub/pull/434)
- [PR #435 — authenticated confirmation API](https://github.com/abbaslotfinasab/EatHub/pull/435)
- [PR #436 — authenticated confirmation UI](https://github.com/abbaslotfinasab/EatHub/pull/436)
- [PR #437 — atomic confirmation execution](https://github.com/abbaslotfinasab/EatHub/pull/437)
- [PR #438 — idempotent approval retry](https://github.com/abbaslotfinasab/EatHub/pull/438)

## 1. Approved execution model

The user approved **Option C**: the authenticated EatHub confirmation POST both records approval and continues execution through the canonical DjangoConfirmationExecutor. The browser must show the final operation result. The user must not be asked to return to the original MCP conversation to trigger the mutation again.

This is an architecture decision, not a production enablement decision. It does not authorize deployment, production migration application, route mounting, or publication of high-risk MCP tools.

## 2. Current verified boundary

The current MCP capability adapter validates arguments and calls CapabilityDispatcher.invoke() directly. It has no confirmation coordinator and does not inject confirmation evidence.

The current trusted MCP context path:
- Validates the bearer token and resolves the EatHub actor and live membership/tenant.
- Generates fresh request_id and correlation_id values for each invocation.
- Does not derive a stable idempotency key.
- Deliberately ignores MCP _meta, transport session IDs, protocol request IDs and tool arguments as authority.

The current ExecutionContext.idempotency_key is optional and is not populated by the current production-shaped MCP context factory.

The order status mutation is a high-risk write with EXPLICIT_USER confirmation and required idempotency. It remains Availability.PROPOSED, so it is not published by the adapter. Keep it that way until the complete lifecycle is proven.

## 3. Required invariants

1. Actor and tenant are re-resolved from a freshly validated OAuth token and live EatHub membership on every MCP invocation and from the authenticated JWT on the confirmation POST.
2. Tool arguments never supply actor, tenant, role, permissions, OAuth scopes, idempotency authority or confirmation evidence.
3. The server constructs the operation summary from a strict capability-specific allowlist and canonical validated input. Never display arbitrary model text as the approval summary.
4. The challenge binds capability ID/version, canonical input digest, actor, business/table context, and a challenge-specific stable idempotency key.
5. The EatHub confirmation UI requires the same authenticated actor and rechecks current tenant membership immediately before execution.
6. An approved challenge is not execution evidence. Only the trusted executor may consume it and construct OperationEvidence.
7. Challenge consumption, domain mutation, idempotency result and success audit commit atomically.
8. A duplicate POST returns only the exact stored result; it never re-runs the handler.
9. A failed operation rolls back domain changes and challenge consumption; failure/security audit is persisted separately.
10. No MCP ElicitResult, request_state, OAuth client_id, token ID, transport session ID or model-supplied value is treated as proof of human approval.
11. Table-session confirmation stays fail-closed until a separate authenticated table approval model exists.
12. The confirmation challenge stores only the minimum canonical execution data required by its capability. Do not persist arbitrary raw model arguments or sensitive free text. Sensitive payload fields require authenticated encryption with a runtime-managed key and explicit retention policy.

## 4. Challenge and execution contract

### Initial MCP invocation

1. Authenticate the MCP request and resolve the actor, active membership, tenant and OAuth scopes from trusted server-side sources.
2. Validate the tool arguments against the canonical capability schema.
3. Resolve the exact capability definition and canonicalize its validated input.
4. If the operation is a confirmed write, build a capability-specific, allowlisted summary from canonical values.
5. Create one durable challenge with a random locator whose digest alone is stored. Bind it to capability/version, canonical input digest, actor, business/table context, and an idempotency key derived from the newly created challenge identity (never from model arguments or MCP metadata).
6. Return an EatHub confirmation URL and a pending status. Do not invoke the mutation and do not mint execution evidence at this stage.

### Authenticated confirmation POST

1. Require the existing EatHub JWT authentication. Resolve actor from request.user, not request data.
2. Load the challenge by locator digest; the locator is only a lookup handle.
3. Re-resolve the challenge's business membership and current permissions. Reject actor, tenant, membership or table-session mismatches.
4. Read the stored canonical capability/version/input binding and reconstruct the exact validated input. Never accept a replacement payload from the browser.
5. Use the challenge's server-generated idempotency key and invoke DjangoConfirmationExecutor with the canonical dispatcher.
6. The executor locks and consumes the challenge, dispatches the canonical application use case, stores the idempotency result and success audit in one outer database transaction.
7. Return a bounded, allowlisted execution result. A repeated POST for the same challenge returns the same committed result after current authorization checks and never invokes the handler again.
8. The frontend displays pending, completed, expired, denied or failed state and the safe operation result. It does not instruct the user to return to MCP to execute.

### Payload storage and retention

- Only capability-specific, schema-validated canonical values may be stored.
- For the first supported mutation, the expected payload is the minimal order identifier and target status; do not store the original tool request, natural-language prompt, customer data or arbitrary extension fields.
- The storage design must reject unsupported capability IDs and unsupported schema versions rather than falling back to generic JSON execution.
- Define cleanup/retention for expired, revoked and completed challenges without deleting audit records or breaking replay guarantees.
- If later capabilities need sensitive fields, introduce authenticated encryption and key rotation before storing those fields. A plaintext generic JSON payload field is not an acceptable shortcut.

## Tax Policy lifecycle confirmation extension

Tax Policy publication and retirement use the same authenticated EatHub confirmation continuation, but its domain preparation record is not itself a bearer credential.

1. The Tax Policy prepare use case validates the draft/published policy and creates a short-lived, actor/business-bound `TaxPolicyConfirmationChallenge` row. It returns only the internal numeric `confirmation_id`; it does not return a bearer token.
2. The MCP execute capability accepts only `action` and `confirmation_id`. The generic confirmation allowlist canonicalizes exactly those fields and rejects arbitrary payloads.
3. Before issuing a generic confirmation, `ConfirmationEvidenceService` resolves the referenced Tax Policy row against the authenticated actor, business, action and expiry. It builds the approval summary from the related policy version, jurisdiction and effective interval.
4. The generic `ConfirmationChallenge.execution_payload` stores only the canonical action and internal Tax Policy confirmation ID. It never stores a raw Tax Policy challenge token, draft contents, treatment values or model-provided free text.
5. The authenticated EatHub confirmation POST uses `DjangoConfirmationExecutor` to consume the generic approval and dispatch the canonical Tax Policy execute capability in the same outer database transaction.
6. The capability handler requires `OperationEvidence` matching the exact capability/version/input digest/actor/business and the authenticated approving actor. The Tax Policy repository then rechecks live membership and `tax.policy.publish`, locks the business and policy, verifies revision/digest/expiry, performs the lifecycle transition and audit, and consumes the Tax Policy intent row.
7. Generic approval consumption, Tax Policy intent consumption, lifecycle mutation, idempotency result and audit commit or roll back together. Duplicate authenticated POSTs replay only the committed generic result; they do not invoke the lifecycle handler again.

The internal `confirmation_id` is a locator only. It is not approval evidence and cannot execute a mutation without the generic authenticated confirmation flow. Keep the two challenge lifecycles distinct: the Tax Policy row represents the prepared business intent; the generic EatHub challenge represents human approval.

## 5. Implementation sequence

1. Extend the challenge model/service with capability-specific minimal execution payload storage and challenge-derived idempotency.
2. Implement a confirmation coordinator outside the MCP protocol adapter. It returns a pending EatHub confirmation URL for confirmed writes and a canonical result only after the authenticated continuation.
3. Update the authenticated POST to call the existing DjangoConfirmationExecutor; do not implement business logic in the API view.
4. Update the existing confirmation page to display the final result and support safe retry after a lost response.
5. Add PostgreSQL tests for duplicate POST concurrency, exact payload binding, actor/tenant mismatch, membership/permission revocation, expiry, revoked challenges, rollback, failure audit and committed-result replay.
6. Keep high-risk capabilities PROPOSED and unpublished until the full MCP-to-browser-to-executor flow and host UX have passed verification.
7. Review production route mounting, migrations, monitoring, rate limits, backup/restore and staged release as separate gates.

## 6. Explicit non-goals

- No production ASGI route mounting, deployment, production migration application or feature activation.
- No automatic publication of high-risk writes.
- No trust in client-provided actor/tenant/permission/confirmation fields.
- No use of MCP request_state or generic elicitation acceptance as signed approval evidence.
- No weakening of the current atomic executor or idempotency policy.
- No generic persistence of arbitrary model-provided operation payloads.
