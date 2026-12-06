# ARCH-07.10 — External Identity Persistence & Lifecycle Contract

- Status: Conditionally approved by product owner on 2026-12-06, subject to the two security contract refinements in Sections 10–11; no runtime behavior, schema change, migration, provider selection, or endpoint authorized
- Date: 2026-12-06
- Baseline: `develop` at `8b477bb53fa2c6c24352b2bfeb457e6b3a029718`
- Related: ARCH-07.06 External Identity Domain & Contracts; ARCH-07.06 Identity Linking Threat Model; ARCH-07.06 OAuth Provider Decision; ARCH-07.09 MCP Authentication & Tenant Context Contract

## 1. Decision required before persistence implementation

The earlier domain proposal requires both a unique external identity and retained revocation tombstones, but the phrase "unique active identity" leaves an unsafe ambiguity: can a revoked provider subject be assigned to a different EatHub User later?

This contract resolves that ambiguity conservatively:

**A provider identity key may be permanently reserved by its first successfully linked EatHub User only when the provider contract guarantees that the subject is stable and is never reassigned to another person.** Revocation disables authentication but does not release the key for reassignment. Re-linking is permitted only to the same canonical User, after a fresh proof-of-control and explicit confirmation. Moving an external subject to another User is an exceptional account-recovery operation requiring a separately approved, audited process; it is not ordinary link/unlink behavior.

This reservation rule does not make a recyclable identifier safe. If a provider can reassign a subject (for example, a phone number or mutable handle), that value must not be used as a durable ExternalIdentity key or to authenticate a long-lived EatHub User. Such a channel may provide only short-lived, session-bound context after fresh proof, without cross-session account mapping. A provider adapter must document and evidence its subject-stability guarantee before it is eligible for durable linking.

## 2. Canonical external identity key

The lookup key is the exact tuple:

`(provider_namespace, issuer, subject)`

- `provider_namespace` is a server-configured, normalized identifier for the channel or identity system. It is not supplied as an authority-bearing value by the model.
- `issuer` is the exact issuer identifier validated against the provider configuration. For systems without an issuer concept, use a documented stable namespace value owned by the adapter; never use a display name or client ID.
- `subject` is the exact opaque provider subject after provider-specific validation. It must be stable, unique within its namespace, and non-reassignable for the lifetime of the mapping. Do not lowercase, trim, parse, or otherwise normalize it unless the provider's authoritative specification explicitly defines that canonicalization. A phone number, email address, mutable username, or handle is not acceptable merely because a provider returns it as an identifier.
- Each provider adapter must carry a reviewed compatibility record describing the source of its stable-subject guarantee, account deletion/recreation semantics, and any documented subject migration behavior. If the guarantee cannot be established, durable linking is disabled for that provider.
- OAuth client identity is separate and is not part of the human identity key.
- Email, phone, username, display name, Telegram handle, WhatsApp phone, table QR, and model-supplied IDs are never fallback keys.

All three key components must be non-empty, bounded, and validated before persistence. The eventual database schema must enforce `NOT NULL` and non-empty `CHECK` constraints for all three key columns (plus explicit maximum lengths), so nullable/blank values cannot bypass the unconditional unique constraint. Application validation alone is insufficient. Raw subject values must not appear in logs, traces, metrics labels, or public errors.

## 3. Persistence constraints

The eventual relational model should be provider-agnostic and point directly to the canonical `accounts.User` model.

Required invariants:

1. Enforce an **unconditional database unique constraint** on `(provider_namespace, issuer, subject)`, including revoked rows. Application-level pre-checks are not sufficient.
2. A single external key can belong to at most one EatHub User for its entire retained lifetime.
3. A User may have multiple external identities, including multiple identities under one provider where policy allows.
4. Retain revoked identity rows as tombstones; do not hard-delete and recreate a key as part of ordinary unlink/relink.
5. The identity's canonical `user_id` is immutable after initial successful linking. Ordinary link/revoke code must reject attempts to change it.
6. External identity rows use only `verified` and `revoked` lifecycle states. A pending link is represented by a separate challenge record, not by a pending identity row. Only `verified` identities may authenticate.
7. Keep provider metadata minimal and allow-listed. Never persist bearer tokens, refresh tokens, authorization codes, OTPs, PKCE verifiers, private keys, or client secrets in this table.
8. Do not use a generic polymorphic principal reference. Service/workload identities require a distinct model and authentication path.
9. Database foreign-key deletion behavior and privacy retention must be reviewed against ADR-013 before a migration is proposed; tombstone retention is not a blanket override of lawful deletion requirements.

