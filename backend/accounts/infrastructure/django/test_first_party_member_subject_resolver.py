from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.infrastructure.django.first_party_member_subject_resolver import (
    DjangoFirstPartyMemberSubjectResolver,
)


ISSUER = "https://auth.eathub.example/o"


class DjangoFirstPartyMemberSubjectResolverTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="first-party-subject@example.test",
            password="test-only-password",
            name="First Party Subject",
            number="fp-subject-001",
        )
        self.resolver = DjangoFirstPartyMemberSubjectResolver(
            trusted_issuer=ISSUER,
        )

    def test_resolves_only_the_exact_first_party_issuer_and_user_primary_key(self):
        self.assertEqual(
            self.resolver.resolve_active_user_id(
                issuer=ISSUER,
                subject=str(self.user.pk),
            ),
            self.user.pk,
        )

    def test_rejects_another_issuer_even_when_subject_matches(self):
        self.assertIsNone(
            self.resolver.resolve_active_user_id(
                issuer="https://attacker.example/o",
                subject=str(self.user.pk),
            )
        )

    def test_rejects_noncanonical_or_out_of_range_subjects(self):
        for subject in (
            "",
            "0",
            "00",
            "01",
            "+1",
            "-1",
            "1.0",
            " 1",
            "1 ",
            "١",
            "9223372036854775808",
            "99999999999999999999",
        ):
            with self.subTest(subject=subject):
                self.assertIsNone(
                    self.resolver.resolve_active_user_id(
                        issuer=ISSUER,
                        subject=subject,
                    )
                )

    def test_inactive_or_missing_user_does_not_resolve(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertIsNone(
            self.resolver.resolve_active_user_id(
                issuer=ISSUER,
                subject=str(self.user.pk),
            )
        )
        self.assertIsNone(
            self.resolver.resolve_active_user_id(
                issuer=ISSUER,
                subject=str(self.user.pk + 100000),
            )
        )

    def test_requires_a_pinned_https_issuer_without_userinfo_or_query(self):
        for issuer in (
            "",
            "http://auth.eathub.example/o",
            "https://user:pass@auth.eathub.example/o",
            "https://auth.eathub.example/o?tenant=1",
            "https://auth.eathub.example/o#fragment",
            "https://",
        ):
            with self.subTest(issuer=issuer), self.assertRaises(ValueError):
                DjangoFirstPartyMemberSubjectResolver(trusted_issuer=issuer)
