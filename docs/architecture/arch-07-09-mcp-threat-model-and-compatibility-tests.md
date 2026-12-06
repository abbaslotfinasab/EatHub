# ARCH-07.09 — MCP Threat Model & Compatibility Test Plan

**Status:** Proposed test plan; no MCP server or test suite implemented by this document

## 1. Security assets

OAuth access tokens and refresh tokens; ExternalIdentity mapping; ActorContext; Membership/RBAC; TableSession/handoff binding; capability allow-list; canonical schemas; OperationEvidence; idempotency keys; audit records; customer/order/menu data; correlation identifiers.

## 2. Trust boundaries

- MCP client and model arguments are untrusted.
- HTTPS transport is required but does not itself authenticate a user or authorize a tenant.
- OAuth client identity is not human actor identity.
- Token claims are untrusted until issuer/signature/algorithm/audience/time/scope validation succeeds.
- Actor/tenant/TableSession are trusted only after server-side resolution.
- MCP annotations and tool descriptions are advisory, not enforcement.
- Dispatcher and durable policy/audit/rate/idempotency adapters are the execution authority.

## 3. Threat scenarios and mandatory controls

| Threat | Required behavior |
|---|---|
| Unauthenticated remote invocation | Reject protected tools; no fallback to anonymous actor |
| Wrong audience or issuer | Reject token before actor resolution |
| Algorithm/key confusion | Explicit algorithm allow-list; validate issuer JWKS and key use |
| Expired/revoked token | Reject; do not rely on stale cached membership |
| Client identity confused with user | Resolve human actor separately; deny when no verified mapping |
| Cross-tenant tool arguments | Ignore/reject authority fields; use server-resolved context |
| Cross-table session replay | TableSession binding checked on every invocation |
| Tool-name/version substitution | Exact allow-list mapping; no client-controlled version fallback |
| Schema drift/mass assignment | Canonical schema validation + strict unknown-field rejection |
| Prompt injection through menu/note | Treat content as data; Dispatcher policy remains deterministic |
| Fake `confirmed=true` | Ignore/reject; require trusted OperationEvidence |
| Annotation spoofing | Never rely on readOnly/destructive hints for authorization |
| Duplicate write/retry | Durable idempotency with canonical fingerprint |
| Tool discovery enumeration | Return only published tools permitted for the authenticated principal |
| Error information leak | Stable safe errors; no traceback/SQL/PII/tenant existence |
| Resource exhaustion | Body/result caps, bounded concurrency, rate limit, deadlines |
| Cancellation race | Propagate cancellation safely; preserve transaction/idempotency semantics |
| Secret leakage | Redact Authorization, cookies, QR/handoff/TableSession secrets and PII |
| Protocol downgrade | Explicit supported-version negotiation; reject unsupported versions |
| MCP session fixation | Transport session ID never becomes actor or business session |
| Unavailable audit/rate-limit backend | Fail closed; do not execute capability |
| Unavailable idempotency backend | Fail closed for writes/deduplicated operations |

## 4. Protocol and adapter test matrix

### 4.1 Protocol lifecycle
1. Streamable HTTP initialize handshake and negotiated protocol version.
2. Initialized notification handling.
3. tools/list returns only explicit registered + allow-listed + IMPLEMENTED tools.
4. tools/call maps exact tool name to exact canonical ID/version.
5. Unknown tool, unknown version and malformed arguments return safe errors.
6. Unsupported protocol version is rejected with protocol-compliant response.
7. Sessionless reconnect and transport-session renewal do not change actor/tenant authority.
8. Notifications, cancellation and client disconnect follow selected SDK semantics.
9. No debug inspector or development endpoint is exposed in production configuration.

### 4.2 Schema and mapping
10. MCP input schema is byte/semantically consistent with canonical definition schema.
11. Unknown/authority-bearing fields are rejected before Dispatcher.
12. Input and output limits are enforced.
13. Canonical pagination/cursor behavior is preserved.
14. Structured content and text fallback are valid for selected protocol/client versions.
15. Tool names remain stable across compatible releases and breaking versions are not silently substituted.

### 4.3 Authentication and context
16. Missing/invalid token, wrong issuer/audience, expiry and unsupported algorithm are rejected.
17. Key rotation and unknown key refresh follow safe bounded behavior.
18. Provider subject without verified ExternalIdentity mapping cannot impersonate a customer.
19. Inactive/revoked restaurant Membership denies access immediately according to policy.
20. Restaurant actor cannot invoke platform-only or another-business capability.
21. Client/model-supplied actor, role, scope, business, table or session values cannot override context.
22. Raw QR/handoff/session bearer secret never appears in model-callable input, result, prompt or logs.

### 4.4 Policy, consent and writes
23. Read-only MCP annotation cannot authorize a write capability.
24. A write capability with no durable idempotency backend is not published/invokable.
25. A capability with no audit or rate-limit backend fails closed.
26. `confirmed=true`, natural-language “yes”, prior-turn confirmation or client-supplied evidence is rejected.
27. OperationEvidence replay across actor, business, TableSession, capability version or input digest is rejected.
28. Duplicate write with same key/fingerprint returns one result.
29. Same key with changed payload returns IDEMPOTENCY_CONFLICT.
30. Cross-channel retry does not create duplicate domain side effects.

### 4.5 Reliability and observability
31. Slow handler reaches bounded timeout and returns safe retry semantics.
32. Client cancellation does not leave partially committed domain state.
33. Rate limit is enforced by server-side principal/tenant/tool class.
34. Audit records success, denial and failure with request/correlation IDs.
35. Audit failure prevents protected handler execution.
36. Logs redact tokens, phone numbers, QR secrets, handoff codes and session credentials.
37. Output errors do not disclose SQL, ORM internals, stack traces or private tenant records.
38. Server health/readiness reports missing mandatory adapters and cannot report ready when protected tools would fail closed.

## 5. Client compatibility matrix

Do not claim generic MCP compatibility based only on a successful local handshake. Validate each supported client and deployment mode separately.

| Client / environment | Required validation | Status |
|---|---|---|
| ChatGPT supported remote MCP environment | discovery, OAuth, tool schemas, explicit confirmation, tenant isolation, duplicate submit | Not tested |
| Claude supported remote MCP environment | discovery, OAuth, schema behavior, errors, confirmation, tenant isolation | Not tested |
| Local MCP inspector/SDK harness | protocol lifecycle and adapter tests only | Pending SDK spike |
| Gemini environment selected by ARCH-07.12 | only after environment/transport is selected | Not tested |

## 6. Acceptance gates

ARCH-07.09 implementation is not complete until:
- selected SDK and version are pinned and maintained;
- remote Streamable HTTP endpoint is isolated and authenticated;
- actor/tenant/TableSession context is server-resolved;
- only explicit allow-listed implemented capabilities are discoverable;
- all calls flow through CapabilityDispatcher;
- durable audit, rate limit and idempotency dependencies are available;
- protocol, auth, policy, schema, concurrency and client compatibility tests pass;
- staging proves no cross-tenant access and no duplicate write;
- production endpoint/credentials/ingress are separately approved.

This document does not claim any of those runtime gates have passed.
