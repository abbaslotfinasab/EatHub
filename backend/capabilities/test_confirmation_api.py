from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.tenant_context import BusinessAccessDenied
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
            actor_id="42",
            business_id="business-7",
            table_session_id=None,
            expires_at=timezone.now() + timedelta(minutes=4),
            status=ConfirmationChallenge.Status.PENDING,
            capability_id="orders.update_status",
            capability_version="1.0.0",
            operation_summary={"title": "Update order", "status": "ready"},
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

    @patch("capabilities.presentation.confirmation_api.ConfirmationEvidenceService")
    def test_post_approves_using_authenticated_actor_and_resolved_tenant(self, service_class):
        service_class.return_value.approve.return_value = SimpleNamespace(
            status=ConfirmationChallenge.Status.APPROVED,
            approved_at=self.challenge.approved_at,
        )

        response = self.client.post(URL, {}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], ConfirmationChallenge.Status.APPROVED)
        kwargs = service_class.return_value.approve.call_args.kwargs
        self.assertEqual(kwargs["locator"], LOCATOR)
        self.assertEqual(kwargs["authenticated_actor"].actor_id, "42")
        self.assertEqual(kwargs["authenticated_actor"].actor_type, ActorType.RESTAURANT_MEMBER)
        self.assertEqual(kwargs["tenant"].business_id, "7")

    def test_table_session_challenges_fail_closed(self):
        self.challenge.table_session_id = "table-session-1"

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 404)

    def test_anonymous_request_cannot_read_confirmation(self):
        self.client.force_authenticate(user=None)

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 401)
