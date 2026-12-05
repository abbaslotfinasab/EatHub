# ADR-011: Provider-Neutral Channel Adapters and Compatibility Proof

- Status: Proposed
- Date: 2026-12-05
- Context: ARCH-07.01 provider capability matrix

## Context

V1 targets ChatGPT, Claude, Gemini, Telegram and WhatsApp. Their protocol, authentication, UI and policy support are not identical. No EatHub production adapter was found in the As-Is audit.

## Decision

All channels invoke the same canonical Capability contracts. Adapters perform only:
- transport authentication and request verification
- provider payload parsing and schema normalization
- external subject/conversation mapping
- capability invocation
- result/error formatting and channel delivery
- provider retry/deduplication handling

Adapters must not own business rules, price calculation, authorization, tenant resolution, consent semantics or order state transitions.

Provider strategy:
- ChatGPT: validate Remote MCP on the exact ChatGPT surface selected for V1.
- Claude: reuse the same MCP server; validate its exact client and auth configuration independently.
- Gemini: first select one exact runtime (Gemini app, Gemini API, or agent/developer runtime); use MCP only if proven, otherwise a thin native tool/function bridge to the same core.
- Telegram: Bot API webhook with secret validation, update deduplication, deterministic conversation state and delivery tracking.
- WhatsApp: WhatsApp Business Platform/Cloud API with business verification, webhook validation, opt-in/opt-out, template/window policy and delivery receipts.

A channel is not “supported” until end-to-end tests prove discovery, auth, tenant scope, consent, idempotency, retries and required UX on the named product surface/runtime.

## Consequences

- Capability contract tests are provider-independent.
- Provider-specific compatibility tests live beside adapter integration tests.
- Provider outages do not authorize bypassing core policy.
- Provider limitations and unsupported surfaces are documented, not hidden behind a generic support claim.

## Rejected alternatives

- Assume MCP works identically in all Gemini products — rejected.
- Implement business logic separately for Telegram/WhatsApp — rejected.
- Mark a channel supported because a webhook or server endpoint exists — rejected.

No provider connection, webhook deployment or production integration is authorized by this ADR alone.
