from unittest import TestCase

from accounts.domain.exceptions import (
    InvalidExternalIdentityKey,
    InvalidExternalIdentityRecord,
)
from accounts.domain.external_identity import ExternalIdentityRecord, ExternalIdentityStatus
from accounts.domain.value_objects.external_identity_key import ExternalIdentityKey


class ExternalIdentityKeyTests(TestCase):
    def test_preserves_exact_opaque_values(self):
        key = ExternalIdentityKey(
            provider_namespace="ChatGPT",
            issuer="https://issuer.example/CaseSensitive",
            subject=" Subject/ABC ",
        )

        self.assertEqual(key.provider_namespace, "ChatGPT")
        self.assertEqual(key.issuer, "https://issuer.example/CaseSensitive")
        self.assertEqual(key.subject, " Subject/ABC ")

    def test_rejects_missing_or_whitespace_only_components(self):
        for values in (
            ("", "issuer", "subject"),
            ("provider", "   ", "subject"),
            ("provider", "issuer", "\t"),
            (None, "issuer", "subject"),
        ):
            with self.subTest(values=values):
                with self.assertRaises(InvalidExternalIdentityKey):
                    ExternalIdentityKey(*values)

    def test_repr_redacts_all_provider_identifiers(self):
        key = ExternalIdentityKey("private-provider", "private-issuer", "private-subject")

        self.assertEqual(repr(key), "ExternalIdentityKey(<redacted>)")
        self.assertNotIn("private", repr(key))

    def test_equality_uses_exact_values_without_normalization(self):
        first = ExternalIdentityKey("provider", "issuer", "Subject")
        second = ExternalIdentityKey("provider", "issuer", "subject")

        self.assertNotEqual(first, second)


class ExternalIdentityRecordTests(TestCase):
    def test_accepts_verified_and_revoked_retained_records(self):
        key = ExternalIdentityKey("provider", "issuer", "subject")

        verified = ExternalIdentityRecord(key, 7, ExternalIdentityStatus.VERIFIED)
        revoked = ExternalIdentityRecord(key, 7, ExternalIdentityStatus.REVOKED)

        self.assertEqual(verified.status, ExternalIdentityStatus.VERIFIED)
        self.assertEqual(revoked.status, ExternalIdentityStatus.REVOKED)

    def test_rejects_invalid_user_id_and_pending_status(self):
        key = ExternalIdentityKey("provider", "issuer", "subject")

        for user_id in (0, -1, True, "7"):
            with self.subTest(user_id=user_id):
                with self.assertRaises(InvalidExternalIdentityRecord):
                    ExternalIdentityRecord(key, user_id, ExternalIdentityStatus.VERIFIED)

        with self.assertRaises(InvalidExternalIdentityRecord):
            ExternalIdentityRecord(key, 7, "pending")

    def test_record_repr_redacts_key(self):
        record = ExternalIdentityRecord(
            ExternalIdentityKey("private-provider", "private-issuer", "private-subject"),
            7,
            ExternalIdentityStatus.REVOKED,
        )

        self.assertNotIn("private", repr(record))
        self.assertIn("user_id=7", repr(record))
