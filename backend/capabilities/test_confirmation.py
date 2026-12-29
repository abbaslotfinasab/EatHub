from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from capabilities.models import ConfirmationChallenge
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext, payload_digest


class ConfirmationEvidenceServiceTests(TestCase):
    def setUp(self):
        self.service = ConfirmationEvidenceService()
        self.actor = ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="user-17")
        self.other_actor = ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="user-18")
        self.tenant = TenantContext(business_id="business-9")
        self.digest = "a" * 64
        self.key = "idem-123"
        self.summary = {"action": "Change order status", "order": "Order #42", "new_status": "ready"}

    def _issue(self):
        return self.service.issue(
            capability_id="orders.update_status",
            version="1.0.0",
            input_digest=self.digest,
            actor=self.actor,
            tenant=self.tenant,
            idempotency_key=self.key,
            operation_summary=self.summary,
        )

    def test_dedicated_order_cancel_uses_canonical_confirmation_payload(self):
        payload = {"order_id": 42}
        locator, challenge = self.service.issue(
            capability_id="orders.cancel",
            version="1.0.0",
            input_digest=payload_digest(payload),
            actor=self.actor,
            tenant=self.tenant,
            execution_payload=payload,
        )
        self.assertTrue(locator)
        self.assertEqual(challenge.execution_payload, payload)
        self.assertEqual(challenge.operation_summary, {
            "title": "Cancel restaurant order",
            "order_id": 42,
            "inventory": "Release remaining reservation only; preserve actual consumption.",
        })
        self.assertTrue(challenge.idempotency_key.startswith("confirmation:"))

    def test_locator_is_not_stored_in_database(self):
        locator, challenge = self._issue()
        self.assertNotEqual(locator, challenge.locator_digest)
        self.assertEqual(len(challenge.locator_digest), 64)

    def test_only_same_authenticated_actor_and_tenant_can_approve(self):
        locator, _ = self._issue()
        with self.assertRaises(CapabilityError) as error:
            self.service.approve(locator=locator, authenticated_actor=self.other_actor, tenant=self.tenant)
        self.assertEqual(error.exception.code, "CONFIRMATION_ACTOR_MISMATCH")
        approved = self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.assertEqual(approved.status, ConfirmationChallenge.Status.APPROVED)
        self.assertEqual(approved.approved_by_actor_id, self.actor.actor_id)

    def test_approval_is_rejected_for_different_tenant(self):
        locator, _ = self._issue()
        with self.assertRaises(CapabilityError) as error:
            self.service.approve(
                locator=locator,
                authenticated_actor=self.actor,
                tenant=TenantContext(business_id="business-other"),
            )
        self.assertEqual(error.exception.code, "CONFIRMATION_ACTOR_MISMATCH")

    def test_expired_challenge_cannot_be_approved(self):
        locator, challenge = self._issue()
        ConfirmationChallenge.objects.filter(pk=challenge.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(CapabilityError) as error:
            self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.assertEqual(error.exception.code, "CONFIRMATION_EXPIRED")
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.EXPIRED)

    def test_consumption_requires_outer_transaction_and_exact_binding(self):
        locator, _ = self._issue()
        self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        # TestCase provides an outer transaction, matching the required caller contract.
        evidence = self.service.consume_for_execution(
            locator=locator, actor=self.actor, tenant=self.tenant,
            capability_id="orders.update_status", version="1.0.0",
            input_digest=self.digest, idempotency_key=self.key,
        )
        self.assertEqual(evidence.verified_by_actor_id, self.actor.actor_id)
        challenge = ConfirmationChallenge.objects.get(locator_digest__isnull=False)
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.CONSUMED)

    def test_payload_or_idempotency_mismatch_fails_closed(self):
        locator, _ = self._issue()
        self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        with self.assertRaises(CapabilityError) as error:
            self.service.consume_for_execution(
                locator=locator, actor=self.actor, tenant=self.tenant,
                capability_id="orders.update_status", version="1.0.0",
                input_digest="b" * 64, idempotency_key=self.key,
            )
        self.assertEqual(error.exception.code, "CONFIRMATION_BINDING_MISMATCH")

    def test_same_actor_can_retry_approval_idempotently(self):
        locator, _ = self._issue()
        first = self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        second = self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.status, ConfirmationChallenge.Status.APPROVED)
        self.assertEqual(second.status, ConfirmationChallenge.Status.APPROVED)
        self.assertEqual(first.approved_at, second.approved_at)

    def test_different_actor_cannot_retry_an_existing_approval(self):
        locator, _ = self._issue()
        self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        with self.assertRaises(CapabilityError) as error:
            self.service.approve(locator=locator, authenticated_actor=self.other_actor, tenant=self.tenant)
        self.assertEqual(error.exception.code, "CONFIRMATION_ACTOR_MISMATCH")

    def test_consumed_approval_retry_is_idempotent_for_same_actor(self):
        locator, challenge = self._issue()
        approved = self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        ConfirmationChallenge.objects.filter(pk=challenge.pk).update(
            status=ConfirmationChallenge.Status.CONSUMED,
            consumed_at=timezone.now(),
        )
        retried = self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.assertEqual(retried.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(retried.approved_at, approved.approved_at)

    def test_expired_approved_challenge_is_not_reactivated_by_retry(self):
        locator, challenge = self._issue()
        self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        ConfirmationChallenge.objects.filter(pk=challenge.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(CapabilityError) as error:
            self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.assertEqual(error.exception.code, "CONFIRMATION_EXPIRED")
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.EXPIRED)

    def test_pending_or_approved_challenge_can_be_revoked_once(self):
        locator, challenge = self._issue()
        revoked = self.service.revoke(
            locator=locator, authenticated_actor=self.actor, tenant=self.tenant
        )
        self.assertEqual(revoked.status, ConfirmationChallenge.Status.REVOKED)
        with self.assertRaises(CapabilityError) as error:
            self.service.revoke(
                locator=locator, authenticated_actor=self.actor, tenant=self.tenant
            )
        self.assertEqual(error.exception.code, "CONFIRMATION_CHALLENGE_UNAVAILABLE")

    def test_other_actor_cannot_revoke_challenge(self):
        locator, _ = self._issue()
        with self.assertRaises(CapabilityError) as error:
            self.service.revoke(
                locator=locator, authenticated_actor=self.other_actor, tenant=self.tenant
            )
        self.assertEqual(error.exception.code, "CONFIRMATION_ACTOR_MISMATCH")

    def test_expired_challenge_cannot_be_revoked(self):
        locator, challenge = self._issue()
        ConfirmationChallenge.objects.filter(pk=challenge.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(CapabilityError) as error:
            self.service.revoke(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.assertEqual(error.exception.code, "CONFIRMATION_EXPIRED")
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.EXPIRED)

    def test_expired_execution_rejection_does_not_mutate_outer_transaction_state(self):
        locator, challenge = self._issue()
        self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        ConfirmationChallenge.objects.filter(pk=challenge.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(CapabilityError) as error:
            self.service.consume_for_execution(
                locator=locator, actor=self.actor, tenant=self.tenant,
                capability_id="orders.update_status", version="1.0.0",
                input_digest=self.digest, idempotency_key=self.key,
            )
        self.assertEqual(error.exception.code, "CONFIRMATION_EXPIRED")
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.APPROVED)
