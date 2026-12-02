from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Business, Membership, Role, User
from products.application.delete_menu import DeleteMenu
from products.infrastructure.django.menu_write_repository import (
    DjangoMenuWriteRepository,
)
from products.models import Menu, MenuItem


class DeleteMenuUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.repository = Mock()
        self.repository.delete_menu.return_value = True
        self.use_case = DeleteMenu(self.repository)

    def test_deletes_using_scalar_tenant_and_menu_identifiers(self):
        result = self.use_case.execute(business_id=3, menu_id=41)

        self.assertTrue(result)
        self.repository.delete_menu.assert_called_once_with(
            business_id=3,
            menu_id=41,
        )

    def test_returns_false_when_menu_is_not_found_for_tenant(self):
        self.repository.delete_menu.return_value = False

        result = self.use_case.execute(business_id=3, menu_id=99)

        self.assertFalse(result)
        self.repository.delete_menu.assert_called_once_with(
            business_id=3,
            menu_id=99,
        )

    def test_application_use_case_has_no_framework_or_infrastructure_dependency(self):
        source = Path(__file__).parent.joinpath(
            "application", "delete_menu.py"
        ).read_text(encoding="utf-8")
        for forbidden in (
            "django",
            "rest_framework",
            "accounts.models",
            "products.infrastructure",
            "products.services.menu_service",
        ):
            self.assertNotIn(forbidden, source)


class DjangoMenuDeleteRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Delete Menu Business")
        self.other_business = Business.objects.create(name="Other Delete Menu Business")
        self.menu = Menu.objects.create(
            business=self.business,
            name="Lunch",
            category="Food",
        )
        self.item = MenuItem.objects.create(
            business=self.business,
            menu=self.menu,
            name="Burger",
            price=Decimal("12.00"),
        )
        self.repository = DjangoMenuWriteRepository()

    def test_deletes_tenant_menu_and_preserves_existing_cascade_behavior(self):
        result = self.repository.delete_menu(
            business_id=self.business.pk,
            menu_id=self.menu.pk,
        )

        self.assertTrue(result)
        self.assertFalse(Menu.objects.filter(pk=self.menu.pk).exists())
        self.assertFalse(MenuItem.objects.filter(pk=self.item.pk).exists())

    def test_foreign_tenant_menu_is_not_deleted(self):
        foreign_menu = Menu.objects.create(
            business=self.other_business,
            name="Foreign Menu",
            category="Food",
        )

        result = self.repository.delete_menu(
            business_id=self.business.pk,
            menu_id=foreign_menu.pk,
        )

        self.assertFalse(result)
        self.assertTrue(Menu.objects.filter(pk=foreign_menu.pk).exists())

    def test_missing_menu_returns_false(self):
        result = self.repository.delete_menu(
            business_id=self.business.pk,
            menu_id=999999,
        )

        self.assertFalse(result)

    def test_bootstrap_delete_rolls_back_when_failure_occurs_after_delete(self):
        from products.bootstrap import delete_menu

        original_delete = DjangoMenuWriteRepository.delete_menu

        def delete_then_fail(repository, **kwargs):
            original_delete(repository, **kwargs)
            raise RuntimeError("simulated failure after deletion")

        with patch.object(
            DjangoMenuWriteRepository,
            "delete_menu",
            delete_then_fail,
        ):
            with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                delete_menu(
                    business_id=self.business.pk,
                    menu_id=self.menu.pk,
                )

        self.assertTrue(Menu.objects.filter(pk=self.menu.pk).exists())
        self.assertTrue(MenuItem.objects.filter(pk=self.item.pk).exists())


class MenuDeleteApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="menu-delete@example.com",
            password="password",
            name="Menu Delete User",
            number="8201",
        )
        self.business = Business.objects.create(name="Menu Delete Business")
        self.other_business = Business.objects.create(name="Other Menu Delete Business")
        role = Role.objects.create(
            business=self.business,
            name="Owner",
            code="OWNER",
        )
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
        self.foreign_menu = Menu.objects.create(
            business=self.other_business,
            name="Foreign Menu",
            category="Food",
        )
        self.client.force_authenticate(self.user)
        self.client.defaults["HTTP_X_BUSINESS_ID"] = str(self.business.pk)

    def test_delete_returns_204_and_removes_menu_and_items(self):
        response = self.client.delete(
            f"/api/products/menus/{self.menu.pk}/delete/"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Menu.objects.filter(pk=self.menu.pk).exists())
        self.assertFalse(MenuItem.objects.filter(pk=self.item.pk).exists())

    def test_delete_returns_404_for_missing_menu(self):
        response = self.client.delete("/api/products/menus/999999/delete/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_returns_404_and_preserves_foreign_tenant_menu(self):
        response = self.client.delete(
            f"/api/products/menus/{self.foreign_menu.pk}/delete/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(Menu.objects.filter(pk=self.foreign_menu.pk).exists())


class MenuDeletePresentationArchitectureTests(SimpleTestCase):
    def test_delete_view_uses_application_composition_not_orm_or_service(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "menu_delete_views.py"
        ).read_text(encoding="utf-8")

        self.assertIn("from products.bootstrap import delete_menu", source)
        self.assertIn("business_id=request.business_id", source)
        self.assertNotIn("DjangoMenuWriteRepository", source)
        self.assertNotIn("MenuService", source)
        self.assertNotRegex(source, r"request\\.(business|membership|role)\\b")

    def test_bootstrap_composes_application_use_case(self):
        source = Path(__file__).parent.joinpath("bootstrap.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "from products.application.delete_menu import DeleteMenu",
            source,
        )
        self.assertIn("@transaction.atomic\ndef delete_menu", source)
