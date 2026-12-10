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
