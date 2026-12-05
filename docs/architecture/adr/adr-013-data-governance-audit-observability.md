# ADR-013: Data Governance, Audit and Observability

- Status: Proposed
- Date: 2026-12-05
- Context: ARCH-07.01 gap analysis and ARCH-07.02 target architecture

## Context

EatHub will process restaurant operational data, customer identity and order history, provider conversation metadata, and potentially financial records. The current repository does not establish a complete cross-channel data governance contract. Adding AI and messaging channels increases the risk of excess prompt disclosure, provider-side retention, ambiguous data ownership, and fragmented audit trails.

## Decision

### Data classification

Define a centrally maintained classification for every capability input/output field:
- Public: published restaurant profile and public menu fields.
- Internal: operational data not intended for public channels.
- Confidential: customer contact details, order history, staff and supplier records.
- Restricted: credentials, access tokens, payment secrets, financial account data, security events and platform-admin data.

Each capability schema must declare its data classification and allowed disclosure purposes. Adapters may return only fields explicitly permitted for that actor, tenant, channel and purpose.

### Data minimization and provider boundaries

- Send only the minimum fields required to complete the current capability.
- Do not send credentials, raw payment secrets, internal audit trails, unrelated customer records or full database objects to an LLM/provider.
- Do not use conversation transcripts as a substitute for authoritative domain state.
- Provider conversation IDs and message bodies are metadata/input, not proof of identity or consent.
- Redact QR tokens, bearer tokens, webhook secrets and sensitive identifiers from logs and traces.
- Document provider retention, training, residency and subprocessors for each exact integration before production approval.

### Retention and deletion

- Assign an owner, purpose, retention period and deletion/anonymization rule to each data category.
- Keep legal/financial records according to applicable statutory requirements; do not apply blanket deletion to ledger/audit records.
- Define customer data export, correction and deletion workflows, including external identity unlinking.
- Retain security/audit evidence only as long as required by a documented operational/legal purpose.
- Expired drafts, quotes, TableSessions, webhook inbox records and provider delivery payloads need explicit TTL/cleanup rules.
- Backups and replicas must be included in retention/deletion documentation.

### Audit model

For every privileged or state-changing capability, record:
- actor type and internal actor ID where available
- tenant and resource identifiers
- channel and verified external identity reference
- capability name and contract version
- authorization decision and policy version
- consent/confirmation reference where required
- idempotency key hash, correlation ID and outcome
- timestamp and reason for privileged/break-glass action

Never log raw secrets or full sensitive payloads by default. Audit records must be append-only to normal application roles; administrative correction requires a separately audited process.

### Observability

Use a provider-neutral correlation ID across adapter, capability, use case, database transaction and outbound delivery. Track:
- capability invocation count, latency and error class
- authorization denials and cross-tenant probes
- idempotency replays/conflicts
- quote expiry and confirmation conversion
- QR resolution failures, revocations and abuse
- webhook signature failures, duplicate events, retries and delivery receipts
- provider rate limits, timeouts and availability
- outbox age and worker backlog

Metrics must avoid high-cardinality PII. Logs and traces use redaction and access controls. Alerts should distinguish provider outage from EatHub core failure.

### Incident and access controls

- Separate operational access to logs, audit records and customer content.
- Require least-privilege access and time-bounded break-glass with reason and audit.
- Define incident runbooks for provider compromise, leaked QR token, webhook secret rotation, cross-tenant exposure and duplicate order.
- Keep secrets in the deployment secret manager; never in prompts, source files or Trello descriptions.

## Consequences

- Capability schemas and integration reviews must include data classification and disclosure purpose.
- Provider integrations cannot enter production until data processing and retention terms are reviewed.
- Additional operational work is required for TTL cleanup, audit search, redaction and incident response.
- Analytics and debugging must use minimized/aggregated data.

## Rejected alternatives

- Send full order/customer objects to the LLM for convenience — rejected.
- Store all provider conversations indefinitely as product state — rejected.
- Use application logs as the sole audit trail — rejected.
- Delete all records on customer unlink, including legally required ledger evidence — rejected.

## Open decisions

- Exact retention periods by jurisdiction, data class and provider.
- Approved telemetry/logging destinations and residency.
- Whether provider conversation content is retained at all beyond short-lived debugging windows.
- Data protection roles, processor agreements and customer notices for each channel.

No data migration, retention job, provider connection or production logging change is authorized by this ADR alone.
