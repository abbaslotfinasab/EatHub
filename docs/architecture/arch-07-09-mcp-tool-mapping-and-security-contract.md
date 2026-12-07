# ARCH-07.09 — MCP Tool Mapping & Security Contract

**Status:** Proposed adapter contract; no tool is currently published

## 1. Canonical mapping rules

| Capability metadata | MCP representation | Enforcement |
|---|---|---|
| capability ID + version | stable MCP tool name + adapter mapping entry | Registry resolution on every invocation |
| summary/description | tool title/description | Documentation only; not authorization |
| input_schema | tool inputSchema | Validate at protocol edge and again in Dispatcher |
| effect=read/write | readOnlyHint annotation | Dispatcher definition remains authoritative |
| risk | destructiveHint where appropriate | Server policy, never client hint |
| required_scopes | no model-controlled field | Token/principal + server context |
| tenant_mode | no caller authority field | Trusted context resolver |
| confirmation | no `confirmed` boolean | Trusted OperationEvidence |
| availability | tool discovery filter | Only IMPLEMENTED + allow-listed |
| rate_limit_class | invisible to model | Server RateLimiter port |
| idempotency | bounded request metadata only | Dispatcher + durable store |

MCP annotations are descriptive hints for clients. They cannot weaken or replace server policy.

## 2. Tool naming and versions

Use a deterministic mapping table:
- canonical capability ID is the stable logical key;
- MCP adapter pins one supported canonical version for each exposed tool;
- a breaking canonical major version creates a separately versioned tool mapping or a controlled deprecation window;
- never silently change the meaning of an existing MCP tool name;
- do not expose arbitrary client-selected version strings as a way to bypass policy.

Preferred tool name is the exact canonical ID where supported by the selected SDK/client. If a target client imposes a stricter name grammar, use a reversible stable encoding and include the canonical ID/version in server-owned mapping metadata. The mapping is adapter metadata, not a second schema.

## 3. Initial tool publication allow-list

The following is a future candidate set, **not an active tool list**:

| Candidate | Initial exposure | Gate |
|---|---|---|
| restaurant.discover | read-only | real handler, public DTO, rate limit + audit |
| restaurant.get_profile | read-only | same |
| menu.get_public | read-only | same, tenant-safe |
| menu.search_items | read-only | bounded pagination, query limits |
| menu.get_item | read-only | same-business/public availability rules |
| table.resolve_context | never model-callable | trusted QR bootstrap only |
| customer.resolve_identity | defer | proof-of-control flow and verified identity mapping |
| cart.create_draft / cart.update | defer | persisted TableSession, durable idempotency, draft owner checks |
| checkout.create_quote | defer | ARCH-07.08 runtime and money/currency decisions |
| checkout.confirm / submit | defer | exact quote consent, durable idempotency, transaction tests |
| orders.get_status / orders.cancel | defer | ownership/session authorization and cancellation policy |
| restaurant_ops.* / platform_admin.* | never wildcard | each exact operation separately reviewed |

A Markdown catalog entry or JSON Schema file is not proof of implementation. Discovery must enumerate registered definitions that satisfy the publication gate.

## 4. Invocation pipeline

1. Receive HTTPS MCP request and negotiate supported protocol version.
2. Validate protocol envelope and apply request/body/concurrency limits.
3. Validate bearer token and resource audience, unless the exact published capability is explicitly anonymous read-only.
4. Resolve canonical actor and trusted tenant/TableSession context server-side.
5. Resolve tool name to one pinned canonical capability ID/version from allow-list.
6. Validate input schema; reject unknown and authority-bearing fields.
7. Build immutable ExecutionContext with `channel="mcp"`, request/correlation IDs, server-derived actor/tenant, disclosure purpose, trusted confirmation evidence and idempotency key.
8. Invoke CapabilityDispatcher exactly once.
9. Translate CapabilityResult or CapabilityError to MCP content/structured result.
10. Redact and emit operational logs; capability audit is written through Dispatcher.

The MCP handler must not call Django ORM, domain services or model methods directly.

## 5. Input contract and forbidden fields

Never accept caller/model authority fields, even if a generic schema could represent them:
- actor_id, actor_type, role, permissions, scopes;
- business_id, tenant_id, table_id, table_session_id;
- customer_id as an authorization claim;
- price, subtotal, tax, discount, total, currency, stock/availability override;
- payment_status, order_status override;
- consent/confirmation evidence object or `confirmed=true`;
- raw QR token, one-time handoff code or TableSession bearer credential.

If a canonical business input legitimately needs a public restaurant slug or item ID, validate it under the capability's own schema and resolve its ownership server-side.

## 6. Authentication model

Production authenticated MCP requests require:
- HTTPS only;
- OAuth 2.1 authorization-code flow with PKCE S256 for interactive clients, where supported;
- exact issuer and resource-server metadata;
- signature verification using trusted issuer keys and explicit algorithm allow-list;
- audience/resource, expiry, not-before, issuer and scope validation;
- safe JWKS rotation and cache expiry;
- verified subject-to-ExternalIdentity mapping;
- live membership/role/permission lookup for restaurant actors;
- revocation and key-rotation behavior.

OAuth client identity identifies the application, not the human customer or restaurant actor. Do not authorize a restaurant action solely because a client application is trusted.

No OAuth vendor or authorization server is selected by this contract. Do not reuse SimpleJWT access tokens as MCP OAuth tokens without a separately reviewed resource-server compatibility design.

## 7. Consent and confirmation

For high-risk/write tools:
- the client must show the exact canonical quote/operation summary;
- the user must explicitly confirm that exact operation;
- trusted runtime creates OperationEvidence only after verifying the confirmation signal;
- evidence binds canonical capability ID/version, normalized input digest, actor, business and TableSession;
- changed arguments, quote digest, actor, tenant or table invalidate evidence;
- model-generated natural-language interpretation is not evidence.

If a target MCP client cannot provide a reliable explicit confirmation signal, disable the affected write tool for that client. Do not weaken the capability's confirmation requirement.

## 8. MCP result/error mapping

Success:
- `content`: concise human-readable summary safe for the current actor;
- `structuredContent`: canonical allow-listed output DTO when supported by selected MCP protocol/SDK version;
- `isError=false`.

Capability failure:
- `isError=true`;
- stable `code`, safe `message`, `retryable`, `correlation_id`;
- no traceback, SQL, internal path, secrets, full phone or cross-tenant resource details.

Protocol errors (malformed JSON-RPC, unsupported method/version, invalid envelope) remain protocol errors. Do not disguise an authorization denial as successful empty data.

## 9. Pagination, timeouts and cancellation

- Use canonical cursor/page contracts; no adapter-only offset semantics.
- Bound page size, query length, input bytes, output bytes and concurrent tool calls.
- Propagate cancellation to the Application handler where safe.
- Apply per-tool timeout class and an overall request deadline.
- Never retry a write automatically with a new idempotency key.
- Retry of a write must preserve the same key and canonical fingerprint.
- If the handler outcome is uncertain, return a retryable/in-progress error with the same idempotency guidance.

## 10. Version compatibility

Maintain an explicit matrix for:
- MCP protocol versions supported by the selected SDK;
- Streamable HTTP behavior and session handling;
- tool annotations and structured content support;
- OAuth authorization/resource metadata support;
- client compatibility (ChatGPT, Claude and other approved clients);
- canonical capability contract versions.

A protocol upgrade must pass handshake, discovery, schema, error, cancellation, auth and security regression tests before rollout.
