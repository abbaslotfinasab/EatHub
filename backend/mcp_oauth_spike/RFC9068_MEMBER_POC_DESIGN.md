# DOT 3.4.2 RFC 9068 member-token POC design

Status: proposed implementation contract; not production-approved.

## Scope

Prove a member-only OAuth Authorization Code flow with S256 PKCE on an isolated branch/settings module. The POC must issue an RFC 9068-style signed access JWT with typ=at+jwt while Django OAuth Toolkit (DOT) remains responsible for authorization-code validation, client/redirect validation, refresh-token lifecycle, and revocation records.

No production URL mounting, no production dependency changes, no Guest/TableSession support in this slice.

## Source-level findings (DOT 3.4.2)

1. ACCESS_TOKEN_GENERATOR is passed to OAuthLib server construction as a token generator. It is not a request-aware hook and cannot safely derive the authenticated subject, approved scopes, client, or resource from the token request.
2. DOT's supported validator extension point is OAUTH2_VALIDATOR_CLASS. OAuth2Validator.save_bearer_token() wraps _save_bearer_token() in a database transaction; the latter creates or updates AccessToken and RefreshToken rows. A request-aware RFC 9068 prototype can therefore override _save_bearer_token(), replace only the access-token value using the trusted OAuth request context, and delegate persistence/lifecycle to DOT.
3. DOT's set_token_value() always computes token_checksum. With COMPLIANT_BCP_RFC9700_TOKEN_STORAGE=True, it leaves the raw token column blank and keeps the raw value only transiently for checksum calculation.
4. DOT's refresh retry/grace path can return previous_access_token.token to the client. If the access-token row is redacted, that value is empty. Therefore the POC must not enable a non-zero refresh grace period with the stock redacted-token model unless it implements a separately reviewed encrypted retry-response mechanism. This behavior needs a regression test, not an assumption.
5. DOT's default AccessToken.user is nullable, but RefreshToken.user is a required FK to AUTH_USER_MODEL. A Guest TableSession cannot use the stock refresh-token model without creating a Django User. Guest token lifecycle requires a separate design/model or a deliberately non-refreshable guest grant; do not create durable customer users as a workaround.
6. DOT persists token checksums and supports revocation, but a resource server that validates JWTs only by signature/JWKS will not automatically observe DOT database revocation. MCP bearer validation must perform online introspection or an equivalent authoritative revocation check before dispatch; short JWT expiry alone is not immediate revocation.

## Member-only token contract

The issuer must sign with an asymmetric key held outside source control. The POC may use an ephemeral test key generated in CI. Never commit private keys or production signing material.

Required protected header:
- alg: one explicitly configured asymmetric algorithm (initial POC: RS256)
- typ: at+jwt
- kid: configured key identifier

Required claims:
- iss: exact configured EatHub authorization-server issuer
- aud: exact resource indicator approved on the authorization request / grant; never inferred from an untrusted token request at issuance time
- sub: stable member subject identifier from the authenticated User
- client_id: DOT Application client identifier
- iat, exp, jti: issued-at, bounded expiry, unique token identifier
- scope: exact approved OAuth scopes (space-delimited string)
- token_use: access (defense-in-depth; does not replace typ)

Do not put role names, tenant IDs, membership permissions, email, phone, or mutable profile data into long-lived claims. OAuth scopes are not EatHub RBAC permissions. Every capability invocation must resolve current active Membership and RolePermission from the database.

## Refresh, storage, and revocation gates

The POC must explicitly choose and test one storage strategy:

- Redacted storage + zero grace: set rotation and reuse protection on, set refresh grace to zero, prove a successful refresh issues a new JWT, replaying the old refresh token fails and revokes its family, and revoked access JWTs are rejected by the resource-server check. This intentionally gives up transparent retry of a lost refresh response.
- Encrypted retry storage: if a non-zero grace period is required, implement a separately reviewed encrypted-at-rest token response mechanism so DOT can safely return the exact previously issued JWT on a retry without storing plaintext bearer credentials. Test encryption key rotation, redaction, retry equality, revocation, and failure behavior.

Do not silently disable RFC 9700 token-storage protections or leave bearer JWTs in plaintext database columns.

Required tests:
- Full Authorization Code + PKCE S256 exchange with a public client and exact redirect URI.
- Wrong verifier, wrong redirect URI, missing challenge, plain PKCE, code replay, and client mismatch are rejected.
- Issued token header/claims verify with the public key and match the actual authenticated user, client, granted scopes, and resource.
- Expiry, wrong issuer, wrong audience, wrong key, wrong algorithm, wrong token type, missing claims, and oversized lifetime are rejected by the EatHub resource-server validator.
- Refresh rotation, stale-token replay/reuse-family revocation, storage redaction/encryption, and revocation are tested end to end.
- Resource-server authentication observes revocation before capability dispatch (no dispatch on failure).

## Guest/TableSession is explicitly out of scope

The Guest flow must not use a fabricated, shared, or permanent Django User. Before implementing it, choose and test a separate guest refresh-token model or make guest access tokens non-refreshable and re-issue them only through a one-time server-side handoff. Bind the resulting principal to a live TableSession and revalidate the session and tenant on every invocation.

## Acceptance

This POC is complete only when the full tests above pass on the isolated branch and a security review confirms key management, client registration/redirect policy, consent, revocation semantics, and live RBAC enforcement. A green metadata-only CI job is not sufficient.