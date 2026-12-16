# MCP Confirmation Evidence Lifecycle

**Status:** Proposed architecture; implementation blocked on host-verifiable confirmation semantics  
**Date:** 2026-12-15  
**Scope:** Canonical capability confirmation for high-risk and explicitly confirmed mutations, initially exercised through the MCP adapter.

## 1. Context and verified baseline

EatHub already has:

- `OperationEvidence` in `backend/capabilities/types.py`, carrying capability ID/version, canonical input digest, actor ID, business/table-session binding and verifier actor ID.
- `CapabilityPolicy` checks that evidence matches the exact capability, version, normalized input digest, actor and tenant. Explicit-user confirmation additionally requires `verified_by_actor_id == actor.actor_id`.
- `ExecutionContext.confirmation` as the policy input.
- Dispatcher enforcement before handler execution, with database-backed audit and idempotency adapters.
- A low-level MCP SDK compatibility probe proving the SDK 2.3.0 `InputRequiredResult` / `ElicitResult` multi-round-trip transport path.

The missing component is not a boolean or another context field. It is the trusted lifecycle that can issue, verify, expire and atomically consume evidence. Low-level SDK `request_state` is untrusted pass-through state; `ElicitResult.action == accept` is a user-input result, not a cryptographic or identity attestation.

## 2. Security decision

**MCP elicitation acceptance alone MUST NOT create `OperationEvidence`.**

A transport adapter may issue evidence only when it can validate a host-specific confirmation attestation whose trust contract establishes all of the following:

1. The confirmation originated from the authenticated user interaction associated with the same MCP principal/session, not from model-generated tool arguments.
2. The user was shown a server-generated summary of the exact operation, not a model-authored or client-mutated summary.
3. The attestation is bound to the exact pending challenge and canonical operation digest.
4. The attestation is fresh, authentic, and cannot be replayed across sessions, users, tenants, tools or payloads.

OAuth authentication of the MCP client/session does not by itself prove the user approved a particular operation. A generic elicitation response does not satisfy this contract unless a host's documented and verifiable mechanism provides the required attestation.

If a host cannot provide this guarantee, the adapter MUST fail closed for capabilities requiring confirmation. Read-only and non-confirmation capabilities continue independently.

## 3. Domain lifecycle

Introduce a canonical confirmation application service behind ports. The service is transport-neutral; MCP is one possible adapter.

### 3.1 Prepare

After authentication, tenant resolution, OAuth scope checks and canonical schema validation, run a dedicated pre-confirmation authorization phase. It must enforce actor type, tenant, disclosure purpose, RBAC, risk policy and idempotency requirements while deliberately deferring only the confirmation-evidence predicate. Reuse the canonical policy implementation (for example, an explicit `authorize_preparation` mode); do not duplicate or weaken authorization rules. The normal dispatcher authorization still runs again at execution time with evidence attached.

Then:

1. Resolve the canonical capability definition and normalize its input using the same schema/canonicalization rules used by the dispatcher.
2. Compute `payload_digest(normalized_input)`.
3. Generate a cryptographically random opaque challenge secret (at least 256 bits). Persist only a keyed hash/digest of the secret; never persist or log the raw secret.
4. Persist a pending challenge with exact immutable bindings:
   - capability ID and semantic version;
   - canonical payload digest;
   - actor type and actor ID;
   - business ID and table-session ID, including explicit nulls;
   - authenticated principal/session/client binding;
   - channel and verifier/attestation profile;
   - digest of the required idempotency key (when the capability requires one), so the approval cannot be replayed under a different idempotency operation;
   - creation and expiry timestamps;
   - state and attempt counters.
5. Return a bounded, non-sensitive confirmation presentation generated from server-owned capability metadata and a canonical, allowlisted summary. Do not expose private challenge material to the model as a substitute for proof.

Preparation MUST NOT execute the mutation or reserve domain resources unless the capability's own quote/reservation contract explicitly requires it.

### 3.2 Host interaction

The adapter may use MCP elicitation to display the server-generated summary and collect a response. It must preserve protocol compatibility:

- Use `InputRequiredResult` only for protocol revisions that support it.
- Keep a legacy-compatible path for older negotiated protocol versions.
- Treat all low-level `request_state`, `input_responses`, elicitation text and action values as untrusted transport input.
- Bind any round-trip reference to the persisted challenge and authenticated connection; do not put authoritative actor, tenant, permission or confirmation fields in model-visible arguments.

