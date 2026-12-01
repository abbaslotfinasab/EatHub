from unittest.mock import Mock

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from accounts.application.business_inventory_settings import (
    BusinessInventoryBusinessNotFoundError,
    GetBusinessInventorySettings,
    UpdateBusinessInventorySettings,
)
from accounts.infrastructure.django.business_inventory_settings_repository import (
    DjangoBusinessInventorySettingsRepository,
)
from accounts.models import Business, User
from accounts.services.business_service import BusinessService


class GetBusinessInventorySettingsTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.use_case = GetBusinessInventorySettings(self.repository)

    def test_reads_inventory_setting_for_explicit_business(self):
        self.repository.get_inventory_enabled.return_value = True

        result = self.use_case.execute(business_id=41)

        self.assertTrue(result)
        self.repository.get_inventory_enabled.assert_called_once_with(business_id=41)

    def test_missing_business_is_reported(self):
        self.repository.get_inventory_enabled.return_value = None

        with self.assertRaises(BusinessInventoryBusinessNotFoundError):
            self.use_case.execute(business_id=99)
        self.repository.get_inventory_enabled.assert_called_once_with(business_id=99)


class UpdateBusinessInventorySettingsTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.use_case = UpdateBusinessInventorySettings(self.repository)

    def test_enables_inventory_for_the_explicit_business(self):
        self.repository.set_inventory_enabled.return_value = True

        result = self.use_case.execute(business_id=41, inventory_enabled=True)

        self.assertTrue(result)
        self.repository.set_inventory_enabled.assert_called_once_with(
            business_id=41,
            enabled=True,
        )

    def test_disables_inventory_for_the_explicit_business(self):
        self.repository.set_inventory_enabled.return_value = True

        result = self.use_case.execute(business_id=52, inventory_enabled=False)

        self.assertFalse(result)
        self.repository.set_inventory_enabled.assert_called_once_with(
            business_id=52,
            enabled=False,
        )

    def test_missing_business_is_reported(self):
        self.repository.set_inventory_enabled.return_value = False

        with self.assertRaises(BusinessInventoryBusinessNotFoundError):
            self.use_case.execute(business_id=99, inventory_enabled=True)
        self.repository.set_inventory_enabled.assert_called_once_with(
            business_id=99,
            enabled=True,
        )


class DjangoBusinessInventorySettingsRepositoryTests(TestCase):
    def test_update_is_scoped_to_the_requested_business(self):
        first = Business.objects.create(name="Inventory First", inventory_enabled=False)
        second = Business.objects.create(name="Inventory Second", inventory_enabled=False)

        repository = DjangoBusinessInventorySettingsRepository()
        self.assertTrue(repository.set_inventory_enabled(business_id=first.pk, enabled=True))

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(first.inventory_enabled)
        self.assertFalse(second.inventory_enabled)

    def test_update_returns_false_for_a_missing_business(self):
        repository = DjangoBusinessInventorySettingsRepository()

        self.assertFalse(repository.set_inventory_enabled(business_id=999999, enabled=True))

    def test_read_returns_setting_for_requested_business_only(self):
        first = Business.objects.create(name="Inventory Read First", inventory_enabled=True)
        second = Business.objects.create(name="Inventory Read Second", inventory_enabled=False)
        repository = DjangoBusinessInventorySettingsRepository()

        self.assertTrue(repository.get_inventory_enabled(business_id=first.pk))
        self.assertFalse(repository.get_inventory_enabled(business_id=second.pk))
        self.assertIsNone(repository.get_inventory_enabled(business_id=999999))


class BusinessInventorySettingsApplicationAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(
            email="inventory-application-owner@example.test",
            password="test-password",
            name="Inventory Application Owner",
            number="inv-owner-01",
        )
        self.first_business = BusinessService.create_business(self.owner, "Application First")
        self.second_business = BusinessService.create_business(self.owner, "Application Second")
        self.client.force_authenticate(user=self.owner)
        self.url = "/api/accounts/business/inventory-settings/"

    def test_get_reads_only_the_explicitly_selected_business(self):
        self.first_business.inventory_enabled = True
        self.first_business.save(update_fields=["inventory_enabled"])
        self.second_business.inventory_enabled = False
        self.second_business.save(update_fields=["inventory_enabled"])
        self.client.credentials(HTTP_X_BUSINESS_ID=str(self.first_business.pk))

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {"inventory_enabled": True})

    def test_patch_without_setting_preserves_current_value(self):
        self.first_business.inventory_enabled = True
        self.first_business.save(update_fields=["inventory_enabled"])
        self.client.credentials(HTTP_X_BUSINESS_ID=str(self.first_business.pk))

        response = self.client.patch(self.url, {}, format="json")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {"inventory_enabled": True})
        self.first_business.refresh_from_db()
        self.assertTrue(self.first_business.inventory_enabled)

    def test_patch_updates_only_the_explicitly_selected_business(self):
        self.client.credentials(HTTP_X_BUSINESS_ID=str(self.first_business.pk))
        response = self.client.patch(
            self.url, {"inventory_enabled": True}, format="json"
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {"inventory_enabled": True})
        self.first_business.refresh_from_db()
        self.second_business.refresh_from_db()
        self.assertTrue(self.first_business.inventory_enabled)
        self.assertFalse(self.second_business.inventory_enabled)
