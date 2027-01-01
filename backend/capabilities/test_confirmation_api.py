from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.tenant_context import BusinessAccessDenied
from capabilities.models import ConfirmationChallenge
from capabilities.types import ActorType, CapabilityError, payload_digest


LOCATOR = "a" * 43
URL = f"/api/capability-confirmations/{LOCATOR}/"


class ConfirmationChallengeAPIViewTests(APITestCase):
    def setUp(self):
        self.user = SimpleNamespace(pk=42, is_authenticated=True)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.challenge = SimpleNamespace(
            actor_id="42",
            business_id="business-7",
            table_session_id=None,
            expires_at=timezone.now() + timedelta(minutes=4),
            status=ConfirmationChallenge.Status.PENDING,
            capability_id="orders.update_status",
            capability_version="1.0.0",
            operation_summary={"title": "Update order", "status": "ready"},
            execution_payload={"order_id": 17, "status": "ready"},
            input_digest=payload_digest({"order_id": 17, "status": "ready"}),
            idempotency_key="confirmation:17:server-generated-key",
            approved_at=timezone.now(),
        )
        self.challenge_model_get = patch(
            "capabilities.presentation.confirmation_api.ConfirmationChallenge.objects.get",
            return_value=self.challenge,
        )
        self.challenge_model_get.start()
        self.addCleanup(self.challenge_model_get.stop)
        self.tenant_resolver = patch(
            "capabilities.presentation.confirmation_api.resolve_tenant_context",
            return_value=SimpleNamespace(business_id=7, permissions=("orders.update",)),
        )
        self.tenant_resolver_mock = self.tenant_resolver.start()
        self.addCleanup(self.tenant_resolver.stop)

    def test_get_returns_server_summary_without_cache(self):
        response = self.client.get(URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["operation"], self.challenge.operation_summary)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.tenant_resolver_mock.assert_called_once_with(
            user=self.user,
            business_id="business-7",
        )

    def test_other_actor_cannot_read_challenge(self):
        self.user.pk = 99

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 404)
        self.tenant_resolver_mock.assert_not_called()

    def test_tenant_membership_is_rechecked_before_read(self):
        self.tenant_resolver_mock.side_effect = BusinessAccessDenied()

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 404)

    @patch("capabilities.presentation.confirmation_api._execute_approved_challenge")
    @patch("capabilities.presentation.confirmation_api.ConfirmationEvidenceService")
    def test_post_executes_server_stored_operation_not_browser_payload(
        self, service_class, execute,
    ):
        service_class.return_value.approve.return_value = self.challenge
        execute.return_value = SimpleNamespace(data={"id": 17, "status": "ready"})

        response = self.client.post(
            URL,
            {"order_id": 999, "status": "cancelled", "idempotency_key": "attacker-key"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            "status": "completed",
            "capability": "orders.update_status",
            "version": "1.0.0",
            "result": {"id": 17, "status": "ready"},
        })
        approve_kwargs = service_class.return_value.approve.call_args.kwargs
        self.assertEqual(approve_kwargs["locator"], LOCATOR)
        self.assertEqual(approve_kwargs["authenticated_actor"].actor_id, "42")
        self.assertEqual(approve_kwargs["authenticated_actor"].actor_type, ActorType.RESTAURANT_MEMBER)
        self.assertEqual(approve_kwargs["tenant"].business_id, "7")
        execute.assert_called_once_with(
            locator=LOCATOR,
            challenge=self.challenge,
            actor=approve_kwargs["authenticated_actor"],
            tenant=approve_kwargs["tenant"],
        )
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    @patch("capabilities.presentation.confirmation_api._execute_approved_challenge")
    @patch("capabilities.presentation.confirmation_api.ConfirmationEvidenceService")
    def test_post_does_not_execute_when_approval_fails(self, service_class, execute):
        service_class.return_value.approve.side_effect = CapabilityError(
            "CONFIRMATION_EXPIRED", "The confirmation request has expired.",
        )

        response = self.client.post(URL, {}, format="json")

        self.assertEqual(response.status_code, 410)
        execute.assert_not_called()

    def test_table_session_challenges_fail_closed(self):
        self.challenge.table_session_id = "table-session-1"

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 404)

    def test_anonymous_request_cannot_read_confirmation(self):
        self.client.force_authenticate(user=None)

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 401)