The adapter must pass the host response to a registered `ConfirmationAttestationVerifier`. That verifier returns a typed, trusted attestation only after validating the host's documented proof format, signature/authenticity, freshness, challenge binding and authenticated user/session binding. A generic accept/decline value is insufficient.

### 3.3 Verify and consume

A confirmation application service consumes a verified attestation in one database transaction:

1. Lock the challenge row with `SELECT ... FOR UPDATE`.
2. Verify challenge exists, is pending, is not expired, is not revoked, and has not exceeded bounded attempts.
3. Compare every immutable binding against the freshly resolved execution context and canonical payload digest.
4. Verify attestation issuer/profile, subject, challenge ID, digest, session binding, issue time and expiry.
5. Atomically transition the challenge from pending to consumed and persist a one-time evidence record / consumption identifier.
6. Construct the in-process trusted `OperationEvidence` object inside the same transaction scope as the subsequent canonical dispatcher invocation.

The state transition, evidence persistence, canonical dispatcher execution, idempotency result and success audit must commit or roll back as one database transaction. The current dispatcher runs policy authorization before its internal write/idempotency transaction; therefore the implementation must add an outer application-service transaction boundary around challenge lock/consume plus the full synchronous dispatcher invocation. The dispatcher's existing atomic blocks may be nested savepoints, but the outer transaction owns the final commit. Keep this path limited to bounded database work; external effects must be emitted through a transactional outbox after commit.

Concurrent consume attempts must result in exactly one success. A replay, mismatch, expired challenge, unknown verifier or verifier outage fails closed and must never call the capability handler. A crash or exception before the outer commit rolls back both challenge consumption and domain/idempotency/audit writes. A retry can then safely re-enter using the same idempotency key and pending challenge, subject to expiry.

The application service invokes the canonical dispatcher with the in-process trusted evidence in `ExecutionContext.confirmation`. The dispatcher remains the final policy enforcement point; the MCP adapter does not bypass it.

## 4. Persistence model (proposed)

A new confirmation app/model may use the following conceptual records. Exact names are implementation details.

### ConfirmationChallenge

- UUID primary key (unguessable ID is not a substitute for secret entropy).
- `secret_digest` (keyed digest, unique; raw secret never stored).
- capability ID/version and canonical payload digest.
- actor type/ID, business ID, table-session ID.
- authenticated principal/session/client binding.
- digest of the required idempotency key when the capability declares `IdempotencyMode.REQUIRED`.
- channel, verifier profile/issuer.
- state: PENDING, CONSUMED, DECLINED, EXPIRED, REVOKED.
- created_at, expires_at, consumed_at, declined_at, revoked_at.
- bounded attempt count and terminal reason code (no secrets or payload content).

### ConfirmationEvidence

- UUID primary key and one-to-one challenge reference.
- exact capability/version/digest and actor/tenant/session bindings copied as immutable audit snapshots.
- verifier profile/issuer and attestation identifier / replay key.
- verified_at and evidence expiry / policy version.
- consumed marker or consumption relation tied to one invocation, depending on transaction design.

Database constraints must enforce uniqueness for challenge secret digest, attestation replay identifier within verifier namespace, and one evidence issuance per challenge. Challenge and evidence records are not editable through generic admin paths. Administrative revocation must be explicit, audited and race-safe.

Do not store raw confirmation tokens, signed host assertions, access tokens, private keys or full sensitive operation payloads in logs. Store only digests and allowlisted metadata.

## 5. Binding and canonicalization rules

- Canonical payload digest is computed server-side after schema validation and normalization, using the existing canonical JSON digest function or a versioned successor.
- Digest algorithm and canonicalization version are recorded to avoid silent semantic drift.
- For required-idempotency mutations, bind a digest of the transport idempotency key into the challenge. The raw key is not part of the tool arguments and must not be logged.
- Unknown fields are rejected before challenge creation.
- Capability version is mandatory; a new version cannot inherit an old challenge.
- Actor, tenant, table session, channel and authenticated session are re-resolved at consume time; values echoed by the host or model are never authoritative.
- A change to any operation field invalidates the challenge and requires a new confirmation.
- Do not bind only to order ID or tool name: bind to the entire canonical mutation payload.

## 6. Expiry, retries and idempotency

