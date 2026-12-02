from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Business, Membership, Role, User
from products.application.delete_menu_item import DeleteMenuItem
from products.infrastructure.django.menu_write_repository import (
    DjangoMenuWriteRepository,
)
from products.models import Menu, MenuItem


class DeleteMenuItemUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.repository.delete_menu_item.return_value = True
        self.use_case = DeleteMenuItem(self.repository)

    def test_deletes_using_scalar_tenant_and_item_identifiers(self):
        result = self.use_case.execute(business_id=3, item_id=41)

        self.assertTrue(result)
        self.repository.delete_menu_item.assert_called_once_with(
            business_id=3,
            item_id=41,
        )

    def test_returns_false_when_item_is_not_found_for_tenant(self):
        self.repository.delete_menu_item.return_value = False

        result = self.use_case.execute(business_id=3, item_id=99)

        self.assertFalse(result)
        self.repository.delete_menu_item.assert_called_once_with(
            business_id=3,
            item_id=99,
        )

    def test_application_use_case_has_no_framework_or_infrastructure_dependency(self):
        source = Path(__file__).parent.joinpath(
            "application", "delete_menu_item.py"
        ).read_text(encoding="utf-8")
        for forbidden in (
            "django",
            "rest_framework",
            "accounts.models",
            "products.infrastructure",
            "products.services.menu_service",
        ):
            self.assertNotIn(forbidden, source)


class DjangoMenuItemDeleteRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Delete Menu Item Business")
        self.other_business = Business.objects.create(name="Other Delete Business")
        self.menu = Menu.objects.create(
            business=self.business,
            name="Lunch",
            category="Food",
        )
        self.item = MenuItem.objects.create(
            business=self.business,
            menu=self.menu,
            name="Original",
            price=Decimal("10.00"),
        )
        self.repository = DjangoMenuWriteRepository()

    def test_deletes_item_owned_by_business(self):
        result = self.repository.delete_menu_item(
            business_id=self.business.pk,
            item_id=self.item.pk,
        )

        self.assertTrue(result)
        self.assertFalse(MenuItem.objects.filter(pk=self.item.pk).exists())

    def test_foreign_tenant_item_is_not_deleted(self):
        foreign_menu = Menu.objects.create(
            business=self.other_business,
            name="Foreign",
            category="Food",
        )
        foreign_item = MenuItem.objects.create(
            business=self.other_business,
            menu=foreign_menu,
            name="Foreign item",
            price=Decimal("15.00"),
        )

        result = self.repository.delete_menu_item(
            business_id=self.business.pk,
            item_id=foreign_item.pk,
        )

        self.assertFalse(result)
        self.assertTrue(MenuItem.objects.filter(pk=foreign_item.pk).exists())

    def test_missing_item_returns_false(self):
        result = self.repository.delete_menu_item(
            business_id=self.business.pk,
            item_id=999999,
        )

        self.assertFalse(result)

    def test_bootstrap_delete_rolls_back_repository_delete_when_operation_fails(self):
        from products.bootstrap import delete_menu_item

        original_delete = DjangoMenuWriteRepository.delete_menu_item

        def delete_then_fail(repository, **kwargs):
            original_delete(repository, **kwargs)
            raise RuntimeError("simulated failure after deletion")

        with patch.object(
            DjangoMenuWriteRepository,
            "delete_menu_item",
            delete_then_fail,
        ):
            with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                delete_menu_item(
                    business_id=self.business.pk,
                    item_id=self.item.pk,
                )

        self.assertTrue(MenuItem.objects.filter(pk=self.item.pk).exists())


class MenuItemDeleteApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="menu-item-delete@example.com",
            password="password",
            name="Menu Item Delete User",
            number="8102",
        )
        self.business = Business.objects.create(name="Menu Item Delete Business")
        self.other_business = Business.objects.create(name="Other Menu Item Delete Business")
        role = Role.objects.create(business=self.business, name="Owner", code="OWNER")
        other_role = Role.objects.create(
            business=self.other_business,
            name="Owner",
            code="OWNER",
        )
        Membership.objects.create(
            user=self.user,
            business=self.business,
            role=role,
            is_active=True,
        )
        Membership.objects.create(
            user=self.user,
            business=self.other_business,
            role=other_role,
            is_active=True,
        )
        self.menu = Menu.objects.create(
            business=self.business,
            name="Main Menu",
            category="Food",
        )
        self.item = MenuItem.objects.create(
            business=self.business,
            menu=self.menu,
            name="Burger",
            price=Decimal("12.00"),
        )
        self.other_menu = Menu.objects.create(
            business=self.other_business,
            name="Other Menu",
            category="Food",
        )
        self.foreign_item = MenuItem.objects.create(
            business=self.other_business,
            menu=self.other_menu,
            name="Foreign Burger",
            price=Decimal("14.00"),
        )
        self.client.force_authenticate(self.user)
        self.client.defaults["HTTP_X_BUSINESS_ID"] = str(self.business.pk)

    def test_delete_returns_204_and_removes_item(self):
        response = self.client.delete(
            f"/api/products/menu-items/{self.item.pk}/delete/"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(MenuItem.objects.filter(pk=self.item.pk).exists())

    def test_delete_returns_404_for_missing_item(self):
        response = self.client.delete("/api/products/menu-items/999999/delete/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_returns_404_and_preserves_foreign_tenant_item(self):
        response = self.client.delete(
            f"/api/products/menu-items/{self.foreign_item.pk}/delete/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(MenuItem.objects.filter(pk=self.foreign_item.pk).exists())


class MenuItemDeletePresentationArchitectureTests(SimpleTestCase):
    def test_delete_view_does_not_depend_on_orm_or_menu_service(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "menu_item_delete_views.py"
        ).read_text(encoding="utf-8")
        self.assertIn("delete_menu_item", source)
        self.assertIn("request.business_id", source)
        self.assertNotIn("DjangoMenuWriteRepository", source)
        self.assertNotIn("MenuService", source)
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")

    def test_bootstrap_composes_application_use_case(self):
        source = Path(__file__).parent.joinpath("bootstrap.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(\n            "from products.application.delete_menu_item import DeleteMenuItem",\n            source,\n        )
        self.assertIn("@transaction.atomic\ndef delete_menu_item", source)
