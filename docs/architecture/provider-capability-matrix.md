# EatHub — Multi-Channel Provider Capability Matrix

- Audit baseline: `develop@e195f8c6d4ce4b9b382b1591d03d7c16e2de6ea1`
- Date: 2026-12-05
- V1 scope: ChatGPT, Claude, Gemini, Telegram, WhatsApp
- Product constraint: Zero Frontend

## 1. Important interpretation

All five channel families are in the V1 delivery scope. This does not imply identical protocol support, UI components, authentication behavior, or tool presentation in every provider product.

The canonical EatHub Capability contracts and business rules must be provider-neutral. Each channel adapter translates its native request/response format into those contracts and must not own business logic.

The matrix below records repository evidence and the intended validation path. It does **not** claim that a provider product currently supports a specific integration feature. Compatibility must be proven against the exact product surface, account tier, region, authentication mode, and runtime selected for EatHub.

## 2. Current repository status

| Channel | Current EatHub implementation | Intended adapter | Status |
|---|---|---|---|
| ChatGPT | No EatHub connector/MCP runtime found | Remote MCP adapter | Missing; external compatibility test required |
| Claude | No EatHub connector/MCP runtime found | Remote MCP adapter | Missing; external compatibility test required |
| Gemini | No EatHub Gemini integration found | Gemini-runtime adapter; protocol selected after target runtime validation | Missing; runtime decision required |
| Telegram | No EatHub bot/webhook implementation found | Telegram Bot API webhook adapter | Missing; bot and webhook setup required |
| WhatsApp | No EatHub WhatsApp Business integration found | WhatsApp Business Platform webhook adapter | Missing; business account, number, policy, and webhook validation required |

A local developer-tool MCP entry in `.codex/config.toml` is not an EatHub runtime integration.

## 3. Canonical capabilities shared across channels

| Capability | Customer channels | Restaurant operator channels | Platform admin |
|---|---|---|---|
| Restaurant discovery/profile | Read-only, public fields | Read current business profile | Restricted search/inspection |
| Public menu read/search | Public read | Read and manage menu | Restricted inspection |
| Table context resolution | Resolve a valid QR/session context | Issue/revoke table QR/session | Restricted support/revocation |
| Order draft | Create/update own draft | Create on behalf of customer only when authorized | Support-only, exceptional |
| Quote | Server-calculated and immutable | Read/recalculate through authorized use case | Support-only |
| Confirmation | Explicit customer confirmation | Must not impersonate customer consent | Never bypass consent |
| Order submit | Idempotent, quote-bound | Authorized operation with audit | Exceptional recovery only |
| Order status | Own order or session-scoped order | Business-scoped orders per permission | Restricted support |
| Menu management | Not available | Owner/authorized staff | Restricted support |
| Availability/inventory | Public availability only | Authorized operations | Restricted support |
| Customer/CRM | Own identity and allowed data | Business-scoped CRM per permission | Restricted support |
| Financial operations | Customer-visible allowed balances/receipts only | Finance-specific scopes and confirmation | Highly restricted |
| Platform lifecycle/security | Not available | Not available | Private platform-admin only |

No provider receives capabilities merely because it can invoke a tool. EatHub must authenticate the Actor, resolve the tenant, evaluate scopes/permissions, validate consent, and audit the execution.

## 4. Per-provider adapter plan

### ChatGPT

- Target: Remote MCP adapter over the canonical Capability Registry.
- Validate the exact ChatGPT product surface and connector configuration intended for V1.
- Prove server discovery, tool schema compatibility, authentication/OAuth behavior, tenant propagation, user consent, and write-operation confirmation.
- Prove the customer experience without an EatHub-hosted customer page.
- Do not assume every ChatGPT client or account surface supports identical MCP features.

Acceptance:
- A real supported ChatGPT client can discover and invoke read-only menu capabilities.
- A customer can complete draft → quote → explicit confirmation → idempotent submit.
- Restaurant tools enforce business membership and per-capability scopes.
- Provider retries do not duplicate orders.

### Claude

- Target: Remote MCP adapter over the same canonical Capability Registry.
- Validate the exact Claude client/product surface and authentication configuration intended for V1.
- Prove tool discovery, schema compatibility, authorization, tenant context, write confirmation, and error/retry behavior.
- Do not create Claude-specific business rules or duplicate use cases.

