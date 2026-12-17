from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.tenant_context import BusinessAccessDenied
from capabilities.dispatcher import CapabilityResult
from capabilities.models import ConfirmationChallenge
from capabilities.types import ActorType


LOCATOR = "a" * 43
URL = f"/api/capability-confirmations/{LOCATOR}/"


class ConfirmationChallengeAPIViewTests(APITestCase):
    def setUp(self):
        self.user = SimpleNamespace(pk=42, is_authenticated=True)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.challenge = SimpleNamespace(
            pk=12,
            actor_id="42",
            business_id="7",
            table_session_id=None,
            expires_at=timezone.now() + timedelta(minutes=4),
            status=ConfirmationChallenge.Status.PENDING,
            capability_id="orders.update_status",
            capability_version="1.0.0",
            operation_summary={"title": "Update order status", "order_id": 91, "target_status": "ready"},
            execution_payload={"order_id": 91, "status": "ready"},
            idempotency_key="confirmation:12:server-generated",
            idempotency_digest=sha256(b"confirmation:12:server-generated").hexdigest(),
            input_digest="b" * 64,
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
        self.assertEqual(response.data["status"], ConfirmationChallenge.Status.PENDING)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.tenant_resolver_mock.assert_called_once_with(user=self.user, business_id="7")

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.filter")
    def test_consumed_challenge_get_returns_only_committed_allowlisted_result(self, records):
        self.challenge.status = ConfirmationChallenge.Status.CONSUMED
        self.challenge.input_digest = __import__(
            "capabilities.types", fromlist=["payload_digest"]
        ).payload_digest(self.challenge.execution_payload)
        records.return_value.first.return_value = SimpleNamespace(
            completed_at=timezone.now(),
            fingerprint=self.challenge.input_digest,
            result={"id": 91, "status": "ready"},
        )

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "completed")
        self.assertEqual(response.data["result"], {"id": 91, "status": "ready"})
        self.assertNotIn("execution_payload", response.data)
        records.assert_called_once_with(
            scope="orders.update_status@1.0.0:42:7:no-session",
            key=self.challenge.idempotency_key,
        )

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.filter")
    def test_consumed_challenge_hides_missing_or_invalid_stored_result(self, records):
        self.challenge.status = ConfirmationChallenge.Status.CONSUMED
        self.challenge.input_digest = __import__(
            "capabilities.types", fromlist=["payload_digest"]
        ).payload_digest(self.challenge.execution_payload)
        records.return_value.first.return_value = SimpleNamespace(
            completed_at=timezone.now(),
            fingerprint=self.challenge.input_digest,
            result={"id": 91, "customer_phone": "must-not-leak"},
        )

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "completed")
        self.assertIsNone(response.data["result"])

    def test_other_actor_cannot_read_challenge(self):
        self.user.pk = 99
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 404)
        self.tenant_resolver_mock.assert_not_called()

    def test_tenant_membership_is_rechecked_before_read(self):
        self.tenant_resolver_mock.side_effect = BusinessAccessDenied()
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 404)

    @patch("capabilities.presentation.confirmation_api._build_confirmation_dispatcher")
    @patch("capabilities.presentation.confirmation_api.DjangoConfirmationExecutor.execute")
    @patch("capabilities.presentation.confirmation_api.ConfirmationEvidenceService")
    def test_post_approves_and_executes_with_stored_payload_and_server_key(
        self, service_class, execute, dispatcher_builder,
    ):
        service_class.return_value.approve.return_value = self.challenge
        execute.return_value = CapabilityResult(
            data={"id": 91, "status": "ready"},
            meta={"capability": "orders.update_status", "version": "1.0.0"},
        )
        dispatcher_builder.return_value = object()

        response = self.client.post(URL, {"status": "cancelled"}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "completed")
        self.assertEqual(response.data["result"], {"id": 91, "status": "ready"})
        approve_kwargs = service_class.return_value.approve.call_args.kwargs
        self.assertEqual(approve_kwargs["locator"], LOCATOR)
        self.assertEqual(approve_kwargs["authenticated_actor"].actor_id, "42")
        self.assertEqual(approve_kwargs["authenticated_actor"].actor_type, ActorType.RESTAURANT_MEMBER)
        self.assertEqual(approve_kwargs["tenant"].business_id, "7")
        execute_kwargs = execute.call_args.kwargs
        self.assertEqual(execute_kwargs["input_data"], self.challenge.execution_payload)
        self.assertEqual(execute_kwargs["context"].idempotency_key, self.challenge.idempotency_key)
        self.assertEqual(execute_kwargs["context"].actor.actor_id, "42")
        self.assertEqual(execute_kwargs["context"].tenant.business_id, "7")
        self.assertEqual(execute_kwargs["locator"], LOCATOR)
        self.assertEqual(execute_kwargs["dispatcher"], dispatcher_builder.return_value)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    @patch("capabilities.presentation.confirmation_api.DjangoConfirmationExecutor.execute")
    @patch("capabilities.presentation.confirmation_api.ConfirmationEvidenceService")
    def test_post_fails_closed_for_unsupported_or_unpersisted_execution(
        self, service_class, execute,
    ):
        self.challenge.execution_payload = None
        service_class.return_value.approve.return_value = self.challenge
        response = self.client.post(URL, {}, format="json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "CONFIRMATION_EXECUTION_UNSUPPORTED")
        execute.assert_not_called()

    @patch("capabilities.presentation.confirmation_api._build_confirmation_dispatcher")
    @patch("capabilities.presentation.confirmation_api.DjangoConfirmationExecutor.execute")
    @patch("capabilities.presentation.confirmation_api.ConfirmationEvidenceService")
    def test_duplicate_post_returns_executor_replay_result(
        self, service_class, execute, dispatcher_builder,
    ):
        self.challenge.status = ConfirmationChallenge.Status.CONSUMED
        service_class.return_value.approve.return_value = self.challenge
        execute.return_value = CapabilityResult(
            data={"id": 91, "status": "ready"},
            meta={"capability": "orders.update_status", "version": "1.0.0"},
        )
        response = self.client.post(URL, {}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["result"], {"id": 91, "status": "ready"})
        execute.assert_called_once()

    def test_table_session_challenges_fail_closed(self):
        self.challenge.table_session_id = "table-session-1"
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 404)

    def test_anonymous_request_cannot_read_confirmation(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 401)
