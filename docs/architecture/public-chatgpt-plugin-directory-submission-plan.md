# EatHub — ChatGPT Public Plugin Directory Submission Plan

- Status: Planning only; no public submission authorized
- Date: 2026-12-07
- Target: Public plugin directory shared by ChatGPT and Codex
- Integration type: Remote MCP plugin
- Related: ARCH-07.09 Remote MCP, ARCH-07.10 ChatGPT custom MCP compatibility, ARCH-07.20 External Identity Domain Foundation
- Product boundary: QR/table-based restaurant ordering; no B2C marketplace, delivery fleet, or customer-facing EatHub frontend

## 1. Executive decision

The intended distribution channel is the **public Plugin Directory**, not a private ChatGPT workspace custom-MCP connection.

OpenAI's current plugin documentation describes a public submission and review flow for plugins containing remote MCP servers. An approved plugin is not published automatically: the publisher explicitly chooses Publish after approval. Published plugins are discoverable in the universal directory shared by ChatGPT and Codex.

A ChatGPT Business subscription is not listed as a prerequisite for public directory submission. The actual prerequisites are:
- OpenAI Platform organization/project access.
- Individual verification when publishing under the developer's personal name, or business verification when publishing under a business name.
- `api.apps.write` permission to create drafts and submit them; organization owners receive the Apps permissions by default.
- A stable, publicly reachable MCP server endpoint and successful review.

Do not purchase ChatGPT Business solely to submit a public plugin. Do not confuse this public distribution flow with private custom MCP connections, which have separate ChatGPT plan/workspace eligibility.

## 2. Important OpenAI submission constraints

1. **Public endpoint:** the remote MCP server must be hosted on a publicly accessible domain. Local and testing endpoints are not accepted for public review.
2. **Universal endpoint:** prefer one universal MCP URL for all users/organizations. Template URLs are intended for trusted developers with established relationships and workspace-specific MCP endpoints; do not design EatHub around per-restaurant endpoint templates.
3. **Identity verification:** verify the exact publishing identity in OpenAI Platform before submission. Personal publishing requires individual verification; company-name publishing requires business verification.
4. **Permissions:** the submitting identity needs `api.apps.write`; dashboard read access uses `api.apps.read`.
5. **Review process:** register/provide the MCP server in the submission portal, configure OAuth if selected, scan tools, complete listing/review fields and submit. Automated scans and manual review may both occur.
6. **Reviewer access:** if authentication is required, provide a dedicated demo account and instructions through the secure reviewer form, not in the public package. Reviewer login must work without additional setup; avoid MFA flows that require SMS/email codes for the reviewer account.
7. **Tool metadata:** tool names, descriptions, schemas, security schemes, annotations, UI metadata and server instructions are scanned and stored as a versioned review snapshot. Annotations must accurately describe actual tool behavior.
8. **Test cases:** initial MCP review requires exactly five positive and three negative test cases, with expected tool names and observable expected behavior for positive cases.
9. **Privacy:** disclose every category of personal data the tools collect, process or return in the privacy policy. Minimize PII and do not echo internal IDs, session IDs, trace IDs, timestamps, logs, or secrets unless strictly required and explicitly disclosed.
10. **EU data residency:** current OpenAI documentation states that projects with EU data residency cannot submit plugins with MCP servers for review. Before submission, verify the selected OpenAI Platform project's data residency; use a global-data-residency project if eligible and required. Do not silently move data or change residency.
11. **Publication:** after approval, explicitly select Publish. Directory approval and public availability are separate states.

## 3. EatHub product and security constraints

The public plugin must preserve EatHub's established product strategy:
- Customer scans the restaurant/table QR code and uses the AI conversation to explore the menu and place an order.
- EatHub is not a food-delivery marketplace and does not provide delivery logistics.
- Customer pays the restaurant in person in V1; EatHub does not collect or settle the customer's payment.
- Capture the customer's first name, last name and phone number during order placement, and persist the values as an immutable order-time snapshot.
- A phone number alone is not proof of account ownership.
- QR tokens are opaque high-entropy credentials; never expose raw QR/handoff/session credentials to the model, tool output, analytics, or logs.
- Tenant, restaurant, table, price, actor, permission and consent authority must be resolved or verified server-side. Never accept them as authoritative model-supplied tool arguments.
- Order submission remains deny-by-default until trusted quote-bound confirmation, idempotency, durable audit, rate limiting, and real implemented handlers are present.
- A model-supplied `confirmed=true` is never valid confirmation evidence.
- OAuth scopes are not a replacement for current EatHub Membership/RBAC checks.
- No anonymous or unauthenticated write tools.

## 4. Proposed public tool surface

Publish only tools backed by real, tested EatHub capability handlers and approved for public use.

Potential initial read capabilities:
- Resolve QR/table context without returning raw credentials.
- Read restaurant identity and public operating information.
- Browse menu categories, items, availability and allergen information with clear freshness semantics.
- Create or update an order draft, if the draft flow is fully implemented and safely scoped.