A partial unique constraint on active rows is insufficient for the key reservation rule. The database constraint must cover every retained ExternalIdentity row. Pending link challenges are separate records and do not reserve an external subject before proof is validated and the link commits.

## 4. Linking and revocation lifecycle

### First link

1. An authenticated EatHub User starts a link for a server-allow-listed provider.
2. The server creates a cryptographically random, single-use challenge bound to the initiating User, provider, intended action, expiry, and relevant request context.
3. Only a hash of the challenge is stored in a dedicated challenge record. The challenge is short-lived, rate-limited, and consumed atomically; it does not store or reserve an unverified provider subject.
4. The provider proof is validated independently (signature/issuer/audience/time/state/nonce/PKCE as applicable), producing the exact trusted provider/issuer/subject tuple.
5. The user explicitly confirms the link before persistence.
6. In one transaction, the application consumes the challenge and inserts the verified identity. The unconditional ExternalIdentity unique constraint arbitrates races between different users claiming the same provider key.
7. A uniqueness conflict returns a generic public response; internal audit classifies the conflict without exposing the other account.

### Re-link after revocation

- The same provider key may be reactivated only for its original `user_id`.
- A fresh challenge and fresh provider proof are mandatory.
- The previous row is reactivated; a second row for the same key is never created.
- Re-linking is rejected if the initiating EatHub User differs from the immutable original owner.
- Revocation takes effect on the next protected request; cached identity authorization is not permitted.

### Exceptional account recovery

Changing ownership of a reserved provider key is not supported by ordinary self-service APIs. If recovery is ever required, it must be a separate security-reviewed workflow with stronger proof of control over both the existing EatHub account and the external identity, dual control for support-assisted cases, immutable audit, and explicit approval. No implementation is authorized by this document.

## 5. Concurrency and failure semantics

PostgreSQL is the source of truth for uniqueness and challenge consumption.

- Two concurrent attempts to link the same external key to different Users: exactly one transaction may create the mapping; the other is denied.
- Two concurrent completions of one challenge: exactly one may consume it.
- A transaction failure after challenge validation must not leave a verified mapping without the corresponding committed challenge consumption and audit outcome.
- A replayed, expired, mismatched, or already-consumed challenge is denied.
- A revoked mapping never authenticates, even if an old provider token remains cryptographically valid.
- Unknown provider, issuer mismatch, subject mismatch, and ownership conflict produce generic external errors.

Tests must run against PostgreSQL, not only SQLite or mocked repositories, for uniqueness and transaction race guarantees.

## 6. Required application/repository boundary

The application layer should depend on provider-neutral ports, not Django ORM models or channel SDKs. The minimum responsibilities are:

- Resolve a verified external key to one active EatHub User.
- Create a pending link challenge in a separate persistence record without exposing the raw challenge after issuance or storing an unverified provider subject.
- Atomically consume a challenge and persist the first verified mapping.
- Revoke a mapping only when owned by the authenticated User.
- Re-link a revoked mapping only to the same immutable User after fresh proof.
- List only safe provider labels, status, and timestamps for the authenticated User.

The provider adapter validates provider protocol evidence and constructs a trusted value object. The application service owns linking policy and state transitions. The repository owns transactional persistence and uniqueness handling. MCP/channel tool arguments never supply `user_id`, `issuer`, `subject`, tenant, role, or permissions as trusted authority.

## 7. Acceptance tests before any production integration