- Use a short configurable TTL, initially proposed at 5 minutes, with a hard maximum policy cap. Persist UTC timestamps and compare using database time where practical.
- Decline, expiry, revocation and successful consumption are terminal states. No transition back to pending.
- A failed transport round-trip may retry presentation while the same challenge remains pending and unexpired; it must not mint a second evidence record.
- A capability execution retry after a committed success uses the capability's existing idempotency contract and the same key; it must return the stored result without re-consuming evidence. The first consume and first execution must share the outer transaction described above, so a failed execution does not strand a consumed challenge.
- The idempotency key remains transport metadata (HTTP `Idempotency-Key` where applicable), never a tool argument.
- A consumed challenge cannot authorize a different idempotency key or a different payload. Define and test the relationship between evidence consumption and idempotent execution before implementation; avoid a crash window that consumes evidence but loses the operation's durable idempotency outcome. Preferred design is a single transaction that consumes evidence, executes bounded DB work, writes idempotency result and audit together. External side effects require an outbox and are outside this transaction.

## 7. Failure and abuse controls

Fail closed on:

- missing or invalid attestation;
- unsupported host/verifier profile;
- unknown, expired, declined, revoked, consumed or mismatched challenge;
- actor, tenant, table-session, client or session drift;
- payload/capability version mismatch;
- verifier key/configuration outage or invalid signature;
- replay, concurrent consume, rate-limit or persistence failure.

Apply rate limits to prepare, decline and invalid verification attempts by authenticated actor, tenant, session and client. Bound outstanding pending challenges per actor/session. Use generic external errors that do not reveal whether a challenge ID exists. Emit append-only audit events for prepared, declined, expired, revoked, verification-denied and consumed outcomes, with correlation IDs and reason codes but no secrets.

Background expiry cleanup is storage hygiene only; authorization must check expiry synchronously even if cleanup has not run.

## 8. Trust boundary and provider neutrality

Define a narrow port such as:

- `ConfirmationAttestationVerifier.verify(response, challenge, authenticated_context) -> VerifiedConfirmationAttestation`

Implementations are selected from a fixed server-side allowlist by trusted channel/profile configuration. Never select a verifier based on model arguments, arbitrary issuer URLs or untrusted claims. No generic "accept means verified" fallback exists.

This design does not require an external KMS or identity provider. Database stores challenge/evidence metadata; runtime-protected secrets may protect keyed challenge digests and any local verifier credentials. Key material must not be stored in the database or repository. A future KMS can implement the same provider-neutral port.

## 9. Required tests before any mutation uses this lifecycle

- Challenge creation stores only secret digest; raw secret absent from DB/logs.
- Exact payload, capability/version, actor, tenant, table session, channel, client and session binding.
- Reject changed payload, actor, tenant, session, capability version and stale verifier profile.
- Expiry at boundary; decline/revoke/expired/consumed terminal behavior.
- Invalid signature, wrong issuer/audience/subject, stale/future attestation, unsupported verifier and verifier outage.
- Parallel consume race using PostgreSQL; exactly one consumer succeeds.
- Replay across same and different challenges, users, tenants, tools and sessions.
- Transaction rollback proves no evidence is consumed if operation/idempotency/audit transaction fails; verify this with the outer transaction spanning challenge consumption and full dispatcher invocation.
- Required idempotency-key mismatch is rejected; same-key retry after committed success returns stored result without re-consuming evidence.
- Idempotent retry after successful execution returns the stored result without re-consuming evidence or re-executing the mutation.
- Host response cancellation/timeout and legacy protocol behavior.
- Dispatcher still rejects missing or mismatched `OperationEvidence`; no adapter bypass.
- Security tests ensure `request_state`, `input_responses`, tool arguments and model-provided fields cannot mint trusted evidence.

## 10. Rollout gates

1. **Design accepted:** host trust profiles and evidence semantics are documented.
2. **Backend ready:** persistence, application service, verifier port, transaction integration and PostgreSQL race tests pass.
3. **MCP adapter ready:** supported host verifier integration is independently proven; unsupported hosts fail closed.
4. **Capability tested:** end-to-end tests prove the real authenticated host path and exact mutation lifecycle.
5. **Production enabled:** separate explicit release approval, monitoring, rate limits, key recovery, rollback and incident procedures.

No production route mounting, migration application, feature activation, deployment or capability publication is authorized by this document.

## 11. Open blocker

The current generic MCP elicitation result does not provide a verified host attestation by itself. Before implementing a verifier, select and prove a host-specific trust contract. If no supported host exposes verifiable confirmation provenance, do not pretend that the protocol supplies it; keep high-risk MCP mutations unpublished and use a separately authenticated confirmation mechanism when one is designed.


## 12. Host research: ChatGPT and protocol-level confirmation

**Research date:** 2026-12-16. This section records the current public documentation boundary; it is not a claim that every ChatGPT surface has identical behavior.

### 12.1 What ChatGPT documents

