from datetime import datetime, timezone
from unittest import TestCase

from accounts.domain.external_identity_link_challenge import (
    ExternalIdentityLinkChallenge,
)


class ExternalIdentityLinkChallengeTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

    def test_accepts_digest_only_challenge_with_aware_expiry(self):
        challenge = ExternalIdentityLinkChallenge(
            challenge_digest="a" * 64,
            user_id=7,
            provider_namespace="managed-idp",
            expires_at=self.now,
        )

        self.assertEqual(challenge.user_id, 7)
        self.assertNotIn("a" * 64, repr(challenge))

    def test_rejects_non_sha256_digest(self):
        with self.assertRaises(ValueError):
            ExternalIdentityLinkChallenge(
                challenge_digest="raw-challenge",
                user_id=7,
                provider_namespace="managed-idp",
                expires_at=self.now,
            )

    def test_rejects_invalid_user_and_provider_namespace(self):
        for user_id, provider_namespace in (
            (0, "managed-idp"),
            (True, "managed-idp"),
            (7, ""),
            (7, "x" * 129),
        ):
            with self.subTest(user_id=user_id, provider_namespace=provider_namespace):
                with self.assertRaises(ValueError):
                    ExternalIdentityLinkChallenge(
                        challenge_digest="b" * 64,
                        user_id=user_id,
                        provider_namespace=provider_namespace,
                        expires_at=self.now,
                    )

    def test_rejects_naive_timestamps(self):
        with self.assertRaises(ValueError):
            ExternalIdentityLinkChallenge(
                challenge_digest="c" * 64,
                user_id=7,
                provider_namespace="managed-idp",
                expires_at=datetime(2026, 12, 7, 12, 0),
            )
