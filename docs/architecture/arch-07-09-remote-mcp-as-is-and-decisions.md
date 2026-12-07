# ARCH-07.09 — Remote MCP Server: As-Is Audit & Architecture Decisions

**Status:** Proposed design; implementation is gated by missing runtime prerequisites  
**Scope:** Remote MCP transport adapter over the canonical Capability Dispatcher  
**Non-goals:** No customer frontend, duplicate business logic, anonymous write tools, provider-specific order rules, production exposure or deployment.

## 1. Executive finding

The repository has a useful transport-neutral Capability Registry and Dispatcher, but it does **not** yet have a safe, publishable Remote MCP service.

The adapter must not be built as a thin HTTP endpoint that trusts request arguments for actor, tenant or table session. Nor may it publish catalog entries simply because JSON Schemas exist. At the inspected `develop` revision, definitions are explicit in-memory allow-list entries, no capability is registered by import side effect, and catalog entries are documented as proposed.

**Decision:** first define the MCP protocol/auth/context boundary and validate the SDK/transport in a non-production spike. Public tool publication remains deny-by-default until real handlers, trusted context resolution, persistent audit/rate-limit/idempotency implementations and contract tests are present.

## 2. Verified repository baseline

Inspected `develop`:

### 2.1 Capability runtime
- `backend/capabilities/registry.py`: in-memory `CapabilityRegistry`; duplicate ID/version registration rejected; `definitions()` enumerates explicit registrations; nothing registers by import side effect.
- `CapabilityDefinition` carries canonical ID/version, input/output JSON Schemas, handler, actors, tenant mode, effect, risk, scopes, confirmation, idempotency, disclosure purposes, rate-limit class and availability.
- `backend/capabilities/dispatcher.py`: one transport-neutral `CapabilityDispatcher.invoke()` path validates input/output, enforces policy, rate limiting, audit and idempotency.
- Dispatcher fails closed if `RateLimiter` or `AuditSink` is absent, and requires `IdempotencyStore` for writes/deduplicated operations.
- `backend/capabilities/policy.py`: enforces actor, tenant, disclosure purpose, risk/confirmation, scopes, consent and explicit confirmation. Context is expected to be server-resolved.
- `backend/capabilities/types.py`: `ExecutionContext` includes actor, tenant, channel, disclosure purpose, request/correlation IDs, idempotency key and trusted operation evidence.
- `backend/capabilities/ports.py`: audit, rate limit and idempotency are protocols/ports, not concrete durable adapters in this package.

### 2.2 Capability publication state
- `docs/architecture/capability-catalog-v1.md` explicitly says catalog entries are proposed and must not be published before handlers, policy, audit, idempotency and tests meet gates.
- `table.resolve_context` is adapter/bootstrap-only and must not be model-callable.
- No capability is registered by default. No verified production-ready public capability set exists yet.

### 2.3 Web and authentication baseline
- `backend/EatHub/asgi.py` currently exposes the standard Django ASGI application.
- `backend/EatHub/urls.py` has REST route includes; no MCP endpoint or ASGI mount exists.
- `backend/requirements.txt` has Django/DRF/jsonschema but no MCP SDK dependency.
- Existing SimpleJWT authentication belongs to existing REST account flows. It does not by itself establish an MCP OAuth protected-resource integration, resource audience validation or provider-specific OAuth metadata.
- ARCH-07.06 is a merged design document, not a deployed OAuth/OIDC provider, ExternalIdentity store, callback route or token-verification/context-resolution implementation.

## 3. Target architecture

```text
MCP client
  │ HTTPS + supported MCP transport
  ▼
MCP protocol adapter
  ├─ protocol/version negotiation
  ├─ tool discovery from explicit publish allow-list
  ├─ JSON Schema input validation / bounded output
  ├─ MCP error/result translation
  └─ request/correlation tracing
       │
       ▼
Authentication + trusted context resolver
  ├─ validate bearer token / issuer / audience / expiry / scopes
  ├─ resolve canonical actor (never trust model-supplied actor)
  ├─ resolve tenant/membership or verified TableSession
  └─ construct immutable ExecutionContext
       │
       ▼
CapabilityDispatcher (single shared execution path)
  ├─ Registry + canonical JSON Schemas
  ├─ Policy + consent + confirmation
  ├─ RateLimiter + AuditSink + IdempotencyStore
  └─ registered Application handler
       │
       ▼
Django modular monolith / PostgreSQL
```

MCP is an adapter only. It must not import Django models or repositories, calculate prices, change order state, infer identity, or implement authorization rules separately.

## 4. Decisions

### D-01 — Remote transport
Use MCP Streamable HTTP over HTTPS for the remote service, subject to SDK and target-client compatibility verification. Do not introduce legacy HTTP+SSE solely for compatibility without evidence. The precise SDK package/version and deployment server remain an implementation spike decision, not a guessed dependency.

### D-02 — Isolated MCP application surface
Expose a dedicated versioned MCP endpoint (proposed path: `/mcp/v1`) through an explicit ASGI integration. Do not mount an unauthenticated development inspector or expose an interactive debug UI. Keep existing Django REST URLs unchanged.

### D-03 — Registry is the sole tool catalog
A tool is discoverable only when:
1. exact capability ID/version is in an explicit MCP publication allow-list;
2. definition is registered;
3. availability is IMPLEMENTED;
4. handler, input/output schemas, policy, audit, rate limit and idempotency dependencies are ready;
5. the authenticated actor/context can discover it under server policy.

