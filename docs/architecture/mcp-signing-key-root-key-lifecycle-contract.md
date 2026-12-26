# MCP Signing-Key Root-Key Lifecycle & Recovery Contract

- Status: Engineering contract for implementation; no runtime behavior or production operation is authorized by this document.
- Date: 2026-12-25
- Baseline: `develop` at `4b0ac8c9e0ae9716cb3a691b91f888dcdf8db5b5`
- Related: `mcp_signing_keys` app (PR #491); MCP signing-key architecture decisions.

## 1. Scope and terminology

EatHub persists signing-key private material as authenticated ciphertext in PostgreSQL. The asymmetric signing key (RS256) and the symmetric root encryption key are different assets and have independent lifecycles.

This contract separates three versions that must never be conflated:

1. **Envelope format version**: identifies the AES-GCM ciphertext serialization and AAD format (currently `v1`).
2. **Root-key version**: identifies one 32-byte runtime-only AES-256-GCM key. It is stored on each `SigningKey` row as `encryption_key_version`.
3. **Signing-key ID**: identifies the RS256 keypair and its public JWK (`kid`).

The database stores only the root-key version number, never root-key bytes or their base64 representation.

## 2. Runtime root-key ring

The runtime must receive a versioned keyring through protected environment injection or a mounted secret file. The proposed settings contract is:

- `MCP_SIGNING_KEYS_ROOT_KEYRING_JSON`: JSON object mapping canonical positive decimal version strings to base64-encoded 32-byte keys.
- `MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION`: canonical positive decimal version string present in the keyring.

Validation is fail-closed:
- Reject malformed JSON, non-object values, duplicate/non-canonical version labels, empty keyrings, invalid base64, keys not exactly 32 bytes, and an active version absent from the ring.
- Never log the keyring, decoded bytes, ciphertext plaintext, PEM, or secret-file contents.
- Never persist root keys in PostgreSQL, repository files, audit payloads, exception messages, metrics, or traces.
- Do not silently fall back to another version if a referenced version is absent.
- All application instances that read signing-key ciphertext must have every version referenced by retained rows and restorable backups. The active write version must be identical across instances before new key staging is enabled.

A transitional compatibility adapter for the current single `MCP_SIGNING_KEYS_ROOT_KEY` setting may map it to version 1 only during a controlled migration window. It must not silently override an explicitly configured keyring or active version. The final removal of the legacy setting requires evidence that no deployed instance or retained backup depends on it.

## 3. Encryption and decryption invariants

- AES-256-GCM remains the only approved envelope cipher for this contract.
- Encryption always uses the configured active root-key version and returns both the ciphertext envelope and that version.
- Decryption selects exactly the root key named by the row's `encryption_key_version`; no "try every key" behavior is allowed.
- AAD must bind at minimum the envelope format version, root-key version, algorithm, and signing-key ID.
- Envelope-format parsing and root-key selection are separate operations. A future envelope format change must not be mistaken for root-key rotation.
- Authentication failure, unknown root-key version, malformed envelope, or key-pair mismatch fails closed and never returns plaintext.
- Plaintext private-key bytes are held only in process memory for the minimum required signing operation and are never logged or serialized into audit data.

## 4. Rotation protocol

Root-key rotation is a staged, multi-instance operation, not a single environment-variable replacement:

1. Generate a new independent 32-byte root key outside the application. Assign a never-reused, monotonically increasing version.
2. Securely distribute a keyring containing the old and new versions to every application instance and recovery environment. Keep the old version active during this rollout.
3. Verify all instances report readiness for the same keyring version set without exposing key material. Do not write with the new version yet.
4. Change the active write version to the new version across all instances in a coordinated rollout.
5. Verify newly staged signing-key rows record the new root-key version and can be decrypted by every instance.
6. Existing rows remain decryptable using their recorded old version until an explicit rewrap operation is approved and completed.
7. Do not remove the old version while any retained database row, point-in-time recovery target, snapshot, or backup may contain ciphertext encrypted with it.

The active signing-key pair and the root encryption key rotate independently. Rotating the root key must not rotate the RS256 keypair, alter its public JWK, invalidate tokens, or change its `kid`.

## 5. Rewrap requirements

A future rewrap operation may decrypt a signing-key ciphertext with its recorded old root-key version and re-encrypt the same PEM using the active root-key version.

It must:
- Be a dedicated, permission-gated application service, never an incidental side effect of reads or startup.
- Lock each target row and re-check its current ciphertext/version before writing.
- Preserve `key_id`, algorithm, public JWK, signing-key status, activation/retirement metadata, and the actual RSA keypair.
- Update ciphertext and root-key version atomically with a transactional audit event that records old/new version numbers and key ID only.
- Never include plaintext, ciphertext, PEM, or root-key bytes in audit details.
- Be idempotent and safe to resume after partial progress; expose counts by version without exposing secret values.
- Fail closed on missing old/new key material, failed authentication, public/private mismatch, or concurrent modification.
- Be tested against PostgreSQL for rollback, locking, retries, and concurrent staging/rotation.

Database-level immutability rules must explicitly permit only the approved rewrap transition for ciphertext and root-key version while keeping signing-key identity and public metadata immutable. Model-level `save()` guards alone are not a database security boundary.

## 6. Backup, restore, and emergency recovery

A database backup is not a complete signing-key backup.

Every recoverable backup set must have a protected, version-matched recovery manifest containing:
- database backup identifier and timestamp;
- the set of root-key versions required by ciphertext present in that backup;
- the envelope format versions present;
- application release/schema compatibility identifier;
- verification result for the backup artifact.

The manifest must never contain root-key bytes. The corresponding root-key versions must be retained in a separate protected secret backup/recovery system with access controls and an independently tested restoration path.

Required recovery drill:
1. Restore the database backup into an isolated environment.
2. Restore only the exact root-key versions named by the manifest from the separate secret recovery path.
3. Verify all retained signing-key ciphertexts can be authenticated and decrypted.
4. Verify each decrypted private key matches its stored public JWK.
5. Verify the expected active key and public JWKS projection.
6. Verify no private key or root key appears in logs, test artifacts, or exported diagnostics.
7. Record a redacted drill result and evidence identifier.

A database backup without its matching root-key recovery material is classified **unrecoverable** for signing-key operations. A root-key backup without its corresponding database backup is not sufficient either.

## 7. Root-key retirement

A root-key version may be retired only after:
- no live row references it;
- no retained backup, snapshot, WAL/PITR window, replica snapshot, or disaster-recovery copy can contain ciphertext requiring it;
- every supported restore point has been verified with the remaining keyring;
- the required recovery retention window has elapsed;
- an authorized operator records an audited retirement decision.

Version numbers are never reused. Loss of every retained copy of a referenced root key is an unrecoverable cryptographic data-loss event.

## 8. Required implementation and verification gates

Implementation must be split into independently reviewable work:
1. Versioned runtime keyring parser and exact-version encrypt/decrypt, with legacy v1 compatibility tests.
2. PostgreSQL-safe rewrap service and database enforcement/audit.
3. Backup manifest generation and restore verification tooling.
4. Documented operational runbook and a successful isolated recovery drill.

Before production use, require exact-head Backend/PostgreSQL CI, CodeQL, configuration validation, multi-instance rollout tests, keyring mismatch fail-closed tests, rewrap interruption/retry tests, backup/restore drills, and an independent security review.

This contract does not authorize production migrations, production secret changes, deployment, route activation, signing-key activation, or token issuance.
