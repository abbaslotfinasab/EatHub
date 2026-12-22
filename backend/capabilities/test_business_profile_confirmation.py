from django.test import TestCase

from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext, payload_digest


class BusinessProfileConfirmationEvidenceTests(TestCase):
    def setUp(self):
        self.service = ConfirmationEvidenceService()
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=frozenset({"business.profile.update"}),
        )
        self.tenant = TenantContext(business_id="73")

    def issue(self, payload):
        return self.service.issue(
            capability_id="businesses.update_profile",
            version="1.0.0",
            input_digest=payload_digest(payload),
            execution_payload=payload,
            actor=self.actor,
            tenant=self.tenant,
        )

    def test_profile_update_persists_only_allowlisted_text_payload_and_safe_summary(self):
        payload = {"name": "EatHub Cafe", "number": "123", "address": "Main Street", "currency_code": "EUR"}
        _locator, challenge = self.issue(payload)
        self.assertEqual(challenge.execution_payload, payload)
        self.assertEqual(challenge.operation_summary, {
            "title": "Update business profile",
            "changes": payload,
        })

    def test_profile_update_allows_partial_changes(self):
        _locator, challenge = self.issue({"address": "New Street"})
        self.assertEqual(challenge.execution_payload, {"address": "New Street"})

    def test_logo_identity_and_empty_payloads_are_rejected(self):
        for payload in (
            {"logo_path": "uploads/businesses/logo.png"},
            {"business_id": 999, "name": "Injected"},
            {"role": "OWNER", "name": "Injected"},
            {},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.issue(payload)

    def test_profile_field_types_and_bounds_are_rechecked_before_persistence(self):
        for payload in (
            {"name": ""},
            {"name": "x" * 256},
            {"number": "x" * 21},
            {"address": "x" * 2001},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.issue(payload)

    def test_currency_code_is_allowlisted_and_checked_against_supported_registry(self):
        _locator, challenge = self.issue({"currency_code": "EUR"})
        self.assertEqual(challenge.execution_payload, {"currency_code": "EUR"})
        with self.assertRaises(CapabilityError):
            self.issue({"currency_code": "ZZZ"})

    def test_profile_payload_cannot_be_used_under_another_capability(self):
        payload = {"name": "EatHub Cafe"}
        with self.assertRaises(CapabilityError) as raised:
            self.service.issue(
                capability_id="orders.update_status",
                version="1.0.0",
                input_digest=payload_digest(payload),
                execution_payload=payload,
                actor=self.actor,
                tenant=self.tenant,
            )
        self.assertEqual(raised.exception.code, "CONFIRMATION_PAYLOAD_INVALID")
