# MCP Signing-Key Backup Manifest & Isolated Recovery Runbook

- Status: implementation runbook; a successful production backup/recovery drill has **not** been performed by this change.
- Scope: offline backup artifact identity, signing-key inventory, and isolated PostgreSQL restore verification.
- Related contract: `docs/architecture/mcp-signing-key-root-key-lifecycle-contract.md`.
- Commands: `create_mcp_signing_key_backup_manifest` and `verify_mcp_signing_key_backup_recovery`.

## Safety boundaries

- Never put root-key bytes, base64 root keys, PEM, decrypted private material, or ciphertext in the manifest, command output, logs, tickets, or artifacts.
- Obtain the exact root-key versions from the separate protected secret-recovery system. The manifest only records version numbers.
- Run both commands against isolated PostgreSQL environments, never the live production database.
- The restore environment must use the exact application release and complete root-key ring needed by the restored rows.
- The backup artifact hash covers the exact stored artifact bytes (for example, the compressed/encrypted dump file), not a decompressed representation.
- The migration fingerprint is a SHA-256 digest of the sorted applied Django migration labels. It detects a different migration state; it is not a physical database-page checksum.
- The command verifies that the restored database inventory matches the manifest. The operator must ensure that the database being inspected was actually restored from the artifact whose digest is recorded.

## Drill procedure

1. Select one retained database backup and record its immutable backup identifier.
2. Restore the artifact into a newly created, isolated PostgreSQL database using the documented restore procedure. Do not connect this environment to production traffic.
3. Inject the matching root-key versions from the separate recovery system through the protected runtime secret mechanism. Keep the active version configured as required by the application's versioned keyring contract. Never paste key bytes into a shell command or terminal transcript.
4. Start the exact application release associated with the backup and confirm that the restored database is fully migrated and available.
5. Generate a manifest from this first isolated restore:

   ```bash
   python manage.py create_mcp_signing_key_backup_manifest \
     --backup-id "backup-identifier" \
     --backup-file "/secure/recovery/database-backup.dump" \
     --application-release "git-sha-or-immutable-release-id" \
     --output "/secure/recovery/backup-manifest.json"
   ```

   The command streams the artifact through SHA-256, inventories every retained signing-key row (including staged and non-active keys), decrypts each row using only its recorded root-key version, validates RSA key strength and public/private JWK equality, and records the active public-JWKS digest. The output file is created with owner-only permissions and is not overwritten.

6. Preserve the manifest separately from the database backup, under the same protected recovery controls. It contains no secret material but reveals key IDs, version numbers, release/migration metadata, and a public-JWKS digest.
7. Destroy the first isolated restore according to the drill environment's data-handling procedure.
8. Create a second, fresh isolated PostgreSQL database and restore the same backup artifact again. Inject the matching root-key versions from the independent secret-recovery path.
9. Run verification on this second restore:

   ```bash
   python manage.py verify_mcp_signing_key_backup_recovery \
     --manifest "/secure/recovery/backup-manifest.json" \
     --backup-file "/secure/recovery/database-backup.dump" \
     --application-release "git-sha-or-immutable-release-id"
   ```

10. A successful report confirms artifact digest and size, exact application release and migration fingerprint, inventory counts, required root-key versions, envelope versions, active signing-key IDs, and public-JWKS digest. It also confirms every retained encrypted private key decrypted and matched its stored public JWK.
11. Capture only the redacted report, backup identifier, application release, manifest digest, timestamps, operator identity, and drill evidence location. Do not capture keyring contents, private material, ciphertext, or raw environment dumps.
12. Destroy both isolated databases and temporary restore artifacts according to retention policy.

## Failure handling

- Missing or incorrect root-key versions, authentication failures, unsupported envelope formats, invalid PEM, RSA/JWK mismatch, changed artifact bytes, release mismatch, migration fingerprint mismatch, or inventory drift are hard failures.
- Do not retry with a different key version, try all keys, or disable verification. Restore the exact required root-key version from the independent recovery system and repeat in a fresh isolated environment.
- A backup without all corresponding root-key versions is unrecoverable for signing-key operations. Do not retire a root-key version while any retained backup or restore point depends on it.
- A passing software test suite is not evidence that an operational backup provider, secret-recovery system, or production restore drill has passed.

## Current implementation boundary

This change provides manifest generation and verification commands. It does not configure a backup provider, create database backups, export or back up root-key secrets, schedule retention, restore PostgreSQL automatically, rotate secrets, or run a production recovery drill. Those remain separate operational integrations and approvals.
