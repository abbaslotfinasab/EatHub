"""Read-only, operator-authorized verification of the managed OAuth signing-key ring.

This service never returns key material or row identifiers. It takes the same
exclusive PostgreSQL ring lock as root-key rotation so lifecycle writes and
issuance cannot race the verification snapshot.
"""
from __future__ import annotations

from collections import Counter

from django.db import connection, transaction

from mcp_oauth_server.models import OAuthSigningKey
from mcp_oauth_server.signing import load_active_signing_key
from mcp_oauth_server.signing_key_encryption import (
    decrypt_private_key,
    acquire_signing_key_ring_exclusive_lock,
)
from mcp_oauth_server.signing_key_lifecycle import (
    OAuthSigningKeyLifecycleError,
    _require_operator,
    validate_public_jwk,
)


@transaction.atomic
def verify_signing_key_ring(*, actor):
    """Authenticate every retained encrypted key and verify its public JWK pair.

    Empty ciphertext is accepted only for revoked tombstones. The return value
    contains aggregate counts and root-key version counts only.
    """
    _require_operator(actor)
    if connection.vendor != "postgresql":
        raise OAuthSigningKeyLifecycleError(
            "Signing-key ring verification is supported only on PostgreSQL."
        )

    acquire_signing_key_ring_exclusive_lock()
    rows = list(OAuthSigningKey.objects.select_for_update().order_by("pk"))
    verified = 0
    empty_revoked_tombstones = 0
    versions: Counter[int] = Counter()
    statuses: Counter[str] = Counter()

    for row in rows:
        statuses[row.status] += 1
        if not row.encrypted_private_key:
            if row.status != OAuthSigningKey.Status.REVOKED:
                raise OAuthSigningKeyLifecycleError(
                    "A non-revoked signing-key row has no retained encrypted material."
                )
            empty_revoked_tombstones += 1
            continue

        try:
            validate_public_jwk(key_id=row.key_id, public_jwk=row.public_jwk)
            private_material = decrypt_private_key(
                encrypted_private_key=row.encrypted_private_key,
                key_id=row.key_id,
                algorithm=row.algorithm,
                version=row.encryption_key_version,
                root_key_version=row.root_key_version,
            )
            resolved = load_active_signing_key(
                private_key_pem=private_material,
                key_id=row.key_id,
                algorithm=row.algorithm,
            )
            if resolved.public_jwk != row.public_jwk:
                raise ValueError("public/private pair mismatch")
        except Exception as exc:
            raise OAuthSigningKeyLifecycleError(
                "A retained signing key failed authentication or public/private pair verification."
            ) from exc

        verified += 1
        versions[row.root_key_version] += 1

    return {
        "verified_retained_rows": verified,
        "empty_revoked_tombstones": empty_revoked_tombstones,
        "root_key_version_counts": dict(sorted(versions.items())),
        "status_counts": dict(sorted(statuses.items())),
    }
