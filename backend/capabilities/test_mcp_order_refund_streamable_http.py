"""Loopback Streamable HTTP E2E for a confirmed restaurant order-refund MCP tool.

The token validator and external-subject mapping are deterministic test doubles.
Membership/RBAC, capability dispatch, confirmation persistence, order mutation,
audit, idempotency and the authenticated confirmation API use the real Django
application and test database. This is not a production OAuth or ASGI endpoint.
"""
from __future__ import annotations

import asyncio
import hashlib
from decimal import Decimal
from uuid import uuid4
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx2
import uvicorn
from asgiref.sync import sync_to_async
from django.core.asgi import get_asgi_application
from django.db import connection, connections
from django.test import TransactionTestCase, override_settings
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from rest_framework.test import APIClient

from accounts.application.tenant_context import TenantContextResolver
from accounts.infrastructure.django.membership_read_repository import (
    DjangoMembershipReadRepository,
)
from accounts.models import (
    Business,
    Membership,
    Permission,
    Role,
    RolePermission,
    User,
)
from capabilities.models import (
    AuditEvent,
    ConfirmationChallenge,
    IdempotencyRecord,
)
from mcp_sdk_spike.asgi_composition import McpDjangoASGI
from mcp_sdk_spike.django_adapter_composition import (
    build_restaurant_member_order_refund_mcp_capability_adapter,
)
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
    ValidatedAccessToken,
)
from products.models import Order, OrderRefund, OrderPaymentEvent
from products.services.order_service import OrderService


TEST_ISSUER = "https://issuer.eathub.test"
TEST_AUDIENCE = "https://api.eathub.test/mcp"
TEST_CLIENT_ID = "mcp-protocol-e2e-client"
TEST_SUBJECT = "provider-subject-e2e-001"
TEST_BEARER = "synthetic-only-e2e-access-token"
TEST_SCOPE = "eathub:orders:write"


class _FixtureTokenValidator:
    """Accept one synthetic bearer and emit a short-lived validated projection."""

    def validate_access_token(
        self,
        *,
        bearer_token: str,
        expected_issuer: str | None,
        expected_audience: str,
    ) -> ValidatedAccessToken:
        if (
            bearer_token != TEST_BEARER
            or expected_issuer != TEST_ISSUER
            or expected_audience != TEST_AUDIENCE
        ):
            raise AccessTokenValidationError("The MCP access token is not trusted.")
        now = datetime.now(timezone.utc)
        return ValidatedAccessToken(
            issuer=TEST_ISSUER,
            subject=TEST_SUBJECT,
            audience=TEST_AUDIENCE,
            client_id=TEST_CLIENT_ID,
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
            scopes=frozenset({TEST_SCOPE}),
            issued_at=now - timedelta(seconds=1),
            expires_at=now + timedelta(minutes=5),
            token_id="synthetic-e2e-token-id",
        )


class _FixtureExternalIdentityResolver:
    """Fixture-only exact (issuer, subject) mapping; not production persistence."""

    def __init__(self, *, user_id: int) -> None:
        self._user_id = user_id

    def resolve_active_user_id(self, *, issuer: str, subject: str) -> int | None:
        if issuer == TEST_ISSUER and subject == TEST_SUBJECT:
            return self._user_id
        return None


class _DjangoActiveUserReader:
    def is_active(self, *, user_id: int) -> bool:
        return User.objects.filter(pk=user_id, is_active=True).exists()


def _reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


