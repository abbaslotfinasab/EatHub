from unittest import TestCase
from unittest.mock import Mock

from accounts.application.business_profile_update_result import (
    BusinessProfileUpdatePersistenceResult,
)
from accounts.application.update_business_profile import UpdateBusinessProfile


class UpdateBusinessProfileCurrencyTests(TestCase):
    def setUp(self):
        self.repository = Mock()
        self.repository.update_profile.return_value = BusinessProfileUpdatePersistenceResult(
            previous_logo_path=None,
        )
        self.storage = Mock()
        self.service = UpdateBusinessProfile(self.repository, self.storage)

    def test_currency_is_validated_and_persisted_through_repository(self):
        self.service.execute(business_id=73, currency_code="EUR")
        self.repository.update_profile.assert_called_once_with(
            business_id=73,
            changes={"currency_code": "EUR"},
        )

    def test_unsupported_currency_is_rejected_before_repository_write(self):
        with self.assertRaises(ValueError):
            self.service.execute(business_id=73, currency_code="ZZZ")
        self.repository.update_profile.assert_not_called()