class ConfirmedChallengeExecutionCompositionTests(APITestCase):
    def setUp(self):
        from capabilities.presentation.confirmation_api import _execute_approved_challenge
        from capabilities.types import ActorContext, ActorType, TenantContext

        self.execute = _execute_approved_challenge
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="42",
            permissions=frozenset({"orders.update", "inventory.order.fulfill"}),
        )
        self.tenant = TenantContext(business_id="7")
        self.challenge = SimpleNamespace(
            execution_payload={"order_id": 17, "status": "ready"},
            input_digest=payload_digest({"order_id": 17, "status": "ready"}),
            idempotency_key="confirmation:17:server-generated-key",
            capability_id="orders.update_status",
            capability_version="1.0.0",
        )

    @patch("capabilities.confirmation_execution.DjangoConfirmationExecutor")
    @patch("capabilities.django_composition.build_django_capability_dispatcher")
    @patch("products.capabilities.orders_update_status.build_restaurant_member_order_status_update_registry")
    def test_executor_receives_server_payload_and_server_idempotency_key(
        self, registry_builder, dispatcher_builder, executor_class,
    ):
        registry = object()
        dispatcher = object()
        registry_builder.return_value = registry
        dispatcher_builder.return_value = dispatcher
        executor_class.return_value.execute.return_value = SimpleNamespace(
            data={"id": 17, "status": "ready"},
        )

        result = self.execute(
            locator=LOCATOR,
            challenge=self.challenge,
            actor=self.actor,
            tenant=self.tenant,
        )

        self.assertEqual(result.data, {"id": 17, "status": "ready"})
        dispatcher_builder.assert_called_once_with(registry=registry)
        kwargs = executor_class.return_value.execute.call_args.kwargs
        self.assertIs(kwargs["dispatcher"], dispatcher)
        self.assertEqual(kwargs["locator"], LOCATOR)
        self.assertEqual(kwargs["capability_id"], "orders.update_status")
        self.assertEqual(kwargs["version"], "1.0.0")
        self.assertEqual(kwargs["input_data"], {"order_id": 17, "status": "ready"})
        self.assertEqual(kwargs["context"].idempotency_key, self.challenge.idempotency_key)
        self.assertEqual(kwargs["context"].actor, self.actor)
        self.assertEqual(kwargs["context"].tenant, self.tenant)
        self.assertEqual(kwargs["context"].disclosure_purpose, "restaurant_order_management")

    @patch("capabilities.confirmation_execution.DjangoConfirmationExecutor")
    @patch("capabilities.django_composition.build_django_capability_dispatcher")
    @patch("accounts.capabilities.business_menu_mutations.build_business_menu_mutation_capability_registry")
    def test_menu_mutation_uses_exact_registry_and_menu_disclosure_purpose(
        self, registry_builder, dispatcher_builder, executor_class,
    ):
        self.challenge.capability_id = "menus.create"
        self.challenge.execution_payload = {
            "name": "Lunch",
            "category": "Food",
            "items": [{"name": "Soup", "price": 8.5}],
        }
        self.challenge.capability_version = "1.0.0"
        registry = object()
        dispatcher = object()
        registry_builder.return_value = registry
        dispatcher_builder.return_value = dispatcher
        executor_class.return_value.execute.return_value = SimpleNamespace(data={"status": "created", "id": 71})

        result = self.execute(
            locator=LOCATOR,
            challenge=self.challenge,
            actor=self.actor,
            tenant=self.tenant,
        )

        self.assertEqual(result.data, {"status": "created", "id": 71})
        registry_builder.assert_called_once_with()
        dispatcher_builder.assert_called_once_with(registry=registry)
        kwargs = executor_class.return_value.execute.call_args.kwargs
        self.assertEqual(kwargs["capability_id"], "menus.create")
        self.assertEqual(kwargs["input_data"], self.challenge.execution_payload)
        self.assertEqual(kwargs["context"].disclosure_purpose, "business_menu_management")

    @patch("capabilities.django_composition.build_django_capability_dispatcher")
    def test_unsupported_or_missing_server_payload_fails_closed(self, dispatcher_builder):
        self.challenge.execution_payload = None

        with self.assertRaises(CapabilityError) as raised:
            self.execute(
                locator=LOCATOR,
                challenge=self.challenge,
                actor=self.actor,
                tenant=self.tenant,
            )

        self.assertEqual(raised.exception.code, "CONFIRMATION_EXECUTION_UNSUPPORTED")
        dispatcher_builder.assert_not_called()


