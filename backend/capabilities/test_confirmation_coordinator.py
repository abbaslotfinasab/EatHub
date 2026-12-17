from django.test import TestCase

from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.confirmation_coordinator import ConfirmationCoordinator
from capabilities.models import ConfirmationChallenge
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    Effect,
    ExecutionContext,
    TenantContext,
    payload_digest,
)


class ConfirmationCoordinatorTests(TestCase):
    def setUp(self):
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="17",
            permissions=frozenset({"orders.update"}),
        )
        self.tenant = TenantContext(business_id="9")
        self.context = ExecutionContext(
            actor=self.actor,
            tenant=self.tenant,
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="request-1",
            correlation_id="correlation-1",
        )
        self.coordinator = ConfirmationCoordinator(
            public_base_url="https://eathub.example",
            evidence_service=ConfirmationEvidenceService(),
        )
        self.payload = {"order_id": 42, "status": "ready"}

    def test_creates_pending_challenge_and_same_origin_confirmation_url(self):
        result = self.coordinator.create_pending_confirmation(
            capability_id="orders.update_status",
            version="1.0.0",
            input_data=self.payload,
            context=self.context,
            effect=Effect.WRITE,
        )
        self.assertEqual(result["status"], "confirmation_required")
        self.assertEqual(result["capability"], "orders.update_status")
        self.assertEqual(result["operation"], {
            "title": "Update order status",
            "order_id": 42,
            "target_status": "ready",
        })
        self.assertTrue(result["confirmation_url"].startswith("https://eathub.example/confirm/"))
        challenge = ConfirmationChallenge.objects.get(
            input_digest=payload_digest(self.payload),
        )
        self.assertEqual(challenge.actor_id, "17")
        self.assertEqual(challenge.business_id, "9")
        self.assertEqual(challenge.execution_payload, self.payload)
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.PENDING)

    def test_non_write_or_unsupported_capability_is_rejected(self):
        with self.assertRaises(CapabilityError) as read_error:
            self.coordinator.create_pending_confirmation(
                capability_id="orders.update_status",
                version="1.0.0",
                input_data=self.payload,
                context=self.context,
                effect=Effect.READ,
            )
        self.assertEqual(read_error.exception.code, "CONFIRMATION_NOT_APPLICABLE")

        with self.assertRaises(CapabilityError) as unsupported:
            self.coordinator.create_pending_confirmation(
                capability_id="orders.delete",
                version="1.0.0",
                input_data=self.payload,
                context=self.context,
                effect=Effect.WRITE,
            )
        self.assertEqual(unsupported.exception.code, "CONFIRMATION_EXECUTION_UNSUPPORTED")

    def test_table_session_and_non_mcp_context_fail_closed(self):
        table_context = ExecutionContext(
            actor=self.actor,
            tenant=TenantContext(business_id="9", table_session_id="table-1"),
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="request-2",
            correlation_id="correlation-2",
        )
        with self.assertRaises(CapabilityError) as table_error:
            self.coordinator.create_pending_confirmation(
                capability_id="orders.update_status",
                version="1.0.0",
                input_data=self.payload,
                context=table_context,
                effect=Effect.WRITE,
            )
        self.assertEqual(table_error.exception.code, "CONFIRMATION_CONTEXT_INVALID")

        web_context = ExecutionContext(
            actor=self.actor,
            tenant=self.tenant,
            channel="web",
            disclosure_purpose="restaurant_order_management",
            request_id="request-3",
            correlation_id="correlation-3",
        )
        with self.assertRaises(CapabilityError) as channel_error:
            self.coordinator.create_pending_confirmation(
                capability_id="orders.update_status",
                version="1.0.0",
                input_data=self.payload,
                context=web_context,
                effect=Effect.WRITE,
            )
        self.assertEqual(channel_error.exception.code, "CONFIRMATION_CONTEXT_INVALID")

    def test_public_url_must_be_https_and_have_no_credentials_or_query(self):
        for url in (
            "http://eathub.example",
            "https://user:pass@eathub.example",
            "https://eathub.example?tenant=9",
            "https://eathub.example#fragment",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    ConfirmationCoordinator(public_base_url=url)
