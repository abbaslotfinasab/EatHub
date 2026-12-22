from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from capabilities.models import ConfirmationChallenge
from capabilities.presentation.confirmation_api import _completed_business_currency_result
from capabilities.types import ActorContext, ActorType, TenantContext, payload_digest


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
        self.assertIsNone(_completed_business_currency_result(
            challenge=self.challenge,
            actor=self.actor,
            tenant=self.tenant,
        ))
