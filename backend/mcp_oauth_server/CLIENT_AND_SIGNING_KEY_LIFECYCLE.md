# EatHub-owned OAuth client and signing-key lifecycle

Status: isolated implementation contract. This document does not register production routes, provision production credentials, apply production migrations, or activate production services.

## 1. Ownership boundary

EatHub owns client registration, approval, redirect policy, allowed OAuth scopes, enable/disable state, consent policy, signing-key lifecycle, audit history, and credential revocation.

Django OAuth Toolkit (DOT) remains the protocol engine for Authorization Code + PKCE, authorization-code persistence/one-time use, token endpoint protocol validation, refresh rotation/reuse detection, and token revocation records. A DOT Application is a protocol projection of an EatHub-owned client, not the source of truth.

Do not expose DOT's generic Application CRUD/admin as the public management interface. No self-service dynamic client registration endpoint is in scope.

## 2. Client registry and protocol policy

- Public clients use Authorization Code + PKCE S256 only; no implicit, password, client-credentials, or plain PKCE grants for the member flow.
- Redirect URI matching is exact. Resource audience and requested scopes must be exact members of the current server-owned allow-lists.
- DOT Application fields are derived from the registry and checked at protocol boundaries. Missing, stale, duplicated, mismatched, or inactive registry records fail closed.
- Consent is required. OAuth scopes are not EatHub RBAC; every MCP call still resolves current business membership and permissions.
- Client disablement and token refresh/invocation are serialized against the current registry state. Audit events are committed with lifecycle mutations.

## 3. Signing-key storage and cryptography

The signing-key ring stores public metadata and **authenticated ciphertext**, never plaintext private PEM or an external secret-manager reference.

- Algorithm: RS256 only; RSA keys must be at least 2048 bits.
- Encryption: AES-256-GCM with a fresh 96-bit random nonce for every encryption.
- Envelope: `v1:` followed by unpadded base64url of nonce + authenticated ciphertext/tag.
- Associated data binds the encryption format version, algorithm, and immutable `kid`; moving ciphertext between rows or changing key identity causes authentication failure.
- Root key: `MCP_OAUTH_SIGNING_ENCRYPTION_KEY`, base64 encoding of exactly 32 random bytes. Inject it only into the runtime through a protected environment secret or mounted secret file. It must never be stored in PostgreSQL, source control, logs, audit details, or application responses.
- Database fields: `encrypted_private_key` and `encryption_key_version`, alongside public JWK and lifecycle metadata.
- JWT issuance decrypts the active row inside the token transaction, validates the recovered private/public pair, then signs. The legacy settings-only private-key fallback is disabled by default (`MCP_OAUTH_ALLOW_LEGACY_STATIC_SIGNING_KEY = False`) and may be enabled only by isolated compatibility fixtures; production composition must use a managed registry key. Missing/invalid root key, unsupported envelope version, tampering, or metadata mismatch fails closed.

A database dump alone is insufficient to recover signing material. Conversely, loss of the runtime root key makes stored ciphertext unrecoverable; root-key backup and restore are operational requirements, not optional conveniences.

## 4. Legacy migration behavior

The previous isolated spike stored external secret-manager version references. Those references cannot be converted into ciphertext without retrieving the private keys from the external system, and migration must not guess or silently resolve them.

Migration `0004_encrypted_signing_key_material` (dependent on `0003_oauth_lifecycle_permissions`) therefore preserves old rows as revoked audit tombstones, removes their external references, and leaves them unusable. After configuring the runtime root key, an authorized operator must stage fresh keys by supplying the private PEM and matching public JWK. No old key is automatically activated.

## 5. Lifecycle and rotation

- Staging validates the exact public RSA JWK and proves that the supplied private PEM corresponds to it before encrypting and persisting.
- Activation decrypts and authenticates the staged ciphertext, validates the pair again, then atomically switches the active key. The previous active key remains verify-only for the configured overlap.
- Retirement is blocked until the overlap expires. Emergency revocation immediately removes the key from the registry JWKS and creates an audit event.
- Ciphertext, key ID, algorithm, public JWK, and encryption version are immutable through ordinary model saves. A future root-key rotation must use a dedicated audited re-encryption operation; changing the environment variable alone is unsafe and will make existing ciphertext unreadable.
- For root-key rotation, retain the old root key securely, decrypt and re-encrypt every non-revoked row under the new key in a controlled transaction, verify all rows, and only then switch runtime configuration. Rollback and backup restoration must be tested before production use.

## 6. Required verification before production adoption

- AES-GCM round-trip, ciphertext tamper rejection, wrong-root-key rejection, and AAD/key-identity mismatch rejection.
- Missing, malformed, and non-32-byte runtime root keys fail closed.
- Plaintext PEM never appears in model fields, database rows, logs, or audit details.
- Staging rejects mismatched private/public key pairs; activation rejects corrupt ciphertext.
- JWT issuance decrypts the active registry key and signs with the matching `kid`; no external resolver is involved.
- PostgreSQL concurrency tests cover rotation versus token issuance and disablement versus refresh/invocation.
- Backup/restore, root-key recovery, root-key rotation, and emergency-revocation propagation are exercised operationally.
- Exact-head CI must pass, including PostgreSQL 16 lifecycle and migration-drift checks.

## 7. Deployment boundary

This implementation remains isolated to the OAuth compatibility spike. It does not mount production OAuth or MCP routes, change production settings, apply production migrations, configure production secrets, enable feature flags, or deploy. Keep the work Draft until source review, exact-head CI, operational recovery tests, and separate production authorization are complete.