Potential consequential capabilities, only after all security gates pass:
- Create an immutable quote from a server-resolved draft.
- Submit an order using trusted quote-bound consent and concurrency-safe idempotency.
- Read the resulting order status within the authenticated customer's authorized table/session context.

Do not publish placeholders, simulated order writes, capabilities marked anything other than `IMPLEMENTED`, or tools that bypass the central CapabilityDispatcher.

## 5. Submission package and listing preparation

Prepare the plugin package and portal fields from the current OpenAI package/submission documentation. The package should contain only public metadata and assets; never include secrets, OAuth client secrets, reviewer passwords, tokens, private keys, or production credentials.

Required preparation work:
- Public plugin name: EatHub.
- Short and long descriptions that accurately describe AI-powered ordering at participating restaurants.
- Publisher identity matching the verified individual or business identity.
- Public support/contact URL and privacy policy URL.
- Primary square app icon and composer icon; use valid supported image formats and dimensions.
- MCP server configuration for the stable universal endpoint.
- Tool metadata and accurate read-only/destructive/open-world annotations.
- Five positive and three negative MCP review cases.
- Reviewer walkthrough and expected outputs.
- Country availability and localization declarations.
- Dedicated synthetic reviewer tenant, restaurant, table and sample menu/order data.
- Dedicated reviewer access instructions and credentials entered only in the secure portal form, if required.

Do not submit references to pre-registered workspace MCP integrations via `.app.json`; current public directory validation requires the supported direct MCP submission path ("With MCP"). Confirm the current portal's exact package format before creating the final ZIP.

## 6. Pre-submission gates

| Gate | Required evidence | Current status |
|---|---|---|
| Publishing identity | Individual/business verification complete | Not checked |
| Apps permission | `api.apps.write` available | Not checked |
| Project residency | Eligible global data residency for MCP submission | Not checked |
| Public endpoint | Stable, publicly reachable HTTPS MCP endpoint; not local/testing | Not ready / not verified |
| OAuth | Selected provider and end-to-end authorization, refresh, revocation and audience validation | Not selected |
| Trusted identity | Verified external identity to canonical EatHub user mapping | Domain foundation only |
| Tenant/table context | Trusted server-side actor, tenant and TableSession resolution | Not complete |
| Write safety | Quote-bound confirmation, idempotency, audit, rate limits and real handlers | Not complete |
| Tool scan | Only intended tools and correct schemas/annotations appear | Not run |
| Review cases | Exactly five positive and three negative cases; all pass | Not prepared |
| Privacy/legal | Privacy policy covers every returned/processed user-data field and purpose | Not checked |
| Reviewer environment | Synthetic tenant/data and working reviewer account | Not prepared |
| Publication | OpenAI approval and explicit Publish action | Not started |

## 7. Recommended execution sequence

1. Keep PR #373 as the separate private custom-MCP compatibility assessment; do not treat it as the public directory submission implementation.
2. Confirm OpenAI Platform individual verification, Apps permission and project data residency manually in the dashboard. No account or residency changes are authorized by this plan.
3. Complete the remote MCP runtime, OAuth and trusted actor/tenant/table foundations in EatHub.
4. Implement and test a minimal, safe, read-only public capability slice first. Add order-write tools only after their security gates are independently satisfied.
5. Establish the stable public HTTPS endpoint only after an explicit hosting/production-readiness approval.
6. Prepare the public listing package, reviewer test cases, privacy disclosures and synthetic reviewer environment.
7. Test the exact MCP endpoint in ChatGPT developer mode, scan the final tool set, and resolve all findings.
8. Submit through the public plugin submission portal, complete attestations and provide reviewer access securely.
9. After approval, explicitly publish and verify directory discovery using the exact listing name/link.

## 8. Explicitly out of scope / not authorized

This plan does not:
- Buy or change any ChatGPT subscription.
- Complete identity verification on the user's behalf.
- Change OpenAI organization roles, project permissions or data residency.
- Select or purchase an OAuth vendor.
- Create or expose a public endpoint.
- Add or rotate credentials/secrets.
- Deploy to production or alter ingress.
- Publish any tool or submit the plugin for review.
- Enable customer order-write capabilities before the stated security gates pass.

## 9. Official sources

Revalidate these sources immediately before implementation and submission:
- OpenAI, Upload and submit your plugin: https://developers.openai.com/plugins/deploy/submission
- OpenAI, Remote MCP server review requirements: https://developers.openai.com/plugins/deploy/app-review
- OpenAI, Plugin guidelines: https://developers.openai.com/plugins/plugin-guidelines
- OpenAI, Plugin submission errors: https://developers.openai.com/plugins/deploy/submission-errors
- OpenAI, Package your plugin: https://developers.openai.com/plugins/build/plugins
