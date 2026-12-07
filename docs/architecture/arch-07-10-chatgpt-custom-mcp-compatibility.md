# ARCH-07.10 — ChatGPT Custom MCP Compatibility & Eligibility

- Status: Compatibility assessment; no OAuth provider selected
- Date: 2026-12-07
- Related: ARCH-07.09 Remote MCP, ARCH-07.06 OAuth provider bake-off, ARCH-07.20 External Identity Domain Foundation
- Scope: ChatGPT custom MCP connection surface for EatHub's zero-frontend ordering channel
- Non-goals: No public endpoint, OAuth provider procurement, credential, migration, production route, capability publication, or deployment

## 1. Executive decision

Treat ChatGPT custom MCP as a **workspace-gated channel**, not a universally available consumer integration.

Current OpenAI Help Center documentation states:
- Custom MCP connections and full MCP support are available to ChatGPT Business and Enterprise/Edu customers on ChatGPT web.
- Pro users can connect custom MCP servers with read/fetch permissions only; this does not meet EatHub's order-write requirement.
- Custom MCP connections are not supported on mobile.
- Workspace admins/owners control creation and publishing permissions; Enterprise/Edu can further restrict developer access with RBAC.

Therefore EatHub must not claim that every ChatGPT account can place an order through the custom MCP integration. The initial supported target must be an eligible Business or Enterprise/Edu workspace, with the exact workspace role and policy confirmed during staging.

This is a product-distribution constraint, not a reason to weaken authorization or expose anonymous write tools.

## 2. Distinguish the integration surfaces

These are separate products and must not be conflated:

### A. ChatGPT custom MCP connection

- User/workspace connects an HTTPS MCP endpoint in ChatGPT web.
- ChatGPT owns the connection UX and tool invocation experience.
- The documented custom MCP surface supports SSE and streaming HTTP.
- Authentication options include OAuth and unauthenticated modes; mixed auth is possible when tool security metadata is correctly declared.
- For EatHub writes, use authenticated OAuth only; never use no-auth or mixed unauthenticated write paths.
- ChatGPT may dynamically discover tools per member or use a shared tool list, depending on workspace configuration.

### B. OpenAI Responses API remote MCP

- An application integrating with the Responses API supplies a remote MCP server URL (or Secure MCP Tunnel ID).
- The calling application is responsible for OAuth authorization and supplies the access token to the API request.
- This is a server/application integration, not the same as a diner connecting EatHub directly inside their ChatGPT workspace.
- It would require an EatHub-owned application/runtime and its own user experience and token lifecycle; it does not automatically solve the zero-frontend direct ChatGPT channel requirement.

Do not mark the ChatGPT custom MCP acceptance gate complete based on a Responses API test alone.

## 3. Transport and hosting requirements

- Use Streamable HTTP over HTTPS as the preferred candidate, retaining SSE only if a real target-client test demonstrates a requirement.
- A public custom MCP connection requires a publicly reachable HTTPS MCP endpoint. Secure MCP Tunnel is an alternative for private/on-premises development and supported OpenAI products; it is not a substitute for deciding production hosting.
- The local SDK loopback spike is not proof of ChatGPT cloud reachability, OAuth compatibility, or production readiness.
- Keep the existing Django ASGI app as the application core. The MCP ASGI integration remains a separately reviewed runtime change.
- No public endpoint or ingress is authorized by this document.

## 4. OAuth requirements and boundaries

For authenticated MCP tools:
- Follow the MCP OAuth 2.1 authorization model, including Authorization Code + PKCE S256 for public clients where applicable.
- Publish Protected Resource Metadata and correct authorization-server discovery metadata.
- Preserve exact resource/audience binding from authorization through token issuance and validation.
- Validate signature, issuer, audience/resource, expiry, not-before, token type and required scopes on every protected request.
- Advertise and implement the selected client-registration/token-endpoint authentication mode accurately (pre-registered client, CIMD, or DCR as supported by the exact ChatGPT surface).
- Support refresh-token issuance/renewal. OpenAI's current ChatGPT setup guidance recommends offline_access or the provider's equivalent and verifying discovery metadata advertises it.
- Treat OpenAI transport-level client identity (such as an OpenAI-managed mTLS certificate where available) as defense-in-depth only. It never replaces end-user authentication or EatHub authorization.
- OAuth scopes are consent boundaries, not EatHub RBAC permissions. Resolve the canonical EatHub actor and re-check current Membership, tenant, capability permission and TableSession on every invocation.

