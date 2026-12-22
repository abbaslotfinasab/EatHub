from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient, APITestCase

from capabilities.models import ConfirmationChallenge
from capabilities.presentation.confirmation_api import _completed_business_currency_result
from capabilities.types import (
    ActorContext,
    ActorType,
    TenantContext,
    payload_digest,
)


class CompletedBusinessCurrencyResultTests(TestCase):
    def setUp(self):
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=frozenset({"business.profile.update"}),
        )
        self.tenant = TenantContext(business_id="73")
        self.challenge = SimpleNamespace(
            capability_id="businesses.update_currency",
            capability_version="1.0.0",
            status=ConfirmationChallenge.Status.CONSUMED,
            execution_payload={"currency_code": "EUR"},
            idempotency_key="confirmation:currency:key",
        )
        self.challenge.idempotency_digest = sha256(
            self.challenge.idempotency_key.encode("utf-8")
        ).hexdigest()
        self.challenge.input_digest = payload_digest(self.challenge.execution_payload)

    def test_reads_only_the_exact_committed_result(self):
        record = SimpleNamespace(
            completed_at=object(),
            fingerprint=self.challenge.input_digest,
            result={"business_id": 73, "updated": True},
        )
        with patch(
            "capabilities.presentation.confirmation_api.IdempotencyRecord.objects.filter",
            return_value=SimpleNamespace(first=lambda: record),
        ) as lookup:
            result = _completed_business_currency_result(
                challenge=self.challenge,
                actor=self.actor,
                tenant=self.tenant,
            )
        self.assertEqual(result, {"business_id": 73, "updated": True})
        lookup.assert_called_once_with(
            scope="businesses.update_currency@1.0.0:41:73:no-session",
            key=self.challenge.idempotency_key,
        )

    def test_rejects_mismatched_or_untrusted_payload_and_result(self):
        self.challenge.execution_payload = {"currency_code": "ZZZ"}
        self.assertIsNone(
            _completed_business_currency_result(
                challenge=self.challenge,
                actor=self.actor,
                tenant=self.tenant,
            )
        )


@override_settings(ROOT_URLCONF="capabilities.test_confirmation_urls")
class BusinessCurrencyConfirmationAPIViewTests(APITestCase):
    def test_post_executes_only_the_confirmed_currency_capability(self):
        locator = "c" * 43
        user = SimpleNamespace(pk=41, is_authenticated=True)
        client = APIClient()
        client.force_authenticate(user=user)
        actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=frozenset({"business.profile.update"}),
        )
        tenant = TenantContext(business_id="73")
        challenge = SimpleNamespace(
            pk=91,
            actor_id="41",
            business_id="73",
            table_session_id=None,
            capability_id="businesses.update_currency",
            capability_version="1.0.0",
            status=ConfirmationChallenge.Status.APPROVED,
            execution_payload={"currency_code": "EUR"},
            idempotency_key="confirmation:91:currency-key",
        )
        result = SimpleNamespace(data={"business_id": 73, "updated": True})
        with (
            patch(
                "capabilities.presentation.confirmation_api._load_challenge",
                return_value=challenge,
            ),
            patch(
                "capabilities.presentation.confirmation_api._trusted_context",
                return_value=(actor, tenant),
            ),
            patch(
                "capabilities.presentation.confirmation_api.ConfirmationEvidenceService.approve",
                return_value=challenge,
            ),
            patch(
                "capabilities.presentation.confirmation_api._build_confirmation_dispatcher",
                return_value=object(),
            ),
            patch(
                "capabilities.presentation.confirmation_api.DjangoConfirmationExecutor.execute",
                return_value=result,
            ) as execute,
        ):
            response = client.post(
                f"/api/capability-confirmations/{locator}/",
                {},
                format="json",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["capability"], "businesses.update_currency")
        self.assertEqual(response.data["result"], {"business_id": 73, "updated": True})
        context = execute.call_args.kwargs["context"]
        self.assertEqual(context.disclosure_purpose, "business_profile_management")
        self.assertEqual(
            execute.call_args.kwargs["input_data"],
            {"currency_code": "EUR"},
        )
