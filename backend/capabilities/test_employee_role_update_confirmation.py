from django.test import TestCase
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext, payload_digest


class EmployeeRoleUpdateConfirmationEvidenceTests(TestCase):
    def setUp(self):
        self.service = ConfirmationEvidenceService()
        self.actor = ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="41", permissions=frozenset({"employees.update"}))
        self.tenant = TenantContext(business_id="73")

    def test_role_update_payload_is_bound_to_confirmation(self):
        payload = {"membership_id": 801, "role_id": 12}
        locator, challenge = self.service.issue(capability_id="employees.update_role", version="1.0.0", input_digest=payload_digest(payload), execution_payload=payload, actor=self.actor, tenant=self.tenant)
        self.assertTrue(locator)
        self.assertEqual(challenge.execution_payload, payload)
        self.assertEqual(challenge.operation_summary, {"title": "Change employee role", "membership_id": 801, "target_role_id": 12})

    def test_owner_or_extra_payload_fields_and_invalid_ids_are_rejected_by_confirmation_contract(self):
        for payload in ({"membership_id": 1, "role_id": 2, "business_id": 99}, {"membership_id": True, "role_id": 2}, {"membership_id": 1, "role_id": 0}, {}):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.service.issue(capability_id="employees.update_role", version="1.0.0", input_digest=payload_digest(payload), execution_payload=payload, actor=self.actor, tenant=self.tenant)
