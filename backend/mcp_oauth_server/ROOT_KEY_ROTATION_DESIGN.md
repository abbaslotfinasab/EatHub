# OAuth signing root-key rotation design

Status: implementation contract for a separately reviewed slice stacked on PR #446. This document does not execute rotation, change runtime secrets, apply migrations, or enable production OAuth.

## Problem

The current encrypted-key implementation uses one runtime root key and stores the ciphertext format version in `encryption_key_version`. That field identifies the envelope/AAD format, not which root key encrypted a row. Changing `MCP_OAUTH_SIGNING_ENCRYPTION_KEY` in place makes existing ciphertext unreadable. Ordinary `OAuthSigningKey.save()` intentionally rejects ciphertext mutation.

## Data and configuration contract

1. Keep `encryption_key_version` as the ciphertext-format version; do not overload it.
2. Add immutable-by-ordinary-save `root_key_version` to each signing-key row. Existing rows migrate to version 1. Keep this separate from `encryption_key_version`, which remains the ciphertext format version.
3. Runtime configuration exposes a version-indexed keyring (`MCP_OAUTH_SIGNING_ENCRYPTION_KEYS`, mapping positive integer versions to base64-encoded 32-byte keys) and one explicit active write version (`MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION`). The target version must be the configured active write version and differ from the source version. This permits both forward rotation and an audited rollback while both versions remain in the keyring. The legacy single-key setting may map only to version 1 for compatibility; it must not silently override an explicit keyring.
4. Encryption writes only with the configured active write version. Decryption selects the row's exact root-key version. Missing, malformed, duplicate, or ambiguous versions fail closed.
5. The keyring is injected through protected runtime secrets only. No key bytes, encoded key values, PEM, or ciphertext are copied into audit details, logs, API responses, or repository files.

## Concurrency contract

Use a PostgreSQL transaction-scoped advisory lock as the signing-key-ring coordination primitive:
- Token issuance takes the shared form before reading/locking the active signing-key row and holds it through decrypt + signature creation + token transaction commit.
- Root-key re-encryption takes the exclusive form before reading any signing-key row and holds it through verification, ciphertext updates, audit writes, and commit.
- Every path that mutates the signing-key ring (stage, activate, retire, emergency revoke) must take the shared/exclusive mode consistently with its lock order; no path may acquire a row lock first and advisory lock second.
- Document and test a stable, namespaced 64-bit lock identifier. PostgreSQL-only runtime is explicit; unsupported database vendors fail closed for managed key issuance/rotation.
- This prevents issuance from observing a partially rotated ring and avoids row-lock-order deadlocks. A plain `select_for_update()` over an unordered set is not an adequate substitute.

## Re-encryption operation

Provide an operator-authorized, audited application service; no public endpoint or management command that accepts raw keys on command-line arguments.

1. Require an authenticated actor with `manage_oauth_signing_keys`, an explicitly configured source key version, a distinct target version, and a target version distinct from source. Configure target as the active write version before starting the operation; both versions must be present in the keyring. For rollback, configure the previous version as active and run the same audited service in reverse.
2. Require both source and target key material to be present and valid before opening the transaction. Never accept key bytes from a request payload.
3. Acquire the exclusive ring advisory lock, then lock rows in deterministic primary-key order.
4. Process every row that still has encrypted private material, regardless of lifecycle status; emergency revocation destroys the ciphertext and leaves an empty tombstone. Rows already on target are decrypted and pair-validated before being skipped; any retained row on an unexpected third version aborts the transaction. For each source row, decrypt with its recorded root-key version, validate the recovered private/public JWK pair, encrypt with a fresh AES-GCM nonce under the target root-key version, decrypt the new envelope again, and validate the pair again.
5. Update ciphertext, ciphertext-format version, and root-key version through a dedicated private persistence function while the exclusive ring lock is held. New writes use v2 envelopes with root-version-bound AAD; v1 envelopes from PR #446 remain readable only with root version 1 and are upgraded during rotation. Do not weaken the ordinary model immutability guard or expose a general-purpose bypass.
6. Write one bounded audit event per changed key and a run-level completion event. Audit metadata may contain actor, source/target versions, row counts, timestamp and outcome only; never key material or plaintext.
7. Entire operation is atomic for the bounded signing-key ring. Any invalid row, missing key, failed authentication, or failed post-encryption verification rolls back all ciphertext and audit changes. Emergency revocation separately clears private ciphertext immediately and records a bounded destruction event.
8. Return only counts and versions. Do not return PEM, ciphertext, root-key material, or per-row cryptographic details.

## Rollout, rollback and recovery

- Deploy every issuer instance with both old and new root keys present before invoking rotation. Keep the old key available until post-rotation verification and rollback window are complete.
- Set target write version explicitly for new staging operations. Existing rows continue to decrypt by their recorded version.
- After rotation commits, verify no retained ciphertext row references the old version and perform a read-only decrypt/JWK-pair verification under the new key.
- Rollback is a second audited re-encryption to the previous version while both keys remain available; never restore an old DB snapshot without restoring its matching root-key backup.
- Remove the old runtime key only after all instances are confirmed on the new key, rollback is closed, backup/restore has been exercised, and no database row references the old version.
- Root-key backups are protected independently from PostgreSQL backups. Loss of all key copies is unrecoverable; recovery drills must test restoring a database backup and its exact matching root-key version.

## Required tests / acceptance

- Migration drift and existing rows default to root-key version 1.
- Keyring parsing, exact-version lookup, invalid/missing versions, legacy compatibility, and active write-version validation.
- Re-encryption covers staged/active/verify-only/retired rows and excludes revoked tombstones.
- Corrupt ciphertext or mismatched private/public material aborts the whole operation with no partial row or audit changes.
- Ordinary model save still rejects ciphertext/root-key-version mutation.
- Audit events contain no secret material and record only bounded metadata.
- PostgreSQL concurrency tests prove an in-flight issuer blocks exclusive re-encryption and an in-flight exclusive rotation blocks new issuance; no mixed-version read is possible.
- Rollback re-encryption succeeds while both versions remain available.
- Exact-head Backend/PostgreSQL 16, OAuth compatibility, Frontend, and CodeQL checks pass.
- Operational backup/restore and key-loss recovery are verified before production promotion.

## Explicit non-goals

No production route mounting, OAuth dependency promotion, secret changes, production migration application, deployment, feature activation, merge, or live rotation is authorized by this design.
