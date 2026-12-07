# MCP OAuth provider compatibility spike

This isolated spike evaluates `django-oauth-toolkit==3.4.2` against the
Django version resolved by EatHub's backend requirements. It is not imported
by the production Django settings, does not add OAuth routes to the deployed
application, and does not issue production credentials.

The CI gate checks dependency resolution, Django system checks, migrations
for the provider's models, and the authorization-server metadata endpoint's
Authorization Code + S256 PKCE advertisement.

A green result is only a compatibility signal. Before adoption, a separate
implementation and security review must cover authorization consent, client
registration policy, redirect URI policy, resource/audience binding, token
introspection and revocation, OAuth-scope separation from EatHub RBAC,
ExternalIdentity persistence/linking, and MCP request authentication.