class ConfirmationCompletedResultAPIViewTests(APITestCase):
    def setUp(self):
        import hashlib

        self.user = SimpleNamespace(pk=42, is_authenticated=True)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.locator = "b" * 43
        self.url = f"/api/capability-confirmations/{self.locator}/result/"
        self.challenge = SimpleNamespace(
            actor_id="42",
            business_id="7",
            table_session_id=None,
            status=ConfirmationChallenge.Status.CONSUMED,
            approved_by_actor_id="42",
            approved_at=timezone.now(),
            consumed_at=timezone.now(),
            capability_id="orders.update_status",
            capability_version="1.0.0",
            execution_payload={"order_id": 17, "status": "ready"},
            input_digest=payload_digest({"order_id": 17, "status": "ready"}),
            idempotency_key="confirmation:17:server-generated-key",
            idempotency_digest=hashlib.sha256(
                b"confirmation:17:server-generated-key"
            ).hexdigest(),
        )
        self.challenge_lookup = patch(
            "capabilities.presentation.confirmation_api.ConfirmationChallenge.objects.get",
            return_value=self.challenge,
        )
        self.challenge_lookup.start()
        self.addCleanup(self.challenge_lookup.stop)
        self.tenant_resolver = patch(
            "capabilities.presentation.confirmation_api.resolve_tenant_context",
            return_value=SimpleNamespace(business_id=7, permissions=("orders.update",)),
        )
        self.tenant_resolver_mock = self.tenant_resolver.start()
        self.addCleanup(self.tenant_resolver.stop)

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_reads_only_exact_committed_result(self, record_get):
        from capabilities.types import payload_digest

        record_get.return_value = SimpleNamespace(
            fingerprint=payload_digest(self.challenge.execution_payload),
            completed_at=timezone.now(),
            result={"id": 17, "status": "ready"},
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            "status": "completed",
            "capability": "orders.update_status",
            "version": "1.0.0",
            "result": {"id": 17, "status": "ready"},
        })
        record_get.assert_called_once_with(
            scope="orders.update_status@1.0.0:42:7:no-session",
            key=self.challenge.idempotency_key,
        )
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    @patch("products.models.Order.objects.filter")
    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_reads_only_canonical_committed_order_create_result(self, record_get, order_filter):
        import hashlib
        from uuid import uuid4

        key = str(uuid4())
        self.challenge.capability_id = "orders.create_for_business"
        self.challenge.execution_payload = {
            "idempotency_key": key,
            "order_type": "takeaway",
            "items": [{"menu_item_id": 12, "quantity": 2}],
        }
        self.challenge.idempotency_key = key
        self.challenge.idempotency_digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        self.challenge.input_digest = payload_digest(self.challenge.execution_payload)
        record_get.return_value = SimpleNamespace(
            fingerprint=self.challenge.input_digest,
            completed_at=timezone.now(),
            result={"id": 91, "status": "pending"},
        )
        order_filter.return_value.exists.return_value = True

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["result"], {"id": 91, "status": "pending"})
        record_get.assert_called_once_with(
            scope="orders.create_for_business@1.0.0:42:7:no-session",
            key=key,
        )
        order_filter.assert_called_once_with(
            pk=91,
            business_id="7",
            idempotency_key=key,
            status="pending",
        )

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_order_create_readback_rejects_noncanonical_payload(self, record_get):
        import hashlib
        from uuid import uuid4

        key = str(uuid4())
        self.challenge.capability_id = "orders.create_for_business"
        self.challenge.execution_payload = {
            "idempotency_key": key,
            "order_type": "takeaway",
            "items": [{"menu_item_id": 12, "quantity": 2}],
            "unexpected": "tampered",
        }
        self.challenge.idempotency_key = key
        self.challenge.idempotency_digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        self.challenge.input_digest = payload_digest(self.challenge.execution_payload)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 409)
        record_get.assert_not_called()

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_order_create_readback_fails_closed_on_malformed_order_type(self, record_get):
        import hashlib
        from uuid import uuid4

        key = str(uuid4())
        self.challenge.capability_id = "orders.create_for_business"
        self.challenge.execution_payload = {
            "idempotency_key": key,
            "order_type": [],
            "items": [{"menu_item_id": 12, "quantity": 2}],
        }
        self.challenge.idempotency_key = key
        self.challenge.idempotency_digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        self.challenge.input_digest = payload_digest(self.challenge.execution_payload)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 409)
        record_get.assert_not_called()

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_reads_exact_committed_menu_create_item_result(self, record_get):
        self.challenge.capability_id = "menus.create_item"
        self.challenge.execution_payload = {
            "menu_id": 7,
            "name": "Soup",
            "price": 8.5,
        }
        self.challenge.input_digest = payload_digest(self.challenge.execution_payload)
        record_get.return_value = SimpleNamespace(
            fingerprint=self.challenge.input_digest,
            completed_at=timezone.now(),
            result={"status": "created", "id": 71},
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["result"], {"status": "created", "id": 71})
        record_get.assert_called_once_with(
            scope="menus.create_item@1.0.0:42:7:no-session",
            key=self.challenge.idempotency_key,
        )

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_menu_update_readback_rejects_result_for_another_menu(self, record_get):
        self.challenge.capability_id = "menus.update"
        self.challenge.execution_payload = {"menu_id": 17, "name": "Dinner"}
        self.challenge.input_digest = payload_digest(self.challenge.execution_payload)
        record_get.return_value = SimpleNamespace(
            fingerprint=self.challenge.input_digest,
            completed_at=timezone.now(),
            result={"status": "updated", "id": 18},
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 409)

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_pending_or_unconsumed_challenge_never_reads_result(self, record_get):
        self.challenge.status = ConfirmationChallenge.Status.APPROVED
        self.challenge.consumed_at = None

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 409)
        record_get.assert_not_called()

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_other_actor_cannot_read_result(self, record_get):
        self.user.pk = 99

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 404)
        record_get.assert_not_called()

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_missing_active_membership_cannot_read_result(self, record_get):
        self.tenant_resolver_mock.side_effect = BusinessAccessDenied()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 404)
        record_get.assert_not_called()

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_result_with_mismatched_fingerprint_is_not_disclosed(self, record_get):
        record_get.return_value = SimpleNamespace(
            fingerprint="0" * 64,
            completed_at=timezone.now(),
            result={"id": 17, "status": "ready"},
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 409)

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_missing_or_incomplete_record_is_not_disclosed(self, record_get):
        from capabilities.models import IdempotencyRecord

        record_get.side_effect = IdempotencyRecord.DoesNotExist

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 409)

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_malformed_non_string_status_fails_closed(self, record_get):
        from capabilities.types import payload_digest

        record_get.return_value = SimpleNamespace(
            fingerprint=payload_digest(self.challenge.execution_payload),
            completed_at=timezone.now(),
            result={"id": 17, "status": ["ready"]},
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 409)

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_anonymous_request_cannot_read_result(self, record_get):
        self.client.force_authenticate(user=None)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 401)
        record_get.assert_not_called()


