from django.test import TestCase

from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext, payload_digest


class BusinessCurrencyConfirmationEvidenceTests(TestCase):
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
            capability_id="businesses.update_currency",
            version="1.0.0",
            input_digest=payload_digest(payload),
            execution_payload=payload,
            actor=self.actor,
            tenant=self.tenant,
        )

    def test_challenge_binds_exact_currency_and_safe_summary(self):
        _locator, challenge = self.issue({"currency_code": "EUR"})
        self.assertEqual(challenge.execution_payload, {"currency_code": "EUR"})
        self.assertEqual(challenge.operation_summary, {
            "title": "Update restaurant currency",
            "currency_code": "EUR",
        })

    def test_arbitrary_currency_and_extra_payload_fields_are_rejected(self):
        for payload in (
            {"currency_code": "ZZZ"},
            {"currency_code": "eur"},
            {"currency_code": "EUR", "business_id": 999},
            {},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.issue(payload)
