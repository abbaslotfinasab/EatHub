# OAuth signing root-key backup and restore runbook

Status: operational readiness procedure. This document does not authorize a production backup, restore, secret change, key rotation, migration, deployment, or activation.

## 1. Safety boundary

The PostgreSQL database contains signing-key metadata, public JWKs, encrypted private-key envelopes, and audit records. It does **not** contain the runtime root-key bytes. A database backup without the exact root-key version(s) required by its rows is not a recoverable signing-key backup.

Never place root-key bytes, base64-encoded root keys, PEM, decrypted private material, or ciphertext in:
- this repository, issue/PR comments, tickets, chat, shell history, CI variables printed to logs, or application logs;
- the same backup object, bucket, account, or access boundary as the database backup;
- a command-line argument or a diagnostic output.

Root-key backup material must be protected independently from PostgreSQL backups, with restricted access, encryption at rest, access auditing, and a tested recovery path. Keep a versioned inventory of key versions and custody locations; inventory metadata must not contain key bytes.

**Loss of every valid copy of a root key is unrecoverable for ciphertext encrypted by that version.** Do not delete an old key while any retained database row references it or while a backup that may be restored still depends on it.

## 2. Required backup set

For each recovery point, preserve and associate the following metadata:

1. A transactionally consistent PostgreSQL backup and its UTC capture time.
2. The schema/migration revision represented by that backup.
3. The root-key version inventory required by rows in that database snapshot (version numbers only).
4. The configured active write version at capture time.
5. The independently stored, protected root-key backup for every required version.
6. A recovery record identifying who approved and performed the drill, when it ran, and its outcome. Do not record secret values.

The database backup and root-key backup are separate artifacts with a documented, verifiable association. A successful database backup alone is not a successful signing-key backup.

## 3. Before a production backup

Do not start until the responsible operator has confirmed:

- all running issuer instances use the same approved keyring version inventory and active write version;
- every root-key version referenced by retained encrypted rows is present in the protected runtime keyring;
- root-key backup copies for those versions exist outside the database backup boundary and their custody/access controls are verified;
- PostgreSQL backup consistency and retention are understood;
- the backup point, migration revision, required root-key versions, and active write version can be recorded without exposing key material.

Capture the database and protected root-key backup as one recovery set. Record only version identifiers and artifact references in the recovery record.

## 4. Restore drill (isolated environment only)

A restore drill must use an isolated recovery environment, not production:

1. Obtain approval for the drill and identify one specific database recovery point.
2. Restore that PostgreSQL backup into an isolated database/network. Do not point restored code at production OAuth clients, production issuer traffic, or production callback URLs.
3. Restore the exact protected root-key versions associated with that database snapshot into the isolated runtime secret injection mechanism. Do not substitute a newer key or change version numbers to make the configuration load.
4. Configure the keyring to include every required version. Configure the active write version to the value recorded for the recovery point. Do not print environment values or dump settings.
5. Verify the restored schema is at the migration revision represented by the backup. Do not run an unreviewed migration or repair against production.
6. Run the read-only verification below. It must inspect every row that still has encrypted private material, regardless of lifecycle status, and verify authenticated decryption plus private/public JWK correspondence.
7. Record only aggregate counts, required version numbers, the database recovery-point reference, and pass/fail. Never log PEM, ciphertext, root-key bytes, or exception data that might include secret material.
8. Destroy or securely reset the isolated database and runtime secret material according to the drill environment's approved handling procedure.

A drill passes only if every retained encrypted row decrypts under its recorded root-key version and the recovered private key's public JWK exactly matches the persisted public JWK. Revoked tombstones with empty ciphertext are not decryptable and are excluded from this cryptographic check; they must remain revoked and empty.

## 5. Read-only verification procedure

The following is an operator-run Django-shell verification sketch for the isolated restore environment. It performs no writes and intentionally prints only aggregate counts. It is not a management command or a currently exposed application endpoint.