@override_settings(
    CAPABILITY_RATE_LIMIT_REDIS_URL="redis://127.0.0.1:6379/1",
    CAPABILITY_RATE_LIMIT_POLICIES={
        "restaurant_order_mutation": {
            "capacity": 10, "refill_per_second": 1,
        },
    },
)
class ConfirmedOrderStatusEndToEndTests(APITestCase):
    """Exercise the durable challenge, authenticated web approval, domain write and readback."""

    def setUp(self):
        from accounts.models import (
            Business, Membership, Permission, Role, RolePermission, User,
        )
        from products.models import Order

        self.user = User.objects.create_user(
            email="confirmation-e2e@example.test",
            password="test-password-only",
            name="Confirmation E2E",
        )
        self.business = Business.objects.create(
            name="Confirmation E2E Restaurant",
            slug="confirmation-e2e-restaurant",
        )
        role = Role.objects.create(
            business=self.business,
            name="E2E Manager",
            code="e2e_manager",
            is_system=False,
        )
        for code in ("orders.update",):
            permission, _ = Permission.objects.get_or_create(
                code=code,
                defaults={"name": code, "description": "E2E test permission"},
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
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_pending_order_status_confirmation(self):
        from urllib.parse import urlsplit

        from capabilities.confirmation_coordinator import ConfirmationCoordinator
        from capabilities.types import (
            ActorContext, ActorType, Effect, ExecutionContext, TenantContext,
        )

        context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id=str(self.user.pk),
                permissions=frozenset({"orders.update"}),
            ),
            tenant=TenantContext(business_id=str(self.business.pk)),
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="confirmation-e2e-request",
            correlation_id="confirmation-e2e-correlation",
            idempotency_key="mcp-request-idempotency",
        )
        pending = ConfirmationCoordinator(
            public_base_url="https://eathub.example",
        ).create_pending_confirmation(
            capability_id="orders.update_status",
            version="1.0.0",
            input_data={"order_id": self.order.pk, "status": "preparing"},
            context=context,
            effect=Effect.WRITE,
        )
        locator = urlsplit(pending["confirmation_url"]).path.split("/")[-1]
        return pending, locator

    def test_pending_approval_atomic_order_update_and_result_readback(self):
        from capabilities.models import AuditEvent, ConfirmationChallenge, IdempotencyRecord
        from products.models import Order

        pending, locator = self._create_pending_order_status_confirmation()
        challenge_url = f"/api/capability-confirmations/{locator}/"
        result_url = f"{challenge_url}result/"

        detail = self.client.get(challenge_url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["operation"], {
            "title": "Update order status",
            "order_id": self.order.pk,
            "target_status": "preparing",
        })

        # The browser cannot replace the operation or its server-owned replay key.
        approved = self.client.post(
            challenge_url,
            {
                "order_id": self.order.pk,
                "status": "cancelled",
                "idempotency_key": "attacker-controlled-key",
            },
            format="json",
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.data["result"], {
            "id": self.order.pk,
            "status": "preparing",
        })

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PREPARING)
        self.assertEqual(
            ConfirmationChallenge.objects.get(
                locator_digest=__import__("hashlib").sha256(locator.encode()).hexdigest()
            ).status,
            ConfirmationChallenge.Status.CONSUMED,
        )
        self.assertEqual(IdempotencyRecord.objects.count(), 1)
        self.assertTrue(AuditEvent.objects.filter(
            capability_id="orders.update_status",
            outcome="success",
            business_id=str(self.business.pk),
        ).exists())

        # A retry returns the committed result; it must not apply a second transition.
        retry = self.client.post(
            challenge_url,
            {"status": "completed"},
            format="json",
        )
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data["result"]["status"], "preparing")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PREPARING)
        self.assertEqual(IdempotencyRecord.objects.count(), 1)

        readback = self.client.get(result_url)
        self.assertEqual(readback.status_code, 200)
        self.assertEqual(readback.data["result"], {
            "id": self.order.pk,
            "status": "preparing",
        })
        self.assertEqual(IdempotencyRecord.objects.count(), 1)

    def test_another_authenticated_user_cannot_approve_pending_operation(self):
        from accounts.models import User
        from capabilities.models import ConfirmationChallenge

        _pending, locator = self._create_pending_order_status_confirmation()
        other_user = User.objects.create_user(
            email="other-confirmation-e2e@example.test",
            password="test-password-only",
            name="Other User",
            number="e2e-other-0001",
        )
        self.client.force_authenticate(user=other_user)

        response = self.client.post(
            f"/api/capability-confirmations/{locator}/",
            {},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            ConfirmationChallenge.objects.get(
                locator_digest=__import__("hashlib").sha256(locator.encode()).hexdigest()
            ).status,
            ConfirmationChallenge.Status.PENDING,
        )