- Exact provider + issuer + subject tuple resolves; same subject under another issuer/provider does not collide.
- A provider without an evidenced non-reassignable subject guarantee cannot create a durable ExternalIdentity mapping.
- Phone numbers, emails, mutable handles, and recyclable identifiers cannot be used as durable identity keys.
- Subject is treated as opaque and preserved exactly.
- Database unique constraint rejects duplicate ExternalIdentity keys across verified and revoked rows; pending challenges are stored separately and do not reserve provider subjects.
- Concurrent first-link race across two Users has one winner.
- Challenge is single-use under concurrent completion.
- Revoked identity cannot authenticate.
- Fresh re-link by the same User succeeds without creating a duplicate row.
- Re-link by another User is rejected without disclosing the original owner.
- Ordinary application code cannot mutate `user_id` after first link.
- No email/phone/display-name auto-link occurs.
- Inactive EatHub User is rejected even when identity status is verified.
- Revocation is effective on the next request.
- Tokens, raw subjects, challenges, phone numbers, and PII are absent from logs/traces/public errors.
- Tenant membership and RBAC are resolved independently on every restaurant operation.

## 8. Explicit implementation boundary

This document is a design proposal only. It authorizes no model, migration, provider SDK, OAuth server, token validator, callback route, API endpoint, MCP publication, secret, production setting, deployment, or frontend. Those require a reviewed implementation PR and explicit approval at the relevant gate.

Recommended next implementation sequence after design approval:

1. Provider-neutral value objects and application ports with pure unit tests.
2. Django repository and model with PostgreSQL uniqueness/concurrency tests in an isolated PR.
3. Challenge persistence and transactional link/revoke services.
4. Provider-specific proof adapters only after the managed-provider compatibility bake-off, including documented subject stability/non-reassignment evidence.
5. OAuth resource-server validation and MCP ASGI integration only after identity and provider gates pass.

## 9. Compatibility with earlier identity and provider decisions

This document is the controlling persistence contract for any subsequent implementation. It supersedes conflicting *proposed* persistence details in ARCH-07.06 External Identity Domain & Contracts, specifically:

- `pending` is not an ExternalIdentity row state; pending proof belongs in a separate challenge record.
- Uniqueness applies to every retained ExternalIdentity row, not only active/verified rows.
- A provider subject is eligible for durable mapping only when stability, uniqueness, and non-reassignment are evidenced. The older domain proposal's generic stable-subject wording must not be interpreted as permission to use recyclable phone numbers or mutable handles.

The ARCH-07.06 OAuth provider bake-off must include an explicit evidence gate for the provider's subject non-reassignment guarantee, account deletion/recreation semantics, and subject migration behavior. A provider that cannot satisfy this gate may support only short-lived session context, not durable cross-session EatHub account mapping.

### Challenge strength

Link challenges must contain at least 128 bits of cryptographically secure randomness, be stored only as a one-way hash, expire quickly, be rate-limited, and be consumed atomically exactly once. The challenge must not contain or reserve an unverified provider subject.

### Retention and lawful erasure

The unconditional uniqueness constraint applies to all identity rows retained under an approved retention policy. It does not authorize indefinite retention by itself. Retention, deletion, and data-subject requests must follow ADR-013 and applicable law. If lawful erasure requires deleting an identity row, the row may be erased only through a reviewed deletion workflow; after erasure, that database row no longer reserves the key. This is acceptable only for providers whose subject is genuinely non-reassignable, so the same external subject cannot later belong to a different person. A hash or pseudonymized tombstone must not be assumed anonymous without a documented privacy assessment.


## 10. Identity lifecycle audit event contract (ADR-013)

Every link lifecycle transition and security-relevant decision must emit a durable audit event through the approved ADR-013 audit mechanism. At minimum, the event contract must support the following fields:

- `event_id`: unique immutable event identifier.
- `event_type`: one distinct value per event: link-started, proof-failed, link-succeeded, link-conflict, identity-revoked, identity-relinked, recovery-requested, or recovery-completed.
- `occurred_at`: server-generated UTC timestamp.
- `actor_ref`: internal canonical User or service-principal reference; never a provider subject or user-supplied actor identifier.
- `tenant_ref` and `resource_ref`: internal tenant/business and relevant resource references when applicable; omit when genuinely not applicable.
- `channel` and `provider_namespace`: server-configured channel/provider identifiers.
- `capability` and `contract_version`: the application capability/action and the version of the contract governing it.
- `authorization_decision`, `policy_version`, and a bounded `decision_reason_code`: enough to reconstruct the policy outcome without copying sensitive request data.
- `consent_ref` or `confirmation_ref`: an internal reference to the trusted, explicit confirmation record when applicable; do not store the confirmation text or infer consent from model/tool arguments.
- `idempotency_key_hash`: a one-way hash of the idempotency key, never the raw key.
- `correlation_id`: request/trace correlation identifier suitable for joining related events.
- `outcome` and bounded `reason_code`: success/denial/failure classification, including generic conflict and proof-failure categories.
- `identity_ref`: internal ExternalIdentity surrogate reference when one exists; never the raw issuer/subject tuple.