```python
from django.db import transaction
from mcp_oauth_server.models import OAuthSigningKey
from mcp_oauth_server.signing import load_active_signing_key
from mcp_oauth_server.signing_key_encryption import decrypt_private_key

checked = 0
empty_tombstones = 0

with transaction.atomic():
    rows = OAuthSigningKey.objects.all().order_by("pk")
    for row in rows.iterator():
        if not row.encrypted_private_key:
            if row.status != OAuthSigningKey.Status.REVOKED:
                raise RuntimeError("Unexpected signing-key row without retained ciphertext")
            empty_tombstones += 1
            continue

        plaintext = decrypt_private_key(
            encrypted_private_key=row.encrypted_private_key,
            key_id=row.key_id,
            algorithm=row.algorithm,
            version=row.encryption_key_version,
            root_key_version=row.root_key_version,
        )
        resolved = load_active_signing_key(
            private_key_pem=plaintext,
            key_id=row.key_id,
            algorithm=row.algorithm,
        )
        if resolved.public_jwk != row.public_jwk:
            raise RuntimeError("Signing-key public/private pair verification failed")
        checked += 1

print({"verified_retained_rows": checked, "empty_revoked_tombstones": empty_tombstones})
```

Run this only in the isolated recovery environment. Do not modify the snippet to print row contents, PEM, ciphertext, keyring values, or detailed cryptographic exceptions. A non-zero exit, missing key version, authentication failure, unexpected empty row, or JWK mismatch is a failed drill.

## 6. Root-key rotation operational sequence

The rotation service in `signing_key_lifecycle.py` is a PostgreSQL-only, operator-permission-gated application service. There is intentionally no public API or management command accepting raw key material. The service must only be invoked through a reviewed, authenticated operator execution path; if no such approved invocation path exists in the deployment, rotation is **not operationally ready**.

Before invoking it:

1. Confirm a tested, restorable backup set exists for the current database and all root-key versions it references.
2. Confirm every issuer instance has both source and target root-key versions available in its protected runtime keyring.
3. Configure the target version as the active write version on every instance before new key staging can occur.
4. Confirm the target differs from the source and both versions resolve successfully without exposing their values.
5. Obtain explicit change approval and record the planned source/target version numbers.
6. Invoke the audited service through the approved operator path. Do not pass key bytes through the invocation.
7. Treat any exception or transaction failure as a failed rotation. Do not remove either key or retry with a different version until database state and audit records are inspected.

The service takes the exclusive PostgreSQL advisory lock, locks rows in deterministic primary-key order, verifies each retained key before and after re-encryption, and commits ciphertext updates and audit events atomically. Token issuance and lifecycle writes coordinate through the same lock family.

## 7. After rotation

Before retiring the source root key:

- verify the service reported the expected source version, target version, and changed-row count;
- verify no row with non-empty `encrypted_private_key` references the source root-key version;
- run the read-only verification procedure against all retained encrypted rows using the target keyring;
- inspect the run-level and per-key audit metadata for the expected actor, versions, outcome, and counts; do not expose secret material;
- confirm all issuer instances are running with the target version and that the rollback window has been explicitly closed;
- verify backups that remain within retention still have their matching root-key versions available.

Do not remove the source key merely because the live database no longer references it. A retained pre-rotation backup may still require it.

## 8. Rollback and disaster recovery

A rollback of a completed rotation is another audited re-encryption operation, not a database snapshot restore. Keep both versions available, set the previous version as the active write version, and invoke the same service with source and target reversed after explicit approval.

If the database must be restored:
- restore the database snapshot and the exact root-key versions associated with that snapshot;
- never pair a pre-rotation database snapshot with only the post-rotation root key, or vice versa;
- perform the isolated read-only verification before allowing issuer traffic;
- preserve audit evidence and investigate any mismatch before retrying.

If a root-key version is lost but a protected backup copy exists, recover that exact version through the approved secret custody process and verify it in isolation. If all copies are lost, ciphertext encrypted under that version cannot be recovered; stop issuer activation and follow the separately approved key-compromise/key-loss incident process. Do not silently generate a replacement key and assume existing ciphertext will work.

## 9. Production readiness exit criteria

Production readiness requires all of the following evidence:

- successful isolated restore of a PostgreSQL backup plus its exact matching root-key version set;
- successful read-only verification of every retained encrypted row and public/private JWK pair;
- successful forward rotation and reverse rollback drill in PostgreSQL with audit verification;
- proof that no retained row or still-restorable backup depends on a key proposed for retirement;
- tested custody, access revocation, and recovery procedures for protected root-key backups;
- a reviewed operator invocation path for the rotation service;
- separate approval for production secret changes, migrations, deployment, route mounting, and activation.

This runbook itself does not satisfy those gates. No production operation is authorized by its presence.