@override_settings(
    CAPABILITY_RATE_LIMIT_REDIS_URL="redis://127.0.0.1:6379/1",
    CAPABILITY_RATE_LIMIT_POLICIES={
        "restaurant_order_mutation": {
            "capacity": 10,
            "refill_per_second": 1,
        },
    },
)
class ConfirmedOrderRefundStreamableHTTPTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            email="mcp-order-refund-e2e@example.test",
            password="test-password-only",
            name="MCP Protocol E2E",
            number="mcp-e2e-001",
        )
        self.business = Business.objects.create(
            name="MCP Protocol E2E Restaurant",
            slug="mcp-protocol-e2e-restaurant",
        )
        role = Role.objects.create(
            business=self.business,
            name="MCP E2E Manager",
            code="mcp_e2e_manager",
            is_system=False,
        )
        for code, description in (
            ("orders.cancel", "Cancel restaurant orders"),
            ("payments.manage", "Manage restaurant payments and refunds"),
            ("inventory.order.fulfill", "Release order inventory reservations"),
        ):
            permission, _ = Permission.objects.get_or_create(
                code=code,
                defaults={"name": code, "description": description},
            )
            RolePermission.objects.create(role=role, permission=permission)
        Membership.objects.create(
            user=self.user,
            business=self.business,
            role=role,
            is_active=True,
        )
        self.order = Order.objects.create(
            business=self.business,
            order_type=Order.OrderType.TAKEAWAY,
            status=Order.Status.CONFIRMED,
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
            currency="USD",
            total_amount=Decimal("25.50"),
        )
        self.payment_order, self.payment_receipt = OrderService.record_in_person_payment(
            business=self.business,
            order_id=self.order.pk,
            user=self.user,
            idempotency_key=uuid4(),
            method=Order.PaymentMethod.CASH,
            amount_minor=2550,
            reference="POS-ORIGINAL-REFUND-E2E",
        )

        principal_resolver = McpPrincipalContextResolver(
            expected_issuer=TEST_ISSUER,
            expected_audience=TEST_AUDIENCE,
            identity_users=_FixtureExternalIdentityResolver(user_id=self.user.pk),
            users=_DjangoActiveUserReader(),
            tenants=TenantContextResolver(DjangoMembershipReadRepository()),
        )
        adapter = build_restaurant_member_order_refund_mcp_capability_adapter(
            token_validator=_FixtureTokenValidator(),
            principal_resolver=principal_resolver,
            expected_issuer=TEST_ISSUER,
            expected_audience=TEST_AUDIENCE,
            allowed_client_ids=frozenset({TEST_CLIENT_ID}),
            confirmation_public_base_url="https://app.eathub.test",
        )
        mcp_app = adapter.build_server().streamable_http_app(
            streamable_http_path="/mcp"
        )
        self.application = McpDjangoASGI(
            django_app=get_asgi_application(),
            mcp_app=mcp_app,
            mcp_path="/mcp",
        )
        self._start_loopback_server()

    def tearDown(self) -> None:
        self._stop_loopback_server()
        # MCP ORM work runs on asgiref's process-wide thread-sensitive executor.
        # Close that thread's Django connections before terminating any leftover
        # sessions; otherwise the next loopback test can inherit a stale wrapper.
        asyncio.run(sync_to_async(connections.close_all, thread_sensitive=True)())
        self._terminate_test_database_worker_connections()
        super().tearDown()

    def _terminate_test_database_worker_connections(self) -> None:
        # Django ORM calls made by the ASGI app may run in asgiref's persistent
        # sync thread pool. Closing the Uvicorn event-loop thread's connections
        # does not close those worker-thread connections. The server is fully
        # stopped here, so terminate only remaining sessions attached to this
        # isolated test database before TransactionTestCase drops it.
        if connection.vendor != "postgresql":
            return
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = current_database()
                  AND pid <> pg_backend_pid()
                """
            )

    def _start_loopback_server(self) -> None:
        self.port = _reserve_loopback_port()
        config = uvicorn.Config(
            self.application,
            host="127.0.0.1",
            port=self.port,
            lifespan="on",
            log_level="error",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._server_thread = threading.Thread(
            target=self._run_server,
            name="eathub-mcp-protocol-e2e",
            daemon=True,
        )
        self._server_thread.start()

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self._server.started:
                return
            if not self._server_thread.is_alive():
                raise RuntimeError("Loopback MCP ASGI server exited during startup.")
            time.sleep(0.05)
        self._server.should_exit = True
        self._server_thread.join(timeout=5)
        raise TimeoutError("Loopback MCP ASGI server did not become ready.")

    def _run_server(self) -> None:
        try:
            self._server.run()
        finally:
            # ASGI work runs on this thread; close its thread-local Django DB
            # connections before TransactionTestCase drops the test database.
            connections.close_all()

    def _stop_loopback_server(self) -> None:
        server = getattr(self, "_server", None)
        thread = getattr(self, "_server_thread", None)
        if server is None or thread is None:
            return
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=5)
        if thread.is_alive():
            raise RuntimeError("Loopback MCP ASGI server did not shut down cleanly.")

    def test_streamable_http_pending_confirmation_then_authenticated_refund(self):
        async def call_real_mcp_protocol():
            url = f"http://127.0.0.1:{self.port}/mcp"
            headers = {
                "Authorization": f"Bearer {TEST_BEARER}",
                "X-Business-Id": str(self.business.pk),
            }
            async with httpx2.AsyncClient(
                headers=headers,
                timeout=httpx2.Timeout(30.0, read=300.0),
            ) as http_client:
                transport = streamable_http_client(url, http_client=http_client)
                async with Client(transport) as client:
                    listed = await client.list_tools()
                    self.assertEqual([tool.name for tool in listed.tools], ["orders.refund"])
                    tool = listed.tools[0]
                    self.assertEqual(
                        tool.output_schema["properties"]["status"]["const"],
                        "confirmation_required",
                    )
                    return await client.call_tool(
                        "orders.refund",
                        {
                            "order_id": self.order.pk,
                            "reason": "Customer return",
                            "reference": "POS-REFUND-100",
                            "confirm_external_refund": True,
                        },
                    )

        pending_result = asyncio.run(call_real_mcp_protocol())
        self.assertFalse(pending_result.is_error, str(pending_result.content))
        pending = pending_result.structured_content
        self.assertEqual(pending["status"], "confirmation_required")
        self.assertEqual(pending["capability"], "orders.refund")
        self.assertEqual(pending["operation"], {
            "title": "Refund and cancel restaurant order",
            "target_order_status": "cancelled",
            "order_id": self.order.pk,
            "payment_method": "cash",
            "amount": "25.50",
            "amount_minor": 2550,
            "currency": "USD",
            "reason": "Customer return",
            "refund_reference": "POS-REFUND-100",
            "external_refund_confirmed": True,
        })
        self.assertTrue(pending["confirmation_url"].startswith("https://app.eathub.test/confirm/"))
        self.assertTrue(pending["expires_at"])

        # The first MCP call creates only a pending intent; no refund or cancellation occurs.
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertFalse(OrderRefund.objects.filter(order=self.order).exists())
        self.assertEqual(IdempotencyRecord.objects.count(), 0)
        self.assertEqual(
            AuditEvent.objects.filter(
                capability_id="orders.refund",
                outcome="confirmation_pending",
                business_id=str(self.business.pk),
            ).count(),
            1,
        )

        locator = urlsplit(pending["confirmation_url"]).path.rstrip("/").split("/")[-1]
        challenge_path = f"/api/capability-confirmations/{locator}/"
        result_path = f"{challenge_path}result/"
        challenge = ConfirmationChallenge.objects.get(
            locator_digest=hashlib.sha256(locator.encode()).hexdigest()
        )
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.PENDING)

        web_client = APIClient()
        web_client.force_authenticate(user=self.user)
        detail = web_client.get(challenge_path)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["operation"]["amount"], "25.50")
        self.assertEqual(detail.data["operation"]["currency"], "USD")

        # Client-supplied replacement fields cannot change the approved refund.
        approved = web_client.post(
            challenge_path,
            {
                "order_id": 999999,
                "reason": "Attacker changed reason",
                "reference": "ATTACKER-REF",
                "confirm_external_refund": False,
            },
            format="json",
        )
        self.assertEqual(approved.status_code, 200)
        refund = OrderRefund.objects.get(order=self.order)
        expected_result = {
            "refund_id": refund.pk,
            "order_id": self.order.pk,
            "status": "refunded",
            "payment_method": "cash",
            "amount": "25.50",
            "amount_minor": 2550,
            "currency": "USD",
            "reference": "POS-REFUND-100",
            "external_refund_confirmed": True,
            "original_payment_event_id": self.payment_receipt.pk,
        }
        self.assertEqual(approved.data["result"], expected_result)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.REFUNDED)
        self.assertEqual(refund.amount, Decimal("25.50"))
        self.assertEqual(refund.currency, "USD")
        self.assertEqual(refund.amount_minor, 2550)
        self.assertEqual(refund.original_payment_event_id, self.payment_receipt.pk)
        self.assertTrue(refund.external_refund_confirmed)
        self.assertEqual(refund.reference, "POS-REFUND-100")
        challenge.refresh_from_db()
        self.assertEqual(challenge.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(IdempotencyRecord.objects.count(), 1)
        self.assertTrue(AuditEvent.objects.filter(
            capability_id="orders.refund",
            outcome="success",
            business_id=str(self.business.pk),
        ).exists())

        refund_event = OrderPaymentEvent.objects.get(
            order_id_snapshot=self.order.pk,
            event_type=OrderPaymentEvent.EventType.PAYMENT_REFUNDED,
        )
        self.assertEqual(refund_event.amount_minor, 2550)
        self.assertEqual(refund_event.currency, "USD")
        self.assertEqual(refund_event.source, "STAFF")
        self.assertEqual(refund_event.reference, "POS-REFUND-100")

        readback = web_client.get(result_path)
        self.assertEqual(readback.status_code, 200)
        self.assertEqual(readback.data["result"], expected_result)
        self.assertEqual(IdempotencyRecord.objects.count(), 1)
