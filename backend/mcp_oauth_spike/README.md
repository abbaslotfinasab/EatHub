# MCP OAuth provider compatibility spike

This isolated spike evaluates `django-oauth-toolkit==3.4.2` against the
Django version resolved by EatHub's backend requirements. It is not imported
by the production Django settings, does not add OAuth routes to the deployed
application, and does not issue production credentials.

The CI gate checks dependency resolution, Django system checks, and the
authorization-server metadata endpoint's Authorization Code + S256 PKCE
advertisement.

A green result is only a compatibility signal. Before adoption, a separate
implementation and security review must cover authorization consent, client
registration policy, redirect URI policy, resource/audience binding, token
introspection and revocation, OAuth-scope separation from EatHub RBAC,
ExternalIdentity persistence/linking, and MCP request authentication.


## Next implementation gate

Source-level review of DOT 3.4.2 identified the request-aware validator hook and the token-storage/refresh-retry interaction. See [RFC9068_MEMBER_POC_DESIGN.md](RFC9068_MEMBER_POC_DESIGN.md) for the member-only issuance contract, revocation requirements, Guest isolation, and required end-to-end tests. This design document does not claim that JWT issuance or refresh/revocation integration has been implemented.


## RFC 9068 member issuer prototype

The isolated settings now select `mcp_oauth_spike.jwt_issuer.EatHubMemberJWTValidator`.
Its request-aware `_save_bearer_token` override accepts only authorization-code
and refresh grants, asks DOT to validate/resolve the resource indicator, creates
an RS256 JWT with `typ=at+jwt`, and delegates persistence and refresh lifecycle
back to DOT. The token claims are limited to issuer, one approved HTTPS resource
audience, stable member subject, client ID, issued/expiry times, JTI, approved
OAuth scope string, and `token_use=access`.

The private signing key, issuer, and key ID are environment-provided; no key
material is committed. The implementation fails closed when signing settings,
member context, resource audience, scope, or token lifetime are invalid.

This is an initial issuer slice, not an end-to-end OAuth proof. It still needs
exact-version DOT compatibility CI, real Authorization Code + PKCE exchange,
signature verification against a public key, refresh rotation/reuse and
redaction tests, key/JWKS publication and rotation, online revocation checks,
and security review. Do not mount these URLs in production. Guest/TableSession
issuance remains explicitly out of scope.
