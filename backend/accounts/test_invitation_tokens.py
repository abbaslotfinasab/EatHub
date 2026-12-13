from django.test import SimpleTestCase, override_settings

from accounts.invitation_tokens import (
    digest_invitation_token,
    generate_invitation_token,
    invitation_token_matches,
)


class InvitationTokenPrimitiveTests(SimpleTestCase):
    @override_settings(SECRET_KEY="test-invitation-secret")
    def test_generated_token_is_random_and_round_trips_via_digest(self):
        raw_token = generate_invitation_token()
        stored_digest = digest_invitation_token(raw_token)

        self.assertNotEqual(raw_token, stored_digest)
        self.assertEqual(len(stored_digest), 64)
        self.assertTrue(invitation_token_matches(raw_token, stored_digest))

    @override_settings(SECRET_KEY="test-invitation-secret")
    def test_wrong_token_does_not_match(self):
        stored_digest = digest_invitation_token("correct-token")

        self.assertFalse(invitation_token_matches("wrong-token", stored_digest))

    @override_settings(SECRET_KEY="test-invitation-secret")
    def test_empty_or_missing_digest_fails_closed(self):
        self.assertFalse(invitation_token_matches("", ""))
        self.assertFalse(invitation_token_matches("token", ""))
        with self.assertRaises(ValueError):
            digest_invitation_token("")

    @override_settings(SECRET_KEY="first-secret")
    def test_digest_is_bound_to_application_secret(self):
        digest = digest_invitation_token("same-token")

        with override_settings(SECRET_KEY="second-secret"):
            self.assertFalse(invitation_token_matches("same-token", digest))
