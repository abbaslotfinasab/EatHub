from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APIClient, APITestCase

from capabilities.models import ConfirmationChallenge
from capabilities.presentation.confirmation_api import (
    _completed_business_profile_result,
)
from capabilities.types import ActorContext, ActorType, TenantContext


LOCATOR = "b" * 43
URL = f"/api/capability-confirmations/{LOCATOR}/"


@override_settings(ROOT_URLCONF="capabilities.test_confirmation_urls")
class BusinessProfileConfirmationAPIViewTests(APITestCase):
    def setUp(self):
        self.user = SimpleNamespace(pk=41, is_authenticated=True)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=frozenset({"business.profile.update"}),
        )
        self.tenant = TenantContext(business_id="73")
        self.challenge = SimpleNamespace(
            pk=12,
            actor_id="41",
            business_id="73",
            table_session_id=None,
            capability_id="businesses.update_profile",
            capability_version="1.0.0",
            status=ConfirmationChallenge.Status.APPROVED,
            execution_payload={"name": "New name"},
            operation_summary={"title": "Update business profile", "changes": {"name": "New name"}},
            idempotency_key="confirmation:12:server-key",
            idempotency_digest="a" * 64,
            input_digest="b" * 64,
            approved_by_actor_id="41",
            approved_at=object(),
            consumed_at=object(),
        )

    def test_completed_profile_result_requires_exact_idempotency_record_binding(self):
        from hashlib import sha256
        from capabilities.types import payload_digest

        self.challenge.status = ConfirmationChallenge.Status.CONSUMED
        self.challenge.idempotency_digest = sha256(
            self.challenge.idempotency_key.encode("utf-8")
        ).hexdigest()
        self.challenge.input_digest = payload_digest(self.challenge.execution_payload)
        record = SimpleNamespace(
            completed_at=object(),
            fingerprint=self.challenge.input_digest,
            result={"business_id": 73, "updated": True},
        )
        query = SimpleNamespace(first=lambda: record)
        with patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.filter", return_value=query) as lookup:
            result = _completed_business_profile_result(
                challenge=self.challenge,
                actor=self.actor,
                tenant=self.tenant,
            )
        self.assertEqual(result, {"business_id": 73, "updated": True})
        lookup.assert_called_once_with(
            scope="businesses.update_profile@1.0.0:41:73:no-session",
            key=self.challenge.idempotency_key,
        )

    def test_completed_profile_result_rejects_mismatched_result(self):
        self.challenge.status = ConfirmationChallenge.Status.CONSUMED
        record = SimpleNamespace(
            completed_at=object(),
            fingerprint=self.challenge.input_digest,
            result={"business_id": 999, "updated": True},
        )
        with patch(
            "capabilities.presentation.confirmation_api.IdempotencyRecord.objects.filter",
            return_value=SimpleNamespace(first=lambda: record),
        ):
            self.assertIsNone(_completed_business_profile_result(
                challenge=self.challenge,
                actor=self.actor,
                tenant=self.tenant,
            ))

    def test_post_executes_only_approved_profile_capability_with_correct_disclosure(self):
        self.challenge.status = ConfirmationChallenge.Status.APPROVED
        result = SimpleNamespace(data={"business_id": 73, "updated": True})
        with (
            patch("capabilities.presentation.confirmation_api._load_challenge", return_value=self.challenge),
            patch("capabilities.presentation.confirmation_api._trusted_context", return_value=(self.actor, self.tenant)),
            patch("capabilities.presentation.confirmation_api.ConfirmationEvidenceService.approve", return_value=self.challenge),
            patch("capabilities.presentation.confirmation_api._build_confirmation_dispatcher", return_value=object()),
            patch("capabilities.presentation.confirmation_api.DjangoConfirmationExecutor.execute", return_value=result) as execute,
        ):
            response = self.client.post(URL, {}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            "status": "completed",
            "capability": "businesses.update_profile",
            "version": "1.0.0",
            "result": {"business_id": 73, "updated": True},
        })
        context = execute.call_args.kwargs["context"]
        self.assertEqual(context.disclosure_purpose, "business_profile_management")
        self.assertEqual(execute.call_args.kwargs["input_data"], {"name": "New name"})
