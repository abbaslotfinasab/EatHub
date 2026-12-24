from urllib.parse import unquote, urlsplit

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
        self.coordinator = ConfirmationCoordinator(
            public_base_url="https://app.eathub.example",
        )
        self.context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id="member-17",
                permissions=frozenset({"orders.update"}),
            ),
            tenant=TenantContext(business_id="business-9"),
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="request-1",
            correlation_id="correlation-1",
        )

    def test_creates_minimal_server_bound_confirmation(self):
        result = self.coordinator.create_pending_confirmation(
            capability_id="orders.update_status",
            version="1.0.0",
            input_data={"order_id": 42, "status": "ready"},
            context=self.context,
            effect=Effect.WRITE,
        )

        self.assertEqual(result["status"], "confirmation_required")
        self.assertTrue(result["confirmation_url"].startswith(
            "https://app.eathub.example/confirm/"
        ))
        self.assertEqual(
            result["operation"],
            {"title": "Update order status", "order_id": 42, "target_status": "ready"},
        )
        challenge = ConfirmationChallenge.objects.get(
            capability_id="orders.update_status",
        )
        self.assertEqual(challenge.execution_payload, {"order_id": 42, "status": "ready"})
        self.assertTrue(challenge.idempotency_key.startswith(f"confirmation:{challenge.pk}:"))
        self.assertEqual(len(challenge.idempotency_digest), 64)
        self.assertNotIn("idempotency_key", result)
        self.assertNotIn("execution_payload", result)

    def test_rejects_unreviewed_or_extended_payloads(self):
        for payload in (
            {"order_id": 42, "status": "ready", "business_id": "attacker"},
            {"order_id": True, "status": "ready"},
            {"order_id": 42, "status": "paid"},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(CapabilityError):
                    self.coordinator.create_pending_confirmation(
                        capability_id="orders.update_status",
                        version="1.0.0",
                        input_data=payload,
                        context=self.context,
                        effect=Effect.WRITE,
                    )
        self.assertEqual(ConfirmationChallenge.objects.count(), 0)

    def test_rejects_unsupported_capability_and_table_session_context(self):
        with self.assertRaises(CapabilityError):
            self.coordinator.create_pending_confirmation(
                capability_id="orders.cancel",
                version="1.0.0",
                input_data={"order_id": 42, "status": "cancelled"},
                context=self.context,
                effect=Effect.WRITE,
            )
        table_context = ExecutionContext(
            actor=self.context.actor,
            tenant=TenantContext(
                business_id="business-9",
                table_session_id="table-session-1",
            ),
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="request-2",
            correlation_id="correlation-2",
        )
        with self.assertRaises(CapabilityError):
            self.coordinator.create_pending_confirmation(
                capability_id="orders.update_status",
                version="1.0.0",
                input_data={"order_id": 42, "status": "ready"},
                context=table_context,
                effect=Effect.WRITE,
            )

    def test_generated_idempotency_binding_is_consumed_for_exact_payload(self):
        result = self.coordinator.create_pending_confirmation(
            capability_id="orders.update_status",
            version="1.0.0",
            input_data={"order_id": 42, "status": "ready"},
            context=self.context,
            effect=Effect.WRITE,
        )
        locator = unquote(urlsplit(result["confirmation_url"]).path.rsplit("/", 1)[-1])
        challenge = ConfirmationChallenge.objects.get(capability_id="orders.update_status")
        service = ConfirmationEvidenceService()
        service.approve(
            locator=locator,
            authenticated_actor=self.context.actor,
            tenant=self.context.tenant,
        )
        evidence = service.consume_for_execution(
            locator=locator,
            actor=self.context.actor,
            tenant=self.context.tenant,
            capability_id="orders.update_status",
            version="1.0.0",
            input_digest=payload_digest({"order_id": 42, "status": "ready"}),
            idempotency_key=challenge.idempotency_key,
        )
        self.assertEqual(evidence.capability_id, "orders.update_status")
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.CONSUMED)

    def test_requires_trusted_https_public_base_url(self):
        for url in (
            "http://app.eathub.example",
            "https://user:pass@app.eathub.example",
            "https://app.eathub.example?next=attacker",
            "https://app.eathub.example#fragment",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    ConfirmationCoordinator(public_base_url=url)
