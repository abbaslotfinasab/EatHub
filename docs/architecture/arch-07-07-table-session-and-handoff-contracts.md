# ARCH-07.07 — TableSession and Channel Handoff Contracts

- Status: Proposed; not registered or exposed at runtime
- Contract family: `table.resolve_context` v1
- Related: Capability Catalog v1, Capability Contract Standard, ADR-010

## 1. Trust boundaries

There are three distinct secrets/references:

1. **Physical QR token** — long-lived, printed on a table; resolves only to the server-side table record.
2. **TableSession credential** — short-lived bearer credential held by trusted server-side channel infrastructure. It must not be included in model-visible tool output or conversation history.
3. **Handoff code** — one-time, short-lived code used to transfer a TableSession binding into a supported channel. It is not a customer identity and is not reusable.

The canonical `TenantContext.business_id` and `TenantContext.table_session_id` are resolved by trusted server code after validation. They are never accepted from LLM arguments, client JSON, provider user IDs, display names, QR claims or user-supplied table numbers.

## 2. QR resolver

### Request

`GET /r/{opaque_qr_token}` is the proposed protocol-level resolver path. Exact route and hostname are deployment decisions.

The raw QR token is accepted only at this boundary. It must be redacted from application, proxy, analytics, tracing and error logs. Responses for unknown, revoked, inactive and malformed credentials should be externally indistinguishable to prevent table enumeration.

### Successful internal result

The resolver performs one database transaction:

1. Validate token syntax and compute the keyed digest.
2. Resolve exactly one active credential and its active table/business.
3. Verify the business is eligible for public ordering context.
4. Create a new independent TableSession with fixed `expires_at`.
5. Create a one-time handoff code bound to that session, with a five-minute expiry.
6. Persist audit metadata without the raw QR/session/handoff secrets.
7. Return only the minimum display context and handoff instruction to the protocol boundary.

No resolver response returns a database primary key as authority or the raw QR token.

## 3. Canonical capability contract

The public capability remains `table.resolve_context@1.0.0` and is proposed as server-deduplicated/read-only from the catalog perspective, while session creation is an internal side effect that must be safely deduplicated per resolver request.

Caller input schema:

```json
{
  "type": "object",
  "required": ["qr_token"],
  "additionalProperties": false,
  "properties": {
    "qr_token": {
      "type": "string",
      "minLength": 40,
      "maxLength": 128,
      "pattern": "^[A-Za-z0-9_-]+$"
    }
  }
}
```

The QR token is accepted only by the resolver boundary; ordinary model-facing capabilities should not receive or echo it. If the provider cannot protect this field from model-visible history, the adapter must resolve it before invoking the model and pass only a server-verified internal context.

### Resolver-boundary handoff result

```json
{
  "data": {
    "restaurant": {
      "slug": "sample-pizzeria",
      "display_name": "Sample Pizzeria"
    },
    "table_label": "Table 12",
    "table_context_status": "active",
    "expires_at": "2026-12-06T22:00:00Z",
    "handoff": {
      "method": "one_time_code",
      "code": "short-lived-code",
      "expires_at": "2026-12-06T20:05:00Z"
    }
  },
  "meta": {
    "capability": "table.resolve_context",
    "version": "1.0.0",
    "request_id": "req_example",
    "correlation_id": "corr_example"
  }
}
```

This illustrative result is returned only by the initial resolver boundary to the user/device handoff surface; it is not a model-facing tool result. A trusted channel adapter must intercept a pasted/deep-linked code and exchange it before dispatching the message to the LLM, then retain the resulting session binding server-side. Neither the handoff code nor the TableSession bearer credential is included in model prompts, tool outputs or conversation history. The code is a temporary bearer secret and must be redacted from logs and invalidated after one successful exchange.

## 4. Handoff exchange

### Code properties

- At least 128 bits of cryptographic randomness; URL-safe encoding.
- Store only keyed digest and key version.
- Bound to one TableSession and optionally one intended channel/provider when known.
- Fixed expiry of five minutes; one successful consume only.
- Atomic consume under a row lock or equivalent conditional update.
- Replays, concurrent second consumes, expired codes and revoked/expired parent sessions fail closed.
- Generic external errors; no information about whether a code was previously valid.

### Adapter exchange

The adapter intercepts the code before LLM dispatch and exchanges it through a private server-to-server endpoint or internal application service. On success it receives a trusted session binding, not an unrestricted table credential. It constructs `ExecutionContext.tenant` from the resolved server record. The code and resulting session credential are not forwarded to the model.

If a channel has a supported deep link, the resolver may redirect using the one-time code. If not, it returns a short copyable fallback code. Provider-specific links must be validated in the corresponding adapter compatibility card; no provider URL format is assumed here.

## 5. Subsequent capability enforcement

For every table-scoped operation, server code must:
- Load the TableSession from trusted adapter context.
- Verify `status=active`, `revoked_at IS NULL`, `expires_at > now()`.
- Verify the table and business are active and belong to the same tenant.
- Derive business/table/session identifiers from the persisted session.
- Enforce actor, consent, confirmation, resource ownership and capability policy separately.
- Reject any caller input attempting to override tenant, table or session context.

The existing `TenantMode.TABLE_SESSION` policy check is necessary but not sufficient: it currently checks that trusted context values are present; the future resolver must prove that those values refer to a live persisted session.

## 6. QR lifecycle commands

Restaurant-side operations are private, authenticated and audited:
- Create a table with a business-scoped label.
- Issue/print a QR credential.
- Rotate a credential (old credential revoked in the same transaction as replacement activation).
- Revoke a credential.
- Deactivate a table (all its active credentials and sessions become unusable).
- Inspect non-secret metadata and audit history.

No raw token is readable after issuance. Reprinting requires explicit rotation and a newly displayed secret/QR, not retrieval of the old token.

## 7. Error contract

| Code | Meaning | Retryable |
|---|---|---|
| `TABLE_CONTEXT_INVALID` | QR token malformed, unknown, revoked, or table/business inactive | no |
| `TABLE_SESSION_EXPIRED` | Session expired or parent table/credential revoked | no |
| `TABLE_SESSION_REVOKED` | Session explicitly revoked | no |
| `HANDOFF_CODE_INVALID` | Code unknown, expired, already consumed or parent session unusable | no |
| `RATE_LIMITED` | Resolver/handoff abuse threshold exceeded | yes, after backoff |
| `INTERNAL_ERROR` | Unexpected resolver failure | yes |

Public resolver may intentionally collapse the first three conditions into one generic HTTP response to prevent enumeration. Internal audit may retain the precise reason.

## 8. Idempotency and concurrency

- QR scan retries must not create an unbounded number of sessions. Use a resolver request id/idempotency key scoped to the QR credential and a short bounded retry window, or deduplicate repeated handoff creation for the same request.
- Handoff code consumption must be atomic; only one concurrent exchange succeeds.
- Credential rotation must serialize on the table/credential row and leave at most one active credential.
- Table deactivation/revocation must prevent new sessions immediately and invalidate existing sessions on their next protected operation.
- Order submit idempotency remains separate and must bind the validated TableSession.

## 9. Data minimization and observability

Safe audit fields: event type, credential/session internal IDs, business/table internal references, actor type/ID when known, channel, request/correlation IDs, outcome/reason class and timestamp.

Never log: raw QR token, session bearer token, handoff code, full resolver URL, customer phone, or conversation content. Metrics use aggregate counts and bounded labels; never use raw tokens or customer identifiers as metric labels.
