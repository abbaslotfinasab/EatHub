# ADR-016: Gemini V1 channel through Connected Apps and MCP

- Status: Proposed — product direction selected; compatibility and availability POC required
- Date: 2026-12-05
- Related: ADR-007, ADR-011, ADR-012

## Context

EatHub V1 targets multiple AI and messaging channels without owning a customer-facing frontend. Gemini must access the same restaurant/order capabilities as every other channel while preserving the shared application core.

## Decision

1. The selected Gemini V1 direction is a Gemini Apps Connected App backed by EatHub's remote MCP server, subject to a proof of compatibility and account/region availability.
2. EatHub exposes a public HTTPS MCP endpoint with Streamable HTTP transport and strict authentication/authorization. Public reachability does not mean anonymous access.
3. MCP tools are thin capability entry points. They delegate to the same Django application services/use cases used by REST and other channel adapters.
4. Tenant, actor, restaurant, table-session, and customer context are resolved and authorized server-side. Tool arguments and model-provided text are untrusted.
5. Destructive or financially consequential actions require explicit, quote-bound customer consent and server-side policy checks. Payment completion is never delegated to model judgment.
6. The MCP surface exposes only the minimum tools required for V1; tool schemas are versioned and compatibility-tested.
7. Gemini-specific behavior stays in a channel adapter. No Gemini-specific business rules or persistence are introduced.
8. If Gemini Apps Connected Apps is unavailable for a target user, account, or region, the customer can use another supported channel. The ordering core must not depend on Gemini availability.

## Rationale

This path best fits the zero-EatHub-frontend product direction and the existing MCP-oriented multi-channel architecture. Google's Connected Apps developer guidance describes remote MCP as the cross-platform integration path. Availability, onboarding, authentication, and regional eligibility are external constraints and must be tested before launch.

## Consequences

- A Gemini compatibility POC must validate connection onboarding, OAuth/authentication, tool discovery, schema behavior, latency, errors, and customer checkout interaction.
- The MCP endpoint requires production-grade authentication, authorization, tenant isolation, rate limiting, observability, and abuse protection.
- Tool contracts must remain aligned with the canonical Capability Registry.
- Gemini availability is a channel-level rollout gate, not a platform-wide release gate.

## Acceptance criteria

- Gemini can discover and invoke the approved V1 tool set against staging.
- Unauthorized and cross-tenant calls are rejected server-side.
- QR/table context cannot be forged through tool arguments.
- Quote confirmation, required first name, last name and phone collection, and the pay-at-restaurant instruction work end-to-end in a staging POC.
- The order remains UNPAID after customer submission; only an authorized restaurant-side payment-receipt capability can record PAID.
- No online payment gateway, online checkout, payment handoff, or EatHub collection/processing of customer funds is part of this V1 POC.
- Loss of Gemini connectivity does not affect other channels or order processing.

## References

- Google Connected Apps Platform MCP developer guide: https://developers.google.com/connected-apps/mcp
- Gemini Apps Developer Mode overview: https://developers.google.com/connected-apps/mcp/dev-mode

## Not decided here

Final Google onboarding/approval requirements, exact OAuth scopes and client registration, regional availability at launch, and production rollout are not decided or authorized by this ADR.