Acceptance:
- A real supported Claude client completes the same canonical customer ordering and authorized restaurant workflows.
- The same backend policy and idempotency tests pass as for ChatGPT.

### Gemini

- Target: an adapter for one explicitly selected Gemini runtime.
- First distinguish the target surface: Gemini application, Gemini API, or a development/agent runtime.
- Validate whether the selected surface supports the intended tool protocol and authentication pattern. Do not assume a generic MCP feature is available in every Gemini product.
- Select the smallest supported adapter (MCP where proven, otherwise the documented native tool/function-calling bridge) while keeping canonical contracts unchanged.

Acceptance:
- The selected Gemini runtime is named in the ADR and has a reproducible integration test.
- The same capability schemas, tenant policy, confirmation, and idempotency behavior are proven.
- Other Gemini product surfaces are not claimed as supported unless separately tested.

### Telegram

- Target: Telegram Bot API webhook adapter.
- Validate webhook secret/token handling, update deduplication, message ordering, rate limits, delivery failures, and retry behavior.
- Map Telegram user/chat identity to an EatHub ExternalIdentity only after an explicit linking proof.
- Use Telegram-native messages/buttons as the channel UX; do not build a parallel web UI.
- Preserve deterministic state for draft, quote, confirmation, and order status.

Acceptance:
- A user can start from the restaurant/table QR deep link or a documented short-code fallback.
- The bot resolves a valid TableSession, displays menu data, collects a draft, presents the exact quote, and obtains explicit confirmation.
- Replayed updates do not duplicate state transitions or orders.

### WhatsApp

- Target: WhatsApp Business Platform / Cloud API webhook adapter.
- Validate the approved business account/phone number, webhook verification, message signatures/credentials, template requirements, conversation windows, opt-in/opt-out, delivery receipts, and current platform policies.
- Map the phone identity to an EatHub customer only after verification and explicit account linking; a phone number alone is not cross-channel authorization.
- Use WhatsApp-native messages/templates/buttons as permitted by the selected API surface; no EatHub web UI.

Acceptance:
- A user can discover a restaurant, view the menu, receive a quote, explicitly confirm, and track an order through the approved WhatsApp workflow.
- Webhook replay, delivery retry, opt-out, and account-linking tests pass.

## 5. Shared adapter contract

Each adapter must provide the following normalized envelope to the Application/Capability layer:

- `channel`: canonical channel identifier.
- `external_subject`: verified provider subject; never a display name.
- `external_conversation_id`: channel conversation/thread identifier.
- `actor`: resolved EatHub actor or anonymous public actor.
- `tenant_context`: server-resolved business scope; never trusted from model text.
- `table_session`: validated session reference where applicable.
- `correlation_id`: stable request/trace identifier.
- `idempotency_key`: stable identity for retried write operations.
- `locale`: optional locale hint, not a security input.
- `input`: schema-validated capability payload.

The Capability layer returns a provider-neutral result/error envelope. The adapter may format that result for the channel but may not change price, availability, permissions, order state, or confirmation semantics.

## 6. Required common security and reliability tests

Every provider adapter must pass:
- Authentication failure and revoked credential.
- Invalid/unlinked external identity.
- Cross-tenant IDOR attempt.
- Forged or expired TableSession.
- Malformed/oversized tool input.
- Prompt/tool injection attempt.
- Missing confirmation for write operation.
- Quote expiry or changed price/availability.
- Duplicate submit and webhook replay.
- Provider timeout, retry, and duplicate delivery.
- Rate-limit/quota exhaustion.
- Provider outage and recovery.
- PII redaction and audit completeness.

## 7. Delivery sequence

1. Define canonical capability and actor/tenant contracts.
2. Implement the MCP runtime and prove it against one supported ChatGPT surface.
3. Reuse the same MCP server for Claude and validate separately.
4. Select and validate the Gemini runtime before committing to its adapter protocol.
5. Implement Telegram and WhatsApp webhook adapters over the same capabilities.
6. Run a shared end-to-end ordering test suite against all five channels.
7. Publish only the integrations that have passed their exact compatibility and policy checks.

## 8. Non-goals

- No provider-specific order or pricing business logic.
- No assumption that MCP support is identical across ChatGPT, Claude, and Gemini.
- No generic “all AI apps supported” claim without a compatibility test.
- No dedicated EatHub frontend for any channel.
- No platform-admin capability exposed to customer or restaurant actors.