Never publish by wildcard namespace, schema-file scan, or catalog Markdown parsing.

### D-04 — Canonical ID mapping
MCP tool name maps deterministically to one canonical capability ID and version. Do not create MCP-specific business identifiers or payload semantics. The adapter may add only protocol-required wrapper metadata. Tool description is derived from approved capability summary/description; input schema is the canonical definition schema.

### D-05 — Authentication and authorization are separate
Remote MCP production writes require authenticated OAuth access tokens validated for exact issuer, signature/algorithm, audience/resource, expiry/not-before and scopes. OAuth provider/federation selection remains gated by ARCH-07.06 bake-off. A token's subject is mapped to a canonical EatHub actor using verified ExternalIdentity mapping; raw provider IDs are not accepted as business actors.

Public read-only access may be considered later as a deliberately separate anonymous policy class. It must still be rate-limited, audited and bounded. No anonymous write tool is permitted.

### D-06 — Tenant and table context are server-derived
- Restaurant member tenant is resolved from verified principal and active Membership on every invocation.
- Customer TableSession is resolved from a trusted server-side session/handoff binding established before model dispatch.
- Model arguments cannot set actor ID, business ID, table ID, table_session_id, role, permissions, membership or confirmation evidence.
- QR resolver and one-time handoff secrets are intercepted before LLM dispatch and never appear in tool arguments, prompts, MCP logs or tool results.
- Table context is not customer identity or order-history authorization.

### D-07 — Confirmation is not a tool boolean
MCP `readOnlyHint`, `destructiveHint` and other annotations are client UX hints only; they are not authorization controls. Explicit confirmation evidence must be created by trusted adapter/runtime after a verifiable user action and bound to exact capability ID/version/input digest/actor/tenant/table session. A model argument such as `confirmed: true` is never sufficient.

### D-08 — Tool errors
- Invalid JSON-RPC/MCP framing, unsupported protocol versions and malformed protocol envelopes use protocol-level errors.
- Domain/policy/validation failures use stable canonical capability error codes in an MCP tool result marked as an error, with correlation ID.
- Never expose stack traces, SQL, ORM details, cross-tenant existence, raw tokens, PII or secrets.
- Preserve retryable semantics and avoid turning policy denial into a retryable transport failure.

### D-09 — Pagination and resource bounds
Canonical capabilities own pagination semantics. MCP adapter enforces transport-level caps: bounded tool arguments/results, server timeout, cancellation propagation, bounded concurrent requests, and no unbounded list/read tool. It must not silently truncate business results without an explicit cursor/continuation contract.

### D-10 — Tracing and audit
Create request and correlation IDs at the trusted edge. Carry them through MCP adapter → context → dispatcher → handler. Capability audit is authoritative; MCP access logs are operational metadata and must redact authorization headers, session credentials and PII. Never treat a successful HTTP response as proof that the capability business action succeeded.

### D-11 — Stateless transport, server-side authority
Do not use MCP session IDs, connection IDs or client-supplied metadata as identity, tenant or TableSession authority. If transport sessions are used for protocol negotiation, they are not business sessions and may be discarded/recreated without changing domain authority.

### D-12 — No resources/prompts in initial slice
Initial adapter exposes approved tools only. MCP Resources and Prompts are deferred until there is a concrete read-only resource contract and access policy; avoid leaking internal architecture/docs or creating a second application API.

## 5. Hard implementation prerequisites

The following are blockers to production tool publication, not optional future polish:

1. Concrete trusted principal/token validation and actor resolver.
2. Restaurant Membership and TableSession context resolver, including cross-tenant tests.
3. Durable AuditSink and RateLimiter implementations.
4. Durable, concurrency-safe IdempotencyStore for write capabilities.
5. At least one real registered capability with IMPLEMENTED availability and verified Application handler.
6. SDK/transport pinned dependency and protocol conformance tests.
7. Secret/PII redaction, request limits, timeouts and operational health checks.
8. Explicit provider/OAuth compatibility decision for each target MCP client.

No capability may be exposed while any mandatory dependency is missing; Dispatcher currently fails closed for missing audit/rate-limit/idempotency ports.

## 6. Phased delivery

- **Phase A — Contract/design (this document):** boundaries, decisions, prerequisites and threat model.
- **Phase B — SDK/transport spike:** pin candidate SDK, run local Streamable HTTP handshake/tool discovery/notifications/cancellation, document client compatibility; no external endpoint and no real capabilities.
- **Phase C — Trusted auth/context integration:** OAuth resource validation, ExternalIdentity mapping, tenant/Membership/TableSession context.
- **Phase D — Operational ports:** durable audit, rate limit and idempotency.
- **Phase E — First read-only vertical slice:** only implemented public discovery/menu capabilities, with tests and staging allow-list.
- **Phase F — Writes:** after ARCH-07.08 runtime flow and trusted explicit confirmation are implemented; quote/submit never exposed prematurely.

## 7. Rollout boundary

This design does not add an MCP dependency, endpoint, ASGI mount, OAuth provider, token handling, tool registration, migrations, production secrets, network ingress or deployment. SDK selection and runtime implementation require a separate reviewed implementation PR after prerequisite owners and compatibility targets are confirmed.