OpenAI's current MCP-server guidance states that tool annotations influence ChatGPT/Codex confirmation and safety behavior, but do not replace authorization, validation or confirmation in the server. It describes MCP elicitation as a way to request structured information and warns against using it to bypass normal authentication.

OpenAI's authentication guidance documents two separate identities:
- mTLS authenticates ChatGPT as the MCP client at the transport layer.
- OAuth 2.1 authenticates the end user and authorizes tool access.

The documented OAuth authorization-code + PKCE flow proves account authentication and granted scopes. It does not attest that the user approved a particular operation payload.

No public OpenAI MCP-server documentation reviewed for this design describes a signed, server-verifiable per-operation approval assertion, a callback carrying a cryptographically verifiable approval receipt, or a stable authenticated ChatGPT UI session identifier that can be bound to \`OperationEvidence\`.

Therefore:
- \`readOnlyHint\` / \`destructiveHint\` and any ChatGPT confirmation UI are UX/safety signals, not EatHub authorization evidence.
- ChatGPT mTLS identity is client identity, not user approval.
- OAuth subject/client/token claims authenticate the principal/client and grant; they do not prove consent to a specific mutation.
- Do not infer a cryptographic approval attestation from a successful tool call, elicitation response or host confirmation prompt.

### 12.2 MCP elicitation semantics

The MCP 2026-07-28 specification defines form and URL elicitation. It says \`action: "accept"\` means the user explicitly approved/submitted the elicitation interaction. However, the protocol does not mandate a particular UI implementation; client approval controls are a SHOULD, not a cryptographic attestation requirement. The response is still a client-supplied protocol message. It does not carry a standard signed statement proving which authenticated human saw and approved the exact server-generated mutation summary.

For URL mode specifically, \`accept\` means consent to open/navigate to the URL; it does not mean the out-of-band operation is complete. The server must determine completion from its own state or a secure callback. The MCP specification also prohibits pre-authenticated URLs and requires the server to verify the identity of the user who opens the URL.

Consequently, a generic form-mode accept or URL-mode accept must not mint \`OperationEvidence\`.

### 12.3 Viable provider-neutral fallback: EatHub-owned confirmation

If the host cannot provide a verifiable approval attestation, use an EatHub-owned, separately authenticated confirmation interaction rather than pretending MCP itself proves approval:

1. The canonical confirmation service creates a pending challenge bound to the exact capability/version, normalized payload digest, actor, business/table session and idempotency digest.
2. MCP returns a normal HTTPS link to an EatHub confirmation endpoint, or uses URL-mode elicitation only when the connected host explicitly advertises and passes compatibility tests for URL mode. URL-mode acceptance is only consent to navigate.
3. The link carries only an opaque challenge locator, never a bearer authorization secret. It must not be pre-authenticated.
4. The user opens the EatHub origin in a browser. The endpoint requires a normal authenticated EatHub account session, verifies that its actor matches the challenge actor, and displays a server-generated allowlisted summary of the exact pending operation.
5. A deliberate same-origin POST, protected by normal CSRF controls and reauthentication/step-up policy where required, records approval against the challenge. The server derives actor identity from its authenticated browser session, not form fields or query parameters.
6. The MCP retry is authenticated again and re-resolves the actor/tenant. The canonical service verifies the persisted approval, bindings, expiry and one-time state before constructing \`OperationEvidence\` and invoking the dispatcher in the required outer transaction.

The authenticated EatHub browser session and server-side approval record are the proof source; the MCP client response merely resumes the workflow. A copied link alone cannot authorize anything. If the user is not logged in, require sign-in; if the logged-in actor differs, deny.

This can be implemented as a minimal server-rendered confirmation endpoint within the existing Django application, without introducing a separate customer/restaurant/admin frontend. Whether ChatGPT's current connector surface supports MCP URL-mode elicitation must be verified in a real compatibility test; until then, an ordinary user-openable HTTPS link is the portable fallback.

### 12.4 Required host compatibility matrix

Before enabling any adapter-specific shortcut, test and record per host/surface:
- whether elicitation is advertised and supported;
- form and URL mode support separately;
- whether an approval prompt is actually shown for the exact operation summary;
- whether accept/decline/cancel semantics match the MCP specification;
- whether the response is bound to the same authenticated MCP principal and connection;
- whether any documented verifiable approval attestation exists (do not infer one from UI behavior);
- whether the ordinary EatHub confirmation link can be opened and resumed.

Until a host has a documented and independently verified attestation contract, classify it as \`NO_HOST_ATTESTATION\` and use the EatHub-owned confirmation flow for high-risk mutations.