The existing SimpleJWT implementation is not an OAuth 2.1 authorization server. Do not wrap it in OAuth-shaped endpoints or accept its tokens as MCP credentials without a separate approved architecture.

## 5. EatHub security gates

The MCP endpoint remains deny-by-default until all are present:
1. A selected and tested OAuth authorization-server strategy (managed provider/hybrid bake-off preferred by ARCH-07.06; no vendor selected yet).
2. Verified external identity mapping to a canonical active EatHub User; no email/phone auto-link.
3. Trusted server-side Actor, tenant/Membership and TableSession resolution.
4. Durable audit, rate-limit and concurrency-safe idempotency adapters.
5. A real registered capability marked IMPLEMENTED with an explicit publication allow-list.
6. Canonical schema validation and strict rejection of authority-bearing tool arguments.
7. Trusted quote-bound confirmation evidence for consequential writes; model-supplied confirmed=true is never sufficient.
8. Protocol, OAuth, tenant-isolation, replay, output-bound, timeout, cancellation and safe-error tests.
9. Staging test with synthetic identities and a supported ChatGPT Business/Enterprise/Edu workspace.
10. Separate explicit approval for public endpoint, production credentials, ingress and deployment.

Until then, do not publish customer order-write tools. A loopback tool discovery test is not a release gate pass.

## 6. Required compatibility matrix

| Surface | Discovery/read | Write/order | Status for EatHub |
|---|---|---|---|
| ChatGPT Business web | Documented | Documented full MCP capability; requires workspace permissions and app policy | Eligible staging target; not yet tested |
| ChatGPT Enterprise/Edu web | Documented | Documented full MCP capability; admin/RBAC controls apply | Eligible staging target; not yet tested |
| ChatGPT Pro web | Read/fetch only | Not supported by documented custom MCP permissions | Not sufficient for order submission |
| ChatGPT mobile | Custom MCP connection unavailable | Unavailable | Not supported |
| OpenAI Responses API | Remote MCP via server_url/tunnel_id | Tool calls possible subject to API/application approval design | Separate integration; not equivalent to direct ChatGPT connection |

## 7. Acceptance tests

- Eligible workspace can add and test the public HTTPS endpoint from ChatGPT web.
- OAuth authorization, resource/audience binding, token refresh and revocation work end-to-end.
- Dynamic/shared tool discovery behavior is recorded for the selected workspace configuration.
- Only explicit allow-listed IMPLEMENTED tools are visible.
- Cross-tenant and cross-TableSession attempts fail closed.
- Model-supplied actor, tenant, table, price, permission, consent or confirmation fields are rejected.
- Quote-bound confirmation and idempotent submit produce at most one order.
- Tool errors, output sizes, request deadlines, cancellation and rate limits are bounded.
- Pro/mobile unsupported behavior is not represented as a supported path.

## 8. Sources

Revalidate against the exact product surface immediately before staging and release:
- OpenAI Help Center, Connecting custom MCP servers in ChatGPT: https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt
- OpenAI Developers, Add custom MCP server: https://developers.openai.com/api/docs/guides/custom-mcp-server
- OpenAI Developers, MCP servers / Responses API: https://developers.openai.com/api/docs/guides/tools-connectors-mcp
- OpenAI Developers, Authentication for MCP plugins: https://developers.openai.com/plugins/build/auth
- EatHub ARCH-07.06 OAuth provider decision and compatibility: `docs/architecture/arch-07-06-oauth-provider-decision-and-compatibility.md`

## 9. Approval boundary

This document records compatibility findings and implementation gates only. It does not select or purchase an identity provider, create OAuth endpoints, add secrets, persist external identities, publish capabilities, change production ASGI routing, expose a public endpoint, or deploy anything.