The event must distinguish an attempted action from a committed state transition. Link success, revocation, and re-link success are recorded only after the corresponding transaction commits; failed proof, denied authorization, and uniqueness conflicts are recorded as failed outcomes. Audit write failure must fail closed for security-sensitive state transitions unless ADR-013 explicitly provides a durable transactional-outbox mechanism that preserves the event atomically.

**Never include** raw provider subject, raw issuer where it is user-specific, challenge value/hash, access/refresh tokens, authorization codes, OTPs, PKCE verifier, phone/email, full provider payload, secrets, or confirmation content in audit events, logs, traces, metrics labels, or public errors. Audit records must be append-only to normal application roles; any administrative correction must use a separately audited process. Access to audit records must be restricted and audited. Event retention and deletion follow ADR-013 and the approved retention schedule; this section does not authorize indefinite retention.

## 11. Issuer/subject data classification, purpose, protection, and retention

The exact persisted `issuer` and `subject` values are **pseudonymous identity data and must be treated as confidential personal data**, not as anonymous or harmless technical metadata. Their combination can identify or single out a person within a provider namespace even when it contains no name, phone number, or email address.

### Purpose limitation and minimization

- The sole approved purpose is to resolve a previously verified external identity to its canonical EatHub User for authentication/link lifecycle operations.
- Do not reuse these values for analytics, advertising, profiling, cross-provider correlation, customer discovery, or model context.
- Persist only the exact values and provider metadata required by the identity contract. Do not copy full provider profiles or unrelated claims.
- Raw values must not be exposed to LLMs, channel tools, application logs, traces, metrics labels, support screens, or public errors. Operational interfaces should use internal references and safe provider labels.

### Protection requirements before persistence implementation

- Transport must use authenticated TLS. Database storage, snapshots, replicas, exports, and backups must use managed encryption at rest with access restricted by least privilege.
- Database access to raw issuer/subject values must be limited to the narrowly scoped identity repository and approved security/privacy operators; reads and administrative access must be auditable.
- Before a migration is proposed, a documented threat and privacy assessment must decide whether platform-level encryption is sufficient or field-level encryption is required, considering database operators, backup operators, compromise scenarios, query/index requirements, and key custody.
- If field-level encryption is required, the implementation design must separately specify key management, rotation, recovery, and a uniqueness-preserving lookup strategy. Do not weaken the unconditional exact-key uniqueness invariant or silently replace it with an unkeyed hash.
- Encryption keys must be stored and managed separately from the database and backups. No key material or provider credentials may be stored in ExternalIdentity rows.

### Retention, deletion, and backups

- Define a purpose-based retention schedule for verified and revoked identity rows, associated audit events, challenge records, replicas, exports, and backups before persistence implementation.
- Challenges and their hashes must have a short explicit expiry and must be purged after expiry under the approved schedule; challenge retention must not become an indirect store of provider subjects.
- Revocation disables authentication immediately but does not, by itself, settle the lawful retention period for the identity row. Apply ADR-013 and applicable data-protection law to each data category.
- Data-subject erasure must follow a documented, access-controlled workflow with legal/privacy review where required. The workflow must cover primary storage, replicas, derived lookup material, exports, and backup expiry/rotation. Restores must not silently resurrect data that was lawfully erased; the restore process must replay or otherwise enforce deletion records.
- Where law requires deletion of an ExternalIdentity row, the reviewed deletion workflow may remove it; the uniqueness reservation then ends with that row. This is safe only when the provider's subject is demonstrably non-reassignable. Do not retain a pseudonymized tombstone as a workaround unless a documented privacy assessment establishes its lawful basis and residual identifiability.
- Record the retention schedule, lawful basis, deletion workflow, backup expiry behavior, and field-level protection decision in the implementation PR and security review. No migration may proceed while any of these decisions is unresolved.

These requirements refine the design only. They authorize no runtime implementation, schema, migration, provider integration, endpoint, deployment, or release.
